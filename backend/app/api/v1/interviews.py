"""Interview preparation: question library, mock interview sessions, history, analytics."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.ai.interview.types import CRITERIA
from app.api.deps import InterviewServiceDep, ReportServiceDep, VerifiedAuthDep
from app.api.insight_presenters import (
    categories_response,
    question_response,
    session_detail,
    session_summary,
)
from app.api.presenters import file_response
from app.core.errors import BadRequestError
from app.models.enums import Difficulty, QuestionCategory, SessionStatus
from app.repositories.interviews import QuestionFilters
from app.schemas.common import Page
from app.schemas.interviews import (
    AnalyticsResponse,
    AnswerRequest,
    CategoryResponse,
    CompareSessionsResponse,
    CreateSessionRequest,
    GenerateQuestionsRequest,
    GenerateQuestionsResponse,
    QuestionCounts,
    QuestionPage,
    QuestionResponse,
    SessionDetailResponse,
    SessionSummaryResponse,
    UpdateQuestionRequest,
)

router = APIRouter(prefix="/interviews", tags=["interviews"])


# ====================================================================== question library


@router.get("/categories", response_model=list[CategoryResponse], summary="Question categories")
async def list_categories(auth: VerifiedAuthDep) -> list[CategoryResponse]:
    return categories_response()


@router.post(
    "/questions/generate",
    response_model=GenerateQuestionsResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate personalized questions from a completed analysis",
)
async def generate_questions(
    body: GenerateQuestionsRequest, auth: VerifiedAuthDep, service: InterviewServiceDep
) -> GenerateQuestionsResponse:
    batch = await service.generate_questions(
        user_id=auth.user.id,
        analysis_id=body.analysis_id,
        categories=body.categories,
        difficulty=body.difficulty,
        count=body.count,
    )
    created = len(batch.questions)
    message = None
    if created == 0:
        message = "No new questions: everything available for this selection is in your library."
    elif created < batch.requested:
        message = f"{created} new questions; the rest would have duplicated your library."
    return GenerateQuestionsResponse(
        requested=batch.requested,
        created=created,
        degraded=batch.degraded,
        sources=batch.sources,
        questions=[question_response(q) for q in batch.questions],
        message=message,
    )


@router.get("/questions", response_model=QuestionPage, summary="Your question library")
async def list_questions(
    auth: VerifiedAuthDep,
    service: InterviewServiceDep,
    analysis_id: uuid.UUID | None = None,
    category: Annotated[list[QuestionCategory] | None, Query(max_length=19)] = None,
    difficulty: Difficulty | None = None,
    saved: bool | None = None,
    completed: bool | None = None,
    q: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> QuestionPage:
    items, total, counts = await service.list_questions(
        user_id=auth.user.id,
        filters=QuestionFilters(
            analysis_id=analysis_id,
            categories=tuple(category or ()),
            difficulty=difficulty,
            is_saved=saved,
            is_completed=completed,
            search=q,
        ),
        page=page,
        page_size=page_size,
    )
    return QuestionPage(
        items=[question_response(x) for x in items],
        page=page,
        page_size=page_size,
        total=total,
        counts=QuestionCounts(**counts),
    )


@router.patch(
    "/questions/{question_id}",
    response_model=QuestionResponse,
    summary="Save or mark a question as practised",
)
async def update_question(
    question_id: uuid.UUID,
    body: UpdateQuestionRequest,
    auth: VerifiedAuthDep,
    service: InterviewServiceDep,
) -> QuestionResponse:
    if body.is_saved is None and body.is_completed is None:
        raise BadRequestError("Nothing to update.")
    question = await service.update_question(
        user_id=auth.user.id,
        question_id=question_id,
        is_saved=body.is_saved,
        is_completed=body.is_completed,
    )
    return question_response(question)


@router.delete(
    "/questions/{question_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a question from your library",
)
async def delete_question(
    question_id: uuid.UUID, auth: VerifiedAuthDep, service: InterviewServiceDep
) -> Response:
    await service.delete_question(user_id=auth.user.id, question_id=question_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ====================================================================== sessions


@router.post(
    "/sessions",
    response_model=SessionDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a mock interview",
)
async def create_session(
    body: CreateSessionRequest, auth: VerifiedAuthDep, service: InterviewServiceDep
) -> SessionDetailResponse:
    detail = await service.create_session(
        user_id=auth.user.id,
        analysis_id=body.analysis_id,
        target_role=body.target_role,
        category=body.category,
        difficulty=body.difficulty,
        duration_minutes=body.duration_minutes,
    )
    return session_detail(detail)


@router.get(
    "/sessions", response_model=Page[SessionSummaryResponse], summary="Your interview history"
)
async def list_sessions(
    auth: VerifiedAuthDep,
    service: InterviewServiceDep,
    status_filter: Annotated[SessionStatus | None, Query(alias="status")] = None,
    category: QuestionCategory | None = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[SessionSummaryResponse]:
    items, total = await service.list_sessions(
        user_id=auth.user.id,
        status=status_filter,
        category=category,
        page=page,
        page_size=page_size,
    )
    return Page(
        items=[session_summary(s) for s in items], page=page, page_size=page_size, total=total
    )


@router.get(
    "/sessions/compare",
    response_model=CompareSessionsResponse,
    summary="Compare 2 to 5 completed sessions",
)
async def compare_sessions(
    auth: VerifiedAuthDep,
    service: InterviewServiceDep,
    ids: Annotated[list[uuid.UUID], Query(min_length=2, max_length=5)],
) -> CompareSessionsResponse:
    sessions = await service.compare(user_id=auth.user.id, session_ids=ids)
    return CompareSessionsResponse(
        sessions=[session_summary(s) for s in sessions],
        criteria={
            c: [((s.summary or {}).get("criteria") or {}).get(c) for s in sessions]
            for c in CRITERIA
        },
    )


@router.get(
    "/analytics", response_model=AnalyticsResponse, summary="Progress across completed sessions"
)
async def analytics(auth: VerifiedAuthDep, service: InterviewServiceDep) -> AnalyticsResponse:
    return AnalyticsResponse(**await service.analytics(user_id=auth.user.id))


@router.get(
    "/sessions/{session_id}",
    response_model=SessionDetailResponse,
    summary="A session: current question, answers and feedback",
)
async def get_session(
    session_id: uuid.UUID, auth: VerifiedAuthDep, service: InterviewServiceDep
) -> SessionDetailResponse:
    return session_detail(await service.detail(user_id=auth.user.id, session_id=session_id))


@router.post(
    "/sessions/{session_id}/responses/{response_id}/answer",
    response_model=SessionDetailResponse,
    summary="Answer the current question (evaluated immediately)",
)
async def answer_question(
    session_id: uuid.UUID,
    response_id: uuid.UUID,
    body: AnswerRequest,
    auth: VerifiedAuthDep,
    service: InterviewServiceDep,
) -> SessionDetailResponse:
    detail = await service.answer(
        user_id=auth.user.id, session_id=session_id, response_id=response_id, answer=body.answer
    )
    return session_detail(detail)


@router.post(
    "/sessions/{session_id}/responses/{response_id}/skip",
    response_model=SessionDetailResponse,
    summary="Skip the current question (it is not scored)",
)
async def skip_question(
    session_id: uuid.UUID,
    response_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: InterviewServiceDep,
) -> SessionDetailResponse:
    detail = await service.skip(
        user_id=auth.user.id, session_id=session_id, response_id=response_id
    )
    return session_detail(detail)


@router.post(
    "/sessions/{session_id}/responses/{response_id}/retry-evaluation",
    response_model=SessionDetailResponse,
    summary="Evaluate a saved answer again after the evaluator was unavailable",
)
async def retry_evaluation(
    session_id: uuid.UUID,
    response_id: uuid.UUID,
    auth: VerifiedAuthDep,
    service: InterviewServiceDep,
) -> SessionDetailResponse:
    detail = await service.retry_evaluation(
        user_id=auth.user.id, session_id=session_id, response_id=response_id
    )
    return session_detail(detail)


@router.post(
    "/sessions/{session_id}/finish",
    response_model=SessionDetailResponse,
    summary="End the session now (unanswered questions are not scored)",
)
async def finish_session(
    session_id: uuid.UUID, auth: VerifiedAuthDep, service: InterviewServiceDep
) -> SessionDetailResponse:
    return session_detail(await service.finish(user_id=auth.user.id, session_id=session_id))


@router.delete(
    "/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a session"
)
async def delete_session(
    session_id: uuid.UUID, auth: VerifiedAuthDep, service: InterviewServiceDep
) -> Response:
    await service.delete_session(user_id=auth.user.id, session_id=session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/sessions/{session_id}/report",
    response_class=Response,
    summary="Download the session feedback as a PDF",
    responses={200: {"content": {"application/pdf": {}}}},
)
async def session_report(
    session_id: uuid.UUID, auth: VerifiedAuthDep, reports: ReportServiceDep
) -> Response:
    return file_response(await reports.interview(user_id=auth.user.id, session_id=session_id))
