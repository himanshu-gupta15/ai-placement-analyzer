from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FileDeletion


class FileDeletionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def schedule(self, keys: list[str], *, not_before: datetime) -> None:
        if not keys:
            return
        stmt = insert(FileDeletion).values(
            [{"storage_key": key, "not_before": not_before} for key in dict.fromkeys(keys)]
        )
        # A key already scheduled (e.g. an upload intent) becomes due at the earlier time.
        stmt = stmt.on_conflict_do_update(
            index_elements=[FileDeletion.storage_key],
            set_={"not_before": func.least(FileDeletion.not_before, stmt.excluded.not_before)},
        )
        await self._session.execute(stmt)

    async def cancel(self, key: str) -> None:
        """The file was adopted by a committed record: it must not be deleted."""
        await self._session.execute(delete(FileDeletion).where(FileDeletion.storage_key == key))

    async def due(self, *, now: datetime, limit: int) -> list[str]:
        result = await self._session.execute(
            select(FileDeletion.storage_key)
            .where(FileDeletion.not_before <= now)
            .order_by(FileDeletion.not_before)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(result.scalars())

    async def complete(self, keys: list[str]) -> None:
        if keys:
            await self._session.execute(
                delete(FileDeletion).where(FileDeletion.storage_key.in_(keys))
            )

    async def record_failure(self, key: str, error: str) -> None:
        await self._session.execute(
            update(FileDeletion)
            .where(FileDeletion.storage_key == key)
            .values(attempts=FileDeletion.attempts + 1, last_error=error[:64])
        )
