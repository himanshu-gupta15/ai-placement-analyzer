"""Security audit trail.

Two ways to record, both using their own short transaction:

* `record` writes immediately, so the entry survives even when the request
  fails (failed logins, detected token replay).
* `record_after_commit` writes only once the request's transaction has
  committed, for successful changes. This both avoids auditing work that was
  rolled back and avoids waiting on rows the request has not committed yet.

Audit failures are logged and never break the request.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.db.session import run_after_commit, session_scope
from app.models import AuditLog

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RequestContext:
    ip_address: str | None
    user_agent: str | None


class AuditAction:
    REGISTERED = "auth.registered"
    REGISTER_EXISTING_EMAIL = "auth.register_existing_email"
    LOGIN_SUCCEEDED = "auth.login.succeeded"
    LOGIN_FAILED = "auth.login.failed"
    LOGIN_LOCKED = "auth.login.locked"
    LOGOUT = "auth.logout"
    LOGOUT_ALL = "auth.logout_all"
    SESSION_REVOKED = "auth.session.revoked"
    REFRESH_REUSE_DETECTED = "auth.refresh.reuse_detected"
    EMAIL_VERIFIED = "auth.email_verified"
    PASSWORD_RESET_REQUESTED = "auth.password_reset.requested"
    PASSWORD_RESET_COMPLETED = "auth.password_reset.completed"
    PASSWORD_CHANGED = "auth.password_changed"
    PROFILE_UPDATED = "user.profile_updated"
    ACCOUNT_DELETED = "user.account_deleted"
    RESUME_UPLOADED = "resume.uploaded"
    RESUME_VERSION_UPLOADED = "resume.version_uploaded"
    RESUME_DELETED = "resume.deleted"
    RESUME_VERSION_DELETED = "resume.version_deleted"
    JOB_CREATED = "job.created"
    JOB_REQUIREMENTS_EDITED = "job.requirements_edited"
    JOB_DELETED = "job.deleted"


class AuditService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def record(
        self,
        action: str,
        ctx: RequestContext,
        *,
        user_id: uuid.UUID | None = None,
        resource_id: uuid.UUID | None = None,
        resource_type: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            async with session_scope(self._sessionmaker) as session:
                session.add(
                    AuditLog(
                        user_id=user_id,
                        action=action,
                        resource_type=resource_type
                        or ("user" if (user_id or resource_id) else None),
                        resource_id=resource_id or user_id,
                        ip_address=ctx.ip_address,
                        user_agent=ctx.user_agent,
                        metadata_=metadata or {},
                    )
                )
        except Exception as exc:
            logger.error("audit_write_failed", action=action, error_type=type(exc).__name__)

    def record_after_commit(
        self,
        session: AsyncSession,
        action: str,
        ctx: RequestContext,
        *,
        user_id: uuid.UUID | None = None,
        resource_id: uuid.UUID | None = None,
        resource_type: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        async def write() -> None:
            await self.record(
                action,
                ctx,
                user_id=user_id,
                resource_id=resource_id,
                resource_type=resource_type,
                metadata=metadata,
            )

        run_after_commit(session, write)
