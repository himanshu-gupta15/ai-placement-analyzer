"""Data access for analyses and their result rows (every query is owner-scoped)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Analysis,
    JobDescription,
    Recommendation,
    Resume,
    ResumeVersion,
    SkillGap,
    SkillMatch,
)
from app.models.enums import AnalysisStatus, MatchStatus, Priority, RequirementType


@dataclass(frozen=True, slots=True)
class AnalysisClaim:
    id: uuid.UUID
    user_id: uuid.UUID
    attempt: int
    started_at: datetime
    resume_version_id: uuid.UUID
    job_description_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class AnalysisFilters:
    status: AnalysisStatus | None = None
    resume_version_id: uuid.UUID | None = None
    job_description_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class DocumentNames:
    """Display names of the documents an analysis used (None once a document is deleted)."""

    resume_title: str | None
    resume_version_number: int | None
    job_title: str | None
    company_name: str | None


ACTIVE = (AnalysisStatus.PENDING, AnalysisStatus.PROCESSING)
# LangGraph checkpoint tables (created by the checkpointer in schema `langgraph`).
CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
# Result rows of one analysis share created_at: order them by meaning instead.
_TYPE_ORDER = case(
    {t: i for i, t in enumerate(RequirementType)}, value=SkillMatch.requirement_type, else_=9
)
_STATUS_ORDER = case(
    {s: i for i, s in enumerate(MatchStatus)}, value=SkillMatch.match_status, else_=9
)
_PRIORITY_ORDER = case(
    {p: i for i, p in enumerate(Priority)}, value=Recommendation.priority, else_=9
)


class AnalysisRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------ reads

    async def get(
        self, user_id: uuid.UUID, analysis_id: uuid.UUID, *, for_update: bool = False
    ) -> Analysis | None:
        stmt = select(Analysis).where(Analysis.id == analysis_id, Analysis.user_id == user_id)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_many(self, user_id: uuid.UUID, ids: list[uuid.UUID]) -> list[Analysis]:
        rows = await self._session.execute(
            select(Analysis).where(Analysis.user_id == user_id, Analysis.id.in_(ids))
        )
        return list(rows.scalars())

    async def list_page(
        self, user_id: uuid.UUID, filters: AnalysisFilters, *, page: int, page_size: int
    ) -> tuple[list[Analysis], int]:
        conditions = [Analysis.user_id == user_id]
        if filters.status is not None:
            conditions.append(Analysis.status == filters.status)
        if filters.resume_version_id is not None:
            conditions.append(Analysis.resume_version_id == filters.resume_version_id)
        if filters.job_description_id is not None:
            conditions.append(Analysis.job_description_id == filters.job_description_id)
        total = (
            await self._session.execute(
                select(func.count()).select_from(Analysis).where(*conditions)
            )
        ).scalar_one()
        rows = await self._session.execute(
            select(Analysis)
            .where(*conditions)
            .order_by(Analysis.created_at.desc(), Analysis.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows.scalars()), int(total)

    async def document_names(
        self, user_id: uuid.UUID, analysis_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, DocumentNames]:
        """Titles for a page of analyses; every join is owner-scoped."""
        if not analysis_ids:
            return {}
        rows = await self._session.execute(
            select(
                Analysis.id,
                Resume.title,
                ResumeVersion.version_number,
                JobDescription.title,
                JobDescription.company_name,
            )
            .join(
                ResumeVersion,
                (ResumeVersion.id == Analysis.resume_version_id)
                & (ResumeVersion.user_id == user_id),
                isouter=True,
            )
            .join(
                Resume,
                (Resume.id == ResumeVersion.resume_id) & (Resume.user_id == user_id),
                isouter=True,
            )
            .join(
                JobDescription,
                (JobDescription.id == Analysis.job_description_id)
                & (JobDescription.user_id == user_id),
                isouter=True,
            )
            .where(Analysis.user_id == user_id, Analysis.id.in_(analysis_ids))
        )
        return {
            row[0]: DocumentNames(
                resume_title=row[1],
                resume_version_number=row[2],
                job_title=row[3],
                company_name=row[4],
            )
            for row in rows.all()
        }

    async def find_by_input(
        self, user_id: uuid.UUID, input_hash: str, statuses: tuple[AnalysisStatus, ...]
    ) -> Analysis | None:
        result = await self._session.execute(
            select(Analysis)
            .where(
                Analysis.user_id == user_id,
                Analysis.input_hash == input_hash,
                Analysis.status.in_(statuses),
            )
            .order_by(Analysis.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def find_by_idempotency_key(self, user_id: uuid.UUID, key: str) -> Analysis | None:
        result = await self._session.execute(
            select(Analysis).where(Analysis.user_id == user_id, Analysis.idempotency_key == key)
        )
        return result.scalar_one_or_none()

    async def matches(self, user_id: uuid.UUID, analysis_id: uuid.UUID) -> list[SkillMatch]:
        rows = await self._session.execute(
            select(SkillMatch)
            .where(SkillMatch.analysis_id == analysis_id, SkillMatch.user_id == user_id)
            .order_by(_TYPE_ORDER, _STATUS_ORDER, SkillMatch.skill, SkillMatch.id)
        )
        return list(rows.scalars())

    async def gaps(self, user_id: uuid.UUID, analysis_id: uuid.UUID) -> list[SkillGap]:
        rows = await self._session.execute(
            select(SkillGap)
            .where(SkillGap.analysis_id == analysis_id, SkillGap.user_id == user_id)
            .order_by(SkillGap.roadmap_order)
        )
        return list(rows.scalars())

    async def recommendations(
        self, user_id: uuid.UUID, analysis_id: uuid.UUID
    ) -> list[Recommendation]:
        rows = await self._session.execute(
            select(Recommendation)
            .where(Recommendation.analysis_id == analysis_id, Recommendation.user_id == user_id)
            .order_by(_PRIORITY_ORDER, Recommendation.created_at, Recommendation.id)
        )
        return list(rows.scalars())

    # ------------------------------------------------------------------ writes

    async def add(self, analysis: Analysis) -> None:
        self._session.add(analysis)
        await self._session.flush()

    async def delete(self, analysis: Analysis) -> None:
        await self._session.delete(analysis)
        await self._session.flush()

    async def reset_for_retry(self, analysis_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """failed -> pending (resumes from its checkpoint). False if not failed."""
        result = await self._session.execute(
            update(Analysis)
            .where(
                Analysis.id == analysis_id,
                Analysis.user_id == user_id,
                Analysis.status == AnalysisStatus.FAILED,
            )
            .values(
                status=AnalysisStatus.PENDING,
                attempt_count=0,
                error_code=None,
                error_message_safe=None,
                progress_step="queued",
            )
            .returning(Analysis.id)
        )
        return result.scalar_one_or_none() is not None

    # ------------------------------------------------------------------ worker state

    async def claim(
        self, analysis_id: uuid.UUID, *, now: datetime, lease_s: int
    ) -> AnalysisClaim | None:
        """pending (or processing with an expired lease) -> processing."""
        result = await self._session.execute(
            update(Analysis)
            .where(
                Analysis.id == analysis_id,
                or_(
                    Analysis.status == AnalysisStatus.PENDING,
                    and_(
                        Analysis.status == AnalysisStatus.PROCESSING,
                        Analysis.started_at < now - timedelta(seconds=lease_s),
                    ),
                ),
            )
            .values(
                status=AnalysisStatus.PROCESSING,
                started_at=now,
                attempt_count=Analysis.attempt_count + 1,
                progress_step="started",
            )
            .returning(
                Analysis.id,
                Analysis.user_id,
                Analysis.attempt_count,
                Analysis.resume_version_id,
                Analysis.job_description_id,
            )
        )
        row = result.one_or_none()
        if row is None:
            return None
        return AnalysisClaim(row[0], row[1], row[2], now, row[3], row[4])

    def _owned(self, claim: AnalysisClaim) -> Any:
        return and_(
            Analysis.id == claim.id,
            Analysis.status == AnalysisStatus.PROCESSING,
            Analysis.started_at == claim.started_at,
        )

    async def load_owned(self, claim: AnalysisClaim) -> Analysis | None:
        result = await self._session.execute(
            select(Analysis)
            .where(self._owned(claim))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def set_progress(self, claim: AnalysisClaim, step: str) -> None:
        await self._session.execute(
            update(Analysis).where(self._owned(claim)).values(progress_step=step[:64])
        )

    async def release(self, claim: AnalysisClaim, *, error: str) -> None:
        """Transient failure: back to pending, retried (resuming from the checkpoint)."""
        await self._session.execute(
            update(Analysis)
            .where(self._owned(claim))
            .values(status=AnalysisStatus.PENDING, error_code=error[:64], progress_step="retrying")
        )

    async def mark_failed(
        self, claim: AnalysisClaim | None, analysis_id: uuid.UUID, code: str, message: str
    ) -> None:
        condition = (
            self._owned(claim)
            if claim
            else and_(Analysis.id == analysis_id, Analysis.status.in_(ACTIVE))
        )
        await self._session.execute(
            update(Analysis)
            .where(condition)
            .values(
                status=AnalysisStatus.FAILED,
                error_code=code[:64],
                error_message_safe=message[:500],
                progress_step="failed",
            )
        )

    async def replace_results(
        self,
        analysis: Analysis,
        matches: list[SkillMatch],
        gaps: list[SkillGap],
        recommendations: list[Recommendation],
    ) -> None:
        for model in (SkillMatch, SkillGap, Recommendation):
            await self._session.execute(
                delete(model).where(
                    model.analysis_id == analysis.id,
                    model.user_id == analysis.user_id,
                )
            )
        self._session.add_all([*matches, *gaps, *recommendations])
        await self._session.flush()

    async def stalled(
        self, *, now: datetime, queued_before: datetime, lease_s: int, limit: int
    ) -> list[tuple[uuid.UUID, int]]:
        """Pending rows nobody picked up, and processing rows whose lease expired."""
        result = await self._session.execute(
            select(Analysis.id, Analysis.attempt_count)
            .where(
                or_(
                    and_(
                        Analysis.status == AnalysisStatus.PENDING,
                        Analysis.updated_at < queued_before,
                    ),
                    and_(
                        Analysis.status == AnalysisStatus.PROCESSING,
                        Analysis.started_at < now - timedelta(seconds=lease_s),
                    ),
                )
            )
            .order_by(Analysis.updated_at)
            .limit(limit)
        )
        return [(row[0], row[1]) for row in result.all()]

    async def touch(self, analysis_id: uuid.UUID) -> None:
        await self._session.execute(
            update(Analysis).where(Analysis.id == analysis_id).values(updated_at=func.now())
        )

    # ------------------------------------------------------------------ checkpoints

    async def delete_checkpoints(self, thread_ids: list[str]) -> None:
        """Remove LangGraph checkpoints (they hold resume excerpts) for these analyses."""
        if not thread_ids or not await self._checkpoints_exist():
            return
        for table in CHECKPOINT_TABLES:
            await self._session.execute(
                text(f"DELETE FROM langgraph.{table} WHERE thread_id = ANY(:ids)"),  # noqa: S608
                {"ids": thread_ids},
            )

    async def orphan_checkpoint_threads(self, limit: int) -> list[str]:
        """Checkpoint threads whose analysis no longer exists (e.g. account deleted)."""
        if not await self._checkpoints_exist():
            return []
        result = await self._session.execute(
            text(
                "SELECT DISTINCT c.thread_id FROM langgraph.checkpoints c "
                "WHERE NOT EXISTS (SELECT 1 FROM analyses a WHERE a.id::text = c.thread_id) "
                "LIMIT :limit"
            ),
            {"limit": limit},
        )
        return [str(row[0]) for row in result.all()]

    async def _checkpoints_exist(self) -> bool:
        result = await self._session.execute(
            text("SELECT to_regclass('langgraph.checkpoints') IS NOT NULL")
        )
        return bool(result.scalar_one())
