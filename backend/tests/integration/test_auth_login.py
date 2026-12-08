"""Registration, login, cookies, enumeration resistance and rate limiting."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.main import create_app
from app.models import AuditLog, EmailVerificationToken, User
from tests.integration.auth_helpers import (
    COOKIE_ACCESS,
    COOKIE_CSRF,
    COOKIE_REFRESH,
    STRONG_PASSWORD,
    emails_for,
    login,
    new_email,
    register,
    set_cookie_headers,
    token_from,
)
from tests.integration.conftest import make_client

# --- Registration --------------------------------------------------------------


async def test_register_creates_unverified_user_and_sends_verification_email(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email = new_email()
    response = await register(client, email.upper())  # stored normalized
    assert response.status_code == 202
    assert "verification link" in response.json()["message"]
    assert not response.cookies  # registration never logs in (anti-enumeration)

    user = (await session.execute(select(User).where(User.email == email))).scalar_one()
    assert user.email == email
    assert user.is_verified is False
    assert user.password_hash.startswith("$argon2id$")
    assert STRONG_PASSWORD not in user.password_hash

    messages = await emails_for(settings, email)
    assert len(messages) == 1
    assert messages[0]["Subject"] == "Verify your email address"
    token = token_from(messages[0])
    stored = (
        await session.execute(
            select(EmailVerificationToken).where(EmailVerificationToken.user_id == user.id)
        )
    ).scalar_one()
    # Only a hash of the token is stored.
    assert token not in stored.token_hash
    assert len(stored.token_hash) == 64


async def test_duplicate_registration_is_indistinguishable_and_notifies_owner(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email = new_email()
    first = await register(client, email)
    await emails_for(settings, email)  # deliver the first verification email
    second = await register(client, email.upper(), password="another-strong-passphrase-1")

    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    count = await session.scalar(select(func.count()).select_from(User).where(User.email == email))
    assert count == 1

    subjects = [m["Subject"] for m in await emails_for(settings, email)]
    assert subjects.count("Verify your email address") == 1
    assert "Someone tried to sign up with your email" in subjects


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("short1!", "at least 10"),
        ("password123", "too common"),
        ("aaaaaaaaaaaaaa", "variety"),
        ("abcdefghijklm", "sequences"),
        ("asha-loves-cricket", "name or email"),
    ],
)
async def test_weak_passwords_rejected(
    client: httpx.AsyncClient, session: AsyncSession, password: str, reason: str
) -> None:
    email = new_email()
    response = await register(client, email, password=password)
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "WEAK_PASSWORD"
    assert any(reason in r for r in body["details"]["reasons"])
    assert password not in response.text
    assert await session.scalar(select(func.count()).select_from(User)) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": STRONG_PASSWORD, "full_name": "A"},
        {"email": "a@example.com", "password": STRONG_PASSWORD, "full_name": "   "},
        {"email": "a@example.com", "password": STRONG_PASSWORD, "full_name": "Bad\u0000Name"},
        {"email": "a@example.com", "password": STRONG_PASSWORD},
        {
            "email": "a@example.com",
            "password": STRONG_PASSWORD,
            "full_name": "A",
            "is_verified": True,
        },
    ],
)
async def test_invalid_registration_payloads(
    client: httpx.AsyncClient, payload: dict[str, object]
) -> None:
    response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_form_encoded_login_is_rejected(client: httpx.AsyncClient) -> None:
    """Cross-site HTML forms cannot send JSON, so they cannot drive the auth API."""
    response = await client.post(
        "/api/v1/auth/login",
        content=b"email=a%40example.com&password=x",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 422


# --- Login and cookies ----------------------------------------------------------


async def test_login_sets_hardened_cookies_and_returns_no_tokens(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    email = new_email()
    await register(client, email)
    response = await login(client, email)
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == email
    assert body["user"]["is_verified"] is False
    assert set(body) == {"user", "access_token_expires_at", "session_expires_at"}

    cookies = set_cookie_headers(response)
    access, refresh, csrf = cookies[COOKIE_ACCESS], cookies[COOKIE_REFRESH], cookies[COOKIE_CSRF]
    for header in (access, refresh, csrf):
        assert "Secure" in header
    assert "HttpOnly" in access and "HttpOnly" in refresh
    assert "HttpOnly" not in csrf  # the SPA must read it to echo the header
    assert "SameSite=lax" in access
    assert "SameSite=strict" in refresh
    assert "Path=/api;" in access
    assert "Path=/api/v1/auth;" in refresh
    assert "Path=/;" in csrf
    assert f"Max-Age={settings.access_token_ttl_minutes * 60}" in access or (
        f"Max-Age={settings.access_token_ttl_minutes * 60 - 1}" in access
    )
    assert "Domain=" not in access
    # No token appears in the JSON body.
    for header in (access, refresh):
        value = header.split("=", 1)[1].split(";", 1)[0]
        assert value not in response.text


async def test_insecure_cookie_mode_drops_secure_prefix(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"cookie_secure": False}))
    async with LifespanManager(app), make_client(app) as client:
        email = new_email()
        await register(client, email)
        cookies = set_cookie_headers(await login(client, email))
    assert "access_token" in cookies
    assert "Secure" not in cookies["access_token"]


async def test_wrong_password_and_unknown_email_look_identical(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    email = new_email()
    await register(client, email)
    wrong = await login(client, email, "not-the-right-password-9")
    unknown = await login(client, new_email("ghost"), "not-the-right-password-9")
    assert wrong.status_code == unknown.status_code == 401
    strip = lambda r: {k: v for k, v in r.json()["error"].items() if k != "request_id"}  # noqa: E731
    assert strip(wrong) == strip(unknown)
    assert strip(wrong)["code"] == "INVALID_CREDENTIALS"
    assert not wrong.cookies
    # Failed attempts are audited even though the requests failed.
    failures = await session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "auth.login.failed")
    )
    assert failures == 2


@pytest.fixture
async def strict_client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """App whose lockout triggers after 3 failures, to keep the test short."""
    app: FastAPI = create_app(settings.model_copy(update={"login_max_failures_per_email": 3}))
    async with LifespanManager(app), make_client(app) as client:
        yield client


async def test_brute_force_lockout_blocks_even_the_correct_password(
    strict_client: httpx.AsyncClient,
) -> None:
    email = new_email()
    await register(strict_client, email)
    for _ in range(3):
        assert (await login(strict_client, email, "wrong-password-xyz-1")).status_code == 401
    locked = await login(strict_client, email)  # correct password
    assert locked.status_code == 429
    assert locked.json()["error"]["code"] == "RATE_LIMITED"
    assert int(locked.headers["retry-after"]) > 0


async def test_lockout_applies_to_unknown_emails_too(strict_client: httpx.AsyncClient) -> None:
    """Otherwise a lockout would reveal that the account exists."""
    ghost = new_email("ghost")
    for _ in range(3):
        await login(strict_client, ghost, "wrong-password-xyz-1")
    response = await login(strict_client, ghost, "wrong-password-xyz-1")
    assert response.status_code == 429


async def test_successful_login_resets_failure_counter(strict_client: httpx.AsyncClient) -> None:
    email = new_email()
    await register(strict_client, email)
    for _ in range(2):
        await login(strict_client, email, "wrong-password-xyz-1")
    assert (await login(strict_client, email)).status_code == 200
    for _ in range(2):
        await login(strict_client, email, "wrong-password-xyz-1")
    assert (await login(strict_client, email)).status_code == 200


async def test_login_rate_limited_per_ip(client: httpx.AsyncClient) -> None:
    statuses = [
        (await login(client, new_email("spray"), "wrong-password-xyz-1")).status_code
        for _ in range(31)
    ]
    assert statuses[:30] == [401] * 30
    assert statuses[30] == 429


async def test_registration_rate_limited_per_ip(client: httpx.AsyncClient) -> None:
    statuses = [(await register(client, new_email())).status_code for _ in range(11)]
    assert statuses[:10] == [202] * 10
    assert statuses[10] == 429


async def test_rate_limit_disabled_when_configured(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"rate_limit_enabled": False}))
    async with LifespanManager(app), make_client(app) as client:
        for _ in range(12):
            assert (await register(client, new_email())).status_code == 202
