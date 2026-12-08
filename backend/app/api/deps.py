"""FastAPI dependency providers.

Shared clients (engine, Redis, ARQ pool) are created once in the app lifespan
and read from `app.state`; per-request objects (DB session, services) are built
here. Routers depend on these providers only, so tests can swap any of them via
`app.dependency_overrides`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import session_scope
from app.services.health import HealthService
from app.tasks.queue import TaskQueue


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One transaction per request: committed if the handler succeeds, else rolled back."""
    async with session_scope(request.app.state.sessionmaker) as session:
        yield session


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def get_task_queue(
    request: Request, settings: Annotated[Settings, Depends(get_app_settings)]
) -> TaskQueue:
    return TaskQueue(request.app.state.arq_redis, settings.queue_name)


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
# scope="function": the transaction is committed (or rolled back) before the
# response is sent, so a failed commit becomes an error response rather than a
# success the client wrongly trusts.
DbSession = Annotated[AsyncSession, Depends(get_db, scope="function")]
RedisDep = Annotated[Redis, Depends(get_redis)]
TaskQueueDep = Annotated[TaskQueue, Depends(get_task_queue)]


def get_health_service(request: Request, settings: SettingsDep, redis: RedisDep) -> HealthService:
    return HealthService(
        engine=request.app.state.engine,
        redis=redis,
        settings=settings,
        expected_db_revision=request.app.state.expected_db_revision,
    )


HealthServiceDep = Annotated[HealthService, Depends(get_health_service)]
