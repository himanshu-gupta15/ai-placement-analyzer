"""Job description endpoints: paste or upload, review/edit requirements."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from pydantic import TypeAdapter

from app.api.deps import JobServiceDep, RequestContextDep, SearchServiceDep, VerifiedAuthDep
from app.api.forms import validate_form_field
from app.api.presenters import file_response, job_detail, job_evidence_response, job_summary
from app.schemas.common import Page
from app.schemas.documents import (
    CreateJobFromTextRequest,
    JobDetail,
    JobSummary,
    JobTitle,
    ReplaceRequirementsRequest,
    ShortLine,
    UpdateJobRequest,
)
from app.schemas.search import JobEvidenceResponse
from app.services.jobs import JobUpdate

router = APIRouter(prefix="/jobs", tags=["jobs"])

_JOB_TITLE = TypeAdapter(JobTitle)
_SHORT_LINE = TypeAdapter(ShortLine)


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=JobSummary,
    summary="Create a job description from pasted text",
)
async def create_job_from_text(
    body: CreateJobFromTextRequest,
    auth: VerifiedAuthDep,
    service: JobServiceDep,
    ctx: RequestContextDep,
) -> JobSummary:
    job = await service.create_from_text(
        user_id=auth.user.id,
        text=body.text,
        title=body.title,
        company_name=body.company_name,
        ctx=ctx,
    )
    return job_summary(job)


@router.post(
    "/upload",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=JobSummary,
    summary="Create a job description from a PDF or DOCX file",
)
async def create_job_from_file(
    auth: VerifiedAuthDep,
    service: JobServiceDep,
    ctx: RequestContextDep,
    file: Annotated[UploadFile, File(description="PDF or DOCX")],
    title: Annotated[str | None, Form(max_length=500)] = None,
    company_name: Annotated[str | None, Form(max_length=500)] = None,
) -> JobSummary:
    job = await service.create_from_file(
        user_id=auth.user.id,
        file=file,
        title=validate_form_field(_JOB_TITLE, title, "title"),
        company_name=validate_form_field(_SHORT_LINE, company_name, "company_name"),
        ctx=ctx,
    )
    return job_summary(job)


@router.get("", response_model=Page[JobSummary], summary="List your job descriptions")
async def list_jobs(
    auth: VerifiedAuthDep,
    service: JobServiceDep,
    q: Annotated[str | None, Query(max_length=100, description="Title or company")] = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[JobSummary]:
    jobs, total = await service.list_page(
        user_id=auth.user.id, query=q.strip() if q else None, page=page, page_size=page_size
    )
    return Page(items=[job_summary(j) for j in jobs], page=page, page_size=page_size, total=total)


@router.get("/{job_id}", response_model=JobDetail, summary="A job description with requirements")
async def get_job(
    job_id: uuid.UUID, auth: VerifiedAuthDep, service: JobServiceDep, include_text: bool = False
) -> JobDetail:
    return job_detail(
        await service.get(user_id=auth.user.id, job_id=job_id), include_text=include_text
    )


@router.patch("/{job_id}", response_model=JobDetail, summary="Edit title, company, location, level")
async def update_job(
    job_id: uuid.UUID, body: UpdateJobRequest, auth: VerifiedAuthDep, service: JobServiceDep
) -> JobDetail:
    item = await service.update(
        user_id=auth.user.id,
        job_id=job_id,
        changes=JobUpdate(
            title=body.title,
            company_name=body.company_name,
            location=body.location,
            experience_level=body.experience_level,
        ),
    )
    return job_detail(item, include_text=False)


@router.put(
    "/{job_id}/requirements",
    response_model=JobDetail,
    summary="Replace the requirement list after review (bumps requirements_revision)",
)
async def replace_requirements(
    job_id: uuid.UUID,
    body: ReplaceRequirementsRequest,
    auth: VerifiedAuthDep,
    service: JobServiceDep,
    ctx: RequestContextDep,
) -> JobDetail:
    item = await service.replace_requirements(
        user_id=auth.user.id, job_id=job_id, items=body.requirements, ctx=ctx
    )
    return job_detail(item, include_text=False)


@router.post(
    "/{job_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=JobSummary,
    summary="Retry processing of a failed, retryable job description",
)
async def retry_job(job_id: uuid.UUID, auth: VerifiedAuthDep, service: JobServiceDep) -> JobSummary:
    return job_summary(await service.retry(user_id=auth.user.id, job_id=job_id))


@router.post(
    "/{job_id}/reindex",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=JobSummary,
    summary="Re-chunk and re-embed a processed job description",
)
async def reindex_job(
    job_id: uuid.UUID, auth: VerifiedAuthDep, service: SearchServiceDep
) -> JobSummary:
    return job_summary(await service.reindex_job(user_id=auth.user.id, job_id=job_id))


@router.get(
    "/{job_id}/evidence",
    response_model=JobEvidenceResponse,
    summary="For each requirement, the passages of a resume version that support it",
)
async def job_evidence(
    job_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: SearchServiceDep,
    resume_version_id: uuid.UUID,
    top_k: Annotated[int, Query(ge=1, le=10)] = 3,
) -> JobEvidenceResponse:
    evidence = await service.job_evidence(
        user_id=auth.user.id, job_id=job_id, resume_version_id=resume_version_id, top_k=top_k
    )
    return job_evidence_response(evidence, model=service.embedding_model, dim=service.embedding_dim)


@router.get(
    "/{job_id}/file", response_class=Response, summary="Download the original file (owner only)"
)
async def download_job(
    job_id: uuid.UUID, auth: VerifiedAuthDep, service: JobServiceDep
) -> Response:
    return file_response(await service.download(user_id=auth.user.id, job_id=job_id))


@router.delete(
    "/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a job description and its stored file",
)
async def delete_job(
    job_id: uuid.UUID, auth: VerifiedAuthDep, service: JobServiceDep, ctx: RequestContextDep
) -> Response:
    await service.delete(user_id=auth.user.id, job_id=job_id, ctx=ctx)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
