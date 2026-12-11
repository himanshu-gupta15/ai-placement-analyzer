"""Optional Prometheus endpoint inside the worker process.

The worker has no HTTP server of its own, so its job and LLM metrics would otherwise
exist only in logs. When WORKER_METRICS_PORT is set (and METRICS_ENABLED is true),
the worker serves `GET /metrics` with the same bearer-token check as the API. The
server runs on the worker's event loop and leaves signal handling to ARQ, so SIGTERM
still drains jobs as configured.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterator

import uvicorn
from redis.asyncio import Redis
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from app.core import metrics
from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class _EmbeddedServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        # ARQ owns SIGTERM/SIGINT for the process; uvicorn must not replace its handlers.
        yield


def build_metrics_app(settings: Settings, redis: Redis) -> Starlette:
    token = settings.metrics_token.get_secret_value() if settings.metrics_token else None

    async def endpoint(request: Request) -> Response:
        if not metrics.bearer_authorized(request.headers.get("authorization"), token):
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        await metrics.refresh_queue_metrics(redis, settings.queue_name)
        body, content_type = metrics.render()
        return Response(content=body, media_type=content_type)

    return Starlette(routes=[Route("/metrics", endpoint, methods=["GET"])])


class WorkerMetricsServer:
    def __init__(self, settings: Settings, redis: Redis) -> None:
        assert settings.worker_metrics_port is not None
        config = uvicorn.Config(
            build_metrics_app(settings, redis),
            host=settings.worker_metrics_host,
            port=settings.worker_metrics_port,
            lifespan="off",
            access_log=False,
            log_level="warning",
            server_header=False,
        )
        self._server = _EmbeddedServer(config)
        self._task: asyncio.Task[None] | None = None
        self.port = settings.worker_metrics_port

    async def start(self) -> None:
        self._task = asyncio.create_task(self._server.serve())
        while not self._server.started:
            if self._task.done():  # e.g. the port is taken: surface the error
                await self._task
                raise RuntimeError("worker metrics server exited during startup")
            await asyncio.sleep(0.01)
        logger.info("worker_metrics_listening", port=self.port)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._server.should_exit = True
        await self._task
        self._task = None


def create_metrics_server(settings: Settings, redis: Redis) -> WorkerMetricsServer | None:
    if not settings.metrics_enabled or settings.worker_metrics_port is None:
        return None
    return WorkerMetricsServer(settings, redis)
