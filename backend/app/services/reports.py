"""PDF reports: gather the user's own data, render off the event loop, rate-limit.

Rendering is CPU-bound (PyMuPDF), so it runs in a worker thread. Every lookup goes
through the user-scoped services/repositories, so a report can only ever contain
the requesting user's data.
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.core.rate_limit import RateLimiter, RateLimitPolicy
from app.reports import builders
from app.repositories.interviews import InterviewRepository, QuestionFilters
from app.repositories.roadmaps import RoadmapRepository
from app.services.analyses import AnalysisService
from app.services.insights import InsightService
from app.services.interviews import SessionDetail, summarize
from app.services.resumes import DownloadableFile
from app.services.roadmaps import RoadmapDetail

PDF = "application/pdf"


def report_policy(per_hour: int) -> RateLimitPolicy:
    return RateLimitPolicy("reports_user", limit=per_hour, window_s=60 * 60)


class ReportService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        limiter: RateLimiter,
        analyses: AnalysisService,
    ) -> None:
        self._session = session
        self._settings = settings
        self._limiter = limiter
        self._analyses = analyses
        self._insights = InsightService(session)
        self._roadmaps = RoadmapRepository(session)
        self._interviews = InterviewRepository(session)

    async def _enforce(self, user_id: uuid.UUID) -> None:
        await self._limiter.enforce(
            report_policy(self._settings.report_generations_per_hour), str(user_id)
        )

    async def analysis(self, *, user_id: uuid.UUID, analysis_id: uuid.UUID) -> DownloadableFile:
        detail = await self._analyses.detail(user_id=user_id, analysis_id=analysis_id)
        self._analyses.require_completed(detail.analysis)
        await self._enforce(user_id)
        gaps = await self._insights.skill_gap_report(user_id, analysis_id)
        questions, _ = await self._interviews.list_questions(
            user_id, QuestionFilters(analysis_id=analysis_id), page=1, page_size=15
        )
        roadmap_row = await self._roadmaps.get_by_analysis(user_id, analysis_id)
        roadmap = (
            RoadmapDetail(roadmap_row, await self._roadmaps.milestones(user_id, roadmap_row.id))
            if roadmap_row
            else None
        )
        data = await asyncio.to_thread(builders.analysis_pdf, detail, gaps, questions, roadmap)
        return DownloadableFile(data, f"analysis-{analysis_id}.pdf", PDF)

    async def skill_gaps(self, *, user_id: uuid.UUID, analysis_id: uuid.UUID) -> DownloadableFile:
        report = await self._insights.skill_gap_report(user_id, analysis_id)
        await self._enforce(user_id)
        data = await asyncio.to_thread(builders.skill_gap_pdf, report)
        return DownloadableFile(data, f"skill-gaps-{analysis_id}.pdf", PDF)

    async def roadmap(self, *, user_id: uuid.UUID, roadmap_id: uuid.UUID) -> DownloadableFile:
        roadmap = await self._roadmaps.get(user_id, roadmap_id)
        if roadmap is None:
            raise NotFoundError("Roadmap not found.")
        detail = RoadmapDetail(roadmap, await self._roadmaps.milestones(user_id, roadmap.id))
        await self._enforce(user_id)
        data = await asyncio.to_thread(builders.roadmap_pdf, detail)
        return DownloadableFile(data, f"roadmap-{roadmap_id}.pdf", PDF)

    async def interview(self, *, user_id: uuid.UUID, session_id: uuid.UUID) -> DownloadableFile:
        session = await self._interviews.get_session(user_id, session_id)
        if session is None:
            raise NotFoundError("Interview session not found.")
        responses = await self._interviews.responses(user_id, session.id)
        detail = SessionDetail(session, responses)
        await self._enforce(user_id)
        data = await asyncio.to_thread(builders.interview_pdf, detail, summarize(responses))
        return DownloadableFile(data, f"interview-{session_id}.pdf", PDF)
