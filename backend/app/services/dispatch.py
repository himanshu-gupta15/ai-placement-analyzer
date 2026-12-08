"""Hand committed documents to the worker queue.

Called after the creating transaction commits: marks the row `pending` (with a
new generation) in its own short transaction, then enqueues
``process_document(kind, id)`` with job id ``process:<kind>:<id>:<generation>``.
If either step fails the row stays `uploaded`/`pending` and the recovery cron
dispatches it again; the worker's claim makes duplicates harmless.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import utcnow
from app.core.errors import QueueUnavailableError
from app.core.logging import get_logger
from app.db.session import run_after_commit, session_scope
from app.models.enums import DocumentType
from app.repositories.indexing import IndexingRepository
from app.repositories.processing import ProcessingRepository
from app.tasks.queue import TaskQueue

logger = get_logger(__name__)

PROCESS_DOCUMENT_JOB = "process_document"
INDEX_DOCUMENT_JOB = "index_document"


def job_id_for(document_type: DocumentType, document_id: uuid.UUID, generation: int) -> str:
    return f"process:{document_type.value}:{document_id}:{generation}"


def index_job_id_for(
    document_type: DocumentType, document_id: uuid.UUID, queued_at: datetime
) -> str:
    return f"index:{document_type.value}:{document_id}:{int(queued_at.timestamp() * 1000)}"


class ProcessingDispatcher:
    def __init__(self, *, sessionmaker: async_sessionmaker[AsyncSession], queue: TaskQueue) -> None:
        self._sessionmaker = sessionmaker
        self._queue = queue

    async def dispatch(self, document_type: DocumentType, document_id: uuid.UUID) -> bool:
        async with session_scope(self._sessionmaker) as session:
            generation = await ProcessingRepository(session, document_type).mark_queued(
                document_id, utcnow()
            )
        if generation is None:
            return False  # already processing/finished, or deleted
        try:
            await self._queue.enqueue(
                PROCESS_DOCUMENT_JOB,
                document_type.value,
                str(document_id),
                job_id=job_id_for(document_type, document_id, generation),
            )
        except QueueUnavailableError:
            logger.warning("dispatch_deferred_to_recovery", document_type=document_type.value)
            return False
        return True

    async def enqueue_indexing(
        self, document_type: DocumentType, document_id: uuid.UUID, queued_at: datetime
    ) -> bool:
        """Enqueue chunking/embedding for a row already marked `embedding_status=pending`."""
        try:
            await self._queue.enqueue(
                INDEX_DOCUMENT_JOB,
                document_type.value,
                str(document_id),
                job_id=index_job_id_for(document_type, document_id, queued_at),
            )
        except QueueUnavailableError:
            logger.warning("index_dispatch_deferred_to_recovery", document_type=document_type.value)
            return False
        return True

    async def request_indexing(
        self,
        document_type: DocumentType,
        document_id: uuid.UUID,
        *,
        model: str,
        dim: int,
        user_id: uuid.UUID | None = None,
        force: bool = False,
    ) -> bool:
        """Mark the document for (re-)indexing and enqueue it; False if nothing to do."""
        async with session_scope(self._sessionmaker) as session:
            queued_at = await IndexingRepository(session, document_type).mark_pending(
                document_id, now=utcnow(), model=model, dim=dim, user_id=user_id, force=force
            )
        if queued_at is None:
            return False
        await self.enqueue_indexing(document_type, document_id, queued_at)
        return True

    def dispatch_after_commit(
        self, session: AsyncSession, document_type: DocumentType, document_id: uuid.UUID
    ) -> None:
        async def callback() -> None:
            await self.dispatch(document_type, document_id)

        run_after_commit(session, callback)
