"""Password reset, email verification, password change, profile and account deletion."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import VerifiedAuthDep
from app.core.config import Settings
from app.core.logging import configure_logging
from app.core.security import hash_token
from app.main import create_app
from app.models import AuditLog, EmailVerificationToken, PasswordResetToken, RefreshToken, User
from tests.integration.auth_helpers import (
    OTHER_STRONG_PASSWORD,
    STRONG_PASSWORD,
    Session,
    emails_for,
    login,
    new_email,
    register,
    register_and_login,
    set_cookie_headers,
    token_from,
    use,
)
from tests.integration.conftest import make_client

FORGOT = "/api/v1/auth/forgot-password"
RESET = "/api/v1/auth/reset-password"
VERIFY = "/api/v1/auth/verify-email"
ME = "/api/v1/users/me"


async def _user(session: AsyncSession, email: str) -> User:
    session.expire_all()
    return (await session.execute(select(User).where(User.email == email))).scalar_one()


async def _reset_token(client: httpx.AsyncClient, settings: Settings, email: str) -> str:
    assert (await client.post(FORGOT, json={"email": email})).status_code == 202
    messages = [
        m for m in await emails_for(settings, email) if m["Subject"] == "Reset your password"
    ]
    return token_from(messages[0])


# --- Password reset --------------------------------------------------------------


async def test_password_reset_flow(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email, old_session = await register_and_login(client)
    client.cookies.clear()
    token = await _reset_token(client, settings, email)

    response = await client.post(
        RESET, json={"token": token, "new_password": OTHER_STRONG_PASSWORD}
    )
    assert response.status_code == 200

    assert (await login(client, email, STRONG_PASSWORD)).status_code == 401
    assert (await login(client, email, OTHER_STRONG_PASSWORD)).status_code == 200
    # Every pre-existing session was ended, including its unexpired access token.
    use(client, old_session)
    assert (await client.get(ME)).status_code == 401
    # Proving control of the mailbox also verifies the address.
    assert (await _user(session, email)).is_verified is True
    subjects = [m["Subject"] for m in await emails_for(settings, email)]
    assert "Your password was changed" in subjects


async def test_reset_token_is_single_use(client: httpx.AsyncClient, settings: Settings) -> None:
    email, _ = await register_and_login(client)
    token = await _reset_token(client, settings, email)
    first = await client.post(RESET, json={"token": token, "new_password": OTHER_STRONG_PASSWORD})
    again = await client.post(RESET, json={"token": token, "new_password": "third-strong-pass-77"})
    assert first.status_code == 200
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "INVALID_OR_EXPIRED_TOKEN"


async def test_expired_reset_token_rejected(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email, _ = await register_and_login(client)
    token = await _reset_token(client, settings, email)
    await session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.token_hash == hash_token(token))
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.commit()
    response = await client.post(
        RESET, json={"token": token, "new_password": OTHER_STRONG_PASSWORD}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_OR_EXPIRED_TOKEN"


async def test_requesting_a_new_reset_link_invalidates_the_previous_one(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    email, _ = await register_and_login(client)
    first = await _reset_token(client, settings, email)
    assert (await client.post(FORGOT, json={"email": email})).status_code == 202
    await emails_for(settings, email)
    response = await client.post(
        RESET, json={"token": first, "new_password": OTHER_STRONG_PASSWORD}
    )
    assert response.status_code == 400


async def test_weak_new_password_keeps_the_reset_link_usable(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    email, _ = await register_and_login(client)
    token = await _reset_token(client, settings, email)
    weak = await client.post(RESET, json={"token": token, "new_password": "password123"})
    assert weak.status_code == 422
    assert weak.json()["error"]["code"] == "WEAK_PASSWORD"
    ok = await client.post(RESET, json={"token": token, "new_password": OTHER_STRONG_PASSWORD})
    assert ok.status_code == 200


async def test_forgot_password_does_not_reveal_accounts(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    email, _ = await register_and_login(client)
    ghost = new_email("ghost")
    known = await client.post(FORGOT, json={"email": email})
    unknown = await client.post(FORGOT, json={"email": ghost})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert await emails_for(settings, ghost) == []


async def test_forgot_password_per_email_limit_is_silent(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    email, _ = await register_and_login(client)
    responses = [await client.post(FORGOT, json={"email": email}) for _ in range(5)]
    assert {r.status_code for r in responses} == {202}  # never reveals the limit
    resets = [m for m in await emails_for(settings, email) if m["Subject"] == "Reset your password"]
    assert len(resets) == 3


@pytest.mark.parametrize("token", ["short", "has spaces in the token value!", "x" * 201])
async def test_malformed_tokens_rejected_by_validation(
    client: httpx.AsyncClient, token: str
) -> None:
    response = await client.post(
        RESET, json={"token": token, "new_password": OTHER_STRONG_PASSWORD}
    )
    assert response.status_code == 422


# --- Email verification ----------------------------------------------------------


async def _verification_token(settings: Settings, email: str) -> str:
    messages = [
        m for m in await emails_for(settings, email) if m["Subject"] == "Verify your email address"
    ]
    return token_from(messages[0])


async def test_email_verification_flow(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email = new_email()
    await register(client, email)
    token = await _verification_token(settings, email)

    response = await client.post(VERIFY, json={"token": token})
    assert response.status_code == 200
    user = await _user(session, email)
    assert user.is_verified is True and user.email_verified_at is not None

    again = await client.post(VERIFY, json={"token": token})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "INVALID_OR_EXPIRED_TOKEN"


async def test_expired_verification_token_rejected(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email = new_email()
    await register(client, email)
    token = await _verification_token(settings, email)
    await session.execute(
        update(EmailVerificationToken)
        .where(EmailVerificationToken.token_hash == hash_token(token))
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.commit()
    assert (await client.post(VERIFY, json={"token": token})).status_code == 400
    assert (await _user(session, email)).is_verified is False


async def test_resend_verification_replaces_the_old_link(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email, current = await register_and_login(client)
    old = await _verification_token(settings, email)
    response = await client.post("/api/v1/auth/resend-verification", headers=current.headers())
    assert response.status_code == 202
    tokens = [
        token_from(m)
        for m in await emails_for(settings, email)
        if m["Subject"] == "Verify your email address"
    ]
    new = next(t for t in tokens if t != old)
    assert (await client.post(VERIFY, json={"token": old})).status_code == 400
    assert (await client.post(VERIFY, json={"token": new})).status_code == 200


async def test_resend_verification_is_rate_limited(client: httpx.AsyncClient) -> None:
    _, current = await register_and_login(client)
    statuses = [
        (
            await client.post("/api/v1/auth/resend-verification", headers=current.headers())
        ).status_code
        for _ in range(4)
    ]
    assert statuses == [202, 202, 202, 429]


async def test_verified_only_dependency(settings: Settings, session: AsyncSession) -> None:
    app: FastAPI = create_app(settings)

    @app.get("/api/v1/_test/verified-only")
    async def verified_only(auth: VerifiedAuthDep) -> dict[str, str]:
        return {"user": auth.user.email}

    async with LifespanManager(app), make_client(app) as client:
        email, _ = await register_and_login(client)
        blocked = await client.get("/api/v1/_test/verified-only")
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
        await session.execute(update(User).where(User.email == email).values(is_verified=True))
        await session.commit()
        assert (await client.get("/api/v1/_test/verified-only")).status_code == 200


# --- Password change -------------------------------------------------------------


async def test_change_password(client: httpx.AsyncClient, settings: Settings) -> None:
    email, laptop = await register_and_login(client)
    client.cookies.clear()
    await login(client, email)
    phone = Session(cookies=httpx.Cookies(client.cookies))

    use(client, laptop)
    wrong = await client.post(
        f"{ME}/change-password",
        json={"current_password": "not-my-password-1", "new_password": OTHER_STRONG_PASSWORD},
        headers=laptop.headers(),
    )
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "INVALID_CURRENT_PASSWORD"

    same = await client.post(
        f"{ME}/change-password",
        json={"current_password": STRONG_PASSWORD, "new_password": STRONG_PASSWORD},
        headers=laptop.headers(),
    )
    assert same.status_code == 422

    ok = await client.post(
        f"{ME}/change-password",
        json={"current_password": STRONG_PASSWORD, "new_password": OTHER_STRONG_PASSWORD},
        headers=laptop.headers(),
    )
    assert ok.status_code == 200
    assert "__Secure-access_token" in set_cookie_headers(ok)
    # This device continues with its renewed cookies; the other device is out.
    assert (await client.get(ME)).status_code == 200
    use(client, phone)
    assert (await client.get(ME)).status_code == 401
    assert (await login(client, email, OTHER_STRONG_PASSWORD)).status_code == 200
    assert "Your password was changed" in [m["Subject"] for m in await emails_for(settings, email)]


# --- Profile ---------------------------------------------------------------------


async def test_update_profile(client: httpx.AsyncClient, session: AsyncSession) -> None:
    email, current = await register_and_login(client)
    response = await client.patch(
        ME,
        json={"full_name": "  Asha   Verma  ", "theme_preference": "dark"},
        headers=current.headers(),
    )
    assert response.status_code == 200
    assert response.json()["full_name"] == "Asha Verma"
    assert response.json()["theme_preference"] == "dark"
    user = await _user(session, email)
    assert user.theme_preference == "dark"
    audited = await session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "user.profile_updated", AuditLog.user_id == user.id)
    )
    assert audited == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"theme_preference": "neon"},
        {"full_name": ""},
        {"email": "new@example.com"},
        {"is_verified": True},
    ],
)
async def test_profile_rejects_invalid_or_protected_fields(
    client: httpx.AsyncClient, payload: dict[str, object]
) -> None:
    _, current = await register_and_login(client)
    response = await client.patch(ME, json=payload, headers=current.headers())
    assert response.status_code == 422


# --- Account deletion ------------------------------------------------------------


async def test_account_deletion(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email, current = await register_and_login(client)
    user_id = (await _user(session, email)).id

    wrong = await client.request(
        "DELETE", ME, json={"password": "not-my-password-1"}, headers=current.headers()
    )
    assert wrong.status_code == 400
    no_csrf = await client.request("DELETE", ME, json={"password": STRONG_PASSWORD})
    assert no_csrf.status_code == 403

    response = await client.request(
        "DELETE", ME, json={"password": STRONG_PASSWORD}, headers=current.headers()
    )
    assert response.status_code == 204
    assert all("Max-Age=0" in h for h in set_cookie_headers(response).values())

    session.expire_all()
    assert await session.get(User, user_id) is None
    tokens = await session.scalar(
        select(func.count()).select_from(RefreshToken).where(RefreshToken.user_id == user_id)
    )
    assert tokens == 0
    entry = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.action == "user.account_deleted", AuditLog.resource_id == user_id
            )
        )
    ).scalar_one()
    assert entry.user_id is None
    use(client, current)
    assert (await client.get(ME)).status_code == 401
    assert (await login(client, email)).status_code == 401
    assert "Your account was deleted" in [m["Subject"] for m in await emails_for(settings, email)]


# --- Secrets never reach the logs ------------------------------------------------


async def test_passwords_and_tokens_are_never_logged(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    app = create_app(settings.model_copy(update={"log_level": "DEBUG", "log_json": True}))
    async with LifespanManager(app), make_client(app) as client:
        email, current = await register_and_login(client)
        await client.post("/api/v1/auth/refresh")
        token = await _reset_token(client, settings, email)
        await client.post(RESET, json={"token": token, "new_password": OTHER_STRONG_PASSWORD})
        await login(client, email, "wrong-password-for-log-test")
    configure_logging("WARNING", json_logs=False)
    logging.getLogger().handlers[0].flush()
    output = capsys.readouterr().err
    assert output  # something was logged
    for secret in (
        STRONG_PASSWORD,
        OTHER_STRONG_PASSWORD,
        "wrong-password-for-log-test",
        token,
        current.refresh_token,
        current.access_token,
        current.csrf,
    ):
        assert secret not in output
    # Every line is structured JSON.
    for line in output.strip().splitlines():
        if line.startswith("{"):
            json.loads(line)
