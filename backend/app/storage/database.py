"""Files in PostgreSQL (`stored_files`), for small deployments without object storage.

Meant for demos: files share the database's size limit and make its backups larger, so
use S3-compatible storage for real traffic. Each operation opens its own short-lived
connection, so a file write commits independently of the caller's transaction, exactly
like the other backends; `app.services.files` relies on that to clean up orphans.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import asyncpg_dsn
from app.storage.base import StorageObjectNotFoundError, StorageUnavailableError
from app.storage.keys import validate_key

logger = get_logger(__name__)


class DatabaseFileStorage:
    backend_name = "database"

    def __init__(self, settings: Settings) -> None:
        self._dsn = asyncpg_dsn(settings.database_url)
        self._timeout = settings.storage_timeout_s

    @asynccontextmanager
    async def _connection(self, operation: str) -> AsyncIterator[Any]:
        try:
            connection = await asyncpg.connect(
                self._dsn, timeout=self._timeout, command_timeout=self._timeout
            )
            try:
                yield connection
            finally:
                await connection.close(timeout=self._timeout)
        except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
            logger.error(
                "storage_call_failed",
                backend=self.backend_name,
                operation=operation,
                error_type=type(exc).__name__,
            )
            raise StorageUnavailableError() from exc

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        validate_key(key)
        async with self._connection("put") as connection:
            await connection.execute(
                "INSERT INTO stored_files (key, content, content_type) VALUES ($1, $2, $3) "
                "ON CONFLICT (key) DO UPDATE "
                "SET content = EXCLUDED.content, content_type = EXCLUDED.content_type",
                key,
                data,
                content_type,
            )

    async def get(self, key: str) -> bytes:
        validate_key(key)
        async with self._connection("get") as connection:
            content = await connection.fetchval(
                "SELECT content FROM stored_files WHERE key = $1", key
            )
        if content is None:
            raise StorageObjectNotFoundError()
        return bytes(content)

    async def delete(self, key: str) -> None:
        validate_key(key)
        async with self._connection("delete") as connection:
            await connection.execute("DELETE FROM stored_files WHERE key = $1", key)

    async def exists(self, key: str) -> bool:
        validate_key(key)
        async with self._connection("exists") as connection:
            found = await connection.fetchval(
                "SELECT EXISTS (SELECT 1 FROM stored_files WHERE key = $1)", key
            )
        return bool(found)

    async def check(self) -> None:
        async with self._connection("check") as connection:
            await connection.fetchval("SELECT 1 FROM stored_files LIMIT 1")
