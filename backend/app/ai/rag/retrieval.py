"""Hybrid retrieval over one user's chunks: vector + full-text + exact term.

Pipeline for one query (`Retriever.retrieve`):

1. **embed** the query with the configured provider (same model/dim as the
   stored chunks: vectors of other models are never compared);
2. **search** three ways, each filtered by ``user_id`` (and the scope) in SQL:
   * vector: pgvector cosine distance on the HNSW index, dropping hits below
     `RETRIEVAL_MIN_SIMILARITY`;
   * keyword: PostgreSQL full-text (`websearch_to_tsquery`, English stemming);
   * exact term: whole-term matches of skill names ("C++", "Node.js", "Go");
3. **fuse** the ranked lists with Reciprocal Rank Fusion (k=60), so scores of
   different kinds never need to be put on one scale;
4. **rerank** (optional, `RETRIEVAL_RERANKER=lexical`): mix the fused score with
   query-term coverage;
5. return the **top-k** with source references (document, section, page,
   character offsets) and which method(s) found each chunk.

Keyword and exact hits are labelled as such (`methods`), never passed off as
vector hits. With `RETRIEVAL_HYBRID=false` only vector search runs. If the
embedding provider fails, hybrid retrieval still answers from the lexical
methods and reports `degraded=["vector_unavailable"]`; vector-only retrieval
raises instead.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain_core.callbacks import (
    AsyncCallbackManagerForRetrieverRun,
    CallbackManagerForRetrieverRun,
)
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.embeddings import EmbeddingError, EmbeddingProvider
from app.core.config import RerankStrategy, Settings
from app.core.logging import get_logger
from app.db.session import session_scope
from app.models.enums import DocumentType, SectionType
from app.repositories.chunks import ChunkHit, ChunkRepository, ChunkScope

logger = get_logger(__name__)

RRF_K = 60
MAX_QUERY_CHARS = 1000
MAX_TERMS = 20
_WORD = re.compile(r"[a-z0-9][a-z0-9+#.]*", re.IGNORECASE)
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have i in is it of on or our the to we with you "
    "your will this that".split()
)


@dataclass(frozen=True, slots=True)
class SourceReference:
    chunk_id: uuid.UUID
    document_type: DocumentType
    resume_version_id: uuid.UUID | None
    job_description_id: uuid.UUID | None
    section_type: SectionType | None
    section_name: str | None
    chunk_index: int
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": str(self.chunk_id),
            "document_type": self.document_type.value,
            "resume_version_id": str(self.resume_version_id) if self.resume_version_id else None,
            "job_description_id": (
                str(self.job_description_id) if self.job_description_id else None
            ),
            "section_type": self.section_type.value if self.section_type else None,
            "section_name": self.section_name,
            "chunk_index": self.chunk_index,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "char_start": self.char_start,
            "char_end": self.char_end,
        }


@dataclass(slots=True)
class RetrievedChunk:
    content: str
    source: SourceReference
    score: float  # final ranking score (fused, then reranked); comparable within one result
    similarity: float | None  # cosine similarity, if the vector search found it
    methods: list[str]  # "vector", "keyword", "exact"
    matched_terms: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RetrievalResult:
    query: str
    chunks: list[RetrievedChunk]
    embedding_model: str
    embedding_dim: int
    degraded: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class EvidenceQuery:
    """One thing to find evidence for (e.g. a JD requirement)."""

    key: str
    text: str
    terms: tuple[str, ...] = ()


def query_tokens(text: str) -> list[str]:
    words = [w.casefold().rstrip(".") for w in _WORD.findall(text)]
    return [w for w in dict.fromkeys(words) if w and w not in _STOPWORDS]


def _source(hit: ChunkHit) -> SourceReference:
    return SourceReference(
        chunk_id=hit.id,
        document_type=hit.document_type,
        resume_version_id=hit.resume_version_id,
        job_description_id=hit.job_description_id,
        section_type=hit.section_type,
        section_name=hit.section_name,
        chunk_index=hit.chunk_index,
        page_start=hit.page_start,
        page_end=hit.page_end,
        char_start=hit.char_start,
        char_end=hit.char_end,
    )


def _coverage(tokens: list[str], content: str) -> float:
    if not tokens:
        return 0.0
    words = {w.casefold().rstrip(".") for w in _WORD.findall(content)}
    return sum(1 for t in tokens if t in words) / len(tokens)


def fuse(
    ranked_lists: dict[str, list[ChunkHit]],
    *,
    query: str,
    reranker: RerankStrategy,
    top_k: int,
) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion of several ranked lists, then optional lexical rerank."""
    fused: dict[uuid.UUID, RetrievedChunk] = {}
    rrf: dict[uuid.UUID, float] = {}
    for method, hits in ranked_lists.items():
        for rank, hit in enumerate(hits):
            item = fused.get(hit.id)
            if item is None:
                item = RetrievedChunk(
                    content=hit.content,
                    source=_source(hit),
                    score=0.0,
                    similarity=None,
                    methods=[],
                    metadata=hit.metadata,
                )
                fused[hit.id] = item
                rrf[hit.id] = 0.0
            rrf[hit.id] += 1.0 / (RRF_K + rank + 1)
            item.methods.append(method)
            if method == "vector":
                item.similarity = hit.score
            for term in hit.extra.get("matched_terms", []):
                if term not in item.matched_terms:
                    item.matched_terms.append(term)
    if not fused:
        return []
    best = max(rrf.values())
    tokens = query_tokens(query)
    for chunk_id, item in fused.items():
        normalized = rrf[chunk_id] / best
        if reranker is RerankStrategy.LEXICAL:
            item.score = 0.7 * normalized + 0.3 * _coverage(tokens, item.content)
        else:
            item.score = normalized
        item.score = round(item.score, 6)
    ordered = sorted(
        fused.values(),
        key=lambda c: (-c.score, -(c.similarity or 0.0), str(c.source.chunk_id)),
    )
    return ordered[:top_k]


class Retriever:
    def __init__(self, *, embeddings: EmbeddingProvider, settings: Settings) -> None:
        self._embeddings = embeddings
        self._settings = settings

    @property
    def embeddings(self) -> EmbeddingProvider:
        return self._embeddings

    async def retrieve(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        query: str,
        scope: ChunkScope,
        top_k: int | None = None,
        terms: Sequence[str] | None = None,
        min_similarity: float | None = None,
        query_vector: list[float] | None = None,
    ) -> RetrievalResult:
        query = " ".join(query.split())[:MAX_QUERY_CHARS]
        model = self._embeddings.get_model_name()
        dim = self._embeddings.get_dimensions()
        result = RetrievalResult(query=query, chunks=[], embedding_model=model, embedding_dim=dim)
        if not query:
            return result
        settings = self._settings
        k = top_k or settings.retrieval_top_k
        candidates = max(settings.retrieval_candidate_k, k)
        repo = ChunkRepository(session)
        lists: dict[str, list[ChunkHit]] = {}

        vector = query_vector
        if vector is None:
            try:
                vector = await self._embeddings.embed_query(query)
            except EmbeddingError as exc:
                if not settings.retrieval_hybrid:
                    raise
                logger.warning("retrieval_vector_unavailable", kind=exc.kind, detail=exc.detail)
                result.degraded.append("vector_unavailable")
        if vector is not None:
            lists["vector"] = await repo.vector_search(
                user_id,
                vector,
                model=model,
                dim=dim,
                scope=scope,
                limit=candidates,
                min_similarity=(
                    settings.retrieval_min_similarity if min_similarity is None else min_similarity
                ),
            )

        if settings.retrieval_hybrid:
            lists["keyword"] = await repo.keyword_search(
                user_id, query, scope=scope, limit=candidates
            )
            exact_terms = list(terms) if terms else _default_terms(query)
            if exact_terms:
                lists["exact"] = await repo.exact_term_search(
                    user_id, exact_terms[:MAX_TERMS], scope=scope, limit=candidates
                )

        result.chunks = fuse(lists, query=query, reranker=settings.retrieval_reranker, top_k=k)
        return result

    async def retrieve_many(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        queries: Sequence[EvidenceQuery],
        scope: ChunkScope,
        top_k: int | None = None,
    ) -> tuple[dict[str, RetrievalResult], list[str]]:
        """Evidence for many queries (e.g. every JD requirement) with one embedding call."""
        if not queries:
            return {}, []
        degraded: list[str] = []
        vectors: list[list[float]] | None = None
        try:
            vectors = await self._embeddings.embed_documents([q.text for q in queries])
        except EmbeddingError as exc:
            if not self._settings.retrieval_hybrid:
                raise
            logger.warning("retrieval_vector_unavailable", kind=exc.kind, detail=exc.detail)
            degraded.append("vector_unavailable")
        results: dict[str, RetrievalResult] = {}
        for i, q in enumerate(queries):
            if vectors is None:
                results[q.key] = await self._lexical_only(session, user_id, q, scope, top_k)
            else:
                results[q.key] = await self.retrieve(
                    session,
                    user_id=user_id,
                    query=q.text,
                    scope=scope,
                    top_k=top_k,
                    terms=q.terms or None,
                    query_vector=vectors[i],
                )
        return results, degraded

    async def _lexical_only(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        query: EvidenceQuery,
        scope: ChunkScope,
        top_k: int | None,
    ) -> RetrievalResult:
        settings = self._settings
        k = top_k or settings.retrieval_top_k
        text = " ".join(query.text.split())[:MAX_QUERY_CHARS]
        repo = ChunkRepository(session)
        lists = {
            "keyword": await repo.keyword_search(
                user_id, text, scope=scope, limit=settings.retrieval_candidate_k
            )
        }
        terms = list(query.terms) or _default_terms(text)
        if terms:
            lists["exact"] = await repo.exact_term_search(
                user_id, terms[:MAX_TERMS], scope=scope, limit=settings.retrieval_candidate_k
            )
        return RetrievalResult(
            query=text,
            chunks=fuse(lists, query=text, reranker=settings.retrieval_reranker, top_k=k),
            embedding_model=self._embeddings.get_model_name(),
            embedding_dim=self._embeddings.get_dimensions(),
            degraded=["vector_unavailable"],
        )


def _default_terms(query: str) -> list[str]:
    """A short query ("Kubernetes", "C++", "React Native") is itself an exact term."""
    if len(query) <= 40 and len(query.split()) <= 3:
        return [query]
    return []


class OwnedChunkRetriever(BaseRetriever):
    """LangChain `BaseRetriever` over one user's chunks (async only).

    `user_id` is fixed when the retriever is built from the authenticated user,
    so a chain using it cannot reach another user's data whatever the query is.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    retriever: Retriever
    sessionmaker: async_sessionmaker[AsyncSession]
    user_id: uuid.UUID
    scope: ChunkScope = ChunkScope()
    top_k: int | None = None

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        raise NotImplementedError("OwnedChunkRetriever is async-only; use ainvoke().")

    async def _aget_relevant_documents(
        self, query: str, *, run_manager: AsyncCallbackManagerForRetrieverRun
    ) -> list[Document]:
        async with session_scope(self.sessionmaker) as session:
            result = await self.retriever.retrieve(
                session, user_id=self.user_id, query=query, scope=self.scope, top_k=self.top_k
            )
        return [
            Document(
                page_content=chunk.content,
                metadata={
                    **chunk.source.as_dict(),
                    "score": chunk.score,
                    "similarity": chunk.similarity,
                    "methods": chunk.methods,
                    "matched_terms": chunk.matched_terms,
                },
            )
            for chunk in result.chunks
        ]
