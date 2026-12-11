"""Metrics, security headers, LLM telemetry and worker job context (no external services)."""

from __future__ import annotations

import importlib
import sys
import uuid
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import httpx
import pytest
import structlog
from fastapi import FastAPI
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from app.ai.providers import create_chat_model
from app.ai.telemetry import LLMTelemetry, token_usage
from app.core import metrics
from app.core.config import ConfigurationError, get_settings
from app.main import create_app
from tests.conftest import PRODUCTION_OVERRIDES, TEST_ENV, make_settings

WORKER_MODULE = "app.tasks.worker"


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """The worker module, which reads settings when imported.

    Unit tests have no .env (CI): give the import a test environment, and un-import the
    module afterwards so integration tests import it again with their own settings.
    """
    imported_before = WORKER_MODULE in sys.modules
    if not imported_before:
        env = {
            **TEST_ENV,
            "DATABASE_URL": "postgresql+asyncpg://user:pass@127.0.0.1:1/unit",
            "REDIS_URL": "redis://127.0.0.1:1/0",
        }
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()
    yield importlib.import_module(WORKER_MODULE)
    if not imported_before:
        sys.modules.pop(WORKER_MODULE, None)
        get_settings.cache_clear()


def _value(name: str, labels: dict[str, str] | None = None) -> float:
    return metrics.REGISTRY.get_sample_value(name, labels or {}) or 0.0


def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


def _app(**overrides: Any) -> FastAPI:
    app = create_app(make_settings(**overrides))

    @app.get("/api/v1/items/{item_id}")
    async def item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    @app.get("/api/v1/boom")
    async def boom() -> None:
        raise RuntimeError("unexpected")

    return app


# ------------------------------------------------------------------ metrics


async def test_http_metrics_use_route_templates_not_raw_paths() -> None:
    labels = {"method": "GET", "route": "/api/v1/items/{item_id}", "status": "200"}
    before = _value("http_requests_total", labels)
    async with _client(_app()) as client:
        for _ in range(3):
            assert (await client.get(f"/api/v1/items/{uuid.uuid4()}")).status_code == 200
        body = (await client.get("/metrics")).text
    assert _value("http_requests_total", labels) == before + 3
    assert "/api/v1/items/{item_id}" in body
    unmatched = {"method": "GET", "route": "unmatched", "status": "404"}
    before_unmatched = _value("http_requests_total", unmatched)
    async with _client(_app()) as client:
        await client.get(f"/no/such/{uuid.uuid4()}")
    assert _value("http_requests_total", unmatched) == before_unmatched + 1


async def test_unhandled_errors_are_counted() -> None:
    before = _value("unhandled_errors_total")
    async with _client(_app()) as client:
        assert (await client.get("/api/v1/boom")).status_code == 500
    assert _value("unhandled_errors_total") == before + 1


async def test_metrics_require_the_token_when_configured() -> None:
    async with _client(_app(metrics_token="s3cret-token")) as client:
        assert (await client.get("/metrics")).status_code == 401
        wrong = await client.get("/metrics", headers={"Authorization": "Bearer nope"})
        assert wrong.status_code == 401
        ok = await client.get("/metrics", headers={"Authorization": "Bearer s3cret-token"})
        assert ok.status_code == 200
        assert "http_requests_total" in ok.text


async def test_metrics_can_be_disabled() -> None:
    async with _client(_app(metrics_enabled=False)) as client:
        assert (await client.get("/metrics")).status_code == 404


def test_production_requires_a_metrics_token() -> None:
    with pytest.raises(ConfigurationError, match="METRICS_TOKEN"):
        make_settings(**{**PRODUCTION_OVERRIDES, "metrics_token": None})
    assert make_settings(
        **{**PRODUCTION_OVERRIDES, "metrics_token": None, "metrics_enabled": False}
    )


# ------------------------------------------------------------------ security headers


async def test_api_responses_forbid_loading_and_framing() -> None:
    async with _client(_app()) as client:
        response = await client.get(f"/api/v1/items/{uuid.uuid4()}")
        docs = await client.get("/api/docs")
    csp = response.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "strict-transport-security" not in response.headers  # not production
    assert docs.status_code == 200 and "content-security-policy" not in docs.headers


async def test_production_sends_hsts() -> None:
    async with _client(_app(**PRODUCTION_OVERRIDES)) as client:
        response = await client.get(f"/api/v1/items/{uuid.uuid4()}")
    assert response.headers["strict-transport-security"].startswith("max-age=31536000")


# ------------------------------------------------------------------ LLM telemetry


def test_token_usage_reads_usage_metadata_and_legacy_llm_output() -> None:
    message = AIMessage(
        content="x", usage_metadata={"input_tokens": 12, "output_tokens": 5, "total_tokens": 17}
    )
    assert token_usage(LLMResult(generations=[[ChatGeneration(message=message)]])) == (12, 5)
    legacy = LLMResult(
        generations=[[ChatGeneration(message=AIMessage(content="x"))]],
        llm_output={"token_usage": {"prompt_tokens": 3, "completion_tokens": 4}},
    )
    assert token_usage(legacy) == (3, 4)
    assert token_usage(
        LLMResult(generations=[[ChatGeneration(message=AIMessage(content="x"))]])
    ) == (
        None,
        None,
    )


async def test_llm_calls_are_timed_and_token_counted_without_content() -> None:
    model_name = f"telemetry-test-{uuid.uuid4().hex[:6]}"
    reply = AIMessage(
        content="SECRET OUTPUT",
        usage_metadata={"input_tokens": 40, "output_tokens": 9, "total_tokens": 49},
    )
    model = GenericFakeChatModel(messages=iter([reply]), callbacks=[LLMTelemetry(model_name)])
    with structlog.testing.capture_logs() as logs:
        await model.ainvoke("SECRET PROMPT")
    event = next(e for e in logs if e["event"] == "llm_call")
    assert event["outcome"] == "ok" and event["model"] == model_name
    assert event["input_tokens"] == 40 and event["output_tokens"] == 9
    assert event["latency_ms"] is not None and event["latency_ms"] >= 0
    assert "SECRET" not in repr(logs)
    assert _value("llm_calls_total", {"model": model_name, "outcome": "ok"}) == 1
    assert _value("llm_tokens_total", {"model": model_name, "kind": "input"}) == 40
    assert _value("llm_tokens_total", {"model": model_name, "kind": "output"}) == 9


async def test_llm_errors_are_reported_by_type_only() -> None:
    model_name = f"telemetry-err-{uuid.uuid4().hex[:6]}"
    handler = LLMTelemetry(model_name)
    run_id = uuid.uuid4()
    await handler.on_chat_model_start({}, [[]], run_id=run_id)
    with structlog.testing.capture_logs() as logs:
        await handler.on_llm_error(RuntimeError("provider echoed: SECRET PROMPT"), run_id=run_id)
    assert logs[0]["outcome"] == "error" and logs[0]["error_type"] == "RuntimeError"
    assert "SECRET" not in repr(logs)
    assert _value("llm_calls_total", {"model": model_name, "outcome": "error"}) == 1


def test_real_chat_models_carry_telemetry_and_an_output_cap() -> None:
    settings = make_settings(
        llm_provider="openai", openai_api_key="sk-test", llm_max_output_tokens=777
    )
    model = create_chat_model(settings)
    assert getattr(model, "max_tokens", None) == 777
    assert any(isinstance(c, LLMTelemetry) for c in model.callbacks or [])


# ------------------------------------------------------------------ worker job context


async def test_worker_binds_job_id_for_the_duration_of_a_job(worker: ModuleType) -> None:
    assert worker.WorkerSettings.on_job_start is worker.on_job_start
    assert worker.WorkerSettings.on_job_end is worker.on_job_end
    await worker.on_job_start({"job_id": "job-9", "job_try": 2})
    assert structlog.contextvars.get_contextvars() == {"job_id": "job-9", "job_try": 2}
    await worker.on_job_end({"job_id": "job-9"})
    assert "job_id" not in structlog.contextvars.get_contextvars()
    assert "job_try" not in structlog.contextvars.get_contextvars()


# ------------------------------------------------------------------ worker metrics


async def test_instrumented_jobs_record_outcome_and_keep_their_name() -> None:
    import asyncio

    from arq import Retry

    from app.tasks.instrumentation import instrumented

    async def sample_job(ctx: dict[str, Any], mode: str) -> str:
        if mode == "error":
            raise ValueError("boom")
        if mode == "retry":
            raise Retry(defer=1)
        if mode == "cancel":
            raise asyncio.CancelledError
        return "done"

    wrapped = instrumented(sample_job)
    assert wrapped.__name__ == "sample_job" and wrapped.__qualname__ == sample_job.__qualname__
    before = {
        o: _value("worker_jobs_total", {"function": "sample_job", "outcome": o})
        for o in ("ok", "error", "retry", "cancelled")
    }
    runs_before = _value("worker_job_duration_seconds_count", {"function": "sample_job"})

    assert await wrapped({}, "ok") == "done"
    with pytest.raises(ValueError, match="boom"):
        await wrapped({}, "error")
    with pytest.raises(Retry):
        await wrapped({}, "retry")
    with pytest.raises(asyncio.CancelledError):
        await wrapped({}, "cancel")

    for outcome in before:
        labels = {"function": "sample_job", "outcome": outcome}
        assert _value("worker_jobs_total", labels) == before[outcome] + 1
    assert _value("worker_job_duration_seconds_count", {"function": "sample_job"}) == (
        runs_before + 4
    )


def test_every_worker_job_is_instrumented_and_shutdown_drains_jobs(worker: ModuleType) -> None:
    from arq.worker import func

    WorkerSettings, settings = worker.WorkerSettings, worker._settings
    names = {func(f).name for f in WorkerSettings.functions}
    assert names == {
        "purge_expired_tokens",
        "send_email",
        "process_document",
        "index_document",
        "recover_stalled_documents",
        "purge_deleted_files",
        "run_analysis",
        "recover_analyses",
    }
    assert all(hasattr(f, "__wrapped__") for f in WorkerSettings.functions)
    assert all(hasattr(c.coroutine, "__wrapped__") for c in WorkerSettings.cron_jobs)
    assert WorkerSettings.job_completion_wait == settings.worker_shutdown_grace_s > 0


class _FakeRedis:
    def __init__(self, depth: int = 0, alive: bool = True, fail: bool = False) -> None:
        self.depth, self.alive, self.fail = depth, alive, fail

    async def zcard(self, key: str) -> int:
        if self.fail:
            raise ConnectionError("down")
        return self.depth

    async def exists(self, key: str) -> int:
        return int(self.alive)


async def test_queue_metrics_read_depth_and_heartbeat_and_survive_redis_failure() -> None:
    import math

    await metrics.refresh_queue_metrics(_FakeRedis(depth=7, alive=True), "q")  # type: ignore[arg-type]
    assert _value("worker_queue_depth") == 7 and _value("worker_heartbeat_ok") == 1
    await metrics.refresh_queue_metrics(_FakeRedis(alive=False), "q")  # type: ignore[arg-type]
    assert _value("worker_heartbeat_ok") == 0
    await metrics.refresh_queue_metrics(_FakeRedis(fail=True), "q")  # type: ignore[arg-type]
    assert math.isnan(metrics.REGISTRY.get_sample_value("worker_queue_depth") or 0.0)
    assert _value("worker_heartbeat_ok") == 0


def test_bearer_check() -> None:
    assert metrics.bearer_authorized(None, None)
    assert metrics.bearer_authorized("Bearer t0k", "t0k")
    assert not metrics.bearer_authorized("Bearer wrong", "t0k")
    assert not metrics.bearer_authorized(None, "t0k")


def test_worker_metrics_server_is_off_unless_a_port_is_set() -> None:
    from app.tasks.metrics_server import create_metrics_server

    redis = _FakeRedis()
    assert create_metrics_server(make_settings(), redis) is None  # type: ignore[arg-type]
    assert make_settings(worker_metrics_port="").worker_metrics_port is None
    assert (
        create_metrics_server(
            make_settings(worker_metrics_port=9101, metrics_enabled=False),
            redis,  # type: ignore[arg-type]
        )
        is None
    )


async def test_worker_metrics_server_serves_metrics_behind_the_token() -> None:
    import socket

    from app.tasks.metrics_server import create_metrics_server

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    settings = make_settings(
        worker_metrics_port=port, worker_metrics_host="127.0.0.1", metrics_token="worker-scrape"
    )
    server = create_metrics_server(settings, _FakeRedis(depth=3))  # type: ignore[arg-type]
    assert server is not None
    await server.start()
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            denied = await client.get("/metrics")
            assert denied.status_code == 401
            assert denied.headers["www-authenticate"] == "Bearer"
            assert "server" not in denied.headers
            ok = await client.get("/metrics", headers={"Authorization": "Bearer worker-scrape"})
            assert ok.status_code == 200
            assert "worker_queue_depth 3.0" in ok.text
            assert "worker_jobs_total" in ok.text
    finally:
        await server.stop()
    with socket.socket() as sock:  # the port is released on stop
        sock.bind(("127.0.0.1", port))
