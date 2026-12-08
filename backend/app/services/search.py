"""Retrieval use cases: search, per-requirement evidence and re-indexing.

Ownership: every query is scoped to the authenticated user in SQL (see
app.repositories.chunks). IDs in a request only narrow the scope further, so
another user's IDs simply match nothing (no existence oracle).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.rag.retrieval import EvidenceQuery, RetrievalResult, Retriever
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import ConflictError, ErrorCode, NotFoundError
from app.core.rate_limit import REINDEX_PER_USER, RateLimiter, search_policy
from app.db.session import run_after_commit
from app.models import JobDescription, JobRequirement, ResumeVersion
from app.models.enums import DocumentType, EmbeddingStatus, SectionType
from app.repositories.chunks import ChunkScope
from app.repositories.indexing import IndexingRepository
from app.repositories.jobs import JobRepository
from app.repositories.resumes import ResumeRepository
from app.services.dispatch import ProcessingDispatcher


@dataclass(frozen=True, slots=True)
class SearchFilters:
    document_type: DocumentType | None = None
    resume_version_ids: list[uuid.UUID] | None = None
    job_description_ids: list[uuid.UUID] | None = None
    section_types: list[SectionType] | None = None


@dataclass(slots=True)
class JobEvidence:
    job: JobDescription
    resume_version: ResumeVersion
    items: list[tuple[JobRequirement, RetrievalResult]]
    degraded: list[str]


def _not_ready(what: str) -> ConflictError:
    return ConflictError(
        f"The {what} is not indexed for search yet. Try again when indexing completes.",
        code=ErrorCode.DOCUMENT_NOT_READY,
    )


class SearchService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        retriever: Retriever,
        limiter: RateLimiter,
        dispatcher: ProcessingDispatcher,
    ) -> None:
        self._session = session
        self._settings = settings
        self._retriever = retriever
        self._limiter = limiter
        self._dispatcher = dispatcher

    async def search(
        self, *, user_id: uuid.UUID, query: str, filters: SearchFilters, top_k: int | None
    ) -> RetrievalResult:
        await self._limiter.enforce(
            search_policy(self._settings.search_requests_per_hour), str(user_id)
        )
        scope = ChunkScope(
            document_type=filters.document_type,
            resume_version_ids=tuple(filters.resume_version_ids)
            if filters.resume_version_ids is not None
            else None,
            job_description_ids=tuple(filters.job_description_ids)
            if filters.job_description_ids is not None
            else None,
            section_types=tuple(filters.section_types)
            if filters.section_types is not None
            else None,
        )
        return await self._retriever.retrieve(
            self._session, user_id=user_id, query=query, scope=scope, top_k=top_k
        )

    @property
    def embedding_model(self) -> str:
        return self._retriever.embeddings.get_model_name()

    @property
    def embedding_dim(self) -> int:
        return self._retriever.embeddings.get_dimensions()

    def _indexed(self, row: ResumeVersion | JobDescription) -> bool:
        embeddings = self._retriever.embeddings
        return (
            row.embedding_status is EmbeddingStatus.COMPLETED
            and row.embedding_model == embeddings.get_model_name()
            and row.embedding_dim == embeddings.get_dimensions()
        )

    async def job_evidence(
        self,
        *,
        user_id: uuid.UUID,
        job_id: uuid.UUID,
        resume_version_id: uuid.UUID,
        top_k: int | None,
    ) -> JobEvidence:
        """For each JD requirement, the resume chunks that best support it."""
        await self._limiter.enforce(
            search_policy(self._settings.search_requests_per_hour), str(user_id)
        )
        jobs = JobRepository(self._session)
        job = await jobs.get(user_id, job_id)
        if job is None:
            raise NotFoundError("Job description not found.")
        version = await ResumeRepository(self._session).get_version_by_id(
            user_id, resume_version_id
        )
        if version is None:
            raise NotFoundError("Resume version not found.")
        if not self._indexed(version):
            raise _not_ready("resume")
        requirements = await jobs.requirements(user_id, job.id)
        queries = [
            EvidenceQuery(
                key=str(r.id),
                text=r.text,
                terms=(r.normalized_skill,) if r.normalized_skill else (),
            )
            for r in requirements
        ]
        results, degraded = await self._retriever.retrieve_many(
            self._session,
            user_id=user_id,
            queries=queries,
            scope=ChunkScope(document_type=DocumentType.RESUME, resume_version_ids=(version.id,)),
            top_k=top_k or 3,
        )
        return JobEvidence(
            job=job,
            resume_version=version,
            items=[(r, results[str(r.id)]) for r in requirements],
            degraded=degraded,
        )

    async def reindex_resume_version(
        self, *, user_id: uuid.UUID, resume_id: uuid.UUID, version_id: uuid.UUID
    ) -> ResumeVersion:
        """Re-chunk and re-embed a processed version (e.g. after a model change)."""
        await self._limiter.enforce(REINDEX_PER_USER, str(user_id))
        version = await ResumeRepository(self._session).get_version(user_id, resume_id, version_id)
        if version is None:
            raise NotFoundError("Resume version not found.")
        await self._reindex(user_id, DocumentType.RESUME, version.id)
        await self._session.refresh(version)
        return version

    async def reindex_job(self, *, user_id: uuid.UUID, job_id: uuid.UUID) -> JobDescription:
        await self._limiter.enforce(REINDEX_PER_USER, str(user_id))
        job = await JobRepository(self._session).get(user_id, job_id)
        if job is None:
            raise NotFoundError("Job description not found.")
        await self._reindex(user_id, DocumentType.JOB_DESCRIPTION, job.id)
        await self._session.refresh(job)
        return job

    async def _reindex(
        self, user_id: uuid.UUID, document_type: DocumentType, document_id: uuid.UUID
    ) -> None:
        embeddings = self._retriever.embeddings
        queued_at = await IndexingRepository(self._session, document_type).mark_pending(
            document_id,
            now=utcnow(),
            model=embeddings.get_model_name(),
            dim=embeddings.get_dimensions(),
            user_id=user_id,
            force=True,
        )
        if queued_at is None:
            raise ConflictError(
                "This document can't be re-indexed now: it has not finished processing "
                "or is being indexed.",
                code=ErrorCode.DOCUMENT_NOT_READY,
            )
        dispatcher = self._dispatcher

        async def enqueue() -> None:
            await dispatcher.enqueue_indexing(document_type, document_id, queued_at)

        run_after_commit(self._session, enqueue)
