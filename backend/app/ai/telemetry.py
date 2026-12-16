"""LLM call telemetry: latency, token usage and outcome, never prompt or output text.

Attached as a LangChain callback to every chat model built by `app.ai.providers`, so
each call site (extraction, narrative, questions, answer evaluation, follow-ups) is
covered without instrumenting them one by one. Events are logged as `llm_call` with
the bound request or job id, and counted in the Prometheus metrics of the process.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from app.core import metrics
from app.core.logging import get_logger

logger = get_logger(__name__)


def token_usage(response: LLMResult) -> tuple[int | None, int | None]:
    """(input, output) tokens from the provider's response, if it reported them."""
    for generations in response.generations:
        for generation in generations:
            if isinstance(generation, ChatGeneration):
                usage = getattr(generation.message, "usage_metadata", None)
                if usage:
                    return int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    usage = (response.llm_output or {}).get("token_usage") or {}
    if usage:
        return usage.get("prompt_tokens"), usage.get("completion_tokens")
    return None, None


def finish_reason(response: LLMResult) -> str | None:
    """Why the model stopped, e.g. STOP, or MAX_TOKENS/length for a cut-off answer."""
    for generations in response.generations:
        for generation in generations:
            if isinstance(generation, ChatGeneration):
                metadata = getattr(generation.message, "response_metadata", None) or {}
                reason = metadata.get("finish_reason")
                if reason:
                    return str(reason)
    return None


class LLMTelemetry(AsyncCallbackHandler):
    """Times each LLM run by run id and reports it once it ends or fails."""

    def __init__(self, model: str) -> None:
        self.model = model
        self._started: dict[uuid.UUID, float] = {}

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[BaseMessage]],
        *,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> None:
        self._started[run_id] = time.perf_counter()

    async def on_llm_start(
        self, serialized: dict[str, Any], prompts: list[str], *, run_id: uuid.UUID, **kwargs: Any
    ) -> None:
        self._started[run_id] = time.perf_counter()

    def _elapsed(self, run_id: uuid.UUID) -> float | None:
        started = self._started.pop(run_id, None)
        return None if started is None else time.perf_counter() - started

    async def on_llm_end(self, response: LLMResult, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        elapsed = self._elapsed(run_id)
        input_tokens, output_tokens = token_usage(response)
        metrics.LLM_CALLS.labels(self.model, "ok").inc()
        if elapsed is not None:
            metrics.LLM_DURATION.labels(self.model).observe(elapsed)
        if input_tokens:
            metrics.LLM_TOKENS.labels(self.model, "input").inc(input_tokens)
        if output_tokens:
            metrics.LLM_TOKENS.labels(self.model, "output").inc(output_tokens)
        logger.info(
            "llm_call",
            model=self.model,
            outcome="ok",
            latency_ms=None if elapsed is None else round(elapsed * 1000, 1),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            finish_reason=finish_reason(response),
        )

    async def on_llm_error(self, error: BaseException, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        elapsed = self._elapsed(run_id)
        metrics.LLM_CALLS.labels(self.model, "error").inc()
        if elapsed is not None:
            metrics.LLM_DURATION.labels(self.model).observe(elapsed)
        # The error type only: provider messages can echo request content.
        logger.warning(
            "llm_call",
            model=self.model,
            outcome="error",
            error_type=type(error).__name__,
            latency_ms=None if elapsed is None else round(elapsed * 1000, 1),
        )
