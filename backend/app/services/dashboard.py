"""Dashboard summary built from real rows only (no placeholders, no sample data)."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.dashboard import DashboardRepository
from app.schemas.dashboard import (
    DashboardCounts,
    DashboardSummary,
    RecentAnalysis,
    RecentInterview,
    ScorePoint,
)


class DashboardService:
    def __init__(self, session: AsyncSession) -> None:
        self._repo = DashboardRepository(session)

    async def summary(self, user_id: uuid.UUID) -> DashboardSummary:
        counts = await self._repo.counts(user_id)
        average, best, completed = await self._repo.score_stats(user_id)
        recent = await self._repo.recent_analyses(user_id, 5)
        history = await self._repo.score_history(user_id, 20)
        sessions = await self._repo.recent_sessions(user_id, 5)
        milestones = counts["milestones"]
        return DashboardSummary(
            counts=DashboardCounts(**counts),
            average_score=average,
            best_score=best,
            completed_analyses=completed,
            roadmap_progress=(
                round(counts["milestones_completed"] / milestones, 3) if milestones else None
            ),
            recent_analyses=[
                RecentAnalysis(
                    id=a.id,
                    status=a.status,
                    overall_score=float(a.overall_score) if a.overall_score is not None else None,
                    job_title=job_title,
                    company_name=company,
                    resume_title=resume_title,
                    created_at=a.created_at,
                )
                for a, job_title, company, resume_title in recent
            ],
            score_history=[
                ScorePoint(analysis_id=i, completed_at=at, overall_score=float(score))
                for i, at, score in history
                if score is not None
            ],
            recent_interviews=[
                RecentInterview(
                    id=s.id,
                    status=s.status,
                    target_role=s.target_role,
                    overall=(s.summary or {}).get("overall"),
                    created_at=s.created_at,
                )
                for s in sessions
            ],
        )
