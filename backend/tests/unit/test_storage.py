"""Storage backends: generated keys only, no traversal, atomic writes, idempotent deletes."""

from __future__ import annotations

import os
import stat
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import boto3
import pytest
from moto.server import ThreadedMotoServer

from app.core.config import ConfigurationError
from app.storage import FileStorage
from app.storage.base import StorageObjectNotFoundError, StorageUnavailableError
from app.storage.factory import create_storage
from app.storage.keys import (
    DocumentKind,
    InvalidStorageKeyError,
    key_owner,
    new_storage_key,
    validate_key,
)
from app.storage.local import LocalFileStorage
from app.storage.s3 import S3FileStorage
from tests.conftest import make_settings

USER = uuid.UUID("6f1c2d4e-1111-4a2b-9c3d-0123456789ab")

MALICIOUS_KEYS = [
    "../../etc/passwd",
    "/etc/passwd",
    f"users/{USER}/resumes/../../../etc/passwd",
    f"users/{USER}/resumes/{'a' * 31}",
    f"users/{USER}/resumes/{'A' * 32}",
    f"users/{USER}/avatars/{'a' * 32}",
    f"users/{USER}/resumes/{'a' * 32}/",
    f"users/{USER}/resumes/{'a' * 32}\n",
    f"users/not-a-uuid/resumes/{'a' * 32}",
    f"users\\{USER}\\resumes\\{'a' * 32}",
    "",
]


# --- keys ------------------------------------------------------------------------


def test_generated_keys_are_unique_scoped_and_valid() -> None:
    keys = {new_storage_key(USER, DocumentKind.RESUME) for _ in range(200)}
    assert len(keys) == 200
    for key in keys:
        assert validate_key(key) == key
        assert key.startswith(f"users/{USER}/resumes/")
        assert key_owner(key) == USER
    assert "/jobs/" in new_storage_key(USER, DocumentKind.JOB_DESCRIPTION)


@pytest.mark.parametrize("key", MALICIOUS_KEYS)
def test_malicious_keys_are_rejected(key: str) -> None:
    with pytest.raises(InvalidStorageKeyError):
        validate_key(key)


# --- shared behaviour, run against both backends ----------------------------------


@pytest.fixture(scope="module")
def moto_endpoint() -> Iterator[str]:
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    try:
        yield f"http://{host}:{port}"
    finally:
        server.stop()


def _s3(endpoint: str, bucket: str) -> S3FileStorage:
    settings = make_settings(
        storage_backend="s3",
        s3_bucket=bucket,
        s3_endpoint_url=endpoint,
        s3_region="us-east-1",
        s3_access_key_id="testing",
        s3_secret_access_key="testing",
        s3_force_path_style=True,
        storage_timeout_s=5,
    )
    storage = create_storage(settings)
    assert isinstance(storage, S3FileStorage)
    return storage


@pytest.fixture(params=["local", "s3"])
async def storage(
    request: pytest.FixtureRequest, tmp_path: Path, moto_endpoint: str
) -> AsyncIterator[FileStorage]:
    if request.param == "local":
        yield LocalFileStorage(tmp_path / "storage")
        return
    bucket = f"apa-test-{uuid.uuid4().hex[:12]}"
    boto3.client(
        "s3",
        endpoint_url=moto_endpoint,
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    ).create_bucket(Bucket=bucket)
    yield _s3(moto_endpoint, bucket)


async def test_put_get_exists_delete_round_trip(storage: FileStorage) -> None:
    key = new_storage_key(USER, DocumentKind.RESUME)
    await storage.check()
    assert not await storage.exists(key)
    await storage.put(key, b"%PDF-1.7 resume", content_type="application/pdf")
    assert await storage.exists(key)
    assert await storage.get(key) == b"%PDF-1.7 resume"
    await storage.put(key, b"replaced", content_type="application/pdf")
    assert await storage.get(key) == b"replaced"
    await storage.delete(key)
    assert not await storage.exists(key)
    await storage.delete(key)  # idempotent


async def test_missing_object_raises_not_found(storage: FileStorage) -> None:
    with pytest.raises(StorageObjectNotFoundError):
        await storage.get(new_storage_key(USER, DocumentKind.JOB_DESCRIPTION))


@pytest.mark.parametrize("key", MALICIOUS_KEYS[:4])
async def test_backends_refuse_malicious_keys_before_any_io(storage: FileStorage, key: str) -> None:
    for call in (
        storage.put(key, b"x", content_type="application/pdf"),
        storage.get(key),
        storage.delete(key),
        storage.exists(key),
    ):
        with pytest.raises(InvalidStorageKeyError):
            await call


# --- local specifics -------------------------------------------------------------


async def test_local_files_are_private_and_writes_leave_no_temp_files(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    storage = LocalFileStorage(root)
    key = new_storage_key(USER, DocumentKind.RESUME)
    await storage.put(key, b"data", content_type="application/pdf")
    path = root / key
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == [path.name]


async def test_local_refuses_to_follow_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    storage = LocalFileStorage(root)
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    key = new_storage_key(USER, DocumentKind.RESUME)
    (root / key).parent.mkdir(parents=True)
    os.symlink(secret, root / key)
    with pytest.raises(StorageUnavailableError):
        await storage.get(key)


async def test_local_write_failure_is_unavailable_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "storage"
    storage = LocalFileStorage(root)
    key = new_storage_key(USER, DocumentKind.RESUME)

    def fail_fsync(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", fail_fsync)
    with pytest.raises(StorageUnavailableError):
        await storage.put(key, b"data", content_type="application/pdf")
    assert list((root / key).parent.iterdir()) == []  # no temp file, no partial object


async def test_local_check_fails_for_unwritable_root(tmp_path: Path) -> None:
    root = tmp_path / "readonly"
    root.mkdir(mode=0o500)
    try:
        with pytest.raises(StorageUnavailableError):
            await LocalFileStorage(root / "nested").check()
    finally:
        root.chmod(0o700)


# --- S3 specifics ----------------------------------------------------------------


async def test_s3_unreachable_endpoint_is_unavailable() -> None:
    storage = _s3("http://127.0.0.1:1", "missing")
    with pytest.raises(StorageUnavailableError):
        await storage.put(
            new_storage_key(USER, DocumentKind.RESUME), b"x", content_type="application/pdf"
        )


async def test_s3_missing_bucket_fails_health_check(moto_endpoint: str) -> None:
    with pytest.raises(StorageUnavailableError):
        await _s3(moto_endpoint, "no-such-bucket").check()


def test_s3_configuration_is_validated() -> None:
    with pytest.raises(ConfigurationError, match="S3_BUCKET"):
        make_settings(storage_backend="s3")
    with pytest.raises(ConfigurationError, match="S3_ACCESS_KEY_ID"):
        make_settings(storage_backend="s3", s3_bucket="b", s3_access_key_id="only-the-id")


def test_production_requires_absolute_local_root() -> None:
    from tests.conftest import PRODUCTION_OVERRIDES

    with pytest.raises(ConfigurationError, match="STORAGE_LOCAL_ROOT"):
        make_settings(**{**PRODUCTION_OVERRIDES, "storage_local_root": "./var/storage"})
