"""Request/response models for the question library and mock interviews."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import (
    Difficulty,
    GenerationSource,
    InterviewMode,
    QuestionCategory,
    ResponseKind,
    ResponseStatus,
    SessionStatus,
)


class CategoryResponse(BaseModel):
    key: QuestionCategory
    label: str
    kind: str  # technical | personal


class GenerateQuestionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: uuid.UUID
    categories: list[QuestionCategory] | None = Field(
        default=None,
        max_length=19,
        description="Omit to choose categories relevant to the job and resume",
    )
    difficulty: Difficulty | None = None
    count: int = Field(default=10, ge=1, le=20)


class QuestionResponse(BaseModel):
    id: uuid.UUID
    analysis_id: uuid.UUID | None
    category: QuestionCategory
    category_label: str
    difficulty: Difficulty
    topic: str
    question: str
    why_asked: str | None
    expected_concepts: list[str]
    sample_answer: str | None
    follow_up_questions: list[str]
    is_saved: bool
    is_completed: bool
    source: GenerationSource
    created_at: datetime


class GenerateQuestionsResponse(BaseModel):
    requested: int
    created: int
    degraded: bool = Field(description="The AI generator failed and offline questions were used")
    sources: dict[str, int]
    questions: list[QuestionResponse]
    message: str | None = None


class QuestionCounts(BaseModel):
    total: int
    saved: int
    completed: int


class QuestionPage(BaseModel):
    items: list[QuestionResponse]
    page: int
    page_size: int
    total: int
    counts: QuestionCounts


class UpdateQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_saved: bool | None = None
    is_completed: bool | None = None


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: uuid.UUID | None = Field(
        default=None, description="Personalize from this analysis (recommended)"
    )
    target_role: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
        | None
    ) = None
    category: QuestionCategory | None = Field(default=None, description="Omit for a mixed session")
    difficulty: Difficulty = Difficulty.MEDIUM
    duration_minutes: int = Field(default=30, ge=5, le=120)


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50_000)
    ]


class CurrentQuestion(BaseModel):
    response_id: uuid.UUID
    order_index: int
    kind: ResponseKind
    question: str
    category: QuestionCategory | None
    difficulty: Difficulty | None
    topic: str | None


class AnsweredQuestion(BaseModel):
    response_id: uuid.UUID
    order_index: int
    kind: ResponseKind
    parent_response_id: uuid.UUID | None
    question: str
    category: QuestionCategory | None
    difficulty: Difficulty | None
    topic: str | None
    status: ResponseStatus
    answer: str | None
    expected_concepts: list[str]
    criterion_scores: dict[str, int | None]
    overall_score: float | None
    feedback: str | None
    strengths: list[str]
    weaknesses: list[str]
    missing_concepts: list[str]
    improvements: list[str]
    example_answer: str | None
    evaluation_source: GenerationSource | None
    flags: list[str]
    answered_at: datetime | None
    evaluated_at: datetime | None


class SessionProgress(BaseModel):
    planned_questions: int
    asked_questions: int
    answered: int
    follow_ups_used: int
    max_follow_ups: int


class SessionSummaryResponse(BaseModel):
    id: uuid.UUID
    status: SessionStatus
    mode: InterviewMode
    target_role: str
    category: QuestionCategory | None
    difficulty: Difficulty
    duration_minutes: int
    analysis_id: uuid.UUID | None
    overall: float | None
    evaluated: int
    created_at: datetime
    completed_at: datetime | None


class SessionDetailResponse(SessionSummaryResponse):
    progress: SessionProgress
    current: CurrentQuestion | None
    answered: list[AnsweredQuestion]
    summary: dict[str, Any]
    disclaimer: str


class CompareSessionsResponse(BaseModel):
    sessions: list[SessionSummaryResponse]
    criteria: dict[str, list[float | None]]


class AnalyticsResponse(BaseModel):
    sessions_completed: int
    answers_evaluated: int
    overall: float | None
    criteria: dict[str, float | None]
    by_category: dict[str, float]
    frequently_missed_concepts: list[str]
    trend: float | None = Field(description="Average of the last 3 sessions minus the 3 before")
    timeline: list[dict[str, Any]]
    disclaimer: str
