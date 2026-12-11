"""Aggregate queries for the dashboard. Every query filters on user_id."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Analysis,
    InterviewQuestion,
    InterviewSession,
    JobDescription,
    Resume,
    ResumeVersion,
    Roadmap,
    RoadmapMilestone,
)
from app.models.enums import AnalysisStatus, MilestoneStatus, SessionStatus


class DashboardRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _count(self, stmt: Any) -> int:
        return int((await self._session.execute(stmt)).scalar_one())

    async def counts(self, user_id: uuid.UUID) -> dict[str, int]:
        count = func.count()
        return {
            "resumes": await self._count(
                select(count).select_from(Resume).where(Resume.user_id == user_id)
            ),
            "job_descriptions": await self._count(
                select(count).select_from(JobDescription).where(JobDescription.user_id == user_id)
            ),
            "analyses": await self._count(
                select(count).select_from(Analysis).where(Analysis.user_id == user_id)
            ),
            "roadmaps": await self._count(
                select(count).select_from(Roadmap).where(Roadmap.user_id == user_id)
            ),
            "questions": await self._count(
                select(count)
                .select_from(InterviewQuestion)
                .where(InterviewQuestion.user_id == user_id)
            ),
            "questions_practised": await self._count(
                select(count)
                .select_from(InterviewQuestion)
                .where(InterviewQuestion.user_id == user_id, InterviewQuestion.is_completed)
            ),
            "interviews_completed": await self._count(
                select(count)
                .select_from(InterviewSession)
                .where(
                    InterviewSession.user_id == user_id,
                    InterviewSession.status == SessionStatus.COMPLETED,
                )
            ),
            "milestones": await self._count(
                select(count)
                .select_from(RoadmapMilestone)
                .where(RoadmapMilestone.user_id == user_id)
            ),
            "milestones_completed": await self._count(
                select(count)
                .select_from(RoadmapMilestone)
                .where(
                    RoadmapMilestone.user_id == user_id,
                    RoadmapMilestone.status == MilestoneStatus.COMPLETED,
                )
            ),
        }

    async def score_stats(self, user_id: uuid.UUID) -> tuple[float | None, float | None, int]:
        row = (
            await self._session.execute(
                select(
                    func.avg(Analysis.overall_score),
                    func.max(Analysis.overall_score),
                    func.count(),
                ).where(Analysis.user_id == user_id, Analysis.status == AnalysisStatus.COMPLETED)
            )
        ).one()
        avg, best, n = row
        return (
            round(float(avg), 1) if avg is not None else None,
            float(best) if best is not None else None,
            int(n),
        )

    async def recent_analyses(
        self, user_id: uuid.UUID, limit: int
    ) -> list[tuple[Analysis, str | None, str | None, str | None]]:
        rows = await self._session.execute(
            select(Analysis, JobDescription.title, JobDescription.company_name, Resume.title)
            .join(
                JobDescription,
                (JobDescription.id == Analysis.job_description_id)
                & (JobDescription.user_id == user_id),
                isouter=True,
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
            .where(Analysis.user_id == user_id)
            .order_by(Analysis.created_at.desc(), Analysis.id)
            .limit(limit)
        )
        return [(a, t, c, r) for a, t, c, r in rows.all()]

    async def score_history(
        self, user_id: uuid.UUID, limit: int
    ) -> list[tuple[uuid.UUID, datetime | None, Decimal | None]]:
        rows = await self._session.execute(
            select(Analysis.id, Analysis.completed_at, Analysis.overall_score)
            .where(Analysis.user_id == user_id, Analysis.status == AnalysisStatus.COMPLETED)
            .order_by(Analysis.completed_at.desc(), Analysis.id)
            .limit(limit)
        )
        return [(i, at, score) for i, at, score in reversed(rows.all())]

    async def recent_sessions(self, user_id: uuid.UUID, limit: int) -> list[InterviewSession]:
        rows = await self._session.execute(
            select(InterviewSession)
            .where(InterviewSession.user_id == user_id)
            .order_by(InterviewSession.created_at.desc(), InterviewSession.id)
            .limit(limit)
        )
        return list(rows.scalars())
