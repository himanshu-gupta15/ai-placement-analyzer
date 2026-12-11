"""Prometheus metrics for the API process.

One private registry (not the global default) so tests and multiple app instances
stay isolated. Label values are bounded: HTTP metrics use the route *template*
(`/api/v1/analyses/{analysis_id}`), never the raw path, and unknown paths share one
label.

The worker is a separate process with its own copy of these metrics (job counters,
and the LLM metrics of the analyses and extractions it runs). It serves them on an
optional port (WORKER_METRICS_PORT, see app/tasks/metrics_server.py). Queue depth and
the worker heartbeat are read from Redis at scrape time, so the API reports them too
and a backlog is visible even when no worker is running.
"""

from __future__ import annotations

import math
import secrets

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from redis.asyncio import Redis

from app.core.logging import get_logger

logger = get_logger(__name__)

REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "HTTP requests by route template and status code.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration by route template.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    registry=REGISTRY,
)
UNHANDLED_ERRORS = Counter(
    "unhandled_errors_total",
    "Requests that ended in an unexpected server error (500).",
    registry=REGISTRY,
)
LLM_CALLS = Counter(
    "llm_calls_total",
    "LLM calls by model and outcome (ok, error).",
    ["model", "outcome"],
    registry=REGISTRY,
)
LLM_DURATION = Histogram(
    "llm_call_duration_seconds",
    "LLM call latency by model.",
    ["model"],
    buckets=(0.25, 0.5, 1, 2, 4, 8, 15, 30, 60, 120),
    registry=REGISTRY,
)
LLM_TOKENS = Counter(
    "llm_tokens_total",
    "Tokens reported by the provider, by model and kind (input, output).",
    ["model", "kind"],
    registry=REGISTRY,
)

WORKER_JOBS = Counter(
    "worker_jobs_total",
    "Background jobs by function and outcome (ok, error, retry, cancelled).",
    ["function", "outcome"],
    registry=REGISTRY,
)
WORKER_JOB_DURATION = Histogram(
    "worker_job_duration_seconds",
    "Background job run time by function.",
    ["function"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600),
    registry=REGISTRY,
)
QUEUE_DEPTH = Gauge(
    "worker_queue_depth",
    "Jobs waiting in the queue, read from Redis at scrape time (NaN if Redis is unreachable).",
    registry=REGISTRY,
)
WORKER_HEARTBEAT = Gauge(
    "worker_heartbeat_ok",
    "1 if a worker heartbeat is present in Redis at scrape time, else 0.",
    registry=REGISTRY,
)

UNMATCHED_ROUTE = "unmatched"


def bearer_authorized(header: str | None, token: str | None) -> bool:
    """Constant-time check of an `Authorization: Bearer <token>` header (no token: open)."""
    if not token:
        return True
    return secrets.compare_digest((header or "").encode(), f"Bearer {token}".encode())


async def refresh_queue_metrics(redis: Redis, queue_name: str) -> None:
    """Read queue depth and the worker heartbeat from Redis (never raises)."""
    try:
        depth = await redis.zcard(queue_name)
        alive = await redis.exists(f"{queue_name}:health-check")
    except Exception as exc:
        logger.warning("queue_metrics_unavailable", error_type=type(exc).__name__)
        QUEUE_DEPTH.set(math.nan)
        WORKER_HEARTBEAT.set(0)
        return
    QUEUE_DEPTH.set(depth)
    WORKER_HEARTBEAT.set(1 if alive else 0)


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
