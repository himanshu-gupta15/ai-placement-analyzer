"""Authentication rate limits when Redis is down, and the request body size limit."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from app.core.config import RateLimitFailureMode, Settings
from app.core.rate_limit import LOGIN_PER_IP
from app.core.redis import create_redis
from app.main import create_app
from tests.document_fixtures import PDF_MIME
from tests.integration.auth_helpers import login, new_email, register
from tests.integration.conftest import make_client


@asynccontextmanager
async def _app(
    settings: Settings, *, redis_down: bool = False, **overrides: object
) -> AsyncIterator[FastAPI]:
    application = create_app(settings.model_copy(update=overrides))
    async with LifespanManager(application):
        if redis_down:
            healthy = application.state.redis
            application.state.redis = create_redis(
                settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
            )
            await healthy.aclose()
        try:
            yield application
        finally:
            if redis_down:
                await application.state.redis.aclose()
                application.state.redis = create_redis(settings)


async def test_closed_mode_refuses_logins_with_503_while_redis_is_down(settings: Settings) -> None:
    async with (
        _app(
            settings,
            redis_down=True,
            rate_limit_redis_failure_mode=RateLimitFailureMode.CLOSED,
        ) as app,
        make_client(app) as client,
    ):
        response = await login(client, new_email(), "whatever-password-1")
        assert response.status_code == 503
        assert response.headers["retry-after"] == "30"
        assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert "set-cookie" not in response.headers


async def test_local_mode_keeps_limiting_logins_while_redis_is_down(settings: Settings) -> None:
    async with (
        _app(
            settings, redis_down=True, rate_limit_redis_failure_mode=RateLimitFailureMode.LOCAL
        ) as app,
        make_client(app) as client,
    ):
        statuses = [
            (await login(client, new_email(), "whatever-password-1")).status_code
            for _ in range(LOGIN_PER_IP.limit + 1)
        ]
        assert set(statuses[: LOGIN_PER_IP.limit]) == {401}
        assert statuses[-1] == 429


async def test_local_mode_still_logs_users_in_while_redis_is_down(settings: Settings) -> None:
    email = new_email()
    async with _app(settings) as app, make_client(app) as client:
        assert (await register(client, email)).status_code == 202
    async with (
        _app(
            settings, redis_down=True, rate_limit_redis_failure_mode=RateLimitFailureMode.LOCAL
        ) as app,
        make_client(app) as client,
    ):
        response = await login(client, email)
        assert response.status_code == 200


async def test_oversized_request_bodies_are_cut_off(settings: Settings) -> None:
    async with _app(settings, upload_max_bytes=50_000) as app, make_client(app) as client:
        limit = 50_000 + 256 * 1024
        response = await client.post(
            "/api/v1/resumes",
            files={"file": ("cv.pdf", b"%PDF-1.7\n" + b"0" * limit, PDF_MIME)},
        )
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

        async def chunks() -> AsyncIterator[bytes]:  # no Content-Length: counted while streaming
            yield b'{"email": "a@b.co", "password": "'
            for _ in range(limit // 65_536 + 2):
                yield b"0" * 65_536
            yield b'"}'

        streamed = await client.post(
            "/api/v1/auth/login", content=chunks(), headers={"content-type": "application/json"}
        )
        assert streamed.status_code == 413
        assert streamed.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
        small = await client.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
        assert small.status_code != 413
