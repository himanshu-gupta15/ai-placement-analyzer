"""Metrics, security headers, LLM telemetry and worker job context (no external services)."""

from __future__ import annotations

import uuid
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
from app.core.config import ConfigurationError
from app.main import create_app
from tests.conftest import PRODUCTION_OVERRIDES, make_settings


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


async def test_worker_binds_job_id_for_the_duration_of_a_job() -> None:
    # Imported here: the worker module reads settings at import time (see test_worker.py).
    from app.tasks.worker import WorkerSettings, on_job_end, on_job_start

    assert WorkerSettings.on_job_start is on_job_start
    assert WorkerSettings.on_job_end is on_job_end
    await on_job_start({"job_id": "job-9", "job_try": 2})
    assert structlog.contextvars.get_contextvars() == {"job_id": "job-9", "job_try": 2}
    await on_job_end({"job_id": "job-9"})
    assert "job_id" not in structlog.contextvars.get_contextvars()
    assert "job_try" not in structlog.contextvars.get_contextvars()
