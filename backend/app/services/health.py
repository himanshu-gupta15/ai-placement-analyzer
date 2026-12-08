"""Readiness checks for the API's dependencies.

Required components (database, schema revision, pgvector) decide whether the
API is ready at all. Optional ones (Redis, the vector index for the configured
embedding size, the background worker, file storage) only mark it as degraded.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.vector import indexed_dimensions
from app.schemas.health import ComponentState, ComponentStatus, OverallStatus, ReadinessResponse
from app.storage import FileStorage

logger = get_logger(__name__)

CHECK_TIMEOUT_S = 3.0


class HealthService:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        redis: Redis,
        settings: Settings,
        expected_db_revision: str | None,
        storage: FileStorage | None = None,
    ) -> None:
        self._storage = storage
        self._engine = engine
        self._redis = redis
        self._settings = settings
        self._expected_revision = expected_db_revision

    async def readiness(self) -> ReadinessResponse:
        components: dict[str, ComponentStatus] = {}
        components.update(await self._guard("database", self._check_database, required=True))
        components.update(await self._guard("redis", self._check_redis, required=False))
        if components["redis"].status is ComponentState.OK:
            components.update(await self._guard("worker", self._check_worker, required=False))
        else:
            components["worker"] = ComponentStatus(
                status=ComponentState.UNKNOWN, detail="redis_unavailable", required=False
            )
        if self._storage is not None:
            components.update(await self._guard("storage", self._check_storage, required=False))
        return ReadinessResponse(status=_overall(components), components=components)

    async def _check_storage(self) -> dict[str, ComponentStatus]:
        assert self._storage is not None
        await self._storage.check()
        return {
            "storage": ComponentStatus(
                status=ComponentState.OK, detail=self._storage.backend_name, required=False
            )
        }

    async def _guard(
        self,
        name: str,
        check: Callable[[], Awaitable[dict[str, ComponentStatus]]],
        *,
        required: bool,
    ) -> dict[str, ComponentStatus]:
        try:
            return await asyncio.wait_for(check(), timeout=CHECK_TIMEOUT_S)
        except TimeoutError:
            logger.warning("health_check_timeout", component=name)
            return {
                name: ComponentStatus(
                    status=ComponentState.ERROR, detail="timeout", required=required
                )
            }
        except Exception as exc:
            logger.warning("health_check_failed", component=name, error_type=type(exc).__name__)
            return {
                name: ComponentStatus(
                    status=ComponentState.ERROR, detail="unreachable", required=required
                )
            }

    async def _check_database(self) -> dict[str, ComponentStatus]:
        """Connectivity, migration revision, pgvector extension and vector index."""
        result: dict[str, ComponentStatus] = {}
        async with self._engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            result["database"] = ComponentStatus(status=ComponentState.OK, required=True)

            has_version_table = (
                await conn.execute(text("SELECT to_regclass('public.alembic_version')"))
            ).scalar()
            current = None
            if has_version_table:
                current = (
                    await conn.execute(text("SELECT version_num FROM alembic_version"))
                ).scalar()
            if current is None:
                result["schema"] = ComponentStatus(
                    status=ComponentState.MISSING, detail="not_migrated", required=True
                )
            elif self._expected_revision and current != self._expected_revision:
                result["schema"] = ComponentStatus(
                    status=ComponentState.OUTDATED, detail=f"at_{current}", required=True
                )
            else:
                result["schema"] = ComponentStatus(status=ComponentState.OK, required=True)

            vector_version = (
                await conn.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
            ).scalar()
            result["pgvector"] = ComponentStatus(
                status=ComponentState.OK if vector_version else ComponentState.MISSING,
                detail=f"v{vector_version}" if vector_version else "extension_missing",
                required=True,
            )

            dim = self._settings.embedding_dim
            indexed = await indexed_dimensions(conn) if vector_version else set()
            result["vector_index"] = ComponentStatus(
                status=ComponentState.OK if dim in indexed else ComponentState.MISSING,
                detail=f"dim_{dim}",
                required=False,
            )
        return result

    async def _check_redis(self) -> dict[str, ComponentStatus]:
        await self._redis.ping()
        return {"redis": ComponentStatus(status=ComponentState.OK, required=False)}

    async def _check_worker(self) -> dict[str, ComponentStatus]:
        key = f"{self._settings.queue_name}:health-check"
        alive = bool(await self._redis.exists(key))
        return {
            "worker": ComponentStatus(
                status=ComponentState.OK if alive else ComponentState.MISSING,
                detail=None if alive else "no_recent_heartbeat",
                required=False,
            )
        }


def _overall(components: dict[str, ComponentStatus]) -> OverallStatus:
    if any(c.required and c.status is not ComponentState.OK for c in components.values()):
        return OverallStatus.UNAVAILABLE
    if any(c.status is not ComponentState.OK for c in components.values()):
        return OverallStatus.DEGRADED
    return OverallStatus.OK
