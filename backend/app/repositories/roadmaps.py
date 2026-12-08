"""Data access for roadmaps and milestones (every query is owner-scoped)."""

from __future__ import annotations

import uuid

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Roadmap, RoadmapMilestone
from app.models.enums import MilestoneLevel, MilestoneStatus

_LEVEL_ORDER = case(
    {level: i for i, level in enumerate(MilestoneLevel)}, value=RoadmapMilestone.level, else_=9
)


class RoadmapRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, user_id: uuid.UUID, roadmap_id: uuid.UUID, *, for_update: bool = False
    ) -> Roadmap | None:
        stmt = select(Roadmap).where(Roadmap.id == roadmap_id, Roadmap.user_id == user_id)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_analysis(self, user_id: uuid.UUID, analysis_id: uuid.UUID) -> Roadmap | None:
        result = await self._session.execute(
            select(Roadmap).where(Roadmap.user_id == user_id, Roadmap.analysis_id == analysis_id)
        )
        return result.scalar_one_or_none()

    async def list_page(
        self, user_id: uuid.UUID, *, page: int, page_size: int
    ) -> tuple[list[Roadmap], int]:
        total = (
            await self._session.execute(
                select(func.count()).select_from(Roadmap).where(Roadmap.user_id == user_id)
            )
        ).scalar_one()
        rows = await self._session.execute(
            select(Roadmap)
            .where(Roadmap.user_id == user_id)
            .order_by(Roadmap.created_at.desc(), Roadmap.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows.scalars()), int(total)

    async def progress(
        self, user_id: uuid.UUID, roadmap_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[int, int]]:
        """roadmap id -> (completed, total) milestones."""
        if not roadmap_ids:
            return {}
        rows = await self._session.execute(
            select(
                RoadmapMilestone.roadmap_id,
                func.count().filter(RoadmapMilestone.status == MilestoneStatus.COMPLETED),
                func.count(),
            )
            .where(
                RoadmapMilestone.user_id == user_id, RoadmapMilestone.roadmap_id.in_(roadmap_ids)
            )
            .group_by(RoadmapMilestone.roadmap_id)
        )
        return {row[0]: (int(row[1]), int(row[2])) for row in rows.all()}

    async def milestones(self, user_id: uuid.UUID, roadmap_id: uuid.UUID) -> list[RoadmapMilestone]:
        rows = await self._session.execute(
            select(RoadmapMilestone)
            .where(RoadmapMilestone.roadmap_id == roadmap_id, RoadmapMilestone.user_id == user_id)
            .order_by(_LEVEL_ORDER, RoadmapMilestone.order_index, RoadmapMilestone.id)
        )
        return list(rows.scalars())

    async def milestone(
        self, user_id: uuid.UUID, roadmap_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> RoadmapMilestone | None:
        result = await self._session.execute(
            select(RoadmapMilestone)
            .where(
                RoadmapMilestone.id == milestone_id,
                RoadmapMilestone.roadmap_id == roadmap_id,
                RoadmapMilestone.user_id == user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def next_order_index(self, roadmap_id: uuid.UUID) -> int:
        value = (
            await self._session.execute(
                select(func.coalesce(func.max(RoadmapMilestone.order_index), -1)).where(
                    RoadmapMilestone.roadmap_id == roadmap_id
                )
            )
        ).scalar_one()
        return int(value) + 1

    async def add(self, *rows: Roadmap | RoadmapMilestone) -> None:
        self._session.add_all(rows)
        await self._session.flush()

    async def delete(self, row: Roadmap | RoadmapMilestone) -> None:
        await self._session.delete(row)
        await self._session.flush()
