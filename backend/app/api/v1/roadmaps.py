"""Learning roadmaps: create from an analysis, track milestones, download as PDF."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import ReportServiceDep, RoadmapServiceDep, VerifiedAuthDep
from app.api.insight_presenters import milestone_response, roadmap_detail, roadmap_summary
from app.api.presenters import file_response
from app.core.errors import BadRequestError
from app.schemas.common import Page
from app.schemas.roadmaps import (
    CreateMilestoneRequest,
    CreateRoadmapRequest,
    MilestoneResponse,
    RoadmapDetailResponse,
    RoadmapSummary,
    UpdateMilestoneRequest,
)
from app.services.roadmaps import MilestoneChanges

router = APIRouter(prefix="/roadmaps", tags=["roadmaps"])


@router.post(
    "",
    response_model=RoadmapDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a learning roadmap from a completed analysis",
    responses={200: {"description": "The analysis already has a roadmap; it is returned"}},
)
async def create_roadmap(
    body: CreateRoadmapRequest,
    auth: VerifiedAuthDep,
    service: RoadmapServiceDep,
    response: Response,
) -> RoadmapDetailResponse:
    result = await service.create(
        user_id=auth.user.id, analysis_id=body.analysis_id, title=body.title
    )
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return roadmap_detail(result.detail, reused=not result.created)


@router.get("", response_model=Page[RoadmapSummary], summary="Your roadmaps with progress")
async def list_roadmaps(
    auth: VerifiedAuthDep,
    service: RoadmapServiceDep,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[RoadmapSummary]:
    items, total = await service.list_page(user_id=auth.user.id, page=page, page_size=page_size)
    return Page(
        items=[roadmap_summary(r, done, count) for r, done, count in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/{roadmap_id}", response_model=RoadmapDetailResponse, summary="A roadmap")
async def get_roadmap(
    roadmap_id: uuid.UUID, auth: VerifiedAuthDep, service: RoadmapServiceDep
) -> RoadmapDetailResponse:
    return roadmap_detail(await service.detail(user_id=auth.user.id, roadmap_id=roadmap_id))


@router.delete("/{roadmap_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete")
async def delete_roadmap(
    roadmap_id: uuid.UUID, auth: VerifiedAuthDep, service: RoadmapServiceDep
) -> Response:
    await service.delete(user_id=auth.user.id, roadmap_id=roadmap_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{roadmap_id}/milestones",
    response_model=MilestoneResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add your own milestone",
)
async def add_milestone(
    roadmap_id: uuid.UUID,
    body: CreateMilestoneRequest,
    auth: VerifiedAuthDep,
    service: RoadmapServiceDep,
) -> MilestoneResponse:
    milestone = await service.add_milestone(
        user_id=auth.user.id,
        roadmap_id=roadmap_id,
        skill=body.skill,
        level=body.level,
        title=body.title,
        objectives=list(body.objectives),
        estimated_hours=body.estimated_hours,
        notes=body.notes,
    )
    return milestone_response(milestone)


@router.patch(
    "/{roadmap_id}/milestones/{milestone_id}",
    response_model=MilestoneResponse,
    summary="Complete, reopen, rename or annotate a milestone",
)
async def update_milestone(
    roadmap_id: uuid.UUID,
    milestone_id: uuid.UUID,
    body: UpdateMilestoneRequest,
    auth: VerifiedAuthDep,
    service: RoadmapServiceDep,
) -> MilestoneResponse:
    if not body.has_changes():
        raise BadRequestError("Nothing to update.")
    milestone = await service.update_milestone(
        user_id=auth.user.id,
        roadmap_id=roadmap_id,
        milestone_id=milestone_id,
        changes=MilestoneChanges(
            status=body.status,
            notes=body.notes,
            title=body.title,
            estimated_hours=body.estimated_hours,
            notes_set="notes" in body.model_fields_set,
        ),
    )
    return milestone_response(milestone)


@router.delete(
    "/{roadmap_id}/milestones/{milestone_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a milestone",
)
async def delete_milestone(
    roadmap_id: uuid.UUID,
    milestone_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: RoadmapServiceDep,
) -> Response:
    await service.delete_milestone(
        user_id=auth.user.id, roadmap_id=roadmap_id, milestone_id=milestone_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{roadmap_id}/report",
    response_class=Response,
    summary="Download the roadmap as a PDF",
    responses={200: {"content": {"application/pdf": {}}}},
)
async def roadmap_report(
    roadmap_id: uuid.UUID, auth: VerifiedAuthDep, reports: ReportServiceDep
) -> Response:
    return file_response(await reports.roadmap(user_id=auth.user.id, roadmap_id=roadmap_id))
