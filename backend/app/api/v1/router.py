from fastapi import APIRouter

from app.api.v1 import health
from app.schemas.common import ERROR_RESPONSES

api_router = APIRouter(responses=ERROR_RESPONSES)
api_router.include_router(health.router)
