"""Password hashing, password policy, tokens and CSRF.

Nothing here touches the database or HTTP; services compose these pieces.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cached_property
from importlib import resources
from typing import Any

import jwt
from anyio import to_thread
from argon2 import PasswordHasher as Argon2Hasher
from argon2 import Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

# --------------------------------------------------------------------------
# Passwords
# --------------------------------------------------------------------------

PASSWORD_MIN_LENGTH = 10
# Bounded to keep hashing cost predictable (argon2 itself accepts any length).
PASSWORD_MAX_LENGTH = 128
PASSWORD_MIN_UNIQUE_CHARS = 5


def normalize_password(password: str) -> str:
    """NFKC-normalize so visually identical passwords hash identically (NIST 800-63B)."""
    return unicodedata.normalize("NFKC", password)


class PasswordHasher:
    """Argon2id hashing executed in a worker thread so it never blocks the event loop."""

    def __init__(self, settings: Settings) -> None:
        self._hasher = Argon2Hasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost_kib,
            parallelism=settings.argon2_parallelism,
            type=Type.ID,
        )

    @cached_property
    def dummy_hash(self) -> str:
        """A real hash of a random secret, verified against when the user does not
        exist so that response time does not reveal whether an email is registered."""
        return self._hasher.hash(secrets.token_urlsafe(32))

    async def hash(self, password: str) -> str:
        return await to_thread.run_sync(self._hasher.hash, normalize_password(password))

    async def verify(self, password_hash: str, password: str) -> bool:
        def _verify() -> bool:
            try:
                return self._hasher.verify(password_hash, normalize_password(password))
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                return False

        return await to_thread.run_sync(_verify)

    def needs_rehash(self, password_hash: str) -> bool:
        try:
            return self._hasher.check_needs_rehash(password_hash)
        except InvalidHashError:
            return True


def _load_common_passwords() -> frozenset[str]:
    text = resources.files("app.core").joinpath("common_passwords.txt").read_text("utf-8")
    return frozenset(
        line.strip().lower() for line in text.splitlines() if line.strip() and line[0] != "#"
    )


_COMMON_PASSWORDS = _load_common_passwords()
_SEQUENCES = ("abcdefghijklmnopqrstuvwxyz", "0123456789", "qwertyuiopasdfghjklzxcvbnm")


def password_problems(password: str, *, email: str = "", full_name: str = "") -> list[str]:
    """Return human-readable reasons the password is too weak (empty if acceptable).

    Policy follows NIST 800-63B: length and a blocklist rather than composition
    rules, plus checks against personal data and trivial patterns.
    """
    normalized = normalize_password(password)
    lowered = normalized.lower()
    problems: list[str] = []

    if len(normalized) < PASSWORD_MIN_LENGTH:
        problems.append(f"Use at least {PASSWORD_MIN_LENGTH} characters.")
    if len(normalized) > PASSWORD_MAX_LENGTH:
        problems.append(f"Use at most {PASSWORD_MAX_LENGTH} characters.")
    if not normalized.strip():
        problems.append("The password cannot be only spaces.")
    if len(set(normalized)) < PASSWORD_MIN_UNIQUE_CHARS:
        problems.append("Use a greater variety of characters.")
    if lowered in _COMMON_PASSWORDS or lowered.rstrip("0123456789!") in _COMMON_PASSWORDS:
        problems.append("This password is too common.")
    elif any(lowered in seq or lowered in seq[::-1] for seq in _SEQUENCES):
        problems.append("Avoid simple keyboard or alphabet sequences.")

    personal = {email.split("@")[0].lower()} if email else set()
    personal |= {part.lower() for part in full_name.split() if len(part) >= 3}
    personal.discard("")
    if any(len(item) >= 3 and item in lowered for item in personal):
        problems.append("Do not include your name or email in the password.")
    return problems


# --------------------------------------------------------------------------
# Opaque tokens (refresh, password reset, email verification)
# --------------------------------------------------------------------------


def generate_token() -> str:
    """256 bits of randomness, URL-safe."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Tokens are stored only as SHA-256 hashes; a DB leak does not expose usable tokens."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# Access tokens (JWT)
# --------------------------------------------------------------------------

JWT_ALGORITHM = "HS256"


class TokenExpiredError(Exception):
    pass


class TokenInvalidError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    auth_version: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class IssuedAccessToken:
    token: str
    expires_at: datetime


class AccessTokenService:
    def __init__(self, settings: Settings) -> None:
        self._secret = settings.jwt_secret_key.get_secret_value()
        self._issuer = settings.jwt_issuer
        self._audience = settings.jwt_audience
        self._ttl = timedelta(minutes=settings.access_token_ttl_minutes)

    def issue(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        auth_version: int,
        now: datetime | None = None,
    ) -> IssuedAccessToken:
        issued_at = now or datetime.now(UTC)
        expires_at = issued_at + self._ttl
        payload: dict[str, Any] = {
            "sub": str(user_id),
            "sid": str(session_id),
            "ver": auth_version,
            "typ": "access",
            "iss": self._issuer,
            "aud": self._audience,
            "iat": int(issued_at.timestamp()),
            "nbf": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": uuid.uuid4().hex,
        }
        token = jwt.encode(payload, self._secret, algorithm=JWT_ALGORITHM)
        return IssuedAccessToken(token=token, expires_at=expires_at)

    def decode(self, token: str) -> AccessTokenClaims:
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=[JWT_ALGORITHM],  # pinned: rejects "none" and algorithm confusion
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iat", "nbf", "sub", "sid", "ver", "typ"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise TokenExpiredError from exc
        except jwt.PyJWTError as exc:
            raise TokenInvalidError from exc
        if payload.get("typ") != "access" or not isinstance(payload.get("ver"), int):
            raise TokenInvalidError
        try:
            return AccessTokenClaims(
                user_id=uuid.UUID(payload["sub"]),
                session_id=uuid.UUID(payload["sid"]),
                auth_version=payload["ver"],
                expires_at=datetime.fromtimestamp(payload["exp"], UTC),
            )
        except (ValueError, TypeError) as exc:
            raise TokenInvalidError from exc


# --------------------------------------------------------------------------
# CSRF (signed double-submit cookie bound to the session)
# --------------------------------------------------------------------------


class CsrfService:
    """Token = `<random>.<HMAC(secret, session_id + random)>`.

    The browser holds it in a JS-readable cookie and echoes it in the
    `X-CSRF-Token` header. Validation requires header == cookie *and* a valid
    signature for the caller's session, so a token planted by a sibling
    subdomain or taken from another session is rejected.
    """

    def __init__(self, settings: Settings) -> None:
        self._key = hashlib.sha256(
            b"csrf:" + settings.jwt_secret_key.get_secret_value().encode()
        ).digest()

    def _sign(self, session_id: uuid.UUID, nonce: str) -> str:
        message = f"{session_id}.{nonce}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def issue(self, session_id: uuid.UUID) -> str:
        nonce = secrets.token_urlsafe(16)
        return f"{nonce}.{self._sign(session_id, nonce)}"

    def is_valid(
        self, *, header_token: str | None, cookie_token: str | None, session_id: uuid.UUID
    ) -> bool:
        if not header_token or not cookie_token:
            return False
        if not hmac.compare_digest(header_token, cookie_token):
            return False
        nonce, _, signature = header_token.partition(".")
        if not nonce or not signature:
            return False
        return hmac.compare_digest(signature, self._sign(session_id, nonce))
