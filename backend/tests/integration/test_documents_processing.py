"""Background processing reliability: crashes, duplicates, outages and recovery."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from arq import Retry
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.extraction import AIExtractionError
from app.ai.heuristic import HeuristicExtractor
from app.ai.schemas.job import JobExtraction
from app.ai.schemas.resume import ResumeExtraction
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.redis import create_arq_redis
from app.documents.ocr import NoOcr
from app.models import DocumentProcessingError, Resume, ResumeSection, ResumeVersion
from app.models.enums import DocumentType, ProcessingStatus
from app.repositories.processing import ProcessingRepository
from app.repositories.resumes import ResumeRepository
from app.services.dispatch import job_id_for
from app.services.processing import DocumentProcessor, RetryLater
from app.storage import FileStorage, StorageUnavailableError
from app.storage.local import LocalFileStorage
from app.tasks.documents import process_document
from tests.integration.document_helpers import (
    RESUMES,
    document_context,
    run_document_jobs,
    upload_resume,
    verified_user,
)

RESUME = DocumentType.RESUME


class FlakyStorage:
    """Real local storage whose reads fail `failures` times (or forever if None)."""

    backend_name = "flaky"

    def __init__(self, inner: FileStorage, failures: int | None) -> None:
        self._inner = inner
        self.failures = failures
        self.reads = 0

    async def get(self, key: str) -> bytes:
        self.reads += 1
        if self.failures is None or self.failures > 0:
            if self.failures is not None:
                self.failures -= 1
            raise StorageUnavailableError()
        return await self._inner.get(key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class ScriptedExtractor(HeuristicExtractor):
    """The offline extractor, preceded by scripted failures or side effects."""

    def __init__(self, *steps: Any) -> None:
        self.steps = list(steps)
        self.calls = 0

    async def _step(self) -> None:
        self.calls += 1
        if self.steps:
            step = self.steps.pop(0)
            if isinstance(step, BaseException):
                raise step
            await step()

    async def extract_resume(self, text: str) -> ResumeExtraction:
        await self._step()
        return await super().extract_resume(text)

    async def extract_job(self, text: str) -> JobExtraction:
        await self._step()
        return await super().extract_job(text)


def _processor(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    storage: Any = None,
    extractor: Any = None,
    **overrides: Any,
) -> DocumentProcessor:
    return DocumentProcessor(
        sessionmaker=sessionmaker,
        storage=storage or LocalFileStorage(settings.storage_local_root),
        extractor=extractor or HeuristicExtractor(),
        ocr=NoOcr(),
        settings=settings.model_copy(update=overrides) if overrides else settings,
    )


async def _uploaded(client: httpx.AsyncClient, db: AsyncSession) -> tuple[uuid.UUID, str]:
    """Upload a resume; returns (version id, the job id its dispatch used)."""
    _, s = await verified_user(client, db)
    response = await upload_resume(client, s)
    assert response.status_code == 202
    version_id = uuid.UUID(response.json()["version"]["id"])
    return version_id, job_id_for(RESUME, version_id, 1)


async def _version(db: AsyncSession, version_id: uuid.UUID) -> ResumeVersion:
    db.expire_all()
    version = await db.get(ResumeVersion, version_id)
    assert version is not None
    return version


async def _errors(db: AsyncSession, version_id: uuid.UUID) -> list[DocumentProcessingError]:
    result = await db.execute(
        select(DocumentProcessingError)
        .where(DocumentProcessingError.resume_version_id == version_id)
        .order_by(DocumentProcessingError.attempt)
    )
    return list(result.scalars())


# --- idempotency ---------------------------------------------------------------------


async def test_duplicate_and_concurrent_jobs_process_a_document_once(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, job_id = await _uploaded(client, session)
    processor = _processor(settings, sessionmaker)
    results = await asyncio.gather(
        processor.process(RESUME, version_id, job_id=job_id),
        processor.process(RESUME, version_id, job_id="duplicate-delivery"),
    )
    assert sorted(results) == ["completed", "skipped"]
    sections = await session.scalar(
        select(func.count())
        .select_from(ResumeSection)
        .where(ResumeSection.resume_version_id == version_id)
    )
    # Late re-deliveries, even of the same job id, do nothing once completed.
    assert await processor.process(RESUME, version_id, job_id=job_id) == "skipped"
    assert await processor.process(RESUME, uuid.uuid4(), job_id="unknown") == "skipped"
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.COMPLETED
    assert version.attempt_count == 1
    assert (
        await session.scalar(
            select(func.count())
            .select_from(ResumeSection)
            .where(ResumeSection.resume_version_id == version_id)
        )
        == sections
    )


# --- worker crashes --------------------------------------------------------------------


async def test_crashed_worker_lease_expires_and_recovery_finishes_the_job(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, _ = await _uploaded(client, session)
    # A worker claims the document, then dies (no further writes).
    async with sessionmaker() as db, db.begin():
        claim = await ProcessingRepository(db, RESUME).claim(
            version_id, job_id="dead-worker", now=utcnow(), lease_s=600
        )
        assert claim is not None
    assert (await _version(session, version_id)).status is ProcessingStatus.PROCESSING

    redis = create_arq_redis(settings)
    try:
        ctx = document_context(settings, sessionmaker, redis)
        recovery = ctx["document_recovery"]
        # While the lease is valid nobody else may take over.
        assert await recovery.run() == {
            "redispatched": 0,
            "failed": 0,
            "index_redispatched": 0,
            "index_failed": 0,
        }
        assert (
            await _processor(settings, sessionmaker).process(RESUME, version_id, job_id="other")
            == "skipped"
        )
        await session.execute(
            update(ResumeVersion)
            .where(ResumeVersion.id == version_id)
            .values(lease_expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()
        assert await recovery.run() == {
            "redispatched": 1,
            "failed": 0,
            "index_redispatched": 0,
            "index_failed": 0,
        }
    finally:
        await redis.aclose()
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.PENDING
    assert version.processing_generation == 2

    await run_document_jobs(settings, sessionmaker)
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.COMPLETED
    assert version.attempt_count == 2  # the crashed attempt counts


async def test_retry_of_the_same_job_reclaims_its_own_lease(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """ARQ re-runs a job whose worker was killed; it may continue its own claim."""
    version_id, job_id = await _uploaded(client, session)
    async with sessionmaker() as db, db.begin():
        assert await ProcessingRepository(db, RESUME).claim(
            version_id, job_id=job_id, now=utcnow(), lease_s=600
        )
    processor = _processor(settings, sessionmaker)
    assert await processor.process(RESUME, version_id, job_id="someone-else") == "skipped"
    assert await processor.process(RESUME, version_id, job_id=job_id) == "completed"


async def test_recovery_redispatches_lost_uploads_and_fails_exhausted_ones(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    lost, _ = await _uploaded(client, session)
    exhausted, _ = await _uploaded(client, session)
    long_ago = utcnow() - timedelta(minutes=30)
    await session.execute(
        update(ResumeVersion)
        .where(ResumeVersion.id.in_([lost, exhausted]))
        .values(status=ProcessingStatus.UPLOADED, queued_at=None, created_at=long_ago)
    )
    await session.execute(
        update(ResumeVersion)
        .where(ResumeVersion.id == exhausted)
        .values(attempt_count=settings.processing_max_attempts)
    )
    await session.commit()
    redis = create_arq_redis(settings)
    try:
        await redis.flushdb()  # the queued jobs are lost (e.g. Redis restarted without AOF)
        counts = await document_context(settings, sessionmaker, redis)["document_recovery"].run()
    finally:
        await redis.aclose()
    assert counts == {"redispatched": 1, "failed": 1, "index_redispatched": 0, "index_failed": 0}
    await run_document_jobs(settings, sessionmaker)
    assert (await _version(session, lost)).status is ProcessingStatus.COMPLETED
    failed = await _version(session, exhausted)
    assert failed.status is ProcessingStatus.FAILED
    assert failed.retryable is True
    assert failed.error_code == "PROCESSING_FAILED"


# --- transient failures --------------------------------------------------------------


async def test_storage_outage_is_retried_then_succeeds(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, job_id = await _uploaded(client, session)
    storage = FlakyStorage(LocalFileStorage(settings.storage_local_root), failures=1)
    processor = _processor(settings, sessionmaker, storage=storage)
    with pytest.raises(RetryLater) as exc_info:
        await processor.process(RESUME, version_id, job_id=job_id)
    assert exc_info.value.defer_s == 10
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.PENDING
    assert version.lease_job_id is None
    [error] = await _errors(session, version_id)
    assert (error.transient, error.error_code, error.stage) == (
        True,
        "PROCESSING_FAILED",
        "extracting_text",
    )
    assert "StorageUnavailableError" in error.message

    assert await processor.process(RESUME, version_id, job_id=job_id) == "completed"
    version = await _version(session, version_id)
    assert (version.status, version.attempt_count) == (ProcessingStatus.COMPLETED, 2)
    assert version.error_code is None


async def test_arq_task_turns_transient_failures_into_deferred_retries(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, job_id = await _uploaded(client, session)
    storage = FlakyStorage(LocalFileStorage(settings.storage_local_root), failures=None)
    ctx = {
        "job_id": job_id,
        "document_processor": _processor(settings, sessionmaker, storage=storage),
    }
    with pytest.raises(Retry) as exc_info:
        await process_document(ctx, "resume", str(version_id))
    assert exc_info.value.defer_score == 10_000


async def test_attempts_are_bounded_and_the_user_can_retry(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    body = (await upload_resume(client, s)).json()
    version_id = uuid.UUID(body["version"]["id"])
    job_id = job_id_for(RESUME, version_id, 1)
    storage = FlakyStorage(LocalFileStorage(settings.storage_local_root), failures=None)
    processor = _processor(settings, sessionmaker, storage=storage, processing_max_attempts=2)
    with pytest.raises(RetryLater):
        await processor.process(RESUME, version_id, job_id=job_id)
    assert await processor.process(RESUME, version_id, job_id=job_id) == "failed"
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.FAILED
    assert version.retryable is True
    assert version.error_code == "PROCESSING_FAILED"
    assert "try again" in (version.error_message or "")
    assert "StorageUnavailable" not in (version.error_message or "")  # no internals shown
    assert [e.transient for e in await _errors(session, version_id)] == [True, False]

    url = f"{RESUMES}/{body['resume_id']}/versions/{version_id}/retry"
    retried = await client.post(url, headers=s.headers())
    assert retried.status_code == 202, retried.text
    assert retried.json()["processing"]["attempt_count"] == 0
    await run_document_jobs(settings, sessionmaker)
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.COMPLETED
    assert (await client.post(url, headers=s.headers())).status_code == 409


async def test_database_failure_mid_processing_is_retried(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    version_id, job_id = await _uploaded(client, session)
    original = ResumeRepository.replace_sections
    failures = [OperationalError("INSERT", {}, ConnectionResetError("connection reset"))]

    async def flaky(self: ResumeRepository, *args: Any, **kwargs: Any) -> Any:
        if failures:
            raise failures.pop()
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(ResumeRepository, "replace_sections", flaky)
    processor = _processor(settings, sessionmaker)
    with pytest.raises(RetryLater):
        await processor.process(RESUME, version_id, job_id=job_id)
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.PENDING
    assert version.normalized_text is None  # the failed checkpoint was rolled back
    assert await processor.process(RESUME, version_id, job_id=job_id) == "completed"


async def test_ai_failure_after_checkpoint_resumes_without_rereading_the_file(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, job_id = await _uploaded(client, session)
    extractor = ScriptedExtractor(AIExtractionError("transient", "RateLimitError"))
    storage = FlakyStorage(LocalFileStorage(settings.storage_local_root), failures=0)
    processor = _processor(settings, sessionmaker, storage=storage, extractor=extractor)
    with pytest.raises(RetryLater):
        await processor.process(RESUME, version_id, job_id=job_id)
    version = await _version(session, version_id)
    assert version.status is ProcessingStatus.PENDING
    assert version.normalized_text and version.normalized_text.startswith("Priya Raman")
    assert version.processing_stage == "analyzing"
    [error] = await _errors(session, version_id)
    assert (error.stage, error.error_code) == ("analyzing", "AI_EXTRACTION_FAILED")

    assert await processor.process(RESUME, version_id, job_id=job_id) == "completed"
    assert storage.reads == 1  # the second attempt started from the saved text
    assert extractor.calls == 2


async def test_permanent_ai_failure_fails_retryably(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, job_id = await _uploaded(client, session)
    extractor = ScriptedExtractor(AIExtractionError("permanent", "AuthenticationError"))
    processor = _processor(settings, sessionmaker, extractor=extractor)
    assert await processor.process(RESUME, version_id, job_id=job_id) == "failed"
    version = await _version(session, version_id)
    assert (version.status, version.error_code, version.retryable) == (
        ProcessingStatus.FAILED,
        "AI_EXTRACTION_FAILED",
        True,
    )
    assert version.normalized_text  # extracted text is kept for the retry


# --- documents that change underneath the worker -------------------------------------


async def test_document_deleted_during_processing_is_abandoned(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, job_id = await _uploaded(client, session)

    async def user_deletes_resume() -> None:
        async with sessionmaker() as db, db.begin():
            await db.execute(
                delete(Resume).where(
                    Resume.id
                    == select(ResumeVersion.resume_id)
                    .where(ResumeVersion.id == version_id)
                    .scalar_subquery()
                )
            )

    processor = _processor(settings, sessionmaker, extractor=ScriptedExtractor(user_deletes_resume))
    assert await processor.process(RESUME, version_id, job_id=job_id) == "abandoned"
    assert await session.scalar(select(func.count()).select_from(ResumeVersion)) == 0
    assert await session.scalar(select(func.count()).select_from(DocumentProcessingError)) == 0


async def test_missing_file_fails_without_retry(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    version_id, job_id = await _uploaded(client, session)
    version = await _version(session, version_id)
    await LocalFileStorage(settings.storage_local_root).delete(version.storage_key)
    assert await _processor(settings, sessionmaker).process(RESUME, version_id, job_id=job_id) == (
        "failed"
    )
    version = await _version(session, version_id)
    assert (version.error_code, version.retryable) == ("FILE_MISSING", False)


async def test_a_long_model_name_does_not_break_processing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """parser_version records the real model's name; it once had room for 32 characters."""
    version_id, job_id = await _uploaded(client, session)
    extractor = ScriptedExtractor()
    extractor.model_name = "gemini-3.5-flash-lite-preview-" + "x" * 90  # 120 characters
    processor = _processor(settings, sessionmaker, extractor=extractor)
    assert await processor.process(RESUME, version_id, job_id=job_id) == "completed"
    version = await _version(session, version_id)
    assert version.parser_version is not None
    assert version.parser_version.startswith(extractor.model_name + ":")
