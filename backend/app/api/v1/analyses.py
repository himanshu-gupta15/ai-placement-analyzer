"""Analyses: create, history, detail, compare, rerun, retry, delete, skill gaps, reports."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Response, status

from app.api.analysis_presenters import (
    analysis_detail,
    analysis_list_item,
    analysis_summary,
    compare_response,
    report_json,
    report_markdown,
)
from app.api.deps import (
    AnalysisServiceDep,
    InsightServiceDep,
    ReportServiceDep,
    VerifiedAuthDep,
)
from app.api.insight_presenters import skill_gap_response
from app.api.presenters import file_response
from app.models.enums import AnalysisStatus
from app.repositories.analyses import AnalysisFilters
from app.schemas.analyses import (
    AnalysisDetailResponse,
    AnalysisListItem,
    AnalysisSummary,
    CompareResponse,
    CreateAnalysisRequest,
)
from app.schemas.common import Page
from app.schemas.roadmaps import SkillGapReportResponse
from app.services.resumes import DownloadableFile

router = APIRouter(prefix="/analyses", tags=["analyses"])

IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.:\-]+$",
        description="Safe retries: the same key and body return the same analysis",
    ),
]


@router.post(
    "",
    response_model=AnalysisSummary,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Analyze a resume version against a job description",
    responses={200: {"description": "An existing analysis was returned (reused or replayed)"}},
)
async def create_analysis(
    body: CreateAnalysisRequest,
    auth: VerifiedAuthDep,
    service: AnalysisServiceDep,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> AnalysisSummary:
    result = await service.create(
        user_id=auth.user.id,
        resume_version_id=body.resume_version_id,
        job_description_id=body.job_description_id,
        force=body.force,
        idempotency_key=idempotency_key,
    )
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return analysis_summary(result.analysis, reused=not result.created)


@router.get("", response_model=Page[AnalysisListItem], summary="Your analysis history")
async def list_analyses(
    auth: VerifiedAuthDep,
    service: AnalysisServiceDep,
    status_filter: Annotated[AnalysisStatus | None, Query(alias="status")] = None,
    resume_version_id: uuid.UUID | None = None,
    job_description_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[AnalysisListItem]:
    items, total = await service.list_page(
        user_id=auth.user.id,
        filters=AnalysisFilters(
            status=status_filter,
            resume_version_id=resume_version_id,
            job_description_id=job_description_id,
        ),
        page=page,
        page_size=page_size,
    )
    return Page(
        items=[analysis_list_item(e) for e in items], page=page, page_size=page_size, total=total
    )


@router.get("/compare", response_model=CompareResponse, summary="Compare 2 to 5 completed analyses")
async def compare_analyses(
    auth: VerifiedAuthDep,
    service: AnalysisServiceDep,
    ids: Annotated[list[uuid.UUID], Query(min_length=2, max_length=5)],
) -> CompareResponse:
    return compare_response(await service.compare(user_id=auth.user.id, analysis_ids=ids))


@router.get(
    "/{analysis_id}",
    response_model=AnalysisDetailResponse,
    summary="An analysis with skills, evidence, gaps and recommendations",
)
async def get_analysis(
    analysis_id: uuid.UUID, auth: VerifiedAuthDep, service: AnalysisServiceDep
) -> AnalysisDetailResponse:
    return analysis_detail(await service.detail(user_id=auth.user.id, analysis_id=analysis_id))


@router.post(
    "/{analysis_id}/rerun",
    response_model=AnalysisSummary,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Run a fresh analysis of the same documents",
)
async def rerun_analysis(
    analysis_id: uuid.UUID, auth: VerifiedAuthDep, service: AnalysisServiceDep, response: Response
) -> AnalysisSummary:
    result = await service.rerun(user_id=auth.user.id, analysis_id=analysis_id)
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return analysis_summary(result.analysis, reused=not result.created)


@router.post(
    "/{analysis_id}/retry",
    response_model=AnalysisSummary,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Resume a failed analysis from its last completed step",
)
async def retry_analysis(
    analysis_id: uuid.UUID, auth: VerifiedAuthDep, service: AnalysisServiceDep
) -> AnalysisSummary:
    return analysis_summary(await service.retry(user_id=auth.user.id, analysis_id=analysis_id))


@router.delete(
    "/{analysis_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete an analysis"
)
async def delete_analysis(
    analysis_id: uuid.UUID, auth: VerifiedAuthDep, service: AnalysisServiceDep
) -> Response:
    await service.delete(user_id=auth.user.id, analysis_id=analysis_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{analysis_id}/report",
    response_class=Response,
    summary="Download the analysis report (Markdown, JSON or PDF)",
    responses={200: {"content": {"application/pdf": {}, "text/markdown": {}}}},
)
async def download_report(
    analysis_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: AnalysisServiceDep,
    reports: ReportServiceDep,
    format: Literal["md", "json", "pdf"] = "md",
) -> Response:
    if format == "pdf":
        return file_response(await reports.analysis(user_id=auth.user.id, analysis_id=analysis_id))
    detail = await service.detail(user_id=auth.user.id, analysis_id=analysis_id)
    service.require_completed(detail.analysis)
    name = f"analysis-{analysis_id}"
    if format == "json":
        file = DownloadableFile(report_json(detail), f"{name}.json", "application/json")
    else:
        file = DownloadableFile(
            report_markdown(detail), f"{name}.md", "text/markdown; charset=utf-8"
        )
    return file_response(file)


@router.get(
    "/{analysis_id}/skill-gaps",
    response_model=SkillGapReportResponse,
    summary="Skill-gap report: what to learn, why, how and for how long",
)
async def skill_gaps(
    analysis_id: uuid.UUID, auth: VerifiedAuthDep, insights: InsightServiceDep
) -> SkillGapReportResponse:
    return skill_gap_response(await insights.skill_gap_report(auth.user.id, analysis_id))


@router.get(
    "/{analysis_id}/skill-gaps/report",
    response_class=Response,
    summary="Download the skill-gap report as a PDF",
    responses={200: {"content": {"application/pdf": {}}}},
)
async def skill_gaps_report(
    analysis_id: uuid.UUID, auth: VerifiedAuthDep, reports: ReportServiceDep
) -> Response:
    return file_response(await reports.skill_gaps(user_id=auth.user.id, analysis_id=analysis_id))
