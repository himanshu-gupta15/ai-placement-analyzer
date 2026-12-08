"""Physical file lifecycle: upload intents and reliable deletion.

Uses the `file_deletions` table as a transactional outbox:

* **Upload**: before a file is written, an "intent" row (due after a grace
  period) is committed on its own. The transaction that creates the document
  row deletes the intent. If that transaction rolls back or the process dies
  in between, the intent becomes due and the orphan file is removed.
* **Delete**: the keys of deleted documents (or of a deleted account) are
  inserted in the same transaction as the delete. After commit the files are
  removed immediately; anything that fails stays queued for the cron job
  `purge_deleted_files`, so an interrupted deletion always finishes.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import utcnow
from app.core.logging import get_logger
from app.db.session import run_after_commit, run_after_rollback, session_scope
from app.repositories.files import FileDeletionRepository
from app.storage import FileStorage, StorageError

logger = get_logger(__name__)


class FileLifecycle:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        storage: FileStorage,
        orphan_grace: timedelta,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._storage = storage
        self._orphan_grace = orphan_grace

    async def store_for(
        self, session: AsyncSession, key: str, data: bytes, *, content_type: str
    ) -> None:
        """Write a new file that `session`'s pending row will own once committed."""
        async with session_scope(self._sessionmaker) as intent_session:
            await FileDeletionRepository(intent_session).schedule(
                [key], not_before=utcnow() + self._orphan_grace
            )
        await self._storage.put(key, data, content_type=content_type)
        # Adopt the file in the caller's transaction ...
        await FileDeletionRepository(session).cancel(key)

        # ... and if that transaction rolls back, remove the file right away.
        async def discard() -> None:
            await self.delete_now([key])

        run_after_rollback(session, discard)

    async def schedule_deletion(self, session: AsyncSession, keys: list[str]) -> None:
        """Delete `keys` once `session` commits (retried by cron until done)."""
        keys = [k for k in dict.fromkeys(keys) if k]
        if not keys:
            return
        await FileDeletionRepository(session).schedule(keys, not_before=utcnow())

        async def delete_after_commit() -> None:
            await self.delete_now(keys)

        run_after_commit(session, delete_after_commit)

    async def delete_now(self, keys: list[str]) -> int:
        """Delete files and clear their outbox rows; failures stay queued."""
        deleted: list[str] = []
        for key in keys:
            try:
                await self._storage.delete(key)
                deleted.append(key)
            except (StorageError, ValueError) as exc:
                logger.warning("file_delete_deferred", error_type=type(exc).__name__)
                async with session_scope(self._sessionmaker) as session:
                    await FileDeletionRepository(session).record_failure(key, type(exc).__name__)
        if deleted:
            async with session_scope(self._sessionmaker) as session:
                await FileDeletionRepository(session).complete(deleted)
        return len(deleted)

    async def purge_due(self, *, limit: int = 500) -> int:
        """Cron: delete every file whose deletion (or abandoned intent) is due."""
        async with session_scope(self._sessionmaker) as session:
            keys = await FileDeletionRepository(session).due(now=utcnow(), limit=limit)
        if not keys:
            return 0
        return await self.delete_now(keys)
