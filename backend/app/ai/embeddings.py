"""Embedding providers behind one interface.

`EmbeddingProvider` is what the indexing and retrieval code depends on:

* ``embed_documents(texts)`` / ``embed_query(text)`` (async),
* ``get_model_name()`` / ``get_dimensions()``.

`ValidatedEmbeddings` adapts any LangChain `Embeddings` (OpenAI, Gemini,
Hugging Face Inference API) and adds what LangChain leaves to the caller:
batching, an overall timeout per call, retries with exponential backoff for
transient failures only, typed errors, and validation of every vector
(dimension, finite values, non-zero) before anything reaches the database.

`HashingEmbeddings` (``EMBEDDING_PROVIDER=fake``) is a deterministic offline
stand-in for tests and development. It hashes words, word pairs and character
n-grams into a signed feature vector, so similar *wording* produces similar
vectors; it has no semantic understanding and is rejected when ENV=production.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from itertools import pairwise
from typing import Literal, Protocol, TypeVar

from langchain_core.embeddings import Embeddings

from app.ai.extraction import classify_provider_error
from app.core.config import EmbeddingProvider as ProviderName
from app.core.config import Settings
from app.core.logging import get_logger
from app.db.vector import EmbeddingDimensionError, validate_embedding

logger = get_logger(__name__)

EmbeddingErrorKind = Literal["transient", "permanent", "invalid_output"]
T = TypeVar("T")

# Inputs longer than this are cut before embedding (models have token limits;
# chunks are far smaller, this only guards free-text queries).
MAX_EMBED_INPUT_CHARS = 8_000
_BACKOFF_BASE_S = 0.5
_BACKOFF_MAX_S = 8.0


class EmbeddingError(Exception):
    """An embedding call failed. `kind` tells the caller whether to retry later."""

    def __init__(self, kind: EmbeddingErrorKind, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail  # an exception class name or a short reason; safe to log


class EmbeddingProvider(Protocol):
    @property
    def provider_name(self) -> str: ...

    def get_model_name(self) -> str: ...

    def get_dimensions(self) -> int: ...

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


def _clean(text: str) -> str:
    text = text.strip()[:MAX_EMBED_INPUT_CHARS]
    if not text:
        raise EmbeddingError("permanent", "empty input")
    return text


class ValidatedEmbeddings:
    """A LangChain `Embeddings` with batching, timeouts, retries and validation."""

    def __init__(
        self,
        inner: Embeddings,
        *,
        provider: str,
        model: str,
        dimensions: int,
        batch_size: int = 64,
        timeout_s: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self._inner = inner
        self._provider = provider
        self._model = model
        self._dimensions = dimensions
        self._batch_size = batch_size
        self._timeout_s = timeout_s
        self._max_retries = max_retries

    @property
    def provider_name(self) -> str:
        return self._provider

    def get_model_name(self) -> str:
        return self._model

    def get_dimensions(self) -> int:
        return self._dimensions

    @property
    def langchain(self) -> Embeddings:
        return self._inner

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        cleaned = [_clean(t) for t in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(cleaned), self._batch_size):
            batch = cleaned[start : start + self._batch_size]
            result = await self._call(partial(self._inner.aembed_documents, batch))
            if not isinstance(result, list) or len(result) != len(batch):
                raise EmbeddingError("invalid_output", "wrong number of vectors")
            vectors.extend(self._validate(v) for v in result)
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        cleaned = _clean(text)
        return self._validate(await self._call(partial(self._inner.aembed_query, cleaned)))

    def _validate(self, vector: object) -> list[float]:
        if not isinstance(vector, (list, tuple)):
            raise EmbeddingError("invalid_output", type(vector).__name__)
        try:
            return validate_embedding(vector, self._dimensions)
        except (EmbeddingDimensionError, TypeError, ValueError) as exc:
            # A wrong dimension means misconfiguration: retrying will not help.
            raise EmbeddingError("invalid_output", str(exc)) from exc

    async def _call(self, make_call: Callable[[], Awaitable[T]]) -> T:
        attempt = 0
        while True:
            attempt += 1
            try:
                return await asyncio.wait_for(make_call(), timeout=self._timeout_s)
            except EmbeddingError:
                raise
            except Exception as exc:
                classified = classify_provider_error(exc)
                kind: EmbeddingErrorKind = (
                    "transient" if classified == "invalid_output" else classified
                )
                if kind != "transient" or attempt > self._max_retries:
                    logger.warning(
                        "embedding_call_failed",
                        provider=self._provider,
                        kind=kind,
                        attempts=attempt,
                        error_type=type(exc).__name__,
                    )
                    raise EmbeddingError(kind, type(exc).__name__) from exc
                delay = min(_BACKOFF_BASE_S * 2 ** (attempt - 1), _BACKOFF_MAX_S)
                await asyncio.sleep(delay)


# --------------------------------------------------------------------------- offline


_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.\-]*[a-z0-9+#]|[a-z0-9]")


def _tokens(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return _TOKEN.findall(folded)


class HashingEmbeddings(Embeddings):
    """Deterministic feature hashing (words, word pairs, character 4-grams)."""

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def _features(self, text: str) -> list[tuple[str, float]]:
        words = _tokens(text)
        features: list[tuple[str, float]] = [(f"w:{w}", 1.0) for w in words]
        features += [(f"b:{a} {b}", 0.7) for a, b in pairwise(words)]
        for word in words:
            padded = f" {word} "
            features += [(f"c:{padded[i : i + 4]}", 0.3) for i in range(max(len(padded) - 3, 1))]
        return features

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for feature, weight in self._features(text):
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign * weight
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:
            vector[0] = 1.0  # text without word characters: a fixed, valid vector
            return vector
        return [v / norm for v in vector]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


# --------------------------------------------------------------------------- factory


def _langchain_embeddings(settings: Settings) -> Embeddings:
    provider = settings.embedding_provider
    if provider is ProviderName.OPENAI:
        from langchain_openai import OpenAIEmbeddings

        assert settings.openai_api_key is not None  # validated at startup
        return OpenAIEmbeddings(
            model=settings.embedding_model,
            dimensions=settings.embedding_dim,
            openai_api_key=settings.openai_api_key,
            request_timeout=settings.embedding_timeout_s,
            max_retries=0,  # retries are ours (ValidatedEmbeddings)
        )
    if provider is ProviderName.GEMINI:
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        assert settings.google_api_key is not None
        return GoogleGenerativeAIEmbeddings(
            model=settings.embedding_model,
            google_api_key=settings.google_api_key,
            output_dimensionality=settings.embedding_dim,
        )
    if provider is ProviderName.HUGGINGFACE:
        from langchain_huggingface import HuggingFaceEndpointEmbeddings

        assert settings.huggingface_api_key is not None
        return HuggingFaceEndpointEmbeddings(
            model=settings.embedding_model,
            task="feature-extraction",
            huggingfacehub_api_token=settings.huggingface_api_key.get_secret_value(),
        )
    return HashingEmbeddings(settings.embedding_dim)


def create_embedding_provider(settings: Settings) -> ValidatedEmbeddings:
    return ValidatedEmbeddings(
        _langchain_embeddings(settings),
        provider=settings.embedding_provider.value,
        model=settings.embedding_model,
        dimensions=settings.embedding_dim,
        batch_size=settings.embedding_batch_size,
        timeout_s=settings.embedding_timeout_s,
        max_retries=settings.embedding_max_retries,
    )
