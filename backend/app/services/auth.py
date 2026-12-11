"""Authentication: registration, login sessions, token rotation, recovery and verification.

Session model
-------------
A login creates a *session* = a refresh-token family (`family_id`). The access
JWT carries `sid` (= family id) and `ver` (= the user's `auth_version`). A
request is authenticated only if the JWT is valid, the user is active, `ver`
matches and the session still has an unrevoked, unexpired refresh token, so
logout and password changes take effect immediately rather than when the
15-minute access token expires.

Refresh tokens are opaque, stored as SHA-256 hashes, and rotated on every use.
Presenting a token that was already rotated means it was copied: the whole
family is revoked (in its own transaction, so the revocation survives the error
response). A token rotated less than `refresh_reuse_grace_seconds` ago is
treated as a concurrent refresh from another tab instead and revokes nothing.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import (
    AppError,
    AuthenticationError,
    BadRequestError,
    ErrorCode,
    ForbiddenError,
    NotFoundError,
    RateLimitedError,
    SessionTerminatedError,
)
from app.core.logging import get_logger
from app.core.rate_limit import (
    FORGOT_PASSWORD_PER_EMAIL,
    RESEND_VERIFICATION_PER_USER,
    SENSITIVE_ACTION_PER_USER,
    RateLimiter,
    login_failures_policy,
)
from app.core.security import (
    AccessTokenService,
    CsrfService,
    IssuedAccessToken,
    PasswordHasher,
    TokenExpiredError,
    TokenInvalidError,
    generate_token,
    hash_token,
    password_problems,
)
from app.db.session import session_scope
from app.models import EmailVerificationToken, PasswordResetToken, RefreshToken, User
from app.repositories.tokens import (
    EmailVerificationTokenRepository,
    PasswordResetTokenRepository,
    RefreshTokenRepository,
)
from app.repositories.users import UserRepository
from app.services.audit import AuditAction, AuditService, RequestContext
from app.services.email import EmailOutbox, EmailTemplates

logger = get_logger(__name__)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class WeakPasswordError(AppError):
    status_code = 422
    code = ErrorCode.WEAK_PASSWORD
    message = "Choose a stronger password."

    def __init__(self, reasons: list[str]) -> None:
        super().__init__(details={"reasons": reasons})


class InvalidOrExpiredTokenError(BadRequestError):
    code = ErrorCode.INVALID_OR_EXPIRED_TOKEN
    message = "This link is invalid or has expired. Please request a new one."


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    user: User
    session_id: uuid.UUID
    access_token: IssuedAccessToken
    refresh_token: str
    refresh_expires_at: datetime
    csrf_token: str


@dataclass(frozen=True, slots=True)
class AuthContext:
    user: User
    session_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Credentials:
    access_token: str | None
    csrf_header: str | None
    csrf_cookie: str | None
    method: str


class AuthService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        hasher: PasswordHasher,
        access_tokens: AccessTokenService,
        csrf: CsrfService,
        limiter: RateLimiter,
        outbox: EmailOutbox,
        audit: AuditService,
    ) -> None:
        self._session = session
        self._sessionmaker = sessionmaker
        self._settings = settings
        self._hasher = hasher
        self._access_tokens = access_tokens
        self._csrf = csrf
        self._limiter = limiter
        self._outbox = outbox
        self._audit = audit
        self._templates = EmailTemplates(settings)
        self._users = UserRepository(session)
        self._refresh_tokens = RefreshTokenRepository(session)
        self._reset_tokens = PasswordResetTokenRepository(session)
        self._verify_tokens = EmailVerificationTokenRepository(session)
        self._login_failures = login_failures_policy(
            settings.login_max_failures_per_email, settings.login_failure_window_minutes
        )

    # ------------------------------------------------------------------ register

    async def register(
        self, *, email: str, password: str, full_name: str, ctx: RequestContext
    ) -> None:
        """Create an account and send a verification email.

        The outcome is indistinguishable to the caller whether or not the email
        is already registered: same response, comparable timing (a password
        hash is computed either way), and the existing owner gets a notice
        instead of a second account being created.
        """
        problems = password_problems(password, email=email, full_name=full_name)
        if problems:
            raise WeakPasswordError(problems)

        password_hash = await self._hasher.hash(password)
        existing = await self._users.get_by_email(email)
        if existing is not None:
            if existing.is_active:
                self._outbox.send(
                    self._templates.account_exists(existing.email, existing.full_name)
                )
            self._audit.record_after_commit(
                self._session, AuditAction.REGISTER_EXISTING_EMAIL, ctx, user_id=existing.id
            )
            return

        user = await self._users.add(
            User(email=email, password_hash=password_hash, full_name=full_name)
        )
        await self._issue_verification(user)
        self._audit.record_after_commit(self._session, AuditAction.REGISTERED, ctx, user_id=user.id)

    # ------------------------------------------------------------------ login

    async def login(self, *, email: str, password: str, ctx: RequestContext) -> IssuedSession:
        # Lockout is per email and applies to unknown emails too: a lockout
        # response therefore reveals nothing about whether an account exists.
        status = await self._limiter.is_blocked(self._login_failures, email)
        if not status.allowed:
            await self._audit.record(AuditAction.LOGIN_LOCKED, ctx)
            raise RateLimitedError(
                status.retry_after_s,
                "Too many failed login attempts. Please wait and try again, "
                "or reset your password.",
            )

        user = await self._users.get_by_email(email)
        # Always run one Argon2 verification so timing does not reveal unknown emails.
        password_ok = await self._hasher.verify(
            user.password_hash if user else self._hasher.dummy_hash, password
        )
        if user is None or not password_ok or not user.is_active:
            await self._limiter.hit(self._login_failures, email)
            await self._audit.record(
                AuditAction.LOGIN_FAILED, ctx, user_id=user.id if user else None
            )
            raise AuthenticationError(
                "Incorrect email or password.", code=ErrorCode.INVALID_CREDENTIALS
            )

        await self._limiter.reset(self._login_failures, email)
        if self._hasher.needs_rehash(user.password_hash):
            user.password_hash = await self._hasher.hash(password)
        user.last_login_at = utcnow()
        issued = await self._start_session(user, ctx)
        self._audit.record_after_commit(
            self._session,
            AuditAction.LOGIN_SUCCEEDED,
            ctx,
            user_id=user.id,
            metadata={"session_id": str(issued.session_id)},
        )
        return issued

    # ------------------------------------------------------------------ refresh

    async def refresh(self, *, refresh_token: str | None, ctx: RequestContext) -> IssuedSession:
        if not refresh_token:
            raise SessionTerminatedError(code=ErrorCode.NOT_AUTHENTICATED)
        now = utcnow()
        token_hash = hash_token(refresh_token)

        # Classify without locking first: the reuse path must write in a
        # separate transaction, which a lock held here would block.
        current = await self._refresh_tokens.get_by_hash(token_hash)
        if current is None:
            raise SessionTerminatedError(
                "Your session is no longer valid. Please log in again.",
                code=ErrorCode.INVALID_TOKEN,
            )
        if current.revoked_at is None:
            current = await self._refresh_tokens.get_by_hash(token_hash, for_update=True)
            assert current is not None
        if current.revoked_at is not None:
            await self._handle_revoked_refresh(current, now, ctx)

        if current.expires_at <= now:
            raise SessionTerminatedError()
        user = await self._users.get(current.user_id)
        if user is None or not user.is_active:
            raise SessionTerminatedError()

        expires_at = self._refresh_expiry(current.session_started_at, now)
        if expires_at <= now:
            raise SessionTerminatedError()
        new_token = generate_token()
        replacement = await self._refresh_tokens.add(
            RefreshToken(
                user_id=user.id,
                token_hash=hash_token(new_token),
                family_id=current.family_id,
                session_started_at=current.session_started_at,
                expires_at=expires_at,
                user_agent=ctx.user_agent,
                ip_address=ctx.ip_address,
            )
        )
        current.revoked_at = now
        current.replaced_by_id = replacement.id
        return self._issued(user, current.family_id, new_token, expires_at, now)

    async def _handle_revoked_refresh(
        self, token: RefreshToken, now: datetime, ctx: RequestContext
    ) -> None:
        assert token.revoked_at is not None
        rotated_recently = token.replaced_by_id is not None and (
            now - token.revoked_at
        ) <= timedelta(seconds=self._settings.refresh_reuse_grace_seconds)
        if rotated_recently:
            # Another request (e.g. a second tab) rotated this token a moment
            # ago and its response carries the new cookies. Nothing to revoke;
            # the client should simply retry its original request.
            raise AuthenticationError(
                "Your session was just refreshed. Please retry.", code=ErrorCode.TOKEN_ROTATED
            )
        if token.replaced_by_id is not None:
            # A rotated token presented again => it was copied. Kill the family.
            async with session_scope(self._sessionmaker) as independent:
                await RefreshTokenRepository(independent).revoke_family(
                    user_id=token.user_id, family_id=token.family_id, now=now
                )
            await self._audit.record(
                AuditAction.REFRESH_REUSE_DETECTED,
                ctx,
                user_id=token.user_id,
                metadata={"session_id": str(token.family_id)},
            )
            logger.warning("refresh_token_reuse_detected", user_id=str(token.user_id))
            raise SessionTerminatedError(
                "For your security this session was ended. Please log in again.",
                code=ErrorCode.REFRESH_TOKEN_REUSED,
            )
        # Revoked by logout / password change.
        raise SessionTerminatedError(code=ErrorCode.SESSION_REVOKED)

    # ------------------------------------------------------------------ logout

    async def logout(self, *, refresh_token: str | None, ctx: RequestContext) -> None:
        """Revoke the session that owns `refresh_token`. Idempotent and silent."""
        if not refresh_token:
            return
        token = await self._refresh_tokens.get_by_hash(hash_token(refresh_token))
        if token is None:
            return
        await self._refresh_tokens.revoke_family(
            user_id=token.user_id, family_id=token.family_id, now=utcnow()
        )
        self._audit.record_after_commit(
            self._session,
            AuditAction.LOGOUT,
            ctx,
            user_id=token.user_id,
            metadata={"session_id": str(token.family_id)},
        )

    async def logout_all(self, *, user: User, ctx: RequestContext) -> None:
        await self._refresh_tokens.revoke_all_for_user(user.id, utcnow())
        await self._users.bump_auth_version(user)
        self._audit.record_after_commit(self._session, AuditAction.LOGOUT_ALL, ctx, user_id=user.id)

    async def list_sessions(self, *, auth: AuthContext) -> list[RefreshToken]:
        return await self._refresh_tokens.active_sessions(auth.user.id, utcnow())

    async def revoke_session(
        self, *, auth: AuthContext, session_id: uuid.UUID, ctx: RequestContext
    ) -> None:
        """Sign out one other device. The current session uses logout instead."""
        if session_id == auth.session_id:
            raise BadRequestError(
                "This is your current session. Use log out instead.",
                code=ErrorCode.VALIDATION_ERROR,
            )
        revoked = await self._refresh_tokens.revoke_family(
            user_id=auth.user.id, family_id=session_id, now=utcnow()
        )
        if not revoked:
            raise NotFoundError("Session not found.")
        self._audit.record_after_commit(
            self._session,
            AuditAction.SESSION_REVOKED,
            ctx,
            user_id=auth.user.id,
            metadata={"session_id": str(session_id)},
        )

    # ------------------------------------------------------------------ authenticate

    async def authenticate(self, credentials: Credentials) -> AuthContext:
        if not credentials.access_token:
            raise AuthenticationError()
        try:
            claims = self._access_tokens.decode(credentials.access_token)
        except TokenExpiredError:
            raise AuthenticationError(
                "Your session needs to be refreshed.", code=ErrorCode.ACCESS_TOKEN_EXPIRED
            ) from None
        except TokenInvalidError:
            raise AuthenticationError(
                "Your session is invalid. Please log in again.", code=ErrorCode.INVALID_TOKEN
            ) from None

        user = await self._users.get(claims.user_id)
        if (
            user is None
            or not user.is_active
            or user.auth_version != claims.auth_version
            or not await self._refresh_tokens.is_session_active(
                user_id=user.id, family_id=claims.session_id, now=utcnow()
            )
        ):
            raise AuthenticationError(
                "Your session has ended. Please log in again.", code=ErrorCode.SESSION_REVOKED
            )

        if credentials.method.upper() not in SAFE_METHODS and not self._csrf.is_valid(
            header_token=credentials.csrf_header,
            cookie_token=credentials.csrf_cookie,
            session_id=claims.session_id,
        ):
            raise ForbiddenError(
                "Security check failed. Please reload the page and try again.",
                code=ErrorCode.CSRF_FAILED,
            )
        return AuthContext(user=user, session_id=claims.session_id)

    # ------------------------------------------------------------------ email verification

    async def verify_email(self, *, token: str, ctx: RequestContext) -> None:
        now = utcnow()
        record = await self._verify_tokens.consume(hash_token(token), now)
        # The token must belong to the account's *current* email address.
        if record is None or not await self._users.mark_verified(record.user_id, record.email, now):
            raise InvalidOrExpiredTokenError()
        self._audit.record_after_commit(
            self._session, AuditAction.EMAIL_VERIFIED, ctx, user_id=record.user_id
        )

    async def resend_verification(self, *, user: User) -> None:
        if user.is_verified:
            return
        await self._limiter.enforce(RESEND_VERIFICATION_PER_USER, str(user.id))
        await self._issue_verification(user)

    async def _issue_verification(self, user: User) -> None:
        now = utcnow()
        await self._verify_tokens.invalidate_for_user(user.id, now)
        token = generate_token()
        await self._verify_tokens.add(
            EmailVerificationToken(
                user_id=user.id,
                email=user.email,
                token_hash=hash_token(token),
                expires_at=now + timedelta(hours=self._settings.email_verification_ttl_hours),
            )
        )
        self._outbox.send(self._templates.verify_email(user.email, user.full_name, token))

    # ------------------------------------------------------------------ password recovery

    async def request_password_reset(self, *, email: str, ctx: RequestContext) -> None:
        """Always succeeds from the caller's point of view (no enumeration)."""
        per_email = await self._limiter.hit(FORGOT_PASSWORD_PER_EMAIL, email)
        if not per_email.allowed:
            # Silently drop: responding differently would reveal the limit state.
            logger.info("password_reset_suppressed_by_limit")
            return
        user = await self._users.get_by_email(email)
        if user is None or not user.is_active:
            return
        now = utcnow()
        await self._reset_tokens.invalidate_for_user(user.id, now)
        token = generate_token()
        await self._reset_tokens.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=now + timedelta(minutes=self._settings.password_reset_ttl_minutes),
            )
        )
        self._outbox.send(self._templates.reset_password(user.email, user.full_name, token))
        self._audit.record_after_commit(
            self._session, AuditAction.PASSWORD_RESET_REQUESTED, ctx, user_id=user.id
        )

    async def reset_password(self, *, token: str, new_password: str, ctx: RequestContext) -> None:
        now = utcnow()
        record = await self._reset_tokens.consume(hash_token(token), now)
        user = await self._users.get(record.user_id) if record else None
        if record is None or user is None or not user.is_active:
            raise InvalidOrExpiredTokenError()
        problems = password_problems(new_password, email=user.email, full_name=user.full_name)
        if problems:
            # Raising rolls back the consumption, so the link stays usable.
            raise WeakPasswordError(problems)

        user.password_hash = await self._hasher.hash(new_password)
        # Receiving the reset email proves control of the address.
        if not user.is_verified:
            user.is_verified = True
            user.email_verified_at = now
        await self._end_all_sessions(user, now)
        await self._reset_tokens.invalidate_for_user(user.id, now)
        self._outbox.send(self._templates.password_changed(user.email, user.full_name))
        self._audit.record_after_commit(
            self._session, AuditAction.PASSWORD_RESET_COMPLETED, ctx, user_id=user.id
        )

    async def change_password(
        self, *, auth: AuthContext, current_password: str, new_password: str, ctx: RequestContext
    ) -> IssuedSession:
        user = auth.user
        await self._limiter.enforce(SENSITIVE_ACTION_PER_USER, str(user.id))
        if not await self._hasher.verify(user.password_hash, current_password):
            raise BadRequestError(
                "Your current password is incorrect.", code=ErrorCode.INVALID_CURRENT_PASSWORD
            )
        problems = password_problems(new_password, email=user.email, full_name=user.full_name)
        if problems:
            raise WeakPasswordError(problems)
        if await self._hasher.verify(user.password_hash, new_password):
            raise WeakPasswordError(["The new password must differ from the current one."])

        now = utcnow()
        user.password_hash = await self._hasher.hash(new_password)
        await self._end_all_sessions(user, now)
        self._outbox.send(self._templates.password_changed(user.email, user.full_name))
        self._audit.record_after_commit(
            self._session, AuditAction.PASSWORD_CHANGED, ctx, user_id=user.id
        )
        # Keep the current device signed in with a fresh session.
        return await self._start_session(user, ctx)

    # ------------------------------------------------------------------ helpers

    async def _end_all_sessions(self, user: User, now: datetime) -> None:
        await self._refresh_tokens.revoke_all_for_user(user.id, now)
        await self._users.bump_auth_version(user)

    async def _start_session(self, user: User, ctx: RequestContext) -> IssuedSession:
        now = utcnow()
        family_id = uuid.uuid4()
        refresh_token = generate_token()
        expires_at = self._refresh_expiry(now, now)
        await self._refresh_tokens.add(
            RefreshToken(
                user_id=user.id,
                token_hash=hash_token(refresh_token),
                family_id=family_id,
                session_started_at=now,
                expires_at=expires_at,
                user_agent=ctx.user_agent,
                ip_address=ctx.ip_address,
            )
        )
        return self._issued(user, family_id, refresh_token, expires_at, now)

    def _refresh_expiry(self, session_started_at: datetime, now: datetime) -> datetime:
        sliding = now + timedelta(days=self._settings.refresh_token_ttl_days)
        absolute = session_started_at + timedelta(days=self._settings.session_max_age_days)
        return min(sliding, absolute)

    def _issued(
        self,
        user: User,
        session_id: uuid.UUID,
        refresh_token: str,
        refresh_expires_at: datetime,
        now: datetime,
    ) -> IssuedSession:
        return IssuedSession(
            user=user,
            session_id=session_id,
            access_token=self._access_tokens.issue(
                user_id=user.id, session_id=session_id, auth_version=user.auth_version, now=now
            ),
            refresh_token=refresh_token,
            refresh_expires_at=refresh_expires_at,
            csrf_token=self._csrf.issue(session_id),
        )
