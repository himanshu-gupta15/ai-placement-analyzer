"""Periodic housekeeping jobs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_

from app.core.logging import get_logger
from app.db.session import session_scope
from app.models import EmailVerificationToken, PasswordResetToken, RefreshToken

logger = get_logger(__name__)

# Revoked refresh tokens are kept until they expire: presenting one is how token
# reuse (theft) is detected. Expired tokens can no longer be presented at all.
USED_RESET_TOKEN_RETENTION = timedelta(days=1)


async def purge_expired_tokens(ctx: dict[str, Any]) -> dict[str, int]:
    now = datetime.now(UTC)
    async with session_scope(ctx["sessionmaker"]) as session:
        refresh = await session.execute(delete(RefreshToken).where(RefreshToken.expires_at < now))
        reset = await session.execute(
            delete(PasswordResetToken).where(
                or_(
                    PasswordResetToken.expires_at < now,
                    PasswordResetToken.used_at < now - USED_RESET_TOKEN_RETENTION,
                )
            )
        )
        verify = await session.execute(
            delete(EmailVerificationToken).where(
                or_(
                    EmailVerificationToken.expires_at < now,
                    EmailVerificationToken.used_at < now - USED_RESET_TOKEN_RETENTION,
                )
            )
        )
    result = {
        "refresh_tokens": refresh.rowcount or 0,  # type: ignore[attr-defined]
        "password_reset_tokens": reset.rowcount or 0,  # type: ignore[attr-defined]
        "email_verification_tokens": verify.rowcount or 0,  # type: ignore[attr-defined]
    }
    logger.info("purged_expired_tokens", **result)
    return result
