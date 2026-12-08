"""Job descriptions: create (paste or file), list, read, edit, requirements, delete."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import BadRequestError, ConflictError, ErrorCode, NotFoundError
from app.core.rate_limit import (
    DOCUMENT_RETRY_PER_USER,
    DOWNLOADS_PER_USER,
    JOB_CREATE_PER_USER,
    RateLimiter,
)
from app.models import JobDescription, JobRequirement
from app.models.enums import (
    DocumentType,
    ExperienceLevel,
    JobSource,
    ProcessingStatus,
    RequirementCategory,
    RequirementSource,
)
from app.repositories.jobs import JobRepository
from app.repositories.processing import ProcessingRepository
from app.schemas.documents import RequirementInput
from app.services.audit import AuditAction, AuditService, RequestContext
from app.services.dispatch import ProcessingDispatcher
from app.services.files import FileLifecycle
from app.services.intake import accept_upload
from app.services.resumes import DownloadableFile
from app.storage import DocumentKind, FileStorage, StorageObjectNotFoundError, new_storage_key

_SKILL_CATEGORIES = {
    RequirementCategory.REQUIRED_SKILL,
    RequirementCategory.PREFERRED_SKILL,
    RequirementCategory.TOOL,
    RequirementCategory.SOFT_SKILL,
}


@dataclass(slots=True)
class JobWithRequirements:
    job: JobDescription
    requirements: list[JobRequirement]


@dataclass(frozen=True, slots=True)
class JobUpdate:
    title: str | None = None
    company_name: str | None = None
    location: str | None = None
    experience_level: ExperienceLevel | None = None


def _not_found() -> NotFoundError:
    return NotFoundError("Job description not found.")


def _skill_key(category: RequirementCategory, text: str) -> str | None:
    if category in _SKILL_CATEGORIES and len(text) <= 60:
        return text.strip().casefold()[:120]
    return None


class JobService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        files: FileLifecycle,
        storage: FileStorage,
        dispatcher: ProcessingDispatcher,
        limiter: RateLimiter,
        audit: AuditService,
    ) -> None:
        self._session = session
        self._settings = settings
        self._repo = JobRepository(session)
        self._files = files
        self._storage = storage
        self._dispatcher = dispatcher
        self._limiter = limiter
        self._audit = audit

    # ------------------------------------------------------------------ create

    async def create_from_text(
        self,
        *,
        user_id: uuid.UUID,
        text: str,
        title: str | None,
        company_name: str | None,
        ctx: RequestContext,
    ) -> JobDescription:
        await self._limiter.enforce(JOB_CREATE_PER_USER, str(user_id))
        if len(text) > self._settings.job_paste_max_chars:
            raise BadRequestError(
                f"The job description is too long (limit "
                f"{self._settings.job_paste_max_chars:,} characters).",
                code=ErrorCode.DOCUMENT_TOO_LONG,
            )
        job = JobDescription(
            user_id=user_id,
            source=JobSource.PASTE,
            raw_text=text,
            title=title,
            company_name=company_name,
            status=ProcessingStatus.UPLOADED,
        )
        return await self._created(job, ctx)

    async def create_from_file(
        self,
        *,
        user_id: uuid.UUID,
        file: UploadFile,
        title: str | None,
        company_name: str | None,
        ctx: RequestContext,
    ) -> JobDescription:
        await self._limiter.enforce(JOB_CREATE_PER_USER, str(user_id))
        accepted = await accept_upload(file, self._settings)
        upload = accepted.upload
        await self._repo.lock_owner_hash(user_id, upload.sha256)
        existing = await self._repo.find_by_hash(user_id, upload.sha256)
        if existing is not None:
            raise ConflictError(
                "You've already uploaded this exact file.",
                code=ErrorCode.DUPLICATE_DOCUMENT,
                details={"job_id": str(existing.id)},
            )
        key = new_storage_key(user_id, DocumentKind.JOB_DESCRIPTION)
        await self._files.store_for(
            self._session, key, upload.data, content_type=upload.file_type.mime_type
        )
        job = JobDescription(
            user_id=user_id,
            source=JobSource.FILE,
            title=title,
            company_name=company_name,
            original_filename=upload.filename,
            storage_key=key,
            mime_type=upload.file_type.mime_type,
            file_size=upload.size,
            sha256=upload.sha256,
            page_count=accepted.page_count,
            status=ProcessingStatus.UPLOADED,
        )
        return await self._created(job, ctx)

    async def _created(self, job: JobDescription, ctx: RequestContext) -> JobDescription:
        job.id = uuid.uuid4()
        await self._repo.add(job)
        self._dispatcher.dispatch_after_commit(self._session, DocumentType.JOB_DESCRIPTION, job.id)
        self._audit.record_after_commit(
            self._session,
            AuditAction.JOB_CREATED,
            ctx,
            user_id=job.user_id,
            resource_type="job_description",
            resource_id=job.id,
            metadata={"source": job.source.value},
        )
        return job

    # ------------------------------------------------------------------ read

    async def list_page(
        self, *, user_id: uuid.UUID, query: str | None, page: int, page_size: int
    ) -> tuple[list[JobDescription], int]:
        return await self._repo.list_page(
            user_id, query=query, offset=(page - 1) * page_size, limit=page_size
        )

    async def get(self, *, user_id: uuid.UUID, job_id: uuid.UUID) -> JobWithRequirements:
        job = await self._repo.get(user_id, job_id)
        if job is None:
            raise _not_found()
        return JobWithRequirements(job, await self._repo.requirements(user_id, job.id))

    async def download(self, *, user_id: uuid.UUID, job_id: uuid.UUID) -> DownloadableFile:
        await self._limiter.enforce(DOWNLOADS_PER_USER, str(user_id))
        job = await self._repo.get(user_id, job_id)
        if job is None:
            raise _not_found()
        if job.storage_key is None or job.mime_type is None:
            raise NotFoundError("This job description was pasted; there is no file.")
        try:
            data = await self._storage.get(job.storage_key)
        except StorageObjectNotFoundError as exc:
            raise NotFoundError(
                "The file is no longer available.", code=ErrorCode.FILE_MISSING
            ) from exc
        return DownloadableFile(data, job.original_filename or "job-description", job.mime_type)

    # ------------------------------------------------------------------ change

    async def update(
        self, *, user_id: uuid.UUID, job_id: uuid.UUID, changes: JobUpdate
    ) -> JobWithRequirements:
        job = await self._repo.get(user_id, job_id, for_update=True)
        if job is None:
            raise _not_found()
        if changes.title is not None:
            job.title = changes.title
        if changes.company_name is not None:
            job.company_name = changes.company_name
        if changes.location is not None:
            job.location = changes.location
        if changes.experience_level is not None:
            job.experience_level = changes.experience_level
        await self._session.flush()
        await self._session.refresh(job)  # server-side updated_at
        return JobWithRequirements(job, await self._repo.requirements(user_id, job.id))

    async def replace_requirements(
        self,
        *,
        user_id: uuid.UUID,
        job_id: uuid.UUID,
        items: list[RequirementInput],
        ctx: RequestContext,
    ) -> JobWithRequirements:
        """The submitted list becomes the requirement set (review/edit after extraction).

        Unchanged items keep their provenance and evidence, edited ones become
        `user_edited`, new ones `user_added`, and omitted ones are soft-deleted
        (kept for history). Each change bumps `requirements_revision`, which is
        part of every analysis' input hash.
        """
        job = await self._repo.get(user_id, job_id, for_update=True)
        if job is None:
            raise _not_found()
        if job.status is not ProcessingStatus.COMPLETED:
            raise ConflictError(
                "Requirements can be edited once processing has finished.",
                code=ErrorCode.DOCUMENT_NOT_READY,
            )
        existing = {r.id: r for r in await self._repo.requirements(user_id, job.id)}
        referenced = [item.id for item in items if item.id is not None]
        if len(set(referenced)) != len(referenced) or not set(referenced) <= existing.keys():
            raise BadRequestError("Unknown or repeated requirement id.")

        new_rows: list[JobRequirement] = []
        changed = 0
        for position, item in enumerate(items):
            if item.id is None:
                new_rows.append(
                    JobRequirement(
                        job_description_id=job.id,
                        user_id=user_id,
                        category=item.category,
                        text=item.text,
                        normalized_skill=_skill_key(item.category, item.text),
                        min_years=item.min_years,
                        source=RequirementSource.USER_ADDED,
                        order_index=position,
                    )
                )
                continue
            row = existing[item.id]
            if (row.category, row.text, row.min_years) != (
                item.category,
                item.text,
                item.min_years,
            ):
                row.category = item.category
                row.text = item.text
                row.min_years = item.min_years
                row.normalized_skill = _skill_key(item.category, item.text)
                if row.source is RequirementSource.EXTRACTED:
                    row.source = RequirementSource.USER_EDITED
                changed += 1
            row.order_index = position
        removed = existing.keys() - set(referenced)
        for requirement_id in removed:
            existing[requirement_id].is_deleted_by_user = True
        await self._repo.add_requirements(new_rows)
        job.requirements_revision += 1
        await self._session.flush()
        await self._session.refresh(job)  # server-side updated_at
        self._audit.record_after_commit(
            self._session,
            AuditAction.JOB_REQUIREMENTS_EDITED,
            ctx,
            user_id=user_id,
            resource_type="job_description",
            resource_id=job.id,
            metadata={"added": len(new_rows), "edited": changed, "removed": len(removed)},
        )
        return JobWithRequirements(job, await self._repo.requirements(user_id, job.id))

    async def retry(self, *, user_id: uuid.UUID, job_id: uuid.UUID) -> JobDescription:
        await self._limiter.enforce(DOCUMENT_RETRY_PER_USER, str(user_id))
        job = await self._repo.get(user_id, job_id)
        if job is None:
            raise _not_found()
        repo = ProcessingRepository(self._session, DocumentType.JOB_DESCRIPTION)
        if not await repo.reset_for_retry(job.id, user_id):
            raise ConflictError(
                "This document can't be retried.", code=ErrorCode.DOCUMENT_NOT_RETRYABLE
            )
        await self._session.refresh(job)
        self._dispatcher.dispatch_after_commit(self._session, DocumentType.JOB_DESCRIPTION, job.id)
        return job

    async def delete(self, *, user_id: uuid.UUID, job_id: uuid.UUID, ctx: RequestContext) -> None:
        job = await self._repo.get(user_id, job_id, for_update=True)
        if job is None:
            raise _not_found()
        if await self._repo.analyses_using(user_id, job.id):
            raise ConflictError(
                "This job description is used by analyses. Delete those analyses first.",
                code=ErrorCode.DOCUMENT_IN_USE,
            )
        if job.storage_key:
            await self._files.schedule_deletion(self._session, [job.storage_key])
        await self._repo.delete(job)
        self._audit.record_after_commit(
            self._session,
            AuditAction.JOB_DELETED,
            ctx,
            user_id=user_id,
            resource_type="job_description",
            resource_id=job_id,
        )
