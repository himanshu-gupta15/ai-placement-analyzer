"""Prometheus metrics for the API process.

One private registry (not the global default) so tests and multiple app instances
stay isolated. Label values are bounded: HTTP metrics use the route *template*
(`/api/v1/analyses/{analysis_id}`), never the raw path, and unknown paths share one
label. The worker is a separate process: its jobs and LLM calls are observable
through structured logs (`job_id`, `llm_call` events), see docs/ARCHITECTURE.md.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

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

UNMATCHED_ROUTE = "unmatched"


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
