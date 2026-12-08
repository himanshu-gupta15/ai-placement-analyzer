"""Chunk storage and the three retrieval primitives (vector, full-text, exact term).

Ownership is not optional: every method takes `user_id` and every query starts
with ``user_id = :uid``. The caller passes the *authenticated* user's id; it
is never taken from request bodies or LLM output.

Vector search casts and filters exactly like the per-dimension partial HNSW
index (`embedding::vector(<dim>)`, `embedding_dim = <dim>`, plus the model), so
the index is used and vectors from different models are never compared.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.vector import hnsw_index_name
from app.models import DocumentChunk
from app.models.enums import DocumentType, SectionType


@dataclass(frozen=True, slots=True)
class ChunkScope:
    """Which chunks of one user a search may return (all filters are ANDed)."""

    document_type: DocumentType | None = None
    resume_version_ids: tuple[uuid.UUID, ...] | None = None
    job_description_ids: tuple[uuid.UUID, ...] | None = None
    section_types: tuple[SectionType, ...] | None = None


@dataclass(slots=True)
class ChunkHit:
    id: uuid.UUID
    document_type: DocumentType
    resume_version_id: uuid.UUID | None
    job_description_id: uuid.UUID | None
    section_type: SectionType | None
    section_name: str | None
    chunk_index: int
    content: str
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    metadata: dict[str, Any]
    score: float  # similarity (vector), rank (full-text) or 1.0 (exact term)
    extra: dict[str, Any] = field(default_factory=dict)


_COLUMNS = (
    "id, document_type, resume_version_id, job_description_id, section_type, section_name, "
    "chunk_index, content, char_start, char_end, page_start, page_end, metadata"
)


def _hit(row: Any, score: float) -> ChunkHit:
    return ChunkHit(
        id=row.id,
        document_type=DocumentType(row.document_type),
        resume_version_id=row.resume_version_id,
        job_description_id=row.job_description_id,
        section_type=SectionType(row.section_type) if row.section_type else None,
        section_name=row.section_name,
        chunk_index=row.chunk_index,
        content=row.content,
        char_start=row.char_start,
        char_end=row.char_end,
        page_start=row.page_start,
        page_end=row.page_end,
        metadata=dict(row.metadata or {}),
        score=float(score),
    )


def _where(user_id: uuid.UUID, scope: ChunkScope) -> tuple[list[str], dict[str, Any]]:
    clauses = ["user_id = :uid"]
    params: dict[str, Any] = {"uid": user_id}
    if scope.document_type is not None:
        clauses.append("document_type = :doc_type")
        params["doc_type"] = scope.document_type.value
    if scope.resume_version_ids is not None:
        clauses.append("resume_version_id = ANY(:rv_ids)")
        params["rv_ids"] = list(scope.resume_version_ids)
    if scope.job_description_ids is not None:
        clauses.append("job_description_id = ANY(:jd_ids)")
        params["jd_ids"] = list(scope.job_description_ids)
    if scope.section_types is not None:
        clauses.append("section_type = ANY(:sections)")
        params["sections"] = [s.value for s in scope.section_types]
    return clauses, params


_WORDS = re.compile(r"[^\W_][\w+#.\-]*", re.UNICODE)


def term_pattern(term: str) -> re.Pattern[str]:
    """Whole-term, case-insensitive match that also works for C++, .NET, Node.js."""
    return re.compile(rf"(?<![\w+#.]){re.escape(term.strip())}(?![\w+#])", re.IGNORECASE)


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ChunkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------ writes

    async def replace_for_document(
        self,
        user_id: uuid.UUID,
        document_type: DocumentType,
        document_id: uuid.UUID,
        chunks: list[DocumentChunk],
    ) -> None:
        column = (
            DocumentChunk.resume_version_id
            if document_type is DocumentType.RESUME
            else DocumentChunk.job_description_id
        )
        await self._session.execute(
            delete(DocumentChunk).where(DocumentChunk.user_id == user_id, column == document_id)
        )
        self._session.add_all(chunks)
        await self._session.flush()

    async def reusable_vectors(
        self, user_id: uuid.UUID, *, model: str, dim: int, hashes: list[str]
    ) -> dict[str, list[float]]:
        """Vectors this user already has for identical embedded text (same model)."""
        if not hashes:
            return {}
        result = await self._session.execute(
            select(DocumentChunk.content_hash, DocumentChunk.embedding)
            .where(
                DocumentChunk.user_id == user_id,
                DocumentChunk.embedding_model == model,
                DocumentChunk.embedding_dim == dim,
                DocumentChunk.content_hash.in_(hashes),
            )
            .ext(distinct_on(DocumentChunk.content_hash))
        )
        return {h: [float(v) for v in vec] for h, vec in result.all() if h and vec is not None}

    # ------------------------------------------------------------------ search

    async def vector_search(
        self,
        user_id: uuid.UUID,
        vector: list[float],
        *,
        model: str,
        dim: int,
        scope: ChunkScope,
        limit: int,
        min_similarity: float,
    ) -> list[ChunkHit]:
        hnsw_index_name(dim)  # validates dim (it is interpolated into the SQL below)
        clauses, params = _where(user_id, scope)
        clauses += [f"embedding_dim = {dim}", "embedding_model = :model"]
        params.update({"model": model, "q": str(vector), "limit": limit})
        distance = f"embedding::vector({dim}) <=> CAST(:q AS vector({dim}))"
        sql = (
            f"SELECT {_COLUMNS}, 1 - ({distance}) AS similarity FROM document_chunks "  # noqa: S608 (fixed columns, validated int dim; values bound)
            f"WHERE {' AND '.join(clauses)} ORDER BY {distance} LIMIT :limit"
        )
        rows = (await self._session.execute(text(sql), params)).all()
        return [_hit(r, r.similarity) for r in rows if r.similarity >= min_similarity]

    async def keyword_search(
        self, user_id: uuid.UUID, query: str, *, scope: ChunkScope, limit: int
    ) -> list[ChunkHit]:
        """PostgreSQL full-text search (English stemming), ranked by ts_rank_cd.

        Terms are ORed (any term may match) and ranking rewards chunks with more
        of them: for retrieval, a chunk mentioning two of five query words is a
        candidate, not a miss. Words are passed as data to websearch_to_tsquery,
        which never raises on odd input.
        """
        words = [w for w in _WORDS.findall(query[:1000]) if w.casefold() != "or"][:30]
        if not words:
            return []
        clauses, params = _where(user_id, scope)
        clauses.append("content_tsv @@ websearch_to_tsquery('english', :query)")
        params.update({"query": " or ".join(words), "limit": limit})
        sql = (
            f"SELECT {_COLUMNS}, ts_rank_cd(content_tsv, websearch_to_tsquery('english', :query))"  # noqa: S608 (fixed columns, validated int dim; values bound)
            f" AS rank FROM document_chunks WHERE {' AND '.join(clauses)} "
            "ORDER BY rank DESC, chunk_index LIMIT :limit"
        )
        rows = (await self._session.execute(text(sql), params)).all()
        return [_hit(r, r.rank) for r in rows]

    async def exact_term_search(
        self, user_id: uuid.UUID, terms: list[str], *, scope: ChunkScope, limit: int
    ) -> list[ChunkHit]:
        """Chunks containing one of `terms` as a whole term (checked in Python)."""
        terms = [t.strip() for t in dict.fromkeys(terms) if t and t.strip()]
        if not terms:
            return []
        clauses, params = _where(user_id, scope)
        likes = []
        for i, term in enumerate(terms[:20]):
            params[f"t{i}"] = f"%{_like_escape(term)}%"
            likes.append(f"content ILIKE :t{i}")
        clauses.append("(" + " OR ".join(likes) + ")")
        params["limit"] = limit * 4
        sql = (
            f"SELECT {_COLUMNS} FROM document_chunks WHERE {' AND '.join(clauses)} "  # noqa: S608 (fixed columns, validated int dim; values bound)
            "ORDER BY chunk_index LIMIT :limit"
        )
        rows = (await self._session.execute(text(sql), params)).all()
        patterns = {t: term_pattern(t) for t in terms}
        hits = []
        for row in rows:
            found = [t for t, p in patterns.items() if p.search(row.content)]
            if found:
                hit = _hit(row, 1.0)
                hit.extra["matched_terms"] = found
                hits.append(hit)
        return hits[:limit]
