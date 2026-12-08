"""Request-scoped transactions, readiness reporting and failure handling."""

from __future__ import annotations

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession
from app.core.config import Settings
from app.core.errors import BadRequestError
from app.main import create_app
from app.models import User
from tests.integration.conftest import make_user, unique_email


def _with_test_routes(app: FastAPI) -> FastAPI:
    @app.post("/_test/users/{email}")
    async def create_user(email: str, db: DbSession) -> dict[str, str]:
        db.add(User(email=email, password_hash="x", full_name="Route User"))
        return {"status": "created"}

    @app.post("/_test/users/{email}/then-fail")
    async def create_then_fail(email: str, db: DbSession) -> None:
        db.add(User(email=email, password_hash="x", full_name="Route User"))
        await db.flush()
        raise BadRequestError("Rejected after writing.")

    return app


async def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def _count(session: AsyncSession, email: str) -> int:
    return int(
        await session.scalar(select(func.count()).select_from(User).where(User.email == email)) or 0
    )


async def test_request_transaction_commits_on_success(
    settings: Settings, session: AsyncSession
) -> None:
    app = _with_test_routes(create_app(settings))
    email = unique_email()
    async with LifespanManager(app), await _client(app) as client:
        response = await client.post(f"/_test/users/{email}")
    assert response.status_code == 200
    assert await _count(session, email) == 1


async def test_request_transaction_rolls_back_on_error(
    settings: Settings, session: AsyncSession
) -> None:
    app = _with_test_routes(create_app(settings))
    email = unique_email()
    async with LifespanManager(app), await _client(app) as client:
        response = await client.post(f"/_test/users/{email}/then-fail")
    assert response.status_code == 400
    assert await _count(session, email) == 0


async def test_commit_failure_is_reported_not_swallowed(
    settings: Settings, session: AsyncSession
) -> None:
    """The commit happens before the response is sent, so a constraint
    violation discovered at commit time produces an error, not a false 200."""
    existing = await make_user(session)
    await session.commit()
    app = _with_test_routes(create_app(settings))
    async with LifespanManager(app), await _client(app) as client:
        response = await client.post(f"/_test/users/{existing.email.upper()}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"


async def test_database_outage_returns_503_with_safe_message(settings: Settings) -> None:
    broken = settings.model_copy(
        update={"database_url": "postgresql+asyncpg://apa:hidden-pw@127.0.0.1:1/none"}
    )
    app = _with_test_routes(create_app(broken))
    async with LifespanManager(app), await _client(app) as client:
        response = await client.post(f"/_test/users/{unique_email()}")
    assert response.status_code == 503
    body = response.json()["error"]
    assert body["code"] == "DATABASE_UNAVAILABLE"
    assert "hidden-pw" not in response.text
    assert response.headers["retry-after"] == "5"


# --- Readiness ---------------------------------------------------------------


async def test_ready_reports_components(client: httpx.AsyncClient, settings: Settings) -> None:
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    body = response.json()
    components = body["components"]
    for name in ("database", "schema", "pgvector", "vector_index", "redis"):
        assert components[name]["status"] == "ok", name
    # No worker runs during tests, so the heartbeat is missing => degraded, not down.
    assert components["worker"]["status"] == "missing"
    assert body["status"] == "degraded"
    assert response.headers["cache-control"] == "no-store"


async def test_ready_is_ok_when_worker_heartbeat_present(
    app: FastAPI, client: httpx.AsyncClient, settings: Settings
) -> None:
    await app.state.redis.set(f"{settings.queue_name}:health-check", "j_complete=0", ex=60)
    response = await client.get("/api/v1/health/ready")
    assert response.json()["status"] == "ok"


async def test_ready_degraded_when_redis_down(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"}))
    async with LifespanManager(app), await _client(app) as client:
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["components"]["redis"]["status"] == "error"
    assert body["components"]["database"]["status"] == "ok"


async def test_ready_unavailable_when_database_down(settings: Settings) -> None:
    app = create_app(
        settings.model_copy(update={"database_url": "postgresql+asyncpg://u:p@127.0.0.1:1/x"})
    )
    async with LifespanManager(app), await _client(app) as client:
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["components"]["database"] == {
        "status": "error",
        "detail": "unreachable",
        "required": True,
    }


async def test_ready_unavailable_when_schema_behind(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    app.state.expected_db_revision = "9999"
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["components"]["schema"]["status"] == "outdated"


async def test_ready_reports_missing_vector_index_for_new_dimension(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"embedding_dim": 12}))
    async with LifespanManager(app), await _client(app) as client:
        response = await client.get("/api/v1/health/ready")
    body = response.json()
    assert body["components"]["vector_index"] == {
        "status": "missing",
        "detail": "dim_12",
        "required": False,
    }
    assert response.status_code == 200


@pytest.mark.parametrize("path", ["/api/v1/health/live", "/api/v1/health/ready"])
async def test_health_endpoints_need_no_auth(client: httpx.AsyncClient, path: str) -> None:
    assert (await client.get(path)).status_code in {200, 503}
