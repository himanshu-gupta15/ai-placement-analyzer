"""Resumes and their versions: upload, list, read, rename, delete, retry, download."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, ErrorCode, NotFoundError
from app.core.rate_limit import (
    DOCUMENT_RETRY_PER_USER,
    DOWNLOADS_PER_USER,
    UPLOADS_PER_USER,
    RateLimiter,
)
from app.models import Resume, ResumeSection, ResumeVersion
from app.models.enums import DocumentType, ProcessingStatus
from app.repositories.processing import ProcessingRepository
from app.repositories.resumes import ResumeRepository
from app.services.audit import AuditAction, AuditService, RequestContext
from app.services.dispatch import ProcessingDispatcher
from app.services.files import FileLifecycle
from app.services.intake import AcceptedUpload, accept_upload
from app.storage import DocumentKind, FileStorage, StorageObjectNotFoundError, new_storage_key

MAX_TITLE = 120


@dataclass(slots=True)
class ResumeWithVersions:
    resume: Resume
    versions: list[ResumeVersion]


@dataclass(slots=True)
class DownloadableFile:
    data: bytes
    filename: str
    mime_type: str


def _not_found() -> NotFoundError:
    return NotFoundError("Resume not found.")


def _title_from_filename(filename: str) -> str:
    stem = filename.rsplit(".", 1)[0].strip() or "Resume"
    return stem[:MAX_TITLE]


class ResumeService:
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
        self._repo = ResumeRepository(session)
        self._files = files
        self._storage = storage
        self._dispatcher = dispatcher
        self._limiter = limiter
        self._audit = audit

    # ------------------------------------------------------------------ upload

    async def upload(
        self, *, user_id: uuid.UUID, file: UploadFile, title: str | None, ctx: RequestContext
    ) -> tuple[Resume, ResumeVersion]:
        await self._limiter.enforce(UPLOADS_PER_USER, str(user_id))
        accepted = await accept_upload(file, self._settings)
        await self._reject_duplicate(user_id, accepted)
        resume = Resume(user_id=user_id, title=await self._unique_title(user_id, title, accepted))
        await self._repo.add(resume)
        version = await self._add_version(resume, accepted, version_number=1)
        resume.current_version_id = version.id
        self._audit.record_after_commit(
            self._session,
            AuditAction.RESUME_UPLOADED,
            ctx,
            user_id=user_id,
            resource_type="resume",
            resource_id=resume.id,
        )
        return resume, version

    async def upload_version(
        self, *, user_id: uuid.UUID, resume_id: uuid.UUID, file: UploadFile, ctx: RequestContext
    ) -> tuple[Resume, ResumeVersion]:
        await self._limiter.enforce(UPLOADS_PER_USER, str(user_id))
        resume = await self._repo.get(user_id, resume_id, for_update=True)
        if resume is None:
            raise _not_found()
        accepted = await accept_upload(file, self._settings)
        await self._reject_duplicate(user_id, accepted)
        version = await self._add_version(
            resume, accepted, version_number=await self._repo.next_version_number(resume.id)
        )
        resume.current_version_id = version.id
        self._audit.record_after_commit(
            self._session,
            AuditAction.RESUME_VERSION_UPLOADED,
            ctx,
            user_id=user_id,
            resource_type="resume_version",
            resource_id=version.id,
        )
        return resume, version

    async def _reject_duplicate(self, user_id: uuid.UUID, accepted: AcceptedUpload) -> None:
        await self._repo.lock_owner_hash(user_id, accepted.upload.sha256)
        existing = await self._repo.find_version_by_hash(user_id, accepted.upload.sha256)
        if existing is not None:
            raise ConflictError(
                "You've already uploaded this exact file.",
                code=ErrorCode.DUPLICATE_DOCUMENT,
                details={"resume_id": str(existing.resume_id), "version_id": str(existing.id)},
            )

    async def _unique_title(
        self, user_id: uuid.UUID, requested: str | None, accepted: AcceptedUpload
    ) -> str:
        if requested:
            if await self._repo.title_taken(user_id, requested):
                raise ConflictError("You already have a resume with this title.")
            return requested
        base = _title_from_filename(accepted.upload.filename)
        candidate = base
        for suffix in range(2, 100):
            if not await self._repo.title_taken(user_id, candidate):
                return candidate
            tail = f" ({suffix})"
            candidate = base[: MAX_TITLE - len(tail)] + tail
        return f"{base[: MAX_TITLE - 33]} {uuid.uuid4().hex}"

    async def _add_version(
        self, resume: Resume, accepted: AcceptedUpload, *, version_number: int
    ) -> ResumeVersion:
        upload = accepted.upload
        key = new_storage_key(resume.user_id, DocumentKind.RESUME)
        await self._files.store_for(
            self._session, key, upload.data, content_type=upload.file_type.mime_type
        )
        version = ResumeVersion(
            id=uuid.uuid4(),
            resume_id=resume.id,
            user_id=resume.user_id,
            version_number=version_number,
            original_filename=upload.filename,
            storage_key=key,
            mime_type=upload.file_type.mime_type,
            file_size=upload.size,
            sha256=upload.sha256,
            page_count=accepted.page_count,
            status=ProcessingStatus.UPLOADED,
        )
        await self._repo.add(version)
        self._dispatcher.dispatch_after_commit(self._session, DocumentType.RESUME, version.id)
        return version

    # ------------------------------------------------------------------ read

    async def list_page(
        self, *, user_id: uuid.UUID, page: int, page_size: int
    ) -> tuple[list[ResumeWithVersions], int]:
        resumes, total = await self._repo.list_page(
            user_id, offset=(page - 1) * page_size, limit=page_size
        )
        versions = await self._repo.versions(user_id, [r.id for r in resumes])
        grouped: dict[uuid.UUID, list[ResumeVersion]] = {r.id: [] for r in resumes}
        for version in versions:
            grouped[version.resume_id].append(version)
        return [ResumeWithVersions(r, grouped[r.id]) for r in resumes], total

    async def get(self, *, user_id: uuid.UUID, resume_id: uuid.UUID) -> ResumeWithVersions:
        resume = await self._repo.get(user_id, resume_id)
        if resume is None:
            raise _not_found()
        return ResumeWithVersions(resume, await self._repo.versions(user_id, [resume.id]))

    async def get_version(
        self, *, user_id: uuid.UUID, resume_id: uuid.UUID, version_id: uuid.UUID
    ) -> tuple[ResumeVersion, list[ResumeSection]]:
        version = await self._repo.get_version(user_id, resume_id, version_id)
        if version is None:
            raise NotFoundError("Resume version not found.")
        return version, await self._repo.sections(user_id, version.id)

    async def download(
        self, *, user_id: uuid.UUID, resume_id: uuid.UUID, version_id: uuid.UUID
    ) -> DownloadableFile:
        await self._limiter.enforce(DOWNLOADS_PER_USER, str(user_id))
        version = await self._repo.get_version(user_id, resume_id, version_id)
        if version is None:
            raise NotFoundError("Resume version not found.")
        try:
            data = await self._storage.get(version.storage_key)
        except StorageObjectNotFoundError as exc:
            raise NotFoundError(
                "The file is no longer available.", code=ErrorCode.FILE_MISSING
            ) from exc
        return DownloadableFile(data, version.original_filename, version.mime_type)

    # ------------------------------------------------------------------ change

    async def rename(
        self, *, user_id: uuid.UUID, resume_id: uuid.UUID, title: str
    ) -> ResumeWithVersions:
        resume = await self._repo.get(user_id, resume_id, for_update=True)
        if resume is None:
            raise _not_found()
        if title.lower() != resume.title.lower() and await self._repo.title_taken(user_id, title):
            raise ConflictError("You already have a resume with this title.")
        resume.title = title
        await self._session.flush()
        await self._session.refresh(resume)  # server-side updated_at
        return ResumeWithVersions(resume, await self._repo.versions(user_id, [resume.id]))

    async def retry(
        self, *, user_id: uuid.UUID, resume_id: uuid.UUID, version_id: uuid.UUID
    ) -> ResumeVersion:
        await self._limiter.enforce(DOCUMENT_RETRY_PER_USER, str(user_id))
        version = await self._repo.get_version(user_id, resume_id, version_id)
        if version is None:
            raise NotFoundError("Resume version not found.")
        repo = ProcessingRepository(self._session, DocumentType.RESUME)
        if not await repo.reset_for_retry(version.id, user_id):
            raise ConflictError(
                "This document can't be retried.", code=ErrorCode.DOCUMENT_NOT_RETRYABLE
            )
        await self._session.refresh(version)
        self._dispatcher.dispatch_after_commit(self._session, DocumentType.RESUME, version.id)
        return version

    async def delete(
        self, *, user_id: uuid.UUID, resume_id: uuid.UUID, ctx: RequestContext
    ) -> None:
        resume = await self._repo.get(user_id, resume_id, for_update=True)
        if resume is None:
            raise _not_found()
        versions = await self._repo.versions(user_id, [resume.id])
        if await self._repo.analyses_using(user_id, [v.id for v in versions]):
            raise ConflictError(
                "This resume is used by analyses. Delete those analyses first.",
                code=ErrorCode.DOCUMENT_IN_USE,
            )
        await self._files.schedule_deletion(self._session, [v.storage_key for v in versions])
        await self._repo.delete_resume(resume)
        self._audit.record_after_commit(
            self._session,
            AuditAction.RESUME_DELETED,
            ctx,
            user_id=user_id,
            resource_type="resume",
            resource_id=resume_id,
            metadata={"versions": len(versions)},
        )

    async def delete_version(
        self,
        *,
        user_id: uuid.UUID,
        resume_id: uuid.UUID,
        version_id: uuid.UUID,
        ctx: RequestContext,
    ) -> None:
        resume = await self._repo.get(user_id, resume_id, for_update=True)
        version = await self._repo.get_version(user_id, resume_id, version_id)
        if resume is None or version is None:
            raise NotFoundError("Resume version not found.")
        others = [v for v in await self._repo.versions(user_id, [resume.id]) if v.id != version.id]
        if not others:
            raise ConflictError(
                "This is the only version of the resume. Delete the resume instead."
            )
        if await self._repo.analyses_using(user_id, [version.id]):
            raise ConflictError(
                "This version is used by analyses. Delete those analyses first.",
                code=ErrorCode.DOCUMENT_IN_USE,
            )
        if resume.current_version_id == version.id:
            resume.current_version_id = max(others, key=lambda v: v.version_number).id
            await self._session.flush()
        await self._files.schedule_deletion(self._session, [version.storage_key])
        await self._repo.delete_version(version)
        self._audit.record_after_commit(
            self._session,
            AuditAction.RESUME_VERSION_DELETED,
            ctx,
            user_id=user_id,
            resource_type="resume_version",
            resource_id=version_id,
        )
