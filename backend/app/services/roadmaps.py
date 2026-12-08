"""Learning roadmaps: create from an analysis, track milestone progress, custom milestones."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.learning.roadmap import get_catalog, plan_roadmap, resources_for
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import ConflictError, ErrorCode, NotFoundError
from app.core.rate_limit import RateLimiter, RateLimitPolicy
from app.models import Roadmap, RoadmapMilestone
from app.models.enums import GenerationSource, MilestoneLevel, MilestoneStatus, Priority
from app.repositories.analyses import AnalysisRepository
from app.repositories.roadmaps import RoadmapRepository
from app.services.insights import InsightService, candidate_level_of


def roadmap_policy(per_hour: int) -> RateLimitPolicy:
    return RateLimitPolicy("roadmaps_user", limit=per_hour, window_s=60 * 60)


def title_key(title: str) -> str:
    return " ".join(title.casefold().split())[:200]


@dataclass(slots=True)
class RoadmapDetail:
    roadmap: Roadmap
    milestones: list[RoadmapMilestone]

    @property
    def completed(self) -> int:
        return sum(1 for m in self.milestones if m.status is MilestoneStatus.COMPLETED)


@dataclass(slots=True)
class CreatedRoadmap:
    detail: RoadmapDetail
    created: bool


@dataclass(slots=True)
class MilestoneChanges:
    status: MilestoneStatus | None = None
    notes: str | None = None
    title: str | None = None
    estimated_hours: int | None = None
    notes_set: bool = False


def _not_found() -> NotFoundError:
    return NotFoundError("Roadmap not found.")


class RoadmapService:
    def __init__(self, *, session: AsyncSession, settings: Settings, limiter: RateLimiter) -> None:
        self._session = session
        self._settings = settings
        self._limiter = limiter
        self._repo = RoadmapRepository(session)

    async def create(
        self, *, user_id: uuid.UUID, analysis_id: uuid.UUID, title: str | None
    ) -> CreatedRoadmap:
        existing = await self._repo.get_by_analysis(user_id, analysis_id)
        if existing is not None:
            return CreatedRoadmap(await self.detail(user_id=user_id, roadmap_id=existing.id), False)
        await self._limiter.enforce(
            roadmap_policy(self._settings.roadmap_requests_per_hour), str(user_id)
        )
        insights = InsightService(self._session)
        analysis = await insights.completed_analysis(user_id, analysis_id)
        repo = AnalysisRepository(self._session)
        matches = await repo.matches(user_id, analysis.id)
        gaps = await repo.gaps(user_id, analysis.id)
        texts = await insights.requirement_texts(user_id, matches)
        job = await insights.job(analysis)
        level = candidate_level_of(analysis)
        plans = plan_roadmap(
            insights.gap_inputs(gaps, matches, texts),
            role=job.title if job else None,
            candidate_level=level,
        )
        role = job.title if job else None
        roadmap = Roadmap(
            user_id=user_id,
            analysis_id=analysis.id,
            title=(title or f"Roadmap for {role or 'your target role'}")[:200],
            target_role=role,
            candidate_level=level,
            summary={
                "catalog_version": get_catalog().version,
                "gaps": len(gaps),
                "source": "catalog",
                "note": (
                    "Built from your analysis' skill gaps using a curated catalog. Durations "
                    "are estimates. Links are official documentation checked on "
                    f"{get_catalog().docs_checked_on}."
                )
                if plans
                else "Your analysis found no skill gaps. Add your own milestones to keep growing.",
            },
        )
        try:
            async with self._session.begin_nested():
                await self._repo.add(roadmap)
        except IntegrityError:  # a concurrent create for the same analysis won
            winner = await self._repo.get_by_analysis(user_id, analysis_id)
            if winner is None:
                raise
            return CreatedRoadmap(await self.detail(user_id=user_id, roadmap_id=winner.id), False)
        rows = []
        seen: set[tuple[MilestoneLevel, str]] = set()
        for index, plan in enumerate(plans):
            key = (plan.level, title_key(plan.title))
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                RoadmapMilestone(
                    roadmap_id=roadmap.id,
                    user_id=user_id,
                    skill=plan.skill[:120],
                    skill_key=plan.skill_key,
                    level=plan.level,
                    priority=plan.priority,
                    order_index=index,
                    title=plan.title,
                    title_key=key[1],
                    objectives=plan.objectives,
                    current_evidence=plan.current_evidence,
                    reason=plan.reason,
                    exercises=plan.exercises,
                    project=plan.project,
                    estimated_hours=plan.estimated_hours,
                    resources=plan.resources,
                    source=GenerationSource.TEMPLATE,
                )
            )
        if rows:
            await self._repo.add(*rows)
        return CreatedRoadmap(RoadmapDetail(roadmap, rows), True)

    async def detail(self, *, user_id: uuid.UUID, roadmap_id: uuid.UUID) -> RoadmapDetail:
        roadmap = await self._repo.get(user_id, roadmap_id)
        if roadmap is None:
            raise _not_found()
        return RoadmapDetail(roadmap, await self._repo.milestones(user_id, roadmap_id))

    async def list_page(
        self, *, user_id: uuid.UUID, page: int, page_size: int
    ) -> tuple[list[tuple[Roadmap, int, int]], int]:
        items, total = await self._repo.list_page(user_id, page=page, page_size=page_size)
        progress = await self._repo.progress(user_id, [r.id for r in items])
        return [(r, *progress.get(r.id, (0, 0))) for r in items], total

    async def update_milestone(
        self,
        *,
        user_id: uuid.UUID,
        roadmap_id: uuid.UUID,
        milestone_id: uuid.UUID,
        changes: MilestoneChanges,
    ) -> RoadmapMilestone:
        milestone = await self._repo.milestone(user_id, roadmap_id, milestone_id)
        if milestone is None:
            raise NotFoundError("Milestone not found.")
        if changes.status is not None and changes.status is not milestone.status:
            milestone.status = changes.status
            milestone.completed_at = (
                utcnow() if changes.status is MilestoneStatus.COMPLETED else None
            )
        if changes.notes_set:
            milestone.notes = changes.notes
        if changes.estimated_hours is not None:
            milestone.estimated_hours = changes.estimated_hours
        if changes.title is not None and changes.title != milestone.title:
            milestone.title = changes.title
            milestone.title_key = title_key(changes.title)
        await self._flush_unique()
        return milestone

    async def add_milestone(
        self,
        *,
        user_id: uuid.UUID,
        roadmap_id: uuid.UUID,
        skill: str,
        level: MilestoneLevel,
        title: str,
        objectives: list[str],
        estimated_hours: int | None,
        notes: str | None,
    ) -> RoadmapMilestone:
        roadmap = await self._repo.get(user_id, roadmap_id, for_update=True)
        if roadmap is None:
            raise _not_found()
        milestone = RoadmapMilestone(
            roadmap_id=roadmap.id,
            user_id=user_id,
            skill=skill,
            level=level,
            priority=Priority.MEDIUM,
            order_index=await self._repo.next_order_index(roadmap.id),
            title=title,
            title_key=title_key(title),
            objectives=objectives,
            estimated_hours=estimated_hours,
            resources=resources_for(skill, None),
            notes=notes,
            current_evidence=None,
            reason="Added by you.",
            source=GenerationSource.USER,
        )
        self._session.add(milestone)
        await self._flush_unique()
        return milestone

    async def _flush_unique(self) -> None:
        try:
            async with self._session.begin_nested():
                await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                "A milestone with this title already exists at this level.",
                code=ErrorCode.DUPLICATE_MILESTONE,
            ) from exc

    async def delete_milestone(
        self, *, user_id: uuid.UUID, roadmap_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> None:
        milestone = await self._repo.milestone(user_id, roadmap_id, milestone_id)
        if milestone is None:
            raise NotFoundError("Milestone not found.")
        await self._repo.delete(milestone)

    async def delete(self, *, user_id: uuid.UUID, roadmap_id: uuid.UUID) -> None:
        roadmap = await self._repo.get(user_id, roadmap_id, for_update=True)
        if roadmap is None:
            raise _not_found()
        await self._repo.delete(roadmap)
