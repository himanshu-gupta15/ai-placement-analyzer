"""Dashboard summary for the signed-in user."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import DbSession, VerifiedAuthDep
from app.schemas.dashboard import DashboardSummary
from app.services.dashboard import DashboardService

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary, summary="Counts, scores and recent work")
async def summary(auth: VerifiedAuthDep, session: DbSession) -> DashboardSummary:
    return await DashboardService(session).summary(auth.user.id)
