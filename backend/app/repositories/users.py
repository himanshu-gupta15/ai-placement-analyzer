from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self._session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        # `email` is CITEXT, so this comparison is case-insensitive in the database.
        result = await self._session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def add(self, user: User) -> User:
        self._session.add(user)
        await self._session.flush()
        return user

    async def bump_auth_version(self, user: User) -> None:
        """Invalidate every outstanding access token for the user."""
        await self._session.execute(
            update(User).where(User.id == user.id).values(auth_version=User.auth_version + 1)
        )
        await self._session.refresh(user, ["auth_version"])

    async def mark_verified(self, user_id: uuid.UUID, email: str, now: datetime) -> bool:
        """Verify `email` for the user, only if it is still the account's email."""
        result = await self._session.execute(
            update(User)
            .where(User.id == user_id, User.email == email)
            .values(is_verified=True, email_verified_at=now)
            .returning(User.id)
        )
        return result.scalar_one_or_none() is not None

    async def lock(self, user_id: uuid.UUID) -> None:
        """Row-lock the user: concurrent inserts of rows referencing it must wait."""
        await self._session.execute(select(User.id).where(User.id == user_id).with_for_update())

    async def delete(self, user_id: uuid.UUID) -> None:
        # Owned rows go with it through ON DELETE CASCADE; audit rows are kept (SET NULL).
        await self._session.execute(delete(User).where(User.id == user_id))
