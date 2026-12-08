"""Embedding-state transitions for resume versions and JDs (conditional UPDATEs)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import DocumentType, EmbeddingStatus, ProcessingStatus
from app.repositories.processing import model_for


@dataclass(frozen=True, slots=True)
class IndexClaim:
    id: uuid.UUID
    user_id: uuid.UUID
    attempt: int
    text_sha256: str
    started_at: datetime


class IndexingRepository:
    def __init__(self, session: AsyncSession, document_type: DocumentType) -> None:
        self._session = session
        self.document_type = document_type
        self.model: Any = model_for(document_type)

    async def mark_pending(
        self,
        document_id: uuid.UUID,
        *,
        now: datetime,
        model: str,
        dim: int,
        user_id: uuid.UUID | None = None,
        force: bool = False,
    ) -> datetime | None:
        """Request (re-)indexing of a processed document; returns the queued time.

        Without `force`, documents already indexed with this model/dim and the
        current text are left alone (nothing to do), as are in-flight ones.
        """
        m = self.model
        up_to_date = and_(
            m.embedding_status == EmbeddingStatus.COMPLETED,
            m.embedding_model == model,
            m.embedding_dim == dim,
            m.embedding_text_sha256 == m.normalized_text_sha256,
        )
        conditions = [
            m.id == document_id,
            m.status == ProcessingStatus.COMPLETED,
            m.normalized_text_sha256.is_not(None),
            or_(m.embedding_status.is_(None), m.embedding_status != EmbeddingStatus.PROCESSING),
        ]
        if user_id is not None:
            conditions.append(m.user_id == user_id)
        if not force:
            conditions.append(~up_to_date)
        result = await self._session.execute(
            update(m)
            .where(*conditions)
            .values(
                embedding_status=EmbeddingStatus.PENDING,
                embedding_queued_at=now,
                embedding_attempts=0,
                embedding_error=None,
            )
            .returning(m.embedding_queued_at)
        )
        queued: datetime | None = result.scalar_one_or_none()
        return queued

    async def claim(
        self, document_id: uuid.UUID, *, now: datetime, lease_s: int
    ) -> IndexClaim | None:
        """pending (or processing with an expired lease) -> processing."""
        m = self.model
        result = await self._session.execute(
            update(m)
            .where(
                m.id == document_id,
                m.status == ProcessingStatus.COMPLETED,
                m.normalized_text_sha256.is_not(None),
                or_(
                    m.embedding_status == EmbeddingStatus.PENDING,
                    and_(
                        m.embedding_status == EmbeddingStatus.PROCESSING,
                        m.embedding_started_at < now - timedelta(seconds=lease_s),
                    ),
                ),
            )
            .values(
                embedding_status=EmbeddingStatus.PROCESSING,
                embedding_started_at=now,
                embedding_attempts=m.embedding_attempts + 1,
            )
            .returning(m.id, m.user_id, m.embedding_attempts, m.normalized_text_sha256)
        )
        row = result.one_or_none()
        if row is None:
            return None
        return IndexClaim(row[0], row[1], row[2], row[3], now)

    def _owned(self, claim: IndexClaim) -> Any:
        m = self.model
        return and_(
            m.id == claim.id,
            m.embedding_status == EmbeddingStatus.PROCESSING,
            m.embedding_started_at == claim.started_at,
        )

    async def load_owned(self, claim: IndexClaim) -> Any | None:
        m = self.model
        result = await self._session.execute(
            select(m)
            .where(self._owned(claim), m.normalized_text_sha256 == claim.text_sha256)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def release(self, claim: IndexClaim, *, now: datetime, error: str) -> None:
        """Transient failure: back to pending; the job is retried."""
        await self._session.execute(
            update(self.model)
            .where(self._owned(claim))
            .values(
                embedding_status=EmbeddingStatus.PENDING,
                embedding_queued_at=now,
                embedding_error=error[:64],
            )
        )

    async def mark_failed(
        self, claim: IndexClaim | None, document_id: uuid.UUID, error: str
    ) -> None:
        m = self.model
        condition = (
            self._owned(claim)
            if claim is not None
            else and_(m.id == document_id, m.embedding_status != EmbeddingStatus.COMPLETED)
        )
        await self._session.execute(
            update(m)
            .where(condition)
            .values(embedding_status=EmbeddingStatus.FAILED, embedding_error=error[:64])
        )

    async def stalled(
        self, *, now: datetime, queued_before: datetime, lease_s: int, limit: int
    ) -> list[tuple[uuid.UUID, int]]:
        m = self.model
        result = await self._session.execute(
            select(m.id, m.embedding_attempts)
            .where(
                or_(
                    and_(
                        m.embedding_status == EmbeddingStatus.PENDING,
                        or_(m.embedding_queued_at.is_(None), m.embedding_queued_at < queued_before),
                    ),
                    and_(
                        m.embedding_status == EmbeddingStatus.PROCESSING,
                        m.embedding_started_at < now - timedelta(seconds=lease_s),
                    ),
                )
            )
            .order_by(m.embedding_queued_at.nulls_first())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return [(row[0], row[1]) for row in result.all()]

    async def requeue(self, document_id: uuid.UUID, now: datetime) -> None:
        m = self.model
        await self._session.execute(
            update(m)
            .where(
                m.id == document_id,
                m.embedding_status.in_([EmbeddingStatus.PENDING, EmbeddingStatus.PROCESSING]),
            )
            .values(embedding_status=EmbeddingStatus.PENDING, embedding_queued_at=now)
        )

    async def outdated(self, *, model: str, dim: int, limit: int) -> list[uuid.UUID]:
        """Processed documents whose chunks are missing or from another model/dim/text."""
        m = self.model
        result = await self._session.execute(
            select(m.id)
            .where(
                m.status == ProcessingStatus.COMPLETED,
                m.normalized_text_sha256.is_not(None),
                or_(m.embedding_status.is_(None), m.embedding_status != EmbeddingStatus.PROCESSING),
                or_(
                    m.embedding_status.is_(None),
                    m.embedding_model.is_distinct_from(model),
                    m.embedding_dim.is_distinct_from(dim),
                    m.embedding_text_sha256.is_distinct_from(m.normalized_text_sha256),
                    m.embedding_status != EmbeddingStatus.COMPLETED,
                ),
            )
            .order_by(m.created_at)
            .limit(limit)
        )
        return list(result.scalars())
