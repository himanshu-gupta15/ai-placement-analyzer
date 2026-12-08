"""Structured extraction with LangChain (`prompt | model.with_structured_output`).

`StructuredExtractor` is the interface the processing pipeline depends on. The
LangChain implementation works with any chat model that supports tool calling
(OpenAI, Gemini, and the scripted fake models used in tests). Provider errors
are classified so the pipeline can decide whether to retry:

* ``transient``   - timeouts, rate limits, 5xx, connection problems: retry later.
* ``invalid_output`` - the model returned nothing parseable: retry (outputs vary).
* ``permanent``   - bad credentials, unknown model, request rejected: do not retry.
"""

from __future__ import annotations

import asyncio
from typing import Literal, Protocol, TypeVar

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ValidationError

from app.ai.prompts.extraction import (
    JOB_EXTRACTION_PROMPT_VERSION,
    JOB_PROMPT,
    RESUME_EXTRACTION_PROMPT_VERSION,
    RESUME_PROMPT,
    wrap_document,
)
from app.ai.schemas.job import JobExtraction
from app.ai.schemas.resume import ResumeExtraction
from app.core.logging import get_logger

logger = get_logger(__name__)

ErrorKind = Literal["transient", "invalid_output", "permanent"]
SchemaT = TypeVar("SchemaT", bound=BaseModel)


class AIExtractionError(Exception):
    def __init__(self, kind: ErrorKind, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail  # safe to log: an exception class name or a short reason


class StructuredExtractor(Protocol):
    provider: str
    model_name: str

    def versions(self) -> dict[str, str]: ...

    async def extract_resume(self, text: str) -> ResumeExtraction: ...

    async def extract_job(self, text: str) -> JobExtraction: ...


_TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}
_TRANSIENT_NAMES = (
    "Timeout",
    "RateLimit",
    "Connection",
    "ServiceUnavailable",
    "InternalServer",
    "ResourceExhausted",
    "DeadlineExceeded",
    "Overloaded",
)


def classify_provider_error(exc: BaseException) -> ErrorKind:
    if isinstance(exc, (OutputParserException, ValidationError)):
        return "invalid_output"
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return "transient"
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(status, int):
        return "transient" if status in _TRANSIENT_STATUS else "permanent"
    if any(part in type(exc).__name__ for part in _TRANSIENT_NAMES):
        return "transient"
    return "permanent"


class LangChainExtractor:
    def __init__(
        self, model: BaseChatModel, *, provider: str, model_name: str, timeout_s: float
    ) -> None:
        self.provider = provider
        self.model_name = model_name
        self._model = model
        self._timeout_s = timeout_s

    def versions(self) -> dict[str, str]:
        return {
            "resume_prompt": RESUME_EXTRACTION_PROMPT_VERSION,
            "job_prompt": JOB_EXTRACTION_PROMPT_VERSION,
        }

    async def _run(self, prompt: ChatPromptTemplate, schema: type[SchemaT], text: str) -> SchemaT:
        chain = prompt | self._model.with_structured_output(schema, method="function_calling")
        try:
            result = await asyncio.wait_for(
                chain.ainvoke({"document": wrap_document(text)}), timeout=self._timeout_s
            )
        except AIExtractionError:
            raise
        except Exception as exc:
            kind = classify_provider_error(exc)
            logger.warning(
                "ai_extraction_failed",
                provider=self.provider,
                kind=kind,
                error_type=type(exc).__name__,
            )
            raise AIExtractionError(kind, type(exc).__name__) from exc
        if result is None:  # the model answered without calling the schema tool
            raise AIExtractionError("invalid_output", "no structured output")
        if isinstance(result, dict):
            try:
                return schema.model_validate(result)
            except ValidationError as exc:
                raise AIExtractionError("invalid_output", "ValidationError") from exc
        if not isinstance(result, schema):
            raise AIExtractionError("invalid_output", type(result).__name__)
        return result

    async def extract_resume(self, text: str) -> ResumeExtraction:
        return await self._run(RESUME_PROMPT, ResumeExtraction, text)

    async def extract_job(self, text: str) -> JobExtraction:
        return await self._run(JOB_PROMPT, JobExtraction, text)
