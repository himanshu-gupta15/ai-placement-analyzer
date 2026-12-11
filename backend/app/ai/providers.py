"""Chat model and extractor factories. The only place provider SDKs are imported."""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from app.ai.extraction import LangChainExtractor, StructuredExtractor
from app.ai.heuristic import HeuristicExtractor
from app.ai.interview.evaluation import AnswerEvaluator
from app.ai.interview.generation import QuestionGenerator
from app.ai.telemetry import LLMTelemetry
from app.core.config import LLMProvider, Settings


def create_chat_model(settings: Settings) -> BaseChatModel:
    if settings.llm_provider is LLMProvider.OPENAI:
        from langchain_openai import ChatOpenAI

        assert settings.openai_api_key is not None  # validated at startup
        return ChatOpenAI(
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            max_tokens=settings.llm_max_output_tokens,
            api_key=settings.openai_api_key,
            callbacks=[LLMTelemetry(settings.llm_model)],
        )
    if settings.llm_provider is LLMProvider.GEMINI:
        from langchain_google_genai import ChatGoogleGenerativeAI

        assert settings.google_api_key is not None
        return ChatGoogleGenerativeAI(
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            max_output_tokens=settings.llm_max_output_tokens,
            google_api_key=settings.google_api_key,
            callbacks=[LLMTelemetry(settings.llm_model)],
        )
    raise ValueError("the fake provider has no chat model; use create_extractor")


def create_extractor(settings: Settings) -> StructuredExtractor:
    if settings.llm_provider is LLMProvider.FAKE:
        return HeuristicExtractor()
    return LangChainExtractor(
        create_chat_model(settings),
        provider=settings.llm_provider.value,
        model_name=settings.llm_model,
        # Overall cap per call, above the client's own per-request timeout and retries.
        timeout_s=settings.llm_timeout_s * (settings.llm_max_retries + 1) + 10,
    )


def _llm_or_none(settings: Settings) -> BaseChatModel | None:
    return None if settings.llm_provider is LLMProvider.FAKE else create_chat_model(settings)


def _call_timeout(settings: Settings) -> float:
    return settings.llm_timeout_s * (settings.llm_max_retries + 1) + 10


def create_question_generator(settings: Settings) -> QuestionGenerator:
    """LLM-backed generator; the offline bank fills in (offline provider or LLM failure)."""
    return QuestionGenerator(
        _llm_or_none(settings), model_name=settings.llm_model, timeout_s=_call_timeout(settings)
    )


def create_answer_evaluator(settings: Settings) -> AnswerEvaluator:
    """LLM evaluator; with the offline provider, the heuristic evaluator."""
    return AnswerEvaluator(
        _llm_or_none(settings), model_name=settings.llm_model, timeout_s=_call_timeout(settings)
    )
