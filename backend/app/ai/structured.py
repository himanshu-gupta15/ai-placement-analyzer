"""One structured-output LLM call: timeout, error classification and schema validation."""

from __future__ import annotations

import asyncio
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ValidationError

from app.ai.extraction import classify_provider_error


class LLMCallError(Exception):
    """kind: transient | permanent | invalid_output (see classify_provider_error)."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


async def invoke_structured[T: BaseModel](
    model: BaseChatModel,
    prompt: ChatPromptTemplate,
    schema: type[T],
    inputs: dict[str, Any],
    *,
    timeout_s: float,
) -> T:
    chain = prompt | model.with_structured_output(schema, method="function_calling")
    try:
        result = await asyncio.wait_for(chain.ainvoke(inputs), timeout=timeout_s)
    except Exception as exc:
        raise LLMCallError(classify_provider_error(exc), type(exc).__name__) from exc
    if isinstance(result, schema):
        return result
    if isinstance(result, dict):
        try:
            return schema.model_validate(result)
        except ValidationError as exc:
            raise LLMCallError("invalid_output", "ValidationError") from exc
    raise LLMCallError("invalid_output", type(result).__name__)
