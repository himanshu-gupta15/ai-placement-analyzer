"""Semantic + keyword search over your own documents."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import SearchServiceDep, VerifiedAuthDep
from app.api.presenters import search_response
from app.schemas.search import SearchRequest, SearchResponse
from app.services.search import SearchFilters

router = APIRouter(prefix="/search", tags=["search"])


@router.post(
    "",
    response_model=SearchResponse,
    summary="Hybrid (vector + keyword) search over your indexed resumes and job descriptions",
)
async def search(
    body: SearchRequest, auth: VerifiedAuthDep, service: SearchServiceDep
) -> SearchResponse:
    result = await service.search(
        user_id=auth.user.id,
        query=body.query,
        filters=SearchFilters(
            document_type=body.document_type,
            resume_version_ids=body.resume_version_ids,
            job_description_ids=body.job_description_ids,
            section_types=body.section_types,
        ),
        top_k=body.top_k,
    )
    return search_response(result)
