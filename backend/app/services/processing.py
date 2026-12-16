"""Background processing of uploaded documents (runs in the ARQ worker).

Pipeline for one document, each step in its own short transaction:

1. **claim**: atomically move the row to `processing` with a lease (see
   ProcessingRepository.claim). A duplicate or late job finds nothing to claim.
2. **text**: read the file from storage, extract page text (PyMuPDF /
   python-docx, OCR if enabled), normalize, section (resumes), then
   **checkpoint** raw/normalized text, page map and sections. A retry after
   this point skips straight to step 3.
3. **analyze**: structured extraction (LangChain or the offline heuristic),
   verification of every item against the text, then finalize: store the
   verified result, sections' items / JD requirements, and mark `completed`.

Every write after the claim is conditional on still holding the lease, so a
document deleted (or reclaimed) mid-processing is simply left alone.

Failure handling:
* permanent document problems (encrypted, corrupted, scanned, empty, too long,
  file missing) -> `failed`, not retryable, with a user-facing message;
* transient problems (storage, database, LLM timeouts/rate limits/invalid
  output) -> recorded, row released to `pending`, job retried with backoff
  until `PROCESSING_MAX_ATTEMPTS`, then `failed` and retryable by the user;
* anything unexpected -> `failed`, retryable, logged with its type only.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.extraction import AIExtractionError, StructuredExtractor
from app.ai.verification import JOB_LISTS, verify_job, verify_resume
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import DatabaseUnavailableError, ErrorCode
from app.core.logging import get_logger
from app.db.session import session_scope
from app.documents.errors import DocumentExtractionError
from app.documents.evidence import EvidenceIndex
from app.documents.extract import extract_document
from app.documents.normalize import normalize_pages
from app.documents.ocr import OcrEngine
from app.documents.pdf import MIN_DOCUMENT_CHARS
from app.documents.sections import split_sections
from app.documents.types import ExtractedDocument, NormalizedDocument, PageSpan, PageText
from app.documents.validation import FileType
from app.models import JobDescription, JobRequirement, ResumeSection, ResumeVersion
from app.models.enums import (
    DocumentType,
    EmbeddingStatus,
    ExperienceLevel,
    JobSource,
    ProcessingStage,
    ProcessingStatus,
    Provenance,
    RequirementCategory,
    RequirementSource,
    SectionType,
)
from app.repositories.jobs import JobRepository
from app.repositories.processing import Claim, ProcessingRepository
from app.repositories.resumes import ResumeRepository
from app.storage import FileStorage, StorageObjectNotFoundError, StorageUnavailableError

logger = get_logger(__name__)

RETRY_DELAYS_S = (10, 60, 300)
_TRANSIENT_DB_ERRORS = (
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
    DatabaseUnavailableError,
)

TRANSIENT_MESSAGE = "We couldn't finish processing this document. Please try again."
AI_FAILED_MESSAGE = (
    "We extracted the text but couldn't analyze its structure. Please try again in a few minutes."
)
FILE_MISSING_MESSAGE = "The uploaded file is no longer available. Please upload it again."

_RESUME_ITEM_SECTIONS = {
    "education": SectionType.EDUCATION,
    "experience": SectionType.EXPERIENCE,
    "projects": SectionType.PROJECTS,
    "technical_skills": SectionType.SKILLS,
    "certifications": SectionType.CERTIFICATIONS,
    "achievements": SectionType.ACHIEVEMENTS,
    "responsibilities": SectionType.OTHER,
}
_JOB_CATEGORIES = {
    "required_skills": RequirementCategory.REQUIRED_SKILL,
    "preferred_skills": RequirementCategory.PREFERRED_SKILL,
    "responsibilities": RequirementCategory.RESPONSIBILITY,
    "experience_requirements": RequirementCategory.EXPERIENCE,
    "education_requirements": RequirementCategory.EDUCATION,
    "tools": RequirementCategory.TOOL,
    "soft_skills": RequirementCategory.SOFT_SKILL,
}
_SKILL_CATEGORIES = {
    RequirementCategory.REQUIRED_SKILL,
    RequirementCategory.PREFERRED_SKILL,
    RequirementCategory.TOOL,
    RequirementCategory.SOFT_SKILL,
}


class RetryLater(Exception):
    """Raised to the task layer: re-run this job after `defer_s` seconds."""

    def __init__(self, defer_s: int) -> None:
        super().__init__(f"retry in {defer_s}s")
        self.defer_s = defer_s


class _LeaseLost(Exception):
    """The document was deleted or reclaimed while we were working on it."""


@dataclass(frozen=True, slots=True)
class _Source:
    storage_key: str | None
    mime_type: str | None
    pasted_text: str | None


def retry_delay(attempt: int) -> int:
    return RETRY_DELAYS_S[min(attempt - 1, len(RETRY_DELAYS_S) - 1)]


class DocumentProcessor:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        storage: FileStorage,
        extractor: StructuredExtractor,
        ocr: OcrEngine,
        settings: Settings,
        on_completed: Callable[[DocumentType, uuid.UUID, datetime], Awaitable[object]]
        | None = None,
    ) -> None:
        self._on_completed = on_completed
        self._sessionmaker = sessionmaker
        self._storage = storage
        self._extractor = extractor
        self._ocr = ocr
        self._settings = settings

    # ------------------------------------------------------------------ entry point

    async def process(
        self, document_type: DocumentType, document_id: uuid.UUID, *, job_id: str
    ) -> str:
        try:
            async with session_scope(self._sessionmaker) as session:
                claim = await ProcessingRepository(session, document_type).claim(
                    document_id,
                    job_id=job_id,
                    now=utcnow(),
                    lease_s=self._settings.processing_lease_seconds,
                )
        except _TRANSIENT_DB_ERRORS as exc:
            logger.warning("processing_claim_failed", error_type=type(exc).__name__)
            raise RetryLater(RETRY_DELAYS_S[0]) from exc
        if claim is None:
            logger.info("processing_skipped", document_type=document_type.value)
            return "skipped"

        log = logger.bind(document_type=document_type.value, attempt=claim.attempt)
        stage = ProcessingStage.EXTRACTING_TEXT
        try:
            if not claim.has_text:
                await self._extract_text(document_type, claim)
            stage = ProcessingStage.ANALYZING
            completed_at = await self._analyze(document_type, claim)
        except _LeaseLost:
            log.info("processing_abandoned_document_gone")
            return "abandoned"
        except DocumentExtractionError as exc:
            log.info("processing_failed_document", code=exc.code.value)
            await self._fail(document_type, claim, exc.code, exc.message, False, stage)
            return "failed"
        except StorageObjectNotFoundError:
            log.error("processing_failed_file_missing")
            await self._fail(
                document_type, claim, ErrorCode.FILE_MISSING, FILE_MISSING_MESSAGE, False, stage
            )
            return "failed"
        except AIExtractionError as exc:
            if exc.kind == "permanent":
                log.error("processing_ai_permanent_failure", detail=exc.detail)
                await self._fail(
                    document_type,
                    claim,
                    ErrorCode.AI_EXTRACTION_FAILED,
                    AI_FAILED_MESSAGE,
                    True,
                    stage,
                )
                return "failed"
            return await self._transient(
                document_type, claim, stage, ErrorCode.AI_EXTRACTION_FAILED, AI_FAILED_MESSAGE, exc
            )
        except (
            StorageUnavailableError,
            *_TRANSIENT_DB_ERRORS,
            TimeoutError,
            ConnectionError,
        ) as exc:
            return await self._transient(
                document_type, claim, stage, ErrorCode.PROCESSING_FAILED, TRANSIENT_MESSAGE, exc
            )
        except Exception as exc:
            log.exception("processing_unexpected_error", error_type=type(exc).__name__)
            await self._fail(
                document_type, claim, ErrorCode.PROCESSING_FAILED, TRANSIENT_MESSAGE, True, stage
            )
            return "failed"
        log.info("processing_completed")
        if self._on_completed is not None:
            try:  # indexing is best effort here; the recovery cron covers failures
                await self._on_completed(document_type, document_id, completed_at)
            except Exception as exc:
                log.warning("index_dispatch_failed", error_type=type(exc).__name__)
        return "completed"

    # ------------------------------------------------------------------ failures

    async def _fail(
        self,
        document_type: DocumentType,
        claim: Claim,
        code: ErrorCode,
        message: str,
        retryable: bool,
        stage: ProcessingStage,
    ) -> None:
        try:
            async with session_scope(self._sessionmaker) as session:
                repo = ProcessingRepository(session, document_type)
                if await repo.mark_failed(
                    claim.id,
                    job_id=claim.job_id,
                    code=code.value,
                    message=message,
                    retryable=retryable,
                    now=utcnow(),
                ):
                    await repo.record_error(
                        document_id=claim.id,
                        user_id=claim.user_id,
                        attempt=claim.attempt,
                        stage=stage.value,
                        code=code.value,
                        message=message,
                        transient=False,
                    )
        except _TRANSIENT_DB_ERRORS as exc:
            # The lease expires and the recovery cron finishes the job later.
            raise RetryLater(RETRY_DELAYS_S[1]) from exc

    async def _transient(
        self,
        document_type: DocumentType,
        claim: Claim,
        stage: ProcessingStage,
        code: ErrorCode,
        message: str,
        exc: Exception,
    ) -> str:
        logger.warning(
            "processing_transient_failure",
            document_type=document_type.value,
            attempt=claim.attempt,
            stage=stage.value,
            error_type=type(exc).__name__,
            detail=exc.detail if isinstance(exc, AIExtractionError) else None,
        )
        if claim.attempt >= self._settings.processing_max_attempts:
            await self._fail(document_type, claim, code, message, True, stage)
            return "failed"
        try:
            async with session_scope(self._sessionmaker) as session:
                repo = ProcessingRepository(session, document_type)
                await repo.record_error(
                    document_id=claim.id,
                    user_id=claim.user_id,
                    attempt=claim.attempt,
                    stage=stage.value,
                    code=code.value,
                    message=f"{message} ({type(exc).__name__})",
                    transient=True,
                )
                await repo.release(claim.id, claim.job_id, utcnow())
        except _TRANSIENT_DB_ERRORS:
            pass  # still ours (lease_job_id); the retried job can reclaim it
        raise RetryLater(retry_delay(claim.attempt)) from exc

    # ------------------------------------------------------------------ step 2: text

    async def _owned(self, session: AsyncSession, document_type: DocumentType, claim: Claim) -> Any:
        row = await ProcessingRepository(session, document_type).load_owned(claim.id, claim.job_id)
        if row is None:
            raise _LeaseLost()
        return row

    async def _extract_text(self, document_type: DocumentType, claim: Claim) -> None:
        async with session_scope(self._sessionmaker) as session:
            row = await self._owned(session, document_type, claim)
            if isinstance(row, JobDescription) and row.source is JobSource.PASTE:
                source = _Source(None, None, row.raw_text)
            else:
                source = _Source(row.storage_key, row.mime_type, None)

        if source.pasted_text is not None:
            extracted = ExtractedDocument(
                file_type="text",
                extractor="paste",
                pages=[PageText(number=None, text=source.pasted_text)],
                page_count=None,
            )
        else:
            assert source.storage_key and source.mime_type
            data = await self._storage.get(source.storage_key)
            file_type = (
                FileType.PDF if source.mime_type == FileType.PDF.mime_type else FileType.DOCX
            )
            extracted = await asyncio.to_thread(
                extract_document, data, file_type, self._settings, self._ocr
            )
        normalized = normalize_pages(extracted.pages)
        if sum(ch.isalnum() for ch in normalized.text) < MIN_DOCUMENT_CHARS:
            raise DocumentExtractionError(
                ErrorCode.NO_TEXT_FOUND, "We couldn't find enough text in this document."
            )
        sections = (
            split_sections(normalized.text, extracted.heading_hints)
            if document_type is DocumentType.RESUME
            else []
        )
        pages_meta = _pages_metadata(extracted, normalized)
        text_meta = {
            "extractor": extracted.extractor,
            "file_type": extracted.file_type,
            "warnings": extracted.warnings,
            "document": extracted.metadata,
            "normalized_chars": len(normalized.text),
            "sections_found": [s.section_type.value for s in sections],
            "ocr_engine": self._ocr.name,
        }

        async with session_scope(self._sessionmaker) as session:
            row = await self._owned(session, document_type, claim)
            if source.pasted_text is None:
                row.raw_text = extracted.raw_text
            row.normalized_text = normalized.text
            row.normalized_text_sha256 = hashlib.sha256(normalized.text.encode()).hexdigest()
            row.page_count = extracted.page_count
            row.pages = pages_meta
            row.extraction_metadata = {**(row.extraction_metadata or {}), "text": text_meta}
            row.processing_stage = ProcessingStage.ANALYZING.value
            row.lease_expires_at = utcnow() + timedelta(
                seconds=self._settings.processing_lease_seconds
            )
            if isinstance(row, ResumeVersion):
                await ResumeRepository(session).replace_sections(
                    row.user_id,
                    row.id,
                    [
                        ResumeSection(
                            resume_version_id=row.id,
                            user_id=row.user_id,
                            section_type=section.section_type,
                            order_index=index,
                            heading_raw=(section.heading_raw or None) and section.heading_raw[:255],
                            content=section.content,
                            char_start=section.char_start,
                            char_end=section.char_end,
                        )
                        for index, section in enumerate(sections)
                    ],
                )

    # ------------------------------------------------------------------ step 3: analyze

    async def _analyze(self, document_type: DocumentType, claim: Claim) -> datetime:
        async with session_scope(self._sessionmaker) as session:
            row = await self._owned(session, document_type, claim)
            text: str = row.normalized_text or ""
            spans = [
                PageSpan(p.get("number"), int(p["char_start"]), int(p["char_end"]))
                for p in row.pages
                if p.get("char_start") is not None and p.get("char_end") is not None
            ]
        document = NormalizedDocument(text=text, page_spans=spans or [PageSpan(None, 0, len(text))])
        index = EvidenceIndex(document)
        limit = self._settings.llm_max_input_chars
        llm_text = text[:limit]

        if document_type is DocumentType.RESUME:
            resume_result = await self._extractor.extract_resume(llm_text)
            verified, stats = verify_resume(resume_result, index, text)
        else:
            job_result = await self._extractor.extract_job(llm_text)
            verified, stats = verify_job(job_result, index, text)

        ai_meta = {
            "provider": self._extractor.provider,
            "model": self._extractor.model_name,
            "versions": self._extractor.versions(),
            "input_chars": len(llm_text),
            "input_truncated": len(text) > limit,
            "verification": stats.as_dict(),
        }
        if stats.dropped:
            logger.info(
                "extraction_items_dropped", **{"dropped_total": sum(stats.dropped.values())}
            )

        async with session_scope(self._sessionmaker) as session:
            row = await self._owned(session, document_type, claim)
            row.parsed = verified
            row.extraction_metadata = {**(row.extraction_metadata or {}), "ai": ai_meta}
            if isinstance(row, ResumeVersion):
                row.parser_version = (
                    f"{self._extractor.model_name}:{self._extractor.versions()['resume_prompt']}"
                )
                await self._attach_section_items(session, row, verified)
            else:
                await self._store_requirements(session, row, verified)
            now = utcnow()
            row.status = ProcessingStatus.COMPLETED
            row.processing_stage = ProcessingStage.DONE.value
            row.processed_at = now
            row.lease_expires_at = None
            row.lease_job_id = None
            row.error_code = None
            row.error_message = None
            row.retryable = False
            # Chunking + embedding follows as its own job.
            row.embedding_status = EmbeddingStatus.PENDING
            row.embedding_queued_at = now
            row.embedding_attempts = 0
            row.embedding_error = None
        return now

    async def _attach_section_items(
        self, session: AsyncSession, row: ResumeVersion, verified: dict[str, Any]
    ) -> None:
        sections = await ResumeRepository(session).sections(row.user_id, row.id)
        buckets: dict[uuid.UUID, list[dict[str, Any]]] = {s.id: [] for s in sections}
        for key, section_type in _RESUME_ITEM_SECTIONS.items():
            candidates = [s for s in sections if s.section_type is section_type]
            for item in verified.get(key, []):
                start = item["evidence"]["char_start"]
                target = next(
                    (
                        s
                        for s in candidates
                        if s.char_start is not None
                        and s.char_end is not None
                        and s.char_start <= start <= s.char_end
                    ),
                    None,
                ) or next(
                    (
                        s
                        for s in sections
                        if s.char_start is not None
                        and s.char_end is not None
                        and s.char_start <= start <= s.char_end
                    ),
                    candidates[0] if candidates else None,
                )
                if target is not None:
                    buckets[target.id].append({"kind": key, **item})
        for section in sections:
            section.items = buckets[section.id]

    async def _store_requirements(
        self, session: AsyncSession, row: JobDescription, verified: dict[str, Any]
    ) -> None:
        requirements: list[JobRequirement] = []
        for name in JOB_LISTS:
            category = _JOB_CATEGORIES[name]
            for item in verified[name]:
                skill = item.get("skill") or (
                    item["text"]
                    if category in _SKILL_CATEGORIES and len(item["text"]) <= 60
                    else None
                )
                requirements.append(
                    JobRequirement(
                        job_description_id=row.id,
                        user_id=row.user_id,
                        category=category,
                        text=item["text"][:1000],
                        normalized_skill=skill.strip().casefold()[:120] if skill else None,
                        min_years=item.get("min_years"),
                        source=RequirementSource.EXTRACTED,
                        order_index=len(requirements),
                        evidence=item["evidence"],
                        provenance=Provenance(item["provenance"]),
                    )
                )
        await JobRepository(session).replace_extracted_requirements(
            row.user_id, row.id, requirements
        )
        if not row.title and verified.get("title"):
            row.title = verified["title"][:200]
        if not row.company_name and verified.get("company_name"):
            row.company_name = verified["company_name"][:200]
        if not row.location and verified.get("location"):
            row.location = verified["location"][:200]
        if verified.get("experience_level"):
            row.seniority_inferred = ExperienceLevel(verified["experience_level"])


def _pages_metadata(
    extracted: ExtractedDocument, normalized: NormalizedDocument
) -> list[dict[str, Any]]:
    spans = {span.number: span for span in normalized.page_spans}
    result: list[dict[str, Any]] = []
    for page in extracted.pages:
        span = spans.get(page.number)
        result.append(
            {
                "number": page.number,
                "char_start": span.char_start if span else None,
                "char_end": span.char_end if span else None,
                "char_count": (span.char_end - span.char_start) if span else 0,
                "is_empty": page.is_empty,
                "likely_scanned": page.likely_scanned,
                "ocr_applied": page.ocr_applied,
                "has_images": page.has_images,
            }
        )
    return result
