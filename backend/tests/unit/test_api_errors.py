"""Error envelope, middleware and app wiring, without any external services."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from app.core.errors import ConflictError, ErrorCode
from app.main import create_app
from tests.conftest import make_settings


class _Credentials(BaseModel):
    email: str
    password: str
    age: int


def _app(**settings_overrides: object) -> FastAPI:
    app = create_app(make_settings(**settings_overrides))

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail: db password is hunter2")

    @app.get("/conflict")
    async def conflict() -> None:
        raise ConflictError("Already exists.", details={"field": "title"})

    @app.post("/login")
    async def login(body: _Credentials) -> dict[str, str]:
        return {"ok": "yes"}

    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def test_unhandled_exception_returns_safe_500(client: httpx.AsyncClient) -> None:
    response = await client.get("/boom")
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == ErrorCode.INTERNAL_ERROR
    assert "hunter2" not in response.text
    assert "Traceback" not in response.text
    assert body["error"]["request_id"] == response.headers["x-request-id"]


async def test_app_error_maps_to_status_and_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/conflict")
    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "CONFLICT",
            "message": "Already exists.",
            "details": {"field": "title"},
            "request_id": response.headers["x-request-id"],
        }
    }


async def test_validation_error_lists_fields_without_echoing_input(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/login", json={"email": "a@b.c", "password": "TopSecretPassword!", "age": "old"}
    )
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "VALIDATION_ERROR"
    assert body["details"]["fields"][0]["loc"] == ["body", "age"]
    assert "TopSecretPassword!" not in response.text
    assert "old" not in json_values(body)


def json_values(obj: object) -> list[str]:
    if isinstance(obj, dict):
        return [v for value in obj.values() for v in json_values(value)]
    if isinstance(obj, list):
        return [v for value in obj for v in json_values(value)]
    return [str(obj)]


async def test_malformed_json_is_a_validation_error(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/login", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_unknown_route_uses_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_wrong_method_uses_envelope(client: httpx.AsyncClient) -> None:
    response = await client.delete("/api/v1/health/live")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


async def test_valid_incoming_request_id_is_propagated(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-12345678"})
    assert response.headers["x-request-id"] == "abc-12345678"


@pytest.mark.parametrize("bad_id", ["short", "has spaces in it!!", "x" * 65, "line\\nbreak-1234"])
async def test_unsafe_request_id_is_replaced(client: httpx.AsyncClient, bad_id: str) -> None:
    response = await client.get("/api/v1/health/live", headers={"X-Request-ID": bad_id})
    assert response.headers["x-request-id"] != bad_id
    assert len(response.headers["x-request-id"]) == 32


async def test_security_headers_present(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "referrer-policy" in response.headers


async def test_liveness_needs_no_dependencies(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_cors_allows_only_configured_origin(client: httpx.AsyncClient) -> None:
    allowed = await client.options(
        "/api/v1/health/live",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert allowed.headers.get("access-control-allow-credentials") == "true"
    denied = await client.options(
        "/api/v1/health/live",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in denied.headers


async def test_openapi_docs_disabled_in_production() -> None:
    app = _app(
        env="production",
        llm_provider="openai",
        embedding_provider="openai",
        embedding_model="text-embedding-3-small",
        openai_api_key="sk-test",
        cors_origins="https://app.example.com",
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        assert (await http.get("/api/docs")).status_code == 404
        assert (await http.get("/api/openapi.json")).status_code == 404


async def test_openapi_docs_available_outside_production(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health/ready" in response.json()["paths"]
