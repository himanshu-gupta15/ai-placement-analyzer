"""Resume endpoints. Uploads are multipart; everything requires a verified email."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from pydantic import TypeAdapter

from app.api.deps import RequestContextDep, ResumeServiceDep, SearchServiceDep, VerifiedAuthDep
from app.api.forms import validate_form_field
from app.api.presenters import (
    file_response,
    resume_detail,
    resume_summary,
    version_detail,
    version_summary,
)
from app.schemas.common import Page
from app.schemas.documents import (
    RenameResumeRequest,
    ResumeDetail,
    ResumeSummary,
    ResumeVersionDetail,
    ResumeVersionSummary,
    Title,
    UploadAccepted,
)

router = APIRouter(prefix="/resumes", tags=["resumes"])

_TITLE = TypeAdapter(Title)
UploadField = Annotated[UploadFile, File(description="PDF or DOCX, up to UPLOAD_MAX_BYTES")]
PageNumber = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadAccepted,
    summary="Upload a new resume (version 1); processing continues in the background",
)
async def upload_resume(
    auth: VerifiedAuthDep,
    service: ResumeServiceDep,
    ctx: RequestContextDep,
    file: UploadField,
    title: Annotated[str | None, Form(max_length=500)] = None,
) -> UploadAccepted:
    resume, version = await service.upload(
        user_id=auth.user.id,
        file=file,
        title=validate_form_field(_TITLE, title, "title"),
        ctx=ctx,
    )
    return UploadAccepted(resume_id=resume.id, version=version_summary(version))


@router.get("", response_model=Page[ResumeSummary], summary="List your resumes")
async def list_resumes(
    auth: VerifiedAuthDep,
    service: ResumeServiceDep,
    page: PageNumber = 1,
    page_size: PageSize = 20,
) -> Page[ResumeSummary]:
    items, total = await service.list_page(user_id=auth.user.id, page=page, page_size=page_size)
    return Page(
        items=[resume_summary(i) for i in items], page=page, page_size=page_size, total=total
    )


@router.get("/{resume_id}", response_model=ResumeDetail, summary="A resume with its versions")
async def get_resume(
    resume_id: uuid.UUID, auth: VerifiedAuthDep, service: ResumeServiceDep
) -> ResumeDetail:
    return resume_detail(await service.get(user_id=auth.user.id, resume_id=resume_id))


@router.patch("/{resume_id}", response_model=ResumeDetail, summary="Rename a resume")
async def rename_resume(
    resume_id: uuid.UUID,
    body: RenameResumeRequest,
    auth: VerifiedAuthDep,
    service: ResumeServiceDep,
) -> ResumeDetail:
    return resume_detail(
        await service.rename(user_id=auth.user.id, resume_id=resume_id, title=body.title)
    )


@router.delete(
    "/{resume_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a resume, all its versions and their stored files",
)
async def delete_resume(
    resume_id: uuid.UUID, auth: VerifiedAuthDep, service: ResumeServiceDep, ctx: RequestContextDep
) -> Response:
    await service.delete(user_id=auth.user.id, resume_id=resume_id, ctx=ctx)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{resume_id}/versions",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadAccepted,
    summary="Upload a new version of a resume",
)
async def upload_version(
    resume_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: ResumeServiceDep,
    ctx: RequestContextDep,
    file: UploadField,
) -> UploadAccepted:
    resume, version = await service.upload_version(
        user_id=auth.user.id, resume_id=resume_id, file=file, ctx=ctx
    )
    return UploadAccepted(resume_id=resume.id, version=version_summary(version))


@router.get(
    "/{resume_id}/versions/{version_id}",
    response_model=ResumeVersionDetail,
    summary="Processing state, sections and extracted data of one version",
)
async def get_version(
    resume_id: uuid.UUID,
    version_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: ResumeServiceDep,
    include_text: bool = False,
) -> ResumeVersionDetail:
    version, sections = await service.get_version(
        user_id=auth.user.id, resume_id=resume_id, version_id=version_id
    )
    return version_detail(version, sections, include_text=include_text)


@router.get(
    "/{resume_id}/versions/{version_id}/file",
    response_class=Response,
    summary="Download the original file (owner only)",
)
async def download_version(
    resume_id: uuid.UUID, version_id: uuid.UUID, auth: VerifiedAuthDep, service: ResumeServiceDep
) -> Response:
    return file_response(
        await service.download(user_id=auth.user.id, resume_id=resume_id, version_id=version_id)
    )


@router.post(
    "/{resume_id}/versions/{version_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ResumeVersionSummary,
    summary="Retry processing of a failed, retryable version",
)
async def retry_version(
    resume_id: uuid.UUID, version_id: uuid.UUID, auth: VerifiedAuthDep, service: ResumeServiceDep
) -> ResumeVersionSummary:
    return version_summary(
        await service.retry(user_id=auth.user.id, resume_id=resume_id, version_id=version_id)
    )


@router.post(
    "/{resume_id}/versions/{version_id}/reindex",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ResumeVersionSummary,
    summary="Re-chunk and re-embed a processed version",
)
async def reindex_version(
    resume_id: uuid.UUID, version_id: uuid.UUID, auth: VerifiedAuthDep, service: SearchServiceDep
) -> ResumeVersionSummary:
    return version_summary(
        await service.reindex_resume_version(
            user_id=auth.user.id, resume_id=resume_id, version_id=version_id
        )
    )


@router.delete(
    "/{resume_id}/versions/{version_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one version and its stored file",
)
async def delete_version(
    resume_id: uuid.UUID,
    version_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: ResumeServiceDep,
    ctx: RequestContextDep,
) -> Response:
    await service.delete_version(
        user_id=auth.user.id, resume_id=resume_id, version_id=version_id, ctx=ctx
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
