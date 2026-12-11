"""Analysis use cases: create (idempotent, cached), history, compare, rerun, retry, delete.

* **Reuse:** the same inputs under the same configuration (`input_hash`) return the
  existing completed analysis unless `force` is set, and never start a second
  run while one is active (enforced by a partial unique index).
* **Idempotency:** an `Idempotency-Key` returns the analysis it created before, but
  only for the same request (`request_fingerprint`); reusing a key for a different
  request is rejected (409 IDEMPOTENCY_KEY_REUSED).
* All reads and writes are scoped to the authenticated user; another user's
  analysis is simply "not found".
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.config import AnalysisConfig, compute_input_hash, compute_request_fingerprint
from app.core.config import Settings
from app.core.errors import ConflictError, ErrorCode, NotFoundError
from app.core.rate_limit import RateLimiter, RateLimitPolicy
from app.db.session import run_after_commit
from app.models import Analysis, JobDescription, Recommendation, ResumeVersion, SkillGap, SkillMatch
from app.models.enums import AnalysisStatus, ProcessingStatus
from app.repositories.analyses import (
    ACTIVE,
    AnalysisFilters,
    AnalysisRepository,
    DocumentNames,
)
from app.repositories.jobs import JobRepository
from app.repositories.resumes import ResumeRepository
from app.services.analysis_runner import enqueue_analysis
from app.tasks.queue import TaskQueue


def analysis_policy(per_hour: int) -> RateLimitPolicy:
    return RateLimitPolicy("analyses_user", limit=per_hour, window_s=60 * 60)


@dataclass(slots=True)
class CreatedAnalysis:
    analysis: Analysis
    created: bool  # False: an existing analysis was returned (reuse or idempotent replay)


@dataclass(slots=True)
class AnalysisDetail:
    analysis: Analysis
    matches: list[SkillMatch]
    gaps: list[SkillGap]
    recommendations: list[Recommendation]
    resume_title: str | None
    resume_version_number: int | None
    job_title: str | None
    company_name: str | None


@dataclass(slots=True)
class AnalysisListEntry:
    analysis: Analysis
    documents: DocumentNames


def _not_found() -> NotFoundError:
    return NotFoundError("Analysis not found.")


class AnalysisService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        limiter: RateLimiter,
        queue: TaskQueue,
    ) -> None:
        self._session = session
        self._settings = settings
        self._limiter = limiter
        self._queue = queue
        self._repo = AnalysisRepository(session)

    # ------------------------------------------------------------------ create

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        resume_version_id: uuid.UUID,
        job_description_id: uuid.UUID,
        force: bool,
        idempotency_key: str | None,
    ) -> CreatedAnalysis:
        config = AnalysisConfig.from_settings(self._settings)
        fingerprint = compute_request_fingerprint(
            {
                "resume_version_id": str(resume_version_id),
                "job_description_id": str(job_description_id),
                "force": force,
            },
            config.config_hash,
        )
        if idempotency_key:
            previous = await self._repo.find_by_idempotency_key(user_id, idempotency_key)
            if previous is not None:
                if previous.request_fingerprint != fingerprint:
                    raise ConflictError(
                        "This Idempotency-Key was already used for a different request.",
                        code=ErrorCode.IDEMPOTENCY_KEY_REUSED,
                    )
                return CreatedAnalysis(previous, created=False)

        await self._limiter.enforce(
            analysis_policy(self._settings.analysis_requests_per_hour), str(user_id)
        )
        version, job = await self._inputs(user_id, resume_version_id, job_description_id)
        assert version.normalized_text_sha256 is not None
        input_hash = compute_input_hash(
            resume_version_id=version.id,
            resume_text_sha256=version.normalized_text_sha256,
            job_description_id=job.id,
            jd_requirements_revision=job.requirements_revision,
            config_hash=config.config_hash,
        )
        active = await self._repo.find_by_input(user_id, input_hash, ACTIVE)
        if active is not None:
            return CreatedAnalysis(active, created=False)
        if not force:
            done = await self._repo.find_by_input(user_id, input_hash, (AnalysisStatus.COMPLETED,))
            if done is not None:
                return CreatedAnalysis(done, created=False)

        analysis = Analysis(
            user_id=user_id,
            resume_version_id=version.id,
            job_description_id=job.id,
            status=AnalysisStatus.PENDING,
            progress_step="queued",
            resume_text_sha256=version.normalized_text_sha256,
            jd_requirements_revision=job.requirements_revision,
            config_hash=config.config_hash,
            input_hash=input_hash,
            analysis_config=config.model_dump(mode="json"),
            llm_provider=config.llm_provider,
            llm_model=config.llm_model,
            embedding_provider=config.embedding_provider,
            embedding_model=config.embedding_model,
            embedding_dim=config.embedding_dim,
            prompt_version=config.prompt_version,
            scoring_version=config.scoring_version,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint if idempotency_key else None,
        )
        try:
            async with self._session.begin_nested():
                await self._repo.add(analysis)
        except IntegrityError:
            # A concurrent identical request won the race (active input or same key).
            existing = (
                await self._repo.find_by_idempotency_key(user_id, idempotency_key)
                if idempotency_key
                else None
            ) or await self._repo.find_by_input(user_id, input_hash, ACTIVE)
            if existing is None:
                raise
            return CreatedAnalysis(existing, created=False)
        self._enqueue_after_commit(analysis.id)
        return CreatedAnalysis(analysis, created=True)

    async def _inputs(
        self, user_id: uuid.UUID, resume_version_id: uuid.UUID, job_description_id: uuid.UUID
    ) -> tuple[ResumeVersion, JobDescription]:
        version = await ResumeRepository(self._session).get_version_by_id(
            user_id, resume_version_id
        )
        if version is None:
            raise NotFoundError("Resume version not found.")
        job = await JobRepository(self._session).get(user_id, job_description_id)
        if job is None:
            raise NotFoundError("Job description not found.")
        for row, what in ((version, "resume"), (job, "job description")):
            if row.status is not ProcessingStatus.COMPLETED:
                raise ConflictError(
                    f"The {what} has not finished processing yet.",
                    code=ErrorCode.DOCUMENT_NOT_READY,
                )
        if not await JobRepository(self._session).requirements(user_id, job.id):
            raise ConflictError(
                "The job description has no requirements to compare against. Add some first.",
                code=ErrorCode.DOCUMENT_NOT_READY,
            )
        return version, job

    def _enqueue_after_commit(self, analysis_id: uuid.UUID) -> None:
        queue = self._queue

        async def enqueue() -> None:
            await enqueue_analysis(queue, analysis_id)

        run_after_commit(self._session, enqueue)

    # ------------------------------------------------------------------ read

    async def get(self, *, user_id: uuid.UUID, analysis_id: uuid.UUID) -> Analysis:
        analysis = await self._repo.get(user_id, analysis_id)
        if analysis is None:
            raise _not_found()
        return analysis

    async def detail(self, *, user_id: uuid.UUID, analysis_id: uuid.UUID) -> AnalysisDetail:
        analysis = await self.get(user_id=user_id, analysis_id=analysis_id)
        version = await ResumeRepository(self._session).get_version_by_id(
            user_id, analysis.resume_version_id
        )
        resume = (
            await ResumeRepository(self._session).get(user_id, version.resume_id)
            if version
            else None
        )
        job = await JobRepository(self._session).get(user_id, analysis.job_description_id)
        return AnalysisDetail(
            analysis=analysis,
            matches=await self._repo.matches(user_id, analysis.id),
            gaps=await self._repo.gaps(user_id, analysis.id),
            recommendations=await self._repo.recommendations(user_id, analysis.id),
            resume_title=resume.title if resume else None,
            resume_version_number=version.version_number if version else None,
            job_title=job.title if job else None,
            company_name=job.company_name if job else None,
        )

    async def list_page(
        self, *, user_id: uuid.UUID, filters: AnalysisFilters, page: int, page_size: int
    ) -> tuple[list[AnalysisListEntry], int]:
        items, total = await self._repo.list_page(user_id, filters, page=page, page_size=page_size)
        names = await self._repo.document_names(user_id, [a.id for a in items])
        missing = DocumentNames(None, None, None, None)
        return [AnalysisListEntry(a, names.get(a.id, missing)) for a in items], total

    async def compare(
        self, *, user_id: uuid.UUID, analysis_ids: list[uuid.UUID]
    ) -> list[AnalysisDetail]:
        unique = list(dict.fromkeys(analysis_ids))
        found = {a.id for a in await self._repo.get_many(user_id, unique)}
        if len(found) != len(unique):
            raise _not_found()
        details = [await self.detail(user_id=user_id, analysis_id=i) for i in unique]
        if any(d.analysis.status is not AnalysisStatus.COMPLETED for d in details):
            raise ConflictError(
                "Only completed analyses can be compared.", code=ErrorCode.ANALYSIS_IN_PROGRESS
            )
        return details

    # ------------------------------------------------------------------ actions

    async def rerun(self, *, user_id: uuid.UUID, analysis_id: uuid.UUID) -> CreatedAnalysis:
        """A fresh analysis of the same documents (current text, requirements and config)."""
        analysis = await self.get(user_id=user_id, analysis_id=analysis_id)
        return await self.create(
            user_id=user_id,
            resume_version_id=analysis.resume_version_id,
            job_description_id=analysis.job_description_id,
            force=True,
            idempotency_key=None,
        )

    async def retry(self, *, user_id: uuid.UUID, analysis_id: uuid.UUID) -> Analysis:
        """Resume a failed analysis from its last checkpoint."""
        await self.get(user_id=user_id, analysis_id=analysis_id)
        await self._limiter.enforce(
            analysis_policy(self._settings.analysis_requests_per_hour), str(user_id)
        )
        if not await self._repo.reset_for_retry(analysis_id, user_id):
            raise ConflictError(
                "Only failed analyses can be retried.", code=ErrorCode.ANALYSIS_NOT_RETRYABLE
            )
        self._enqueue_after_commit(analysis_id)
        analysis = await self.get(user_id=user_id, analysis_id=analysis_id)
        await self._session.refresh(analysis)
        return analysis

    @staticmethod
    def require_completed(analysis: Analysis) -> None:
        if analysis.status is not AnalysisStatus.COMPLETED:
            raise ConflictError(
                "The analysis has not completed yet.", code=ErrorCode.ANALYSIS_IN_PROGRESS
            )

    async def delete(self, *, user_id: uuid.UUID, analysis_id: uuid.UUID) -> None:
        analysis = await self._repo.get(user_id, analysis_id, for_update=True)
        if analysis is None:
            raise _not_found()
        if analysis.status is AnalysisStatus.PROCESSING:
            raise ConflictError(
                "This analysis is running. Delete it once it has finished.",
                code=ErrorCode.ANALYSIS_IN_PROGRESS,
            )
        await self._repo.delete(analysis)
        await self._repo.delete_checkpoints([str(analysis_id)])
