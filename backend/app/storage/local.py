"""Local-disk storage for development and single-node deployments.

* Root directory is outside the web root (default ``./var/storage``; in Docker a
  named volume shared by the API and the worker).
* Every path is ``root / validated key`` and is re-checked to resolve inside the
  root; symlinks are refused.
* Writes go to a temporary file in the same directory, are fsynced, then
  renamed into place, so a crash never leaves a half-written file under a real key.
* Files are created 0600 and directories 0700.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import uuid
from pathlib import Path

from app.core.logging import get_logger
from app.storage.base import StorageObjectNotFoundError, StorageUnavailableError
from app.storage.keys import validate_key

logger = get_logger(__name__)


class LocalFileStorage:
    backend_name = "local"

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        validate_key(key)
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):  # unreachable for valid keys; defence in depth
            raise StorageUnavailableError()
        return path

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        path = self._path(key)
        try:
            await asyncio.to_thread(self._write_atomic, path, data)
        except OSError as exc:
            logger.error("storage_put_failed", backend="local", error_type=type(exc).__name__)
            raise StorageUnavailableError() from exc

    def _write_atomic(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = path.parent / f".tmp-{uuid.uuid4().hex}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise

    async def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return await asyncio.to_thread(self._read, path)
        except FileNotFoundError as exc:
            raise StorageObjectNotFoundError() from exc
        except OSError as exc:
            logger.error("storage_get_failed", backend="local", error_type=type(exc).__name__)
            raise StorageUnavailableError() from exc

    @staticmethod
    def _read(path: Path) -> bytes:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            return handle.read()

    async def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            await asyncio.to_thread(path.unlink, missing_ok=True)
        except OSError as exc:
            logger.error("storage_delete_failed", backend="local", error_type=type(exc).__name__)
            raise StorageUnavailableError() from exc

    async def exists(self, key: str) -> bool:
        path = self._path(key)
        return await asyncio.to_thread(path.is_file)

    async def check(self) -> None:
        def probe() -> None:
            self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not os.access(self._root, os.W_OK):
                raise PermissionError("storage root is not writable")

        try:
            await asyncio.to_thread(probe)
        except OSError as exc:
            raise StorageUnavailableError() from exc
