"""Recovery sweep for documents nobody is working on (runs as a cron job).

Finds rows that are `uploaded`/`pending` for longer than the longest retry
delay (lost enqueue, ARQ gave up, Redis was flushed) or `processing` with an
expired lease (the worker died), and dispatches them again. Rows that have
used up their attempts are failed (retryable by the user) instead of looping.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import ErrorCode
from app.core.logging import get_logger
from app.db.session import session_scope
from app.models.enums import DocumentType
from app.repositories.indexing import IndexingRepository
from app.repositories.processing import ProcessingRepository
from app.services.dispatch import ProcessingDispatcher
from app.services.processing import TRANSIENT_MESSAGE

logger = get_logger(__name__)

STALE_AFTER = timedelta(minutes=15)
BATCH = 200


class DocumentRecovery:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        dispatcher: ProcessingDispatcher,
        settings: Settings,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._dispatcher = dispatcher
        self._settings = settings

    async def run(self) -> dict[str, int]:
        counts = {"redispatched": 0, "failed": 0, "index_redispatched": 0, "index_failed": 0}
        now = utcnow()
        for document_type in DocumentType:
            to_dispatch = []
            async with session_scope(self._sessionmaker) as session:
                repo = ProcessingRepository(session, document_type)
                for document_id, attempts in await repo.stalled(
                    now=now, queued_before=now - STALE_AFTER, limit=BATCH
                ):
                    if attempts >= self._settings.processing_max_attempts:
                        await repo.mark_failed(
                            document_id,
                            job_id=None,
                            code=ErrorCode.PROCESSING_FAILED.value,
                            message=TRANSIENT_MESSAGE,
                            retryable=True,
                            now=now,
                        )
                        counts["failed"] += 1
                    else:
                        await repo.requeue_expired(document_id, now)
                        to_dispatch.append(document_id)
            for document_id in to_dispatch:
                if await self._dispatcher.dispatch(document_type, document_id):
                    counts["redispatched"] += 1
            await self._recover_indexing(document_type, now, counts)
        if any(counts.values()):
            logger.info("documents_recovered", **counts)
        return counts

    async def _recover_indexing(
        self, document_type: DocumentType, now: datetime, counts: dict[str, int]
    ) -> None:
        from app.services.indexing import INDEX_LEASE_SECONDS

        to_dispatch = []
        async with session_scope(self._sessionmaker) as session:
            repo = IndexingRepository(session, document_type)
            for document_id, attempts in await repo.stalled(
                now=now, queued_before=now - STALE_AFTER, lease_s=INDEX_LEASE_SECONDS, limit=BATCH
            ):
                if attempts >= self._settings.processing_max_attempts:
                    await repo.mark_failed(None, document_id, "attempts_exhausted")
                    counts["index_failed"] += 1
                else:
                    await repo.requeue(document_id, now)
                    to_dispatch.append(document_id)
        for document_id in to_dispatch:
            if await self._dispatcher.enqueue_indexing(document_type, document_id, now):
                counts["index_redispatched"] += 1
