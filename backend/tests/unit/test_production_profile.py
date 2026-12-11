"""The production profile as a deployed app sees it: HTTPS origins, CORS, cookies, docs.

These run without external services: they build the real app with production
settings and inspect what it would send to a browser on https://app.example.com.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import Response

from app.api.cookies import set_session_cookies
from app.core.config import ConfigurationError
from app.core.security import IssuedAccessToken
from app.main import create_app
from app.services.auth import IssuedSession
from tests.conftest import PRODUCTION_OVERRIDES, make_settings

ORIGIN = "https://app.example.com"


def _client(**overrides: Any) -> httpx.AsyncClient:
    app = create_app(make_settings(**{**PRODUCTION_OVERRIDES, **overrides}))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="https://api.example.com")


async def test_cors_allows_only_the_production_frontend_origin() -> None:
    async with _client() as client:
        allowed = await client.options(
            "/api/v1/health/live",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-csrf-token",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == ORIGIN
        assert allowed.headers["access-control-allow-credentials"] == "true"
        assert "x-csrf-token" in allowed.headers["access-control-allow-headers"].lower()
        for other in ("http://localhost:3000", "http://app.example.com", "https://evil.example"):
            denied = await client.options(
                "/api/v1/health/live",
                headers={"Origin": other, "Access-Control-Request-Method": "POST"},
            )
            assert "access-control-allow-origin" not in denied.headers, other


async def test_production_hides_docs_and_protects_metrics() -> None:
    async with _client() as client:
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404
        assert (await client.get("/metrics")).status_code == 401
        scraped = await client.get(
            "/metrics", headers={"Authorization": "Bearer scrape-token-for-tests"}
        )
        assert scraped.status_code == 200
        live = await client.get("/api/v1/health/live")
        assert live.status_code == 200
        assert live.headers["strict-transport-security"].startswith("max-age=31536000")
        assert "server" not in live.headers


def test_production_cookies_are_secure_prefixed_and_host_only() -> None:
    settings = make_settings(**PRODUCTION_OVERRIDES)
    now = datetime.now(UTC)
    issued = IssuedSession(
        user=None,  # type: ignore[arg-type]  # not read by the cookie writer
        session_id=uuid.uuid4(),
        access_token=IssuedAccessToken(token="a", expires_at=now + timedelta(minutes=15)),
        refresh_token="r",
        refresh_expires_at=now + timedelta(days=14),
        csrf_token="c",
    )
    response = Response()
    set_session_cookies(response, issued, settings)
    cookies = {
        header.split("=", 1)[0]: header.lower() for header in response.headers.getlist("set-cookie")
    }
    assert set(cookies) == {
        "__Secure-access_token",
        "__Secure-refresh_token",
        "__Secure-csrf_token",
    }
    for name, header in cookies.items():
        assert "; secure" in header, name
        assert "domain=" not in header, name  # host-only: never shared with subdomains
    assert "httponly" in cookies["__Secure-access_token"]
    assert "samesite=strict" in cookies["__Secure-refresh_token"]
    assert "path=/api/v1/auth" in cookies["__Secure-refresh_token"]
    assert "httponly" not in cookies["__Secure-csrf_token"]  # the SPA echoes it in a header


@pytest.mark.parametrize(
    ("override", "problem"),
    [
        ({"llm_provider": "fake"}, "fake AI providers"),
        ({"embedding_provider": "fake"}, "fake AI providers"),
        ({"cors_origins": "*"}, "CORS_ORIGINS"),
        ({"cookie_secure": False}, "COOKIE_SECURE"),
        ({"frontend_url": "http://app.example.com"}, "FRONTEND_URL"),
        ({"smtp_starttls": False}, "SMTP_USE_TLS or SMTP_STARTTLS"),
        ({"metrics_token": ""}, "METRICS_TOKEN"),
        ({"rate_limit_redis_failure_mode": "open"}, "RATE_LIMIT_REDIS_FAILURE_MODE"),
        ({"jwt_secret_key": "change-me-" + "x" * 40}, "JWT_SECRET_KEY"),
        ({"storage_local_root": "./var/storage"}, "STORAGE_LOCAL_ROOT"),
    ],
)
def test_production_refuses_unsafe_settings(override: dict[str, Any], problem: str) -> None:
    with pytest.raises(ConfigurationError, match=problem):
        make_settings(**{**PRODUCTION_OVERRIDES, **override})
