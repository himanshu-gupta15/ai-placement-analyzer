"""RAG building blocks: chunking, embedding validation/retries, fusion, eval metrics."""

from __future__ import annotations

import asyncio
import math
import uuid
from collections.abc import Sequence
from itertools import pairwise
from typing import Any

import pytest
from langchain_core.embeddings import Embeddings

import app.ai.embeddings as embeddings_module
from app.ai.embeddings import (
    EmbeddingError,
    HashingEmbeddings,
    ValidatedEmbeddings,
    create_embedding_provider,
)
from app.ai.rag.chunking import Chunker, SectionSpan, detect_job_sections
from app.ai.rag.evaluation import score_query, summarize
from app.ai.rag.retrieval import fuse, query_tokens
from app.core.config import ChunkingStrategy, RerankStrategy
from app.documents.types import PageSpan
from app.models.enums import DocumentType, SectionType
from app.repositories.chunks import ChunkHit, term_pattern
from tests.conftest import make_settings
from tests.document_fixtures import job_text

# --------------------------------------------------------------------------- chunking

RESUME = (
    "Experience\n"
    "Backend Intern | Brightpath | 2024\n"
    "- Built a FastAPI service\n"
    "- Wrote PostgreSQL migrations\n"
    "Teaching Assistant | Northfield | 2023\n"
    "- Led lab sessions\n"
    "Skills\n"
    "Python, SQL, Docker\n"
    "Python, SQL, Docker\n"
)


def _sections(text: str) -> list[SectionSpan]:
    skills = text.index("Skills")
    return [
        SectionSpan(0, skills, SectionType.EXPERIENCE, "Experience"),
        SectionSpan(skills, len(text), SectionType.SKILLS, "Skills"),
    ]


def test_section_chunks_keep_offsets_sections_and_pages() -> None:
    pages = [PageSpan(1, 0, 60), PageSpan(2, 60, len(RESUME))]
    result = Chunker(chunk_size=80, chunk_overlap=10).chunk(RESUME, _sections(RESUME), pages)
    assert result.chunks
    for chunk in result.chunks:
        assert RESUME[chunk.char_start : chunk.char_end] == chunk.content
        assert chunk.content == chunk.content.strip()
        assert chunk.section_name in {"Experience", "Skills"}
        assert chunk.page_start is not None and chunk.page_end is not None
        assert chunk.page_start <= chunk.page_end
        assert len(chunk.content) <= 80
    assert [c.index for c in result.chunks] == list(range(len(result.chunks)))
    # Experience entries are not split mid-entry: each job is its own chunk.
    experience = [c for c in result.chunks if c.section_type is SectionType.EXPERIENCE]
    assert any(c.content.startswith("Teaching Assistant") for c in experience)
    # The oversize first entry is split; the later piece keeps its job header as
    # embedding context (not as content, so offsets stay exact).
    tail = next(c for c in experience if c.content.startswith("- Wrote PostgreSQL"))
    assert tail.context == "Backend Intern | Brightpath | 2024"
    assert tail.embedding_text.startswith("Experience: Backend Intern | Brightpath | 2024\n- Wrote")
    assert result.chunks[0].page_start == 1 and result.chunks[-1].page_end == 2


def test_duplicate_chunks_are_skipped() -> None:
    text = "Skills\nPython, SQL, Docker\n\nSkills\nPython, SQL, Docker\n"
    sections = [
        SectionSpan(0, 26, SectionType.SKILLS, "Skills"),
        SectionSpan(27, len(text), SectionType.SKILLS, "Skills"),
    ]
    result = Chunker(chunk_size=30, chunk_overlap=0).chunk(text, sections, [])
    contents = [c.content for c in result.chunks]
    assert len(contents) == len(set(contents))
    assert result.duplicates_skipped >= 1


def test_small_entries_are_packed_whole() -> None:
    result = Chunker(chunk_size=200, chunk_overlap=0).chunk(RESUME, _sections(RESUME), [])
    experience = result.chunks[0]
    assert "Backend Intern" in experience.content and "Led lab sessions" in experience.content
    assert experience.context is None


def test_embedding_text_carries_the_section_name() -> None:
    chunk = Chunker(chunk_size=200, chunk_overlap=0).chunk(RESUME, _sections(RESUME), []).chunks[-1]
    assert chunk.embedding_text.startswith("Skills: ")


def test_oversize_text_is_split_within_the_limit() -> None:
    text = " ".join(f"word{i}" for i in range(400))
    result = Chunker(chunk_size=200, chunk_overlap=40).chunk(
        text, [SectionSpan(0, len(text), SectionType.SUMMARY, "Summary")], []
    )
    assert len(result.chunks) > 5
    for chunk in result.chunks:
        assert len(chunk.content) <= 200
        assert text[chunk.char_start : chunk.char_end] == chunk.content


def test_recursive_strategy_ignores_sections() -> None:
    chunker = Chunker(chunk_size=100, chunk_overlap=0, strategy=ChunkingStrategy.RECURSIVE)
    result = chunker.chunk(RESUME, _sections(RESUME), [])
    assert result.chunks
    assert all(c.section_name is None for c in result.chunks)


def test_empty_text_yields_no_chunks() -> None:
    assert Chunker(chunk_size=100, chunk_overlap=0).chunk("  \n ", [], []).chunks == []


def test_job_sections_are_detected() -> None:
    text = job_text()
    names = [s.name for s in detect_job_sections(text)]
    assert names[0] == "Overview"
    assert {"Responsibilities", "Requirements", "Nice to have"} <= set(names)
    spans = detect_job_sections(text)
    assert all(a.char_end == b.char_start for a, b in pairwise(spans))


# --------------------------------------------------------------------------- embeddings


def _validated(inner: Embeddings, dim: int = 8, **kwargs: Any) -> ValidatedEmbeddings:
    return ValidatedEmbeddings(
        inner, provider="test", model="test-model", dimensions=dim, timeout_s=1.0, **kwargs
    )


class _Scripted(Embeddings):
    """Raises the scripted errors first, then returns `vector` for every input."""

    def __init__(self, vector: Sequence[float] | Any, errors: Sequence[BaseException] = ()) -> None:
        self.vector = vector
        self.errors = list(errors)
        self.calls: list[int] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    def embed_query(self, text: str) -> list[float]:
        raise NotImplementedError

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(len(texts))
        if self.errors:
            raise self.errors.pop(0)
        return [list(self.vector) for _ in texts]

    async def aembed_query(self, text: str) -> list[float]:
        return (await self.aembed_documents([text]))[0]


class _RateLimited(Exception):
    status_code = 429


class _BadRequest(Exception):
    status_code = 400


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instant(_: float) -> None:
        return None

    monkeypatch.setattr(embeddings_module.asyncio, "sleep", instant)


async def test_batches_and_validates_vectors() -> None:
    inner = _Scripted([0.5] * 8)
    provider = _validated(inner, batch_size=3)
    vectors = await provider.embed_documents([f"text {i}" for i in range(7)])
    assert len(vectors) == 7 and all(len(v) == 8 for v in vectors)
    assert inner.calls == [3, 3, 1]


@pytest.mark.parametrize(
    ("vector", "dim"),
    [([0.1] * 7, 8), ([0.1] * 9, 8), ([math.nan] * 8, 8), ([0.0] * 8, 8), ("nope", 8)],
)
async def test_bad_vectors_are_rejected(vector: Any, dim: int) -> None:
    with pytest.raises(EmbeddingError) as info:
        await _validated(_Scripted(vector), dim).embed_query("hello")
    assert info.value.kind == "invalid_output"


async def test_empty_input_is_rejected_without_a_call() -> None:
    inner = _Scripted([0.1] * 8)
    with pytest.raises(EmbeddingError) as info:
        await _validated(inner).embed_documents(["ok", "   "])
    assert info.value.kind == "permanent"
    assert inner.calls == []


async def test_rate_limits_are_retried_then_succeed() -> None:
    inner = _Scripted([0.2] * 8, errors=[_RateLimited(), _RateLimited()])
    assert len(await _validated(inner, max_retries=3).embed_query("q")) == 8
    assert len(inner.calls) == 3


async def test_retries_are_bounded() -> None:
    inner = _Scripted([0.2] * 8, errors=[ConnectionError()] * 5)
    with pytest.raises(EmbeddingError) as info:
        await _validated(inner, max_retries=2).embed_query("q")
    assert info.value.kind == "transient"
    assert len(inner.calls) == 3


async def test_permanent_errors_are_not_retried() -> None:
    inner = _Scripted([0.2] * 8, errors=[_BadRequest()])
    with pytest.raises(EmbeddingError) as info:
        await _validated(inner).embed_query("q")
    assert info.value.kind == "permanent"
    assert len(inner.calls) == 1


async def test_timeouts_are_transient() -> None:
    class Slow(_Scripted):
        async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
            self.calls.append(len(texts))
            await asyncio.Event().wait()  # never returns
            raise AssertionError

    inner = Slow([0.1] * 8)
    provider = ValidatedEmbeddings(
        inner, provider="t", model="m", dimensions=8, timeout_s=0.01, max_retries=1
    )
    with pytest.raises(EmbeddingError) as info:
        await provider.embed_query("q")
    assert info.value.kind == "transient"
    assert len(inner.calls) == 2


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hashing_embeddings_are_deterministic_normalized_and_meaningful() -> None:
    model = HashingEmbeddings(256)
    a = model.embed_query("Kubernetes cluster operations")
    assert a == model.embed_query("Kubernetes cluster operations")
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, rel_tol=1e-6)
    related = model.embed_query("Migrated services to Kubernetes clusters")
    unrelated = model.embed_query("Teaching assistant for data structures labs")
    assert _cosine(a, related) > _cosine(a, unrelated)


def test_provider_factory_respects_configured_dimensions() -> None:
    provider = create_embedding_provider(make_settings(embedding_dim=64))
    assert provider.get_dimensions() == 64
    assert provider.get_model_name() == "fake-embedding"
    assert provider.provider_name == "fake"


async def test_fake_provider_end_to_end() -> None:
    provider = create_embedding_provider(make_settings(embedding_dim=32))
    vectors = await provider.embed_documents(["python", "sql"])
    assert [len(v) for v in vectors] == [32, 32]


# --------------------------------------------------------------------------- retrieval helpers


def _hit(content: str, score: float = 1.0, **extra: Any) -> ChunkHit:
    return ChunkHit(
        id=uuid.uuid4(),
        document_type=DocumentType.RESUME,
        resume_version_id=uuid.uuid4(),
        job_description_id=None,
        section_type=SectionType.SKILLS,
        section_name="Skills",
        chunk_index=0,
        content=content,
        char_start=0,
        char_end=len(content),
        page_start=1,
        page_end=1,
        metadata={},
        score=score,
        extra=dict(extra),
    )


def test_rrf_rewards_agreement_between_methods() -> None:
    both = _hit("Kubernetes and Docker")
    vector_only = _hit("container orchestration", 0.9)
    keyword_only = _hit("kubernetes certification")
    ranked = fuse(
        {"vector": [vector_only, both], "keyword": [both, keyword_only]},
        query="kubernetes",
        reranker=RerankStrategy.NONE,
        top_k=10,
    )
    assert ranked[0].source.chunk_id == both.id
    assert ranked[0].methods == ["vector", "keyword"]
    assert ranked[0].similarity == both.score
    keyword = next(r for r in ranked if r.source.chunk_id == keyword_only.id)
    assert keyword.similarity is None and keyword.methods == ["keyword"]


def test_lexical_rerank_and_top_k() -> None:
    first = _hit("unrelated text")
    second = _hit("python and fastapi services")
    ranked = fuse(
        {"vector": [first, second]},
        query="python fastapi",
        reranker=RerankStrategy.LEXICAL,
        top_k=1,
    )
    assert len(ranked) == 1
    assert ranked[0].source.chunk_id == second.id


def test_fuse_of_nothing_is_empty() -> None:
    assert fuse({}, query="x", reranker=RerankStrategy.LEXICAL, top_k=5) == []


def test_matched_terms_are_kept() -> None:
    hit = _hit("C++ and Go", matched_terms=["C++"])
    ranked = fuse({"exact": [hit]}, query="C++", reranker=RerankStrategy.NONE, top_k=5)
    assert ranked[0].matched_terms == ["C++"]


@pytest.mark.parametrize(
    ("term", "text", "matches"),
    [
        ("C++", "Wrote C++ and Python", True),
        ("C", "Wrote C++ and Python", False),
        ("Go", "Automated runbooks in Go.", True),
        ("Go", "Google Cloud", False),
        ("Node.js", "React, Node.js, MongoDB", True),
        ("Java", "JavaScript only", False),
        (".NET", "ASP.NET and .NET Core", True),
    ],
)
def test_exact_term_pattern(term: str, text: str, matches: bool) -> None:
    assert bool(term_pattern(term).search(text)) is matches


def test_query_tokens_drop_stopwords() -> None:
    assert query_tokens("Experience with the Python and C++") == ["experience", "python", "c++"]


# --------------------------------------------------------------------------- eval metrics


def test_eval_metrics() -> None:
    retrieved = ["Python and SQL", "teaching labs", "PostgreSQL migrations"]
    score = score_query("q", retrieved, ["python", "postgresql", "kafka"], k=3)
    assert score.recall == pytest.approx(2 / 3)
    assert score.precision == pytest.approx(2 / 3)
    assert score.reciprocal_rank == 1.0
    miss = score_query("q", ["nothing here"], ["kafka"], k=2)
    assert (miss.recall, miss.precision, miss.reciprocal_rank) == (0.0, 0.0, 0.0)
    wrapped = score_query("q", ["by automating\nrunbooks in Go"], ["automating runbooks"], k=1)
    assert wrapped.recall == 1.0
    summary = summarize([score, miss], k=3)
    assert summary.mrr == pytest.approx(0.5)
    with pytest.raises(ValueError):
        score_query("q", [], [], k=1)
