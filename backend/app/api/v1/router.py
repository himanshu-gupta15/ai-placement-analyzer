from fastapi import APIRouter

from app.api.v1 import (
    analyses,
    auth,
    dashboard,
    health,
    interviews,
    jobs,
    resumes,
    roadmaps,
    search,
    users,
)
from app.schemas.common import ERROR_RESPONSES

api_router = APIRouter(responses=ERROR_RESPONSES)
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(resumes.router)
api_router.include_router(jobs.router)
api_router.include_router(search.router)
api_router.include_router(analyses.router)
api_router.include_router(roadmaps.router)
api_router.include_router(interviews.router)
api_router.include_router(dashboard.router)
