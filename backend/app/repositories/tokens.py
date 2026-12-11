from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EmailVerificationToken, PasswordResetToken, RefreshToken


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, token: RefreshToken) -> RefreshToken:
        self._session.add(token)
        await self._session.flush()
        return token

    async def get_by_hash(
        self, token_hash: str, *, for_update: bool = False
    ) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        if for_update:
            # Serializes concurrent rotations of the same token; populate_existing
            # replaces any stale copy already loaded in this session.
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def is_session_active(
        self, *, user_id: uuid.UUID, family_id: uuid.UUID, now: datetime
    ) -> bool:
        stmt = select(
            exists().where(
                RefreshToken.family_id == family_id,
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
        )
        return bool(await self._session.scalar(stmt))

    async def revoke_family(
        self, *, user_id: uuid.UUID, family_id: uuid.UUID, now: datetime
    ) -> int:
        result = await self._session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def active_sessions(self, user_id: uuid.UUID, now: datetime) -> list[RefreshToken]:
        """The live token of each active session (one unrevoked token per family)."""
        result = await self._session.execute(
            select(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .order_by(RefreshToken.created_at.desc(), RefreshToken.id)
        )
        return list(result.scalars())

    async def revoke_all_for_user(self, user_id: uuid.UUID, now: datetime) -> int:
        result = await self._session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]


class _OneTimeTokenRepository[T: (PasswordResetToken, EmailVerificationToken)]:
    """Single-use, expiring tokens. Consumption is one atomic UPDATE, so a token
    can never be used twice, even by concurrent requests."""

    model: type[T]

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, token: T) -> T:
        self._session.add(token)
        await self._session.flush()
        return token

    async def consume(self, token_hash: str, now: datetime) -> T | None:
        model = self.model
        result = await self._session.execute(
            update(model)
            .where(
                model.token_hash == token_hash,
                model.used_at.is_(None),
                model.expires_at > now,
            )
            .values(used_at=now)
            .returning(model)
        )
        return result.scalar_one_or_none()

    async def invalidate_for_user(self, user_id: uuid.UUID, now: datetime) -> None:
        """Mark all unused tokens as used, so only the newest issued token works."""
        model = self.model
        await self._session.execute(
            update(model)
            .where(model.user_id == user_id, model.used_at.is_(None))
            .values(used_at=now)
        )


class PasswordResetTokenRepository(_OneTimeTokenRepository[PasswordResetToken]):
    model = PasswordResetToken


class EmailVerificationTokenRepository(_OneTimeTokenRepository[EmailVerificationToken]):
    model = EmailVerificationToken
