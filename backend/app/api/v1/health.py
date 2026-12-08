from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import HealthServiceDep
from app.schemas.health import LivenessResponse, OverallStatus, ReadinessResponse

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", response_model=LivenessResponse, summary="Process is running")
async def live() -> LivenessResponse:
    return LivenessResponse()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Dependencies are reachable",
    responses={503: {"model": ReadinessResponse, "description": "A required dependency failed"}},
)
async def ready(service: HealthServiceDep, response: Response) -> ReadinessResponse:
    report = await service.readiness()
    if report.status is OverallStatus.UNAVAILABLE:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    response.headers["Cache-Control"] = "no-store"
    return report
