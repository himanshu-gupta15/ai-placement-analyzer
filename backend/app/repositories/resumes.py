"""Resume data access. Every query is scoped by the owner's user id."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Analysis, Resume, ResumeSection, ResumeVersion


class ResumeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_owner_hash(self, user_id: uuid.UUID, sha256: str) -> None:
        """Serialize concurrent uploads of the same file by the same user."""
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"upload:{user_id}:{sha256}"},
        )

    async def find_version_by_hash(self, user_id: uuid.UUID, sha256: str) -> ResumeVersion | None:
        result = await self._session.execute(
            select(ResumeVersion)
            .where(ResumeVersion.user_id == user_id, ResumeVersion.sha256 == sha256)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def title_taken(self, user_id: uuid.UUID, title: str) -> bool:
        result = await self._session.execute(
            select(func.count())
            .select_from(Resume)
            .where(Resume.user_id == user_id, func.lower(Resume.title) == title.lower())
        )
        return bool(result.scalar_one())

    async def add(self, obj: Resume | ResumeVersion) -> None:
        self._session.add(obj)
        await self._session.flush()

    async def get(
        self, user_id: uuid.UUID, resume_id: uuid.UUID, *, for_update: bool = False
    ) -> Resume | None:
        stmt = select(Resume).where(Resume.id == resume_id, Resume.user_id == user_id)
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_page(
        self, user_id: uuid.UUID, *, offset: int, limit: int
    ) -> tuple[list[Resume], int]:
        total = (
            await self._session.execute(
                select(func.count()).select_from(Resume).where(Resume.user_id == user_id)
            )
        ).scalar_one()
        rows = await self._session.execute(
            select(Resume)
            .where(Resume.user_id == user_id)
            .order_by(Resume.updated_at.desc(), Resume.id)
            .offset(offset)
            .limit(limit)
        )
        return list(rows.scalars()), int(total)

    async def versions(
        self, user_id: uuid.UUID, resume_ids: list[uuid.UUID]
    ) -> list[ResumeVersion]:
        if not resume_ids:
            return []
        rows = await self._session.execute(
            select(ResumeVersion)
            .where(ResumeVersion.user_id == user_id, ResumeVersion.resume_id.in_(resume_ids))
            .order_by(ResumeVersion.resume_id, ResumeVersion.version_number.desc())
        )
        return list(rows.scalars())

    async def next_version_number(self, resume_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.coalesce(func.max(ResumeVersion.version_number), 0)).where(
                ResumeVersion.resume_id == resume_id
            )
        )
        return int(result.scalar_one()) + 1

    async def get_version(
        self, user_id: uuid.UUID, resume_id: uuid.UUID, version_id: uuid.UUID
    ) -> ResumeVersion | None:
        result = await self._session.execute(
            select(ResumeVersion).where(
                ResumeVersion.id == version_id,
                ResumeVersion.resume_id == resume_id,
                ResumeVersion.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_version_by_id(
        self, user_id: uuid.UUID, version_id: uuid.UUID
    ) -> ResumeVersion | None:
        result = await self._session.execute(
            select(ResumeVersion).where(
                ResumeVersion.id == version_id, ResumeVersion.user_id == user_id
            )
        )
        return result.scalar_one_or_none()

    async def sections(self, user_id: uuid.UUID, version_id: uuid.UUID) -> list[ResumeSection]:
        rows = await self._session.execute(
            select(ResumeSection)
            .where(ResumeSection.resume_version_id == version_id, ResumeSection.user_id == user_id)
            .order_by(ResumeSection.order_index)
        )
        return list(rows.scalars())

    async def replace_sections(
        self, user_id: uuid.UUID, version_id: uuid.UUID, sections: list[ResumeSection]
    ) -> None:
        await self._session.execute(
            delete(ResumeSection).where(
                ResumeSection.resume_version_id == version_id, ResumeSection.user_id == user_id
            )
        )
        self._session.add_all(sections)
        await self._session.flush()

    async def analyses_using(self, user_id: uuid.UUID, version_ids: list[uuid.UUID]) -> int:
        if not version_ids:
            return 0
        result = await self._session.execute(
            select(func.count())
            .select_from(Analysis)
            .where(Analysis.user_id == user_id, Analysis.resume_version_id.in_(version_ids))
        )
        return int(result.scalar_one())

    async def delete_resume(self, resume: Resume) -> None:
        await self._session.delete(resume)
        await self._session.flush()

    async def delete_version(self, version: ResumeVersion) -> None:
        await self._session.delete(version)
        await self._session.flush()

    async def storage_keys_for_user(self, user_id: uuid.UUID) -> list[str]:
        rows = await self._session.execute(
            select(ResumeVersion.storage_key).where(ResumeVersion.user_id == user_id)
        )
        return list(rows.scalars())
