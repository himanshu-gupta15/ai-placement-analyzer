"""Chunk + embed processed documents into pgvector (runs in the ARQ worker).

Runs after processing completes and has its own state (`embedding_status`), so
an embedding outage delays retrieval but never fails a document. One run:

1. **claim** `pending -> processing` (atomic; duplicates and late jobs skip);
2. **chunk** the normalized text (section-aware, see app.ai.rag.chunking);
3. **embed**: vectors this user already has for identical text with the same
   model are re-used (no API call); the rest are embedded in batches;
4. **write** all chunks in one transaction, replacing the previous set, only
   if the claim is still held and the text has not changed meanwhile.

Transient provider/database errors release the row and retry with backoff up
to `PROCESSING_MAX_ATTEMPTS`; a wrong vector size or a rejected request fails
it with a short error code (retry via `POST …/reindex` after fixing config).
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.embeddings import EmbeddingError, EmbeddingProvider
from app.ai.rag.chunking import Chunker, SectionSpan, detect_job_sections
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import DatabaseUnavailableError
from app.core.logging import get_logger
from app.db.session import session_scope
from app.documents.types import PageSpan
from app.models import DocumentChunk, JobDescription, ResumeVersion
from app.models.enums import DocumentType, EmbeddingStatus, SectionType
from app.repositories.chunks import ChunkRepository
from app.repositories.indexing import IndexClaim, IndexingRepository
from app.repositories.resumes import ResumeRepository
from app.services.processing import RETRY_DELAYS_S, RetryLater, retry_delay

logger = get_logger(__name__)

_TRANSIENT_DB = (OperationalError, InterfaceError, PoolTimeoutError, DatabaseUnavailableError)
INDEX_LEASE_SECONDS = 900


class _ClaimLost(Exception):
    pass


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _section_title(section_type: SectionType, heading: str | None) -> str:
    if heading:
        return " ".join(heading.split())[:120]
    return section_type.value.replace("_", " ").title()


def page_spans(pages: list[dict[str, Any]], text_length: int) -> list[PageSpan]:
    spans = [
        PageSpan(p.get("number"), int(p["char_start"]), int(p["char_end"]))
        for p in pages
        if p.get("char_start") is not None and p.get("char_end") is not None
    ]
    return spans or [PageSpan(None, 0, text_length)]


class DocumentIndexer:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        embeddings: EmbeddingProvider,
        settings: Settings,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._embeddings = embeddings
        self._settings = settings
        self._chunker = Chunker(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
            strategy=settings.chunking_strategy,
        )

    async def index(self, document_type: DocumentType, document_id: uuid.UUID) -> str:
        try:
            async with session_scope(self._sessionmaker) as session:
                claim = await IndexingRepository(session, document_type).claim(
                    document_id, now=utcnow(), lease_s=INDEX_LEASE_SECONDS
                )
        except _TRANSIENT_DB as exc:
            raise RetryLater(RETRY_DELAYS_S[0]) from exc
        if claim is None:
            return "skipped"
        log = logger.bind(document_type=document_type.value, attempt=claim.attempt)
        try:
            count = await self._run(document_type, claim)
        except _ClaimLost:
            log.info("indexing_abandoned")
            return "abandoned"
        except EmbeddingError as exc:
            if exc.kind == "transient":
                return await self._transient(document_type, claim, f"embedding_{exc.detail}", exc)
            log.error("indexing_failed", kind=exc.kind, detail=exc.detail)
            await self._fail(document_type, claim, f"embedding_{exc.kind}")
            return "failed"
        except (*_TRANSIENT_DB, TimeoutError, ConnectionError) as exc:
            return await self._transient(document_type, claim, type(exc).__name__, exc)
        except Exception as exc:
            log.exception("indexing_unexpected_error", error_type=type(exc).__name__)
            await self._fail(document_type, claim, "unexpected_error")
            return "failed"
        log.info("indexing_completed", chunks=count)
        return "completed"

    async def _fail(self, document_type: DocumentType, claim: IndexClaim, error: str) -> None:
        try:
            async with session_scope(self._sessionmaker) as session:
                await IndexingRepository(session, document_type).mark_failed(claim, claim.id, error)
        except _TRANSIENT_DB as exc:
            raise RetryLater(RETRY_DELAYS_S[1]) from exc  # lease expiry + recovery finish it

    async def _transient(
        self, document_type: DocumentType, claim: IndexClaim, error: str, exc: Exception
    ) -> str:
        logger.warning(
            "indexing_transient_failure",
            document_type=document_type.value,
            attempt=claim.attempt,
            error_type=type(exc).__name__,
        )
        if claim.attempt >= self._settings.processing_max_attempts:
            await self._fail(document_type, claim, error)
            return "failed"
        try:
            async with session_scope(self._sessionmaker) as session:
                await IndexingRepository(session, document_type).release(
                    claim, now=utcnow(), error=error
                )
        except _TRANSIENT_DB:
            pass  # the lease expires and recovery re-queues it
        raise RetryLater(retry_delay(claim.attempt)) from exc

    async def _load(
        self, document_type: DocumentType, claim: IndexClaim
    ) -> tuple[str, list[PageSpan], list[SectionSpan], dict[str, Any]]:
        async with session_scope(self._sessionmaker) as session:
            row = await IndexingRepository(session, document_type).load_owned(claim)
            if row is None:
                raise _ClaimLost()
            text: str = row.normalized_text or ""
            pages = page_spans(row.pages, len(text))
            if isinstance(row, ResumeVersion):
                sections = [
                    SectionSpan(
                        s.char_start,
                        s.char_end,
                        s.section_type,
                        _section_title(s.section_type, s.heading_raw),
                    )
                    for s in await ResumeRepository(session).sections(row.user_id, row.id)
                    if s.char_start is not None and s.char_end is not None
                ]
                base = {"resume_id": str(row.resume_id), "version_number": row.version_number}
            else:
                sections = detect_job_sections(text)
                base = {"job_title": row.title, "requirements_revision": row.requirements_revision}
        return text, pages, sections, base

    async def _run(self, document_type: DocumentType, claim: IndexClaim) -> int:
        text, pages, sections, base = await self._load(document_type, claim)
        result = self._chunker.chunk(text, sections, pages)
        model = self._embeddings.get_model_name()
        dim = self._embeddings.get_dimensions()
        inputs = [c.embedding_text for c in result.chunks]
        hashes = [_sha256(t) for t in inputs]

        async with session_scope(self._sessionmaker) as session:
            reusable = await ChunkRepository(session).reusable_vectors(
                claim.user_id, model=model, dim=dim, hashes=hashes
            )
        missing = [i for i, h in enumerate(hashes) if h not in reusable]
        fresh = await self._embeddings.embed_documents([inputs[i] for i in missing])
        vectors = dict(reusable)
        for i, vector in zip(missing, fresh, strict=True):
            vectors[hashes[i]] = vector

        is_resume = document_type is DocumentType.RESUME
        rows = [
            DocumentChunk(
                user_id=claim.user_id,
                document_type=document_type,
                resume_version_id=claim.id if is_resume else None,
                job_description_id=None if is_resume else claim.id,
                section_type=chunk.section_type,
                section_name=chunk.section_name[:120] if chunk.section_name else None,
                chunk_index=chunk.index,
                content=chunk.content,
                char_start=chunk.char_start,
                char_end=chunk.char_end,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                token_count=max(1, len(chunk.content) // 4),  # rough estimate
                content_hash=hashes[chunk.index],
                embedding=vectors[hashes[chunk.index]],
                embedding_dim=dim,
                embedding_model=model,
                metadata_={
                    **base,
                    "embedding_provider": self._embeddings.provider_name,
                    "chunking_strategy": self._settings.chunking_strategy.value,
                    **({"context": chunk.context} if chunk.context else {}),
                },
            )
            for chunk in result.chunks
        ]

        async with session_scope(self._sessionmaker) as session:
            row = await IndexingRepository(session, document_type).load_owned(claim)
            if row is None:
                raise _ClaimLost()  # deleted, re-processed or reclaimed meanwhile
            await ChunkRepository(session).replace_for_document(
                claim.user_id, document_type, claim.id, rows
            )
            assert isinstance(row, (ResumeVersion, JobDescription))
            row.embedding_status = EmbeddingStatus.COMPLETED
            row.embedding_model = model
            row.embedding_dim = dim
            row.embedding_text_sha256 = claim.text_sha256
            row.embedded_at = utcnow()
            row.chunk_count = len(rows)
            row.embedding_error = None
            row.extraction_metadata = {
                **(row.extraction_metadata or {}),
                "indexing": {
                    "chunks": len(rows),
                    "duplicates_skipped": result.duplicates_skipped,
                    "vectors_reused": len(hashes) - len(missing),
                    "vectors_embedded": len(missing),
                    "strategy": self._settings.chunking_strategy.value,
                },
            }
        return len(rows)
