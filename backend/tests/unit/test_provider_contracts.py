"""Contract tests for the real OpenAI and Gemini integrations, without credentials.

The production factories (`create_extractor`, `create_embedding_provider`) build the
real LangChain/SDK clients; only the base URL points at a local stub server (via the
SDKs' own OPENAI_BASE_URL / GOOGLE_GEMINI_BASE_URL). The tests assert what we send
(auth header, model, output-token cap, structured-output tool, embedding size) and
how our code treats what comes back (valid, invalid, wrong-size, auth failure).

They prove the wiring and our handling of documented response shapes. They do not
prove that a live provider accepts our requests; see docs/DEPLOYMENT.md
("Real AI provider verification") for the manual smoke test with real keys.
"""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import struct
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.ai.embeddings import EmbeddingError, create_embedding_provider
from app.ai.extraction import AIExtractionError
from app.ai.providers import create_extractor
from tests.conftest import make_settings

JOB_TEXT = "Backend Engineer. Requirements: 3+ years of Python. Nice to have: Docker."
VALID_JOB = {
    "title": "Backend Engineer",
    "required_skills": [
        {
            "text": "3+ years of Python",
            "evidence": "3+ years of Python",
            "skill": "Python",
            "min_years": 3,
        }
    ],
    "preferred_skills": [{"text": "Docker", "evidence": "Nice to have: Docker", "skill": "Docker"}],
}
INVALID_JOB = {"required_skills": [{"text": "Python", "evidence": "x", "min_years": 999}]}

Handler = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]


@dataclass
class Stub:
    """A local HTTP server that records requests and answers with scripted handlers."""

    handler: Handler | None = None
    requests: list[tuple[str, dict[str, str], dict[str, Any]]] = field(default_factory=list)
    url: str = ""

    async def endpoint(self, request: Request) -> Response:
        body = json.loads(await request.body() or b"{}")
        path = request.url.path
        self.requests.append((path, dict(request.headers), body))
        assert self.handler is not None
        status, payload = self.handler(path, body)
        # No keep-alive: the SDK clients are never closed in these tests.
        return JSONResponse(payload, status_code=status, headers={"connection": "close"})


@pytest.fixture
async def stub() -> AsyncIterator[Stub]:
    server_stub = Stub()
    app = Starlette(routes=[Route("/{path:path}", server_stub.endpoint, methods=["POST"])])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="off")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn exposes no startup event
        await asyncio.sleep(0.01)
    server_stub.url = f"http://127.0.0.1:{port}"
    try:
        yield server_stub
    finally:
        server.should_exit = True
        await task


# ------------------------------------------------------------------ OpenAI


def _openai_settings(**overrides: Any) -> Any:
    return make_settings(
        llm_provider="openai",
        llm_model="gpt-4o-mini",
        openai_api_key="sk-contract-test",
        llm_max_output_tokens=1024,
        llm_max_retries=1,
        llm_timeout_s=10,
        embedding_provider="openai",
        embedding_model="text-embedding-3-small",
        embedding_dim=256,
        embedding_max_retries=0,
        **overrides,
    )


def _openai_tool_call(body: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    tool = body["tools"][0]["function"]["name"]
    return {
        "id": "chatcmpl-contract",
        "object": "chat.completion",
        "created": 0,
        "model": body["model"],
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": tool, "arguments": json.dumps(args)},
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
    }


def _openai_embeddings(body: dict[str, Any], dim: int) -> dict[str, Any]:
    inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
    data = []
    for i, _ in enumerate(inputs):
        vector = [((i + 1) * (j + 1)) % 7 / 7 + 0.01 for j in range(dim)]
        if body.get("encoding_format") == "base64":
            encoded: Any = base64.b64encode(struct.pack(f"<{dim}f", *vector)).decode()
        else:
            encoded = vector
        data.append({"object": "embedding", "index": i, "embedding": encoded})
    return {
        "object": "list",
        "data": data,
        "model": body["model"],
        "usage": {"prompt_tokens": 1, "total_tokens": 1},
    }


async def test_openai_structured_extraction_request_and_parsing(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", f"{stub.url}/v1")
    stub.handler = lambda path, body: (200, _openai_tool_call(body, VALID_JOB))

    result = await create_extractor(_openai_settings()).extract_job(JOB_TEXT)

    assert result.title == "Backend Engineer"
    assert result.required_skills[0].skill == "Python" and result.required_skills[0].min_years == 3
    path, headers, body = stub.requests[0]
    assert path == "/v1/chat/completions"
    assert headers["authorization"] == "Bearer sk-contract-test"
    assert body["model"] == "gpt-4o-mini"
    assert body["temperature"] == 0
    assert (body.get("max_completion_tokens") or body.get("max_tokens")) == 1024
    assert body["tools"][0]["function"]["name"] == "JobExtraction"
    assert body["tool_choice"]["function"]["name"] == "JobExtraction"
    # The untrusted document is wrapped as data inside the user message.
    user = next(m for m in body["messages"] if m["role"] == "user")
    assert JOB_TEXT in user["content"]


async def test_openai_output_that_breaks_the_schema_is_rejected(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", f"{stub.url}/v1")
    stub.handler = lambda path, body: (200, _openai_tool_call(body, INVALID_JOB))
    with pytest.raises(AIExtractionError) as err:
        await create_extractor(_openai_settings()).extract_job(JOB_TEXT)
    assert err.value.kind == "invalid_output"


async def test_openai_rate_limit_is_retried_then_succeeds(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", f"{stub.url}/v1")
    calls: list[int] = []

    def handler(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        calls.append(1)
        if len(calls) == 1:
            return 429, {"error": {"message": "rate limited", "type": "rate_limit_error"}}
        return 200, _openai_tool_call(body, VALID_JOB)

    stub.handler = handler
    result = await create_extractor(_openai_settings()).extract_job(JOB_TEXT)
    assert result.title == "Backend Engineer" and len(calls) == 2


async def test_openai_auth_failure_is_permanent_and_never_leaks_the_key(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", f"{stub.url}/v1")
    stub.handler = lambda path, body: (
        401,
        {
            "error": {
                "message": "Incorrect API key provided: sk-contract-test",
                "type": "invalid_request_error",
            }
        },
    )
    with pytest.raises(AIExtractionError) as err:
        await create_extractor(_openai_settings()).extract_job(JOB_TEXT)
    assert err.value.kind == "permanent"
    assert "sk-contract-test" not in str(err.value) and "sk-contract-test" not in err.value.detail
    assert len(stub.requests) == 1  # a 401 is not retried


async def test_openai_embeddings_request_the_configured_dimensions(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", f"{stub.url}/v1")
    stub.handler = lambda path, body: (200, _openai_embeddings(body, 256))

    vectors = await create_embedding_provider(_openai_settings()).embed_documents(["a", "b"])

    assert len(vectors) == 2 and all(len(v) == 256 for v in vectors)
    path, headers, body = stub.requests[0]
    assert path == "/v1/embeddings"
    assert headers["authorization"] == "Bearer sk-contract-test"
    assert body["model"] == "text-embedding-3-small" and body["dimensions"] == 256


async def test_openai_embeddings_of_the_wrong_size_are_rejected(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", f"{stub.url}/v1")
    stub.handler = lambda path, body: (200, _openai_embeddings(body, 128))
    with pytest.raises(EmbeddingError) as err:
        await create_embedding_provider(_openai_settings()).embed_query("python")
    assert err.value.kind == "invalid_output"


# ------------------------------------------------------------------ Gemini


def _gemini_settings(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "llm_provider": "gemini",
        "llm_model": "gemini-3.5-flash",
        "google_api_key": "gm-contract-test",
        "llm_max_output_tokens": 1024,
        "llm_max_retries": 0,
        "llm_timeout_s": 10,
        "embedding_provider": "gemini",
        "embedding_model": "gemini-embedding-001",
        "embedding_dim": 256,
        "embedding_max_retries": 0,
    }
    return make_settings(**{**values, **overrides})


def _gemini_function_call(body: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    name = body["tools"][0]["functionDeclarations"][0]["name"]
    return {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [{"functionCall": {"name": name, "args": args}}],
                },
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 50,
            "candidatesTokenCount": 20,
            "totalTokenCount": 70,
        },
        "modelVersion": body.get("_model", "gemini-3.5-flash"),
    }


def _gemini_embeddings(path: str, body: dict[str, Any], dim: int) -> dict[str, Any]:
    requests = body.get("requests") or [body]
    vectors = [
        {"values": [((i + 1) * (j + 1)) % 5 / 5 + 0.01 for j in range(dim)]}
        for i in range(len(requests))
    ]
    return {"embeddings": vectors} if "batchEmbedContents" in path else {"embedding": vectors[0]}


async def test_gemini_structured_extraction_request_and_parsing(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", stub.url)
    stub.handler = lambda path, body: (200, _gemini_function_call(body, VALID_JOB))

    result = await create_extractor(_gemini_settings()).extract_job(JOB_TEXT)

    assert result.title == "Backend Engineer"
    assert result.preferred_skills[0].skill == "Docker"
    path, headers, body = stub.requests[0]
    assert path.endswith("/models/gemini-3.5-flash:generateContent")
    assert headers["x-goog-api-key"] == "gm-contract-test"
    assert body["generationConfig"]["maxOutputTokens"] == 1024
    assert body["generationConfig"]["temperature"] == 0
    assert body["tools"][0]["functionDeclarations"][0]["name"] == "JobExtraction"
    assert JOB_TEXT in json.dumps(body["contents"])


async def test_gemini_output_that_breaks_the_schema_is_rejected(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", stub.url)
    stub.handler = lambda path, body: (200, _gemini_function_call(body, INVALID_JOB))
    with pytest.raises(AIExtractionError) as err:
        await create_extractor(_gemini_settings()).extract_job(JOB_TEXT)
    assert err.value.kind == "invalid_output"


async def test_gemini_auth_failure_is_permanent_and_never_leaks_the_key(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", stub.url)
    stub.handler = lambda path, body: (
        400,
        {
            "error": {
                "code": 400,
                "message": "API key not valid: gm-contract-test",
                "status": "INVALID_ARGUMENT",
            }
        },
    )
    with pytest.raises(AIExtractionError) as err:
        await create_extractor(_gemini_settings()).extract_job(JOB_TEXT)
    assert err.value.kind == "permanent"
    assert "gm-contract-test" not in str(err.value) and "gm-contract-test" not in err.value.detail


async def test_gemini_embeddings_request_the_configured_dimensions(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", stub.url)
    stub.handler = lambda path, body: (200, _gemini_embeddings(path, body, 256))

    vectors = await create_embedding_provider(_gemini_settings()).embed_documents(["a", "b"])

    assert len(vectors) == 2 and all(len(v) == 256 for v in vectors)
    path, headers, body = stub.requests[0]
    assert "gemini-embedding-001" in path
    assert headers["x-goog-api-key"] == "gm-contract-test"
    sizes = {r.get("outputDimensionality") for r in body.get("requests", [body])}
    assert sizes == {256}


async def test_gemini_embeddings_of_the_wrong_size_are_rejected(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", stub.url)
    stub.handler = lambda path, body: (200, _gemini_embeddings(path, body, 768))
    with pytest.raises(EmbeddingError) as err:
        await create_embedding_provider(_gemini_settings()).embed_query("python")
    assert err.value.kind == "invalid_output"


async def test_gemini_models_with_fixed_sampling_get_no_temperature(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Google reroutes the 2.5 names to models that ignore sampling parameters; we leave
    # temperature out instead of having the client warn and drop it on every call.
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", stub.url)
    stub.handler = lambda path, body: (200, _gemini_function_call(body, VALID_JOB))
    settings = _gemini_settings(llm_model="gemini-2.5-flash")

    result = await create_extractor(settings).extract_job(JOB_TEXT)  # -W error: no warning

    assert result.title == "Backend Engineer"
    assert "temperature" not in stub.requests[0][2]["generationConfig"]
