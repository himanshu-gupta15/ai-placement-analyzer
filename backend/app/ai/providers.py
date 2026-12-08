"""Chat model and extractor factories. The only place provider SDKs are imported."""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from app.ai.extraction import LangChainExtractor, StructuredExtractor
from app.ai.heuristic import HeuristicExtractor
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
            api_key=settings.openai_api_key,
        )
    if settings.llm_provider is LLMProvider.GEMINI:
        from langchain_google_genai import ChatGoogleGenerativeAI

        assert settings.google_api_key is not None
        return ChatGoogleGenerativeAI(
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            google_api_key=settings.google_api_key,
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
