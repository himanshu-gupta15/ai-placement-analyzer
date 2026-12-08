"""Profile management and account deletion."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ErrorCode
from app.core.rate_limit import SENSITIVE_ACTION_PER_USER, RateLimiter
from app.core.security import PasswordHasher
from app.models import User
from app.models.enums import ThemePreference
from app.repositories.jobs import JobRepository
from app.repositories.resumes import ResumeRepository
from app.repositories.users import UserRepository
from app.services.audit import AuditAction, AuditService, RequestContext
from app.services.email import EmailOutbox, EmailTemplates
from app.services.files import FileLifecycle


class UserService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        users: UserRepository,
        hasher: PasswordHasher,
        limiter: RateLimiter,
        outbox: EmailOutbox,
        templates: EmailTemplates,
        audit: AuditService,
        files: FileLifecycle,
    ) -> None:
        self._session = session
        self._files = files
        self._users = users
        self._hasher = hasher
        self._limiter = limiter
        self._outbox = outbox
        self._templates = templates
        self._audit = audit

    async def update_profile(
        self,
        *,
        user: User,
        full_name: str | None,
        theme_preference: ThemePreference | None,
        ctx: RequestContext,
    ) -> User:
        changed: list[str] = []
        if full_name is not None and full_name != user.full_name:
            user.full_name = full_name
            changed.append("full_name")
        if theme_preference is not None and theme_preference != user.theme_preference:
            user.theme_preference = theme_preference
            changed.append("theme_preference")
        if changed:
            self._audit.record_after_commit(
                self._session,
                AuditAction.PROFILE_UPDATED,
                ctx,
                user_id=user.id,
                metadata={"fields": changed},
            )
        return user

    async def delete_account(self, *, user: User, password: str, ctx: RequestContext) -> None:
        """Permanently delete the user and everything they own (requires the password)."""
        await self._limiter.enforce(SENSITIVE_ACTION_PER_USER, str(user.id))
        if not await self._hasher.verify(user.password_hash, password):
            raise BadRequestError(
                "Your password is incorrect.", code=ErrorCode.INVALID_CURRENT_PASSWORD
            )
        email, name, user_id = user.email, user.full_name, user.id
        # Queue every stored file for deletion in the same transaction as the
        # account delete; files are removed after commit (and retried by cron).
        # The row lock makes concurrent uploads wait (then fail on the FK and
        # discard their file), so no file can slip in after the keys are read.
        await self._users.lock(user_id)
        keys = [
            *await ResumeRepository(self._session).storage_keys_for_user(user_id),
            *await JobRepository(self._session).storage_keys_for_user(user_id),
        ]
        await self._files.schedule_deletion(self._session, keys)
        await self._users.delete(user_id)
        # Recorded after commit with no user FK (the user no longer exists);
        # the id is kept in resource_id for the audit trail.
        self._audit.record_after_commit(
            self._session, AuditAction.ACCOUNT_DELETED, ctx, resource_id=user_id
        )
        self._outbox.send(self._templates.account_deleted(email, name))
