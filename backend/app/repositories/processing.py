"""State transitions for processed documents, shared by resume versions and JDs.

Every transition is a single conditional ``UPDATE … RETURNING``, so concurrent
workers, the recovery sweeper and user actions can never both win: whoever's
WHERE clause still matches performs the transition, everyone else gets None.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DocumentProcessingError, JobDescription, ResumeVersion
from app.models.enums import DocumentType, ProcessingStage, ProcessingStatus

ProcessedModel = type[ResumeVersion] | type[JobDescription]


def model_for(document_type: DocumentType) -> ProcessedModel:
    return ResumeVersion if document_type is DocumentType.RESUME else JobDescription


@dataclass(frozen=True, slots=True)
class Claim:
    id: uuid.UUID
    user_id: uuid.UUID
    attempt: int
    job_id: str
    has_text: bool


class ProcessingRepository:
    def __init__(self, session: AsyncSession, document_type: DocumentType) -> None:
        self._session = session
        self.document_type = document_type
        self.model: Any = model_for(document_type)

    async def mark_queued(self, document_id: uuid.UUID, now: datetime) -> int | None:
        """uploaded/pending -> pending with a new generation; returns the generation."""
        m = self.model
        result = await self._session.execute(
            update(m)
            .where(
                m.id == document_id,
                m.status.in_([ProcessingStatus.UPLOADED, ProcessingStatus.PENDING]),
            )
            .values(
                status=ProcessingStatus.PENDING,
                processing_stage=ProcessingStage.QUEUED.value,
                processing_generation=m.processing_generation + 1,
                queued_at=now,
            )
            .returning(m.processing_generation)
        )
        generation: int | None = result.scalar_one_or_none()
        return generation

    async def reset_for_retry(self, document_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """failed (retryable) -> uploaded, with a fresh attempt budget."""
        m = self.model
        result = await self._session.execute(
            update(m)
            .where(
                m.id == document_id,
                m.user_id == user_id,
                m.status == ProcessingStatus.FAILED,
                m.retryable.is_(True),
            )
            .values(
                status=ProcessingStatus.UPLOADED,
                attempt_count=0,
                error_code=None,
                error_message=None,
                retryable=False,
                processing_stage=None,
                lease_expires_at=None,
                lease_job_id=None,
            )
            .returning(m.id)
        )
        return result.scalar_one_or_none() is not None

    async def claim(
        self, document_id: uuid.UUID, *, job_id: str, now: datetime, lease_s: int
    ) -> Claim | None:
        """Take ownership for processing.

        Claimable: queued rows, a `processing` row whose lease expired (its
        worker died), or one this same job already holds (an ARQ retry of it).
        """
        m = self.model
        result = await self._session.execute(
            update(m)
            .where(
                m.id == document_id,
                or_(
                    m.status.in_([ProcessingStatus.UPLOADED, ProcessingStatus.PENDING]),
                    and_(
                        m.status == ProcessingStatus.PROCESSING,
                        or_(m.lease_expires_at < now, m.lease_job_id == job_id),
                    ),
                ),
            )
            .values(
                status=ProcessingStatus.PROCESSING,
                attempt_count=m.attempt_count + 1,
                processing_started_at=now,
                lease_expires_at=now + timedelta(seconds=lease_s),
                lease_job_id=job_id,
                processing_stage=ProcessingStage.EXTRACTING_TEXT.value,
            )
            .returning(m.id, m.user_id, m.attempt_count, m.normalized_text_sha256)
        )
        row = result.one_or_none()
        if row is None:
            return None
        return Claim(row[0], row[1], row[2], job_id, has_text=row[3] is not None)

    def _owned(self, document_id: uuid.UUID, job_id: str) -> Any:
        m = self.model
        return and_(
            m.id == document_id,
            m.status == ProcessingStatus.PROCESSING,
            m.lease_job_id == job_id,
        )

    async def load_owned(self, document_id: uuid.UUID, job_id: str) -> Any | None:
        m = self.model
        result = await self._session.execute(
            select(m)
            .where(self._owned(document_id, job_id))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def release(self, document_id: uuid.UUID, job_id: str, now: datetime) -> bool:
        """processing -> pending after a transient failure (the job will be retried)."""
        m = self.model
        result = await self._session.execute(
            update(m)
            .where(self._owned(document_id, job_id))
            .values(
                status=ProcessingStatus.PENDING,
                lease_expires_at=None,
                lease_job_id=None,
                queued_at=now,
            )
            .returning(m.id)
        )
        return result.scalar_one_or_none() is not None

    async def mark_failed(
        self,
        document_id: uuid.UUID,
        *,
        job_id: str | None,
        code: str,
        message: str,
        retryable: bool,
        now: datetime,
    ) -> bool:
        m = self.model
        condition = (
            self._owned(document_id, job_id)
            if job_id is not None
            else and_(m.id == document_id, m.status != ProcessingStatus.COMPLETED)
        )
        result = await self._session.execute(
            update(m)
            .where(condition)
            .values(
                status=ProcessingStatus.FAILED,
                error_code=code,
                error_message=message[:500],
                retryable=retryable,
                lease_expires_at=None,
                lease_job_id=None,
                processed_at=now,
            )
            .returning(m.id)
        )
        return result.scalar_one_or_none() is not None

    async def record_error(
        self,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
        attempt: int,
        stage: str | None,
        code: str,
        message: str,
        transient: bool,
    ) -> None:
        reference = (
            {"resume_version_id": document_id}
            if self.document_type is DocumentType.RESUME
            else {"job_description_id": document_id}
        )
        self._session.add(
            DocumentProcessingError(
                user_id=user_id,
                document_type=self.document_type,
                attempt=attempt,
                stage=stage,
                error_code=code,
                message=message[:500],
                transient=transient,
                **reference,
            )
        )
        await self._session.flush()

    async def requeue_expired(self, document_id: uuid.UUID, now: datetime) -> None:
        """processing with an expired lease (dead worker) -> pending."""
        m = self.model
        await self._session.execute(
            update(m)
            .where(
                m.id == document_id,
                m.status == ProcessingStatus.PROCESSING,
                m.lease_expires_at < now,
            )
            .values(status=ProcessingStatus.PENDING, lease_expires_at=None, lease_job_id=None)
        )

    async def stalled(
        self, *, now: datetime, queued_before: datetime, limit: int
    ) -> list[tuple[uuid.UUID, int]]:
        """Unfinished rows nobody is working on: (id, attempt_count)."""
        m = self.model
        result = await self._session.execute(
            select(m.id, m.attempt_count)
            .where(
                or_(
                    and_(
                        m.status.in_([ProcessingStatus.UPLOADED, ProcessingStatus.PENDING]),
                        or_(m.queued_at.is_(None), m.queued_at < queued_before),
                        m.created_at < queued_before,
                    ),
                    and_(m.status == ProcessingStatus.PROCESSING, m.lease_expires_at < now),
                )
            )
            .order_by(m.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return [(row[0], row[1]) for row in result.all()]
