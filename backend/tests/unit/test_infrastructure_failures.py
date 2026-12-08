"""Behaviour when PostgreSQL or Redis cannot be reached (no services required)."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.errors import DatabaseUnavailableError, QueueUnavailableError
from app.core.redis import create_arq_redis
from app.db.session import create_engine
from app.schemas.health import ComponentState, ComponentStatus, OverallStatus
from app.services.health import _overall
from app.tasks.queue import TaskQueue
from tests.conftest import make_settings

# Port 1 on localhost is never a PostgreSQL/Redis server, so connections are refused.
UNREACHABLE_DB = "postgresql+asyncpg://user:pass@127.0.0.1:1/none"
UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"


async def test_unreachable_database_raises_typed_error() -> None:
    engine = create_engine(make_settings(database_url=UNREACHABLE_DB))
    try:
        with pytest.raises(DatabaseUnavailableError) as exc_info:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        assert exc_info.value.status_code == 503
        assert "pass" not in exc_info.value.message
    finally:
        await engine.dispose()


async def test_enqueue_with_redis_down_raises_queue_unavailable() -> None:
    settings = make_settings(redis_url=UNREACHABLE_REDIS)
    redis = create_arq_redis(settings)
    try:
        with pytest.raises(QueueUnavailableError):
            await TaskQueue(redis, settings.queue_name).enqueue("purge_expired_tokens")
    finally:
        await redis.aclose()


def _component(state: ComponentState, required: bool) -> ComponentStatus:
    return ComponentStatus(status=state, required=required)


@pytest.mark.parametrize(
    ("components", "expected"),
    [
        ({"db": _component(ComponentState.OK, True)}, OverallStatus.OK),
        (
            {
                "db": _component(ComponentState.OK, True),
                "redis": _component(ComponentState.ERROR, False),
            },
            OverallStatus.DEGRADED,
        ),
        (
            {
                "db": _component(ComponentState.ERROR, True),
                "redis": _component(ComponentState.OK, False),
            },
            OverallStatus.UNAVAILABLE,
        ),
        (
            {"schema": _component(ComponentState.OUTDATED, True)},
            OverallStatus.UNAVAILABLE,
        ),
    ],
)
def test_overall_status_rules(
    components: dict[str, ComponentStatus], expected: OverallStatus
) -> None:
    assert _overall(components) is expected
