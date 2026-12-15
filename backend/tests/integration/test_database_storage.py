"""STORAGE_BACKEND=database: the same contract as the local and S3 backends."""

from __future__ import annotations

import uuid

import pytest

from app.core.config import Settings, StorageBackend
from app.storage import (
    DocumentKind,
    FileStorage,
    InvalidStorageKeyError,
    StorageObjectNotFoundError,
    StorageUnavailableError,
    create_storage,
    new_storage_key,
)

USER = uuid.UUID("6f1c2d4e-1111-4a2b-9c3d-0123456789ab")
EVERY_BYTE = bytes(range(256)) * 8


def _storage(settings: Settings, **overrides: object) -> FileStorage:
    update = {"storage_backend": StorageBackend.DATABASE, **overrides}
    storage = create_storage(settings.model_copy(update=update))
    assert storage.backend_name == "database"
    return storage


async def test_round_trip_replace_and_idempotent_delete(settings: Settings) -> None:
    storage = _storage(settings)
    key = new_storage_key(USER, DocumentKind.RESUME)
    await storage.check()
    assert not await storage.exists(key)
    await storage.put(key, EVERY_BYTE, content_type="application/pdf")
    assert await storage.exists(key)
    assert await storage.get(key) == EVERY_BYTE
    await storage.put(key, b"", content_type="application/pdf")
    assert await storage.get(key) == b""  # empty is not missing
    await storage.delete(key)
    await storage.delete(key)
    assert not await storage.exists(key)
    with pytest.raises(StorageObjectNotFoundError):
        await storage.get(key)


async def test_malicious_keys_never_reach_the_database(settings: Settings) -> None:
    storage = _storage(settings, database_url="postgresql+asyncpg://u:p@127.0.0.1:1/x")
    for key in ("../../etc/passwd", "'; DROP TABLE users; --", ""):
        with pytest.raises(InvalidStorageKeyError):
            await storage.get(key)
        with pytest.raises(InvalidStorageKeyError):
            await storage.put(key, b"x", content_type="text/plain")
    valid = new_storage_key(USER, DocumentKind.RESUME)
    with pytest.raises(StorageUnavailableError):  # unreachable: typed error, no details
        await storage.get(valid)
