"""Job description data access. Every query is scoped by the owner's user id."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Analysis, JobDescription, JobRequirement


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_owner_hash(self, user_id: uuid.UUID, sha256: str) -> None:
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"upload:{user_id}:{sha256}"},
        )

    async def find_by_hash(self, user_id: uuid.UUID, sha256: str) -> JobDescription | None:
        result = await self._session.execute(
            select(JobDescription)
            .where(JobDescription.user_id == user_id, JobDescription.sha256 == sha256)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def add(self, job: JobDescription) -> None:
        self._session.add(job)
        await self._session.flush()

    async def get(
        self, user_id: uuid.UUID, job_id: uuid.UUID, *, for_update: bool = False
    ) -> JobDescription | None:
        stmt = select(JobDescription).where(
            JobDescription.id == job_id, JobDescription.user_id == user_id
        )
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_page(
        self, user_id: uuid.UUID, *, query: str | None, offset: int, limit: int
    ) -> tuple[list[JobDescription], int]:
        conditions = [JobDescription.user_id == user_id]
        if query:
            pattern = (
                "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            )
            conditions.append(
                or_(
                    JobDescription.title.ilike(pattern, escape="\\"),
                    JobDescription.company_name.ilike(pattern, escape="\\"),
                )
            )
        total = (
            await self._session.execute(
                select(func.count()).select_from(JobDescription).where(*conditions)
            )
        ).scalar_one()
        rows = await self._session.execute(
            select(JobDescription)
            .where(*conditions)
            .order_by(JobDescription.created_at.desc(), JobDescription.id)
            .offset(offset)
            .limit(limit)
        )
        return list(rows.scalars()), int(total)

    async def requirements(
        self, user_id: uuid.UUID, job_id: uuid.UUID, *, include_deleted: bool = False
    ) -> list[JobRequirement]:
        stmt = select(JobRequirement).where(
            JobRequirement.job_description_id == job_id, JobRequirement.user_id == user_id
        )
        if not include_deleted:
            stmt = stmt.where(JobRequirement.is_deleted_by_user.is_(False))
        rows = await self._session.execute(stmt.order_by(JobRequirement.order_index))
        return list(rows.scalars())

    async def replace_extracted_requirements(
        self, user_id: uuid.UUID, job_id: uuid.UUID, requirements: list[JobRequirement]
    ) -> None:
        await self._session.execute(
            delete(JobRequirement).where(
                JobRequirement.job_description_id == job_id, JobRequirement.user_id == user_id
            )
        )
        self._session.add_all(requirements)
        await self._session.flush()

    async def add_requirements(self, requirements: list[JobRequirement]) -> None:
        self._session.add_all(requirements)
        await self._session.flush()

    async def analyses_using(self, user_id: uuid.UUID, job_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(Analysis)
            .where(Analysis.user_id == user_id, Analysis.job_description_id == job_id)
        )
        return int(result.scalar_one())

    async def delete(self, job: JobDescription) -> None:
        await self._session.delete(job)
        await self._session.flush()

    async def storage_keys_for_user(self, user_id: uuid.UUID) -> list[str]:
        rows = await self._session.execute(
            select(JobDescription.storage_key).where(
                JobDescription.user_id == user_id, JobDescription.storage_key.is_not(None)
            )
        )
        return [key for key in rows.scalars() if key]
