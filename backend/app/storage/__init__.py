"""File storage behind one interface: local disk (development) or S3-compatible."""

from app.storage.base import (
    FileStorage,
    StorageError,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)
from app.storage.factory import create_storage
from app.storage.keys import DocumentKind, InvalidStorageKeyError, new_storage_key, validate_key

__all__ = [
    "DocumentKind",
    "FileStorage",
    "InvalidStorageKeyError",
    "StorageError",
    "StorageObjectNotFoundError",
    "StorageUnavailableError",
    "create_storage",
    "new_storage_key",
    "validate_key",
]
