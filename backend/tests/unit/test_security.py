from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.rate_limit import LOGIN_PER_IP, RateLimiter
from app.core.redis import create_redis
from app.core.security import (
    AccessTokenService,
    CsrfService,
    PasswordHasher,
    TokenExpiredError,
    TokenInvalidError,
    generate_token,
    hash_token,
    password_problems,
)
from app.services.email import EmailTemplates
from tests.conftest import TEST_JWT_SECRET, make_settings

# --- Password hashing ------------------------------------------------------------


async def test_argon2id_hash_and_verify() -> None:
    hasher = PasswordHasher(make_settings())
    hashed = await hasher.hash("violet-harbor-lantern-42")
    assert hashed.startswith("$argon2id$")
    assert await hasher.verify(hashed, "violet-harbor-lantern-42")
    assert not await hasher.verify(hashed, "violet-harbor-lantern-43")


async def test_hashes_are_salted() -> None:
    hasher = PasswordHasher(make_settings())
    assert await hasher.hash("same-password-twice") != await hasher.hash("same-password-twice")


async def test_unicode_normalization_makes_equivalent_passwords_match() -> None:
    hasher = PasswordHasher(make_settings())
    composed = "café-strong-passphrase"  # é as one code point
    decomposed = "café-strong-passphrase"  # e + combining accent
    assert await hasher.verify(await hasher.hash(composed), decomposed)


async def test_invalid_hash_never_verifies() -> None:
    hasher = PasswordHasher(make_settings())
    assert not await hasher.verify("not-a-hash", "anything")
    assert not await hasher.verify(hasher.dummy_hash, "")


async def test_rehash_needed_when_parameters_change() -> None:
    weak = PasswordHasher(make_settings(argon2_time_cost=1))
    strong = PasswordHasher(make_settings(argon2_time_cost=2))
    hashed = await weak.hash("violet-harbor-lantern-42")
    assert not weak.needs_rehash(hashed)
    assert strong.needs_rehash(hashed)
    assert strong.needs_rehash("garbage")


# --- Password policy -------------------------------------------------------------


@pytest.mark.parametrize(
    "password",
    [
        "correct horse battery staple",
        "violet-harbor-lantern-42",
        "Tr0ub4dor&3xyz",
        "日本語のパスワード長い",
    ],
)
def test_strong_passwords_accepted(password: str) -> None:
    assert password_problems(password, email="asha@example.com", full_name="Asha Verma") == []


@pytest.mark.parametrize(
    ("password", "fragment"),
    [
        ("short", "at least"),
        ("x" * 129 + "abcdefg", "at most"),
        ("          ", "only spaces"),
        ("ababababababab", "variety"),
        ("Password123!", "too common"),
        ("qwertyuiop", "too common"),
        ("zyxwvutsrqpon", "sequences"),
        ("asha-the-great-1", "name or email"),
        ("i-am-verma-really", "name or email"),
    ],
)
def test_weak_passwords_rejected(password: str, fragment: str) -> None:
    problems = password_problems(password, email="asha@example.com", full_name="Asha Verma")
    assert any(fragment in p for p in problems), problems


# --- Opaque tokens ---------------------------------------------------------------


def test_generated_tokens_are_unique_and_hashed_deterministically() -> None:
    tokens = {generate_token() for _ in range(100)}
    assert len(tokens) == 100
    token = tokens.pop()
    assert len(token) >= 43
    assert hash_token(token) == hash_token(token)
    assert token not in hash_token(token)


# --- Access tokens ---------------------------------------------------------------


def _service(**overrides: object) -> AccessTokenService:
    return AccessTokenService(make_settings(**overrides))


def test_access_token_round_trip() -> None:
    service = _service()
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    issued = service.issue(user_id=user_id, session_id=session_id, auth_version=3)
    claims = service.decode(issued.token)
    assert (claims.user_id, claims.session_id, claims.auth_version) == (user_id, session_id, 3)
    assert claims.expires_at == issued.expires_at.replace(microsecond=0)


def test_expired_access_token() -> None:
    service = _service()
    issued = service.issue(
        user_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        auth_version=0,
        now=datetime.now(UTC) - timedelta(minutes=16),
    )
    with pytest.raises(TokenExpiredError):
        service.decode(issued.token)


def test_token_from_another_secret_or_audience_rejected() -> None:
    issued = _service(jwt_secret_key="another-secret-" + "x" * 32).issue(
        user_id=uuid.uuid4(), session_id=uuid.uuid4(), auth_version=0
    )
    with pytest.raises(TokenInvalidError):
        _service().decode(issued.token)
    other_audience = _service(jwt_audience="other-app").issue(
        user_id=uuid.uuid4(), session_id=uuid.uuid4(), auth_version=0
    )
    with pytest.raises(TokenInvalidError):
        _service().decode(other_audience.token)


@pytest.mark.parametrize(
    "mutation",
    [
        {"alg": "none"},
        {"drop": "sid"},
        {"drop": "ver"},
        {"set": ("typ", "refresh")},
        {"set": ("sub", "not-a-uuid")},
        {"set": ("ver", "1")},
    ],
)
def test_malformed_claims_rejected(mutation: dict[str, object]) -> None:
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "sub": str(uuid.uuid4()),
        "sid": str(uuid.uuid4()),
        "ver": 0,
        "typ": "access",
        "iss": "ai-placement-analyzer",
        "aud": "ai-placement-analyzer-web",
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    if "drop" in mutation:
        payload.pop(str(mutation["drop"]))
    if "set" in mutation:
        key, value = mutation["set"]  # type: ignore[misc]
        payload[key] = value
    if mutation.get("alg") == "none":
        token = jwt.encode(payload, None, algorithm="none")  # type: ignore[arg-type]
    else:
        token = jwt.encode(payload, TEST_JWT_SECRET, algorithm="HS256")
    with pytest.raises(TokenInvalidError):
        _service().decode(token)


# --- CSRF ------------------------------------------------------------------------


def test_csrf_token_bound_to_session() -> None:
    csrf = CsrfService(make_settings())
    session_id = uuid.uuid4()
    token = csrf.issue(session_id)
    assert csrf.is_valid(header_token=token, cookie_token=token, session_id=session_id)
    assert not csrf.is_valid(header_token=token, cookie_token=token, session_id=uuid.uuid4())
    assert not csrf.is_valid(header_token=None, cookie_token=token, session_id=session_id)
    assert not csrf.is_valid(header_token=token, cookie_token=None, session_id=session_id)
    other = csrf.issue(session_id)
    assert not csrf.is_valid(header_token=token, cookie_token=other, session_id=session_id)
    assert not csrf.is_valid(header_token="nodot", cookie_token="nodot", session_id=session_id)
    forged = token.split(".")[0] + ".deadbeef"
    assert not csrf.is_valid(header_token=forged, cookie_token=forged, session_id=session_id)


# --- Email templates -------------------------------------------------------------


def test_email_templates_escape_user_content_and_link_to_frontend() -> None:
    templates = EmailTemplates(make_settings(frontend_url="https://app.example.com/"))
    message = templates.verify_email("a@example.com", "<script>alert(1)</script>", "tok_123")
    assert "<script>" not in message.html
    assert "&lt;script&gt;" in message.html
    assert "https://app.example.com/verify-email?token=tok_123" in message.text
    assert "24 hours" in message.text
    reset = templates.reset_password("a@example.com", "Asha", "tok_456")
    assert "https://app.example.com/reset-password?token=tok_456" in reset.html
    assert "30 minutes" in reset.text


# --- Rate limiter availability ---------------------------------------------------


async def test_rate_limiter_fails_open_when_redis_is_down() -> None:
    redis = create_redis(make_settings(redis_url="redis://127.0.0.1:1/0"))
    try:
        limiter = RateLimiter(redis)
        result = await limiter.hit(LOGIN_PER_IP, "203.0.113.1")
        assert result.allowed
        await limiter.enforce(LOGIN_PER_IP, "203.0.113.1")  # does not raise
    finally:
        await redis.aclose()


async def test_disabled_rate_limiter_allows_everything() -> None:
    redis = create_redis(make_settings())
    try:
        limiter = RateLimiter(redis, enabled=False)
        for _ in range(100):
            await limiter.enforce(LOGIN_PER_IP, "x")
    finally:
        await redis.aclose()


def test_production_requires_secure_auth_settings() -> None:
    from app.core.config import ConfigurationError
    from tests.conftest import PRODUCTION_OVERRIDES

    with pytest.raises(ConfigurationError) as exc_info:
        make_settings(
            **{
                **PRODUCTION_OVERRIDES,
                "cookie_secure": False,
                "rate_limit_enabled": False,
                "jwt_secret_key": "change-me-generate-a-long-random-secret-value",
            }
        )
    message = str(exc_info.value)
    assert "COOKIE_SECURE" in message
    assert "RATE_LIMIT_ENABLED" in message
    assert "JWT_SECRET_KEY" in message
    assert "change-me-generate" not in message


def test_short_jwt_secret_rejected() -> None:
    from app.core.config import ConfigurationError

    with pytest.raises(ConfigurationError, match="JWT_SECRET_KEY"):
        make_settings(jwt_secret_key="too-short")
