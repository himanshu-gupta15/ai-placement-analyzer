from __future__ import annotations

from app.core.config import Settings, StorageBackend
from app.storage.base import FileStorage


def create_storage(settings: Settings) -> FileStorage:
    if settings.storage_backend is StorageBackend.S3:
        from app.storage.s3 import S3FileStorage

        return S3FileStorage(settings)
    if settings.storage_backend is StorageBackend.DATABASE:
        from app.storage.database import DatabaseFileStorage

        return DatabaseFileStorage(settings)
    from app.storage.local import LocalFileStorage

    return LocalFileStorage(settings.storage_local_root)
