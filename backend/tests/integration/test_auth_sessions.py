"""Access tokens, refresh rotation, replay detection, logout, CSRF and isolation."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import AccessTokenService, hash_token
from app.models import AuditLog, RefreshToken, User
from tests.conftest import TEST_JWT_SECRET
from tests.integration.auth_helpers import (
    COOKIE_ACCESS,
    COOKIE_CSRF,
    COOKIE_REFRESH,
    Session,
    register_and_login,
    set_cookie_headers,
    use,
)

ME = "/api/v1/users/me"
REFRESH = "/api/v1/auth/refresh"


async def _user(session: AsyncSession, email: str) -> User:
    return (await session.execute(select(User).where(User.email == email))).scalar_one()


async def _me(client: httpx.AsyncClient) -> httpx.Response:
    return await client.get(ME)


def _with_access_token(client: httpx.AsyncClient, token: str) -> None:
    client.cookies.set(COOKIE_ACCESS, token, domain="test.local", path="/api")


# --- Access tokens --------------------------------------------------------------


async def test_profile_requires_authentication(client: httpx.AsyncClient) -> None:
    response = await _me(client)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_authenticated_profile(client: httpx.AsyncClient) -> None:
    email, _ = await register_and_login(client)
    response = await _me(client)
    assert response.status_code == 200
    assert response.json()["email"] == email
    assert "password_hash" not in response.text


async def test_expired_access_token_asks_client_to_refresh(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email, current = await register_and_login(client)
    user = await _user(session, email)
    claims = AccessTokenService(settings).decode(current.access_token)
    expired = AccessTokenService(settings).issue(
        user_id=user.id,
        session_id=claims.session_id,
        auth_version=user.auth_version,
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    client.cookies.clear()
    _with_access_token(client, expired.token)
    response = await _me(client)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "ACCESS_TOKEN_EXPIRED"


async def test_forged_and_tampered_tokens_rejected(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    email, current = await register_and_login(client)
    user = await _user(session, email)
    claims = AccessTokenService(settings).decode(current.access_token)
    base = {
        "sub": str(user.id),
        "sid": str(claims.session_id),
        "ver": 0,
        "typ": "access",
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(datetime.now(UTC).timestamp()),
        "nbf": int(datetime.now(UTC).timestamp()),
        "exp": int((datetime.now(UTC) + timedelta(minutes=5)).timestamp()),
    }
    forged = [
        jwt.encode(base, "a-different-secret-that-is-long-enough-123", algorithm="HS256"),
        jwt.encode(base, None, algorithm="none"),  # type: ignore[arg-type]
        jwt.encode({**base, "aud": "someone-else"}, TEST_JWT_SECRET, algorithm="HS256"),
        jwt.encode({**base, "typ": "refresh"}, TEST_JWT_SECRET, algorithm="HS256"),
        current.access_token[:-4] + "AAAA",
        "not-a-jwt",
    ]
    for token in forged:
        client.cookies.clear()
        _with_access_token(client, token)
        response = await _me(client)
        assert response.status_code == 401, token
        assert response.json()["error"]["code"] == "INVALID_TOKEN", token


async def test_inactive_user_is_rejected(client: httpx.AsyncClient, session: AsyncSession) -> None:
    email, _ = await register_and_login(client)
    await session.execute(update(User).where(User.email == email).values(is_active=False))
    await session.commit()
    response = await _me(client)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_REVOKED"


# --- Refresh rotation ------------------------------------------------------------


async def test_refresh_rotates_tokens(client: httpx.AsyncClient, session: AsyncSession) -> None:
    _, first = await register_and_login(client)
    response = await client.post(REFRESH)
    assert response.status_code == 200
    cookies = set_cookie_headers(response)
    assert {COOKIE_ACCESS, COOKIE_REFRESH, COOKIE_CSRF} <= set(cookies)
    assert client.cookies.get(COOKIE_REFRESH) != first.refresh_token

    old = (
        await session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == hash_token(first.refresh_token))
        )
    ).scalar_one()
    assert old.revoked_at is not None and old.replaced_by_id is not None
    assert (await _me(client)).status_code == 200


async def _age_rotation(session: AsyncSession, token: str, seconds: int) -> None:
    """Pretend the rotation of `token` happened `seconds` ago."""
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(token))
        .values(revoked_at=datetime.now(UTC) - timedelta(seconds=seconds))
    )
    await session.commit()


async def test_reused_refresh_token_revokes_the_whole_session(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    email, stolen = await register_and_login(client)
    assert (await client.post(REFRESH)).status_code == 200  # legitimate rotation
    legit = Session(cookies=httpx.Cookies(client.cookies))
    await _age_rotation(session, stolen.refresh_token, seconds=60)

    use(client, stolen)  # attacker replays the old refresh token
    replay = await client.post(REFRESH)
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"
    # Cookies are cleared on the replaying client.
    assert all("Max-Age=0" in h for h in set_cookie_headers(replay).values())

    # The revocation persisted although the request failed...
    user = await _user(session, email)
    active = await session.scalar(
        select(func.count())
        .select_from(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    )
    assert active == 0
    # ...so the legitimate holder of the newer tokens is signed out too.
    use(client, legit)
    assert (await client.post(REFRESH)).status_code == 401
    use(client, legit)  # the failed refresh cleared the jar; restore the access cookie
    assert (await _me(client)).json()["error"]["code"] == "SESSION_REVOKED"
    audited = await session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "auth.refresh.reuse_detected", AuditLog.user_id == user.id)
    )
    assert audited == 1


async def test_reuse_within_grace_window_is_a_harmless_race(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, first = await register_and_login(client)
    assert (await client.post(REFRESH)).status_code == 200
    newest = Session(cookies=httpx.Cookies(client.cookies))

    use(client, first)  # e.g. a second tab still holding the previous cookie
    race = await client.post(REFRESH)
    assert race.status_code == 401
    assert race.json()["error"]["code"] == "TOKEN_ROTATED"
    assert not set_cookie_headers(race)  # must not wipe the fresh cookies

    use(client, newest)
    assert (await client.post(REFRESH)).status_code == 200


async def test_concurrent_refreshes_rotate_exactly_once(client: httpx.AsyncClient) -> None:
    await register_and_login(client)
    responses = await asyncio.gather(*(client.post(REFRESH) for _ in range(4)))
    codes = sorted(r.status_code for r in responses)
    assert codes.count(200) == 1
    assert all(
        r.json()["error"]["code"] == "TOKEN_ROTATED" for r in responses if r.status_code == 401
    )


async def test_expired_refresh_token(client: httpx.AsyncClient, session: AsyncSession) -> None:
    _, current = await register_and_login(client)
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(current.refresh_token))
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.commit()
    response = await client.post(REFRESH)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_EXPIRED"
    assert all("Max-Age=0" in h for h in set_cookie_headers(response).values())
    # An expired session also stops authenticating access tokens.
    use(client, current)
    assert (await _me(client)).status_code == 401


async def test_session_lifetime_is_capped(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    _, current = await register_and_login(client)
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(current.refresh_token))
        .values(
            session_started_at=datetime.now(UTC)
            - timedelta(days=settings.session_max_age_days, seconds=1)
        )
    )
    await session.commit()
    response = await client.post(REFRESH)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_EXPIRED"


async def test_refresh_without_or_with_unknown_token(client: httpx.AsyncClient) -> None:
    assert (await client.post(REFRESH)).json()["error"]["code"] == "NOT_AUTHENTICATED"
    client.cookies.set(COOKIE_REFRESH, "x" * 43, domain="test.local", path="/api/v1/auth")
    assert (await client.post(REFRESH)).json()["error"]["code"] == "INVALID_TOKEN"


# --- Logout ----------------------------------------------------------------------


async def test_logout_ends_session_immediately(client: httpx.AsyncClient) -> None:
    _, laptop = await register_and_login(client)
    response = await client.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert all("Max-Age=0" in h for h in set_cookie_headers(response).values())

    # The access JWT has not expired, yet it no longer works.
    use(client, laptop)
    me = await _me(client)
    assert me.status_code == 401
    assert me.json()["error"]["code"] == "SESSION_REVOKED"
    refresh = await client.post(REFRESH)
    assert refresh.json()["error"]["code"] == "SESSION_REVOKED"
    # Logging out again is harmless.
    assert (await client.post("/api/v1/auth/logout")).status_code == 204


async def test_logout_only_affects_its_own_session(client: httpx.AsyncClient) -> None:
    email, laptop = await register_and_login(client)
    client.cookies.clear()
    phone_login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "violet-harbor-lantern-42"}
    )
    assert phone_login.status_code == 200
    phone = Session(cookies=httpx.Cookies(client.cookies))

    use(client, laptop)
    await client.post("/api/v1/auth/logout")
    use(client, phone)
    assert (await _me(client)).status_code == 200


async def test_logout_all_ends_every_session(client: httpx.AsyncClient) -> None:
    email, laptop = await register_and_login(client)
    client.cookies.clear()
    await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "violet-harbor-lantern-42"}
    )
    phone = Session(cookies=httpx.Cookies(client.cookies))

    use(client, laptop)
    response = await client.post("/api/v1/auth/logout-all", headers=laptop.headers())
    assert response.status_code == 204
    for device in (laptop, phone):
        use(client, device)
        assert (await _me(client)).status_code == 401
        assert (await client.post(REFRESH)).status_code == 401


# --- CSRF ------------------------------------------------------------------------


async def test_state_changing_requests_require_csrf_token(client: httpx.AsyncClient) -> None:
    _, current = await register_and_login(client)
    payload = {"full_name": "Asha V"}

    missing = await client.patch(ME, json=payload)
    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "CSRF_FAILED"

    wrong = await client.patch(ME, json=payload, headers={"X-CSRF-Token": "abc.def"})
    assert wrong.status_code == 403

    ok = await client.patch(ME, json=payload, headers=current.headers())
    assert ok.status_code == 200
    assert ok.json()["full_name"] == "Asha V"


async def test_csrf_token_from_another_session_is_rejected(client: httpx.AsyncClient) -> None:
    _, victim = await register_and_login(client)
    _, attacker = await register_and_login(client)
    use(client, victim)
    # Attacker plants their own (validly signed) token as cookie + header.
    client.cookies.set(COOKIE_CSRF, attacker.csrf, domain="test.local", path="/")
    response = await client.patch(
        ME, json={"full_name": "Pwned"}, headers={"X-CSRF-Token": attacker.csrf}
    )
    assert response.status_code == 403


# --- Cross-user isolation --------------------------------------------------------


async def test_users_only_ever_see_themselves(client: httpx.AsyncClient) -> None:
    email_a, alice = await register_and_login(client)
    email_b, bob = await register_and_login(client)
    use(client, alice)
    assert (await _me(client)).json()["email"] == email_a
    use(client, bob)
    assert (await _me(client)).json()["email"] == email_b


async def test_token_cannot_borrow_another_users_session(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    """Even a correctly signed token fails if its session belongs to someone else."""
    email_a, _ = await register_and_login(client)
    _, bob = await register_and_login(client)
    alice = await _user(session, email_a)
    bob_sid = AccessTokenService(settings).decode(bob.access_token).session_id
    crafted = AccessTokenService(settings).issue(
        user_id=alice.id, session_id=bob_sid, auth_version=alice.auth_version
    )
    client.cookies.clear()
    _with_access_token(client, crafted.token)
    response = await _me(client)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_REVOKED"


async def test_token_for_unknown_user_rejected(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    token = AccessTokenService(settings).issue(
        user_id=uuid.uuid4(), session_id=uuid.uuid4(), auth_version=0
    )
    _with_access_token(client, token.token)
    assert (await _me(client)).status_code == 401


async def test_one_users_logout_does_not_affect_another(client: httpx.AsyncClient) -> None:
    _, alice = await register_and_login(client)
    _, bob = await register_and_login(client)
    use(client, alice)
    await client.post("/api/v1/auth/logout-all", headers=alice.headers())
    use(client, bob)
    assert (await _me(client)).status_code == 200
