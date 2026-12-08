from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import (
    Difficulty,
    GenerationSource,
    InterviewMode,
    QuestionCategory,
    ResponseKind,
    ResponseStatus,
    SessionStatus,
)


class InterviewQuestion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A generated practice question (never presented as a real company question)."""

    __tablename__ = "interview_questions"
    __table_args__ = (
        # question_hash = SHA-256 of the normalized question text; prevents
        # "generate more" from storing duplicates. NULL analysis ids compare equal.
        UniqueConstraint(
            "user_id", "analysis_id", "question_hash", postgresql_nulls_not_distinct=True
        ),
        Index(None, "user_id", "category", "difficulty"),
        Index(None, "user_id", "is_saved"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("analyses.id", ondelete="SET NULL"), index=True
    )
    job_description_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="SET NULL")
    )
    category: Mapped[QuestionCategory] = mapped_column(
        str_enum(QuestionCategory, "question_category"), nullable=False
    )
    difficulty: Mapped[Difficulty] = mapped_column(
        str_enum(Difficulty, "difficulty"), nullable=False
    )
    topic: Mapped[str] = mapped_column(String(120), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text)
    key_concepts: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    sample_answer: Mapped[str | None] = mapped_column(Text)
    is_saved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    generation_batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    follow_up_questions: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    source: Mapped[GenerationSource] = mapped_column(
        str_enum(GenerationSource, "generation_source"),
        nullable=False,
        default=GenerationSource.TEMPLATE,
        server_default=GenerationSource.TEMPLATE.value,
    )


class InterviewSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "interview_sessions"
    __table_args__ = (
        UniqueConstraint("id", "user_id"),
        Index("ix_interview_sessions_user_id_created_at", "user_id", text("created_at DESC")),
        CheckConstraint("max_questions BETWEEN 1 AND 50", name="max_questions_range"),
        CheckConstraint("current_index >= 0", name="current_index_range"),
        CheckConstraint("duration_minutes BETWEEN 5 AND 120", name="duration_range"),
        CheckConstraint("max_follow_ups BETWEEN 0 AND 10", name="max_follow_ups_range"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("analyses.id", ondelete="SET NULL")
    )
    mode: Mapped[InterviewMode] = mapped_column(
        str_enum(InterviewMode, "interview_mode"), nullable=False
    )
    status: Mapped[SessionStatus] = mapped_column(
        str_enum(SessionStatus, "session_status"),
        nullable=False,
        default=SessionStatus.ACTIVE,
        server_default=SessionStatus.ACTIVE.value,
    )
    max_questions: Mapped[int] = mapped_column(Integer, nullable=False)
    current_index: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    job_description_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="SET NULL")
    )
    target_role: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    # NULL for mixed sessions (several categories).
    category: Mapped[QuestionCategory | None] = mapped_column(
        str_enum(QuestionCategory, "question_category")
    )
    difficulty: Mapped[Difficulty] = mapped_column(
        str_enum(Difficulty, "difficulty"),
        nullable=False,
        default=Difficulty.MEDIUM,
        server_default=Difficulty.MEDIUM.value,
    )
    duration_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default=text("30")
    )
    max_follow_ups: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2, server_default=text("2")
    )
    # Ordered interview_questions ids still to be asked (the main questions).
    question_plan: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )


class InterviewResponse(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "interview_responses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "user_id"],
            ["interview_sessions.id", "interview_sessions.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("session_id", "order_index"),
        CheckConstraint(
            "technical_score IS NULL OR (technical_score >= 0 AND technical_score <= 10)",
            name="technical_score_range",
        ),
        CheckConstraint(
            "communication_score IS NULL OR "
            "(communication_score >= 0 AND communication_score <= 10)",
            name="communication_score_range",
        ),
        CheckConstraint(
            "overall_score IS NULL OR (overall_score >= 0 AND overall_score <= 10)",
            name="overall_score_range",
        ),
        # Only an evaluated answer has scores; skipped or pending questions never do.
        CheckConstraint(
            "status = 'evaluated' OR overall_score IS NULL", name="score_only_when_evaluated"
        ),
        CheckConstraint(
            "status IN ('pending', 'skipped') OR answer_text IS NOT NULL",
            name="answer_required_unless_pending",
        ),
        Index(None, "session_id", "status"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    question_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("interview_questions.id", ondelete="SET NULL")
    )
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    answer_text: Mapped[str | None] = mapped_column(Text)
    technical_score: Mapped[float | None] = mapped_column(Float)
    communication_score: Mapped[float | None] = mapped_column(Float)
    feedback: Mapped[str | None] = mapped_column(Text)
    strengths: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    improvements: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    kind: Mapped[ResponseKind] = mapped_column(
        str_enum(ResponseKind, "response_kind"),
        nullable=False,
        default=ResponseKind.QUESTION,
        server_default=ResponseKind.QUESTION.value,
    )
    parent_response_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("interview_responses.id", ondelete="SET NULL")
    )
    status: Mapped[ResponseStatus] = mapped_column(
        str_enum(ResponseStatus, "response_status"),
        nullable=False,
        default=ResponseStatus.PENDING,
        server_default=ResponseStatus.PENDING.value,
    )
    category: Mapped[QuestionCategory | None] = mapped_column(
        str_enum(QuestionCategory, "question_category")
    )
    difficulty: Mapped[Difficulty | None] = mapped_column(str_enum(Difficulty, "difficulty"))
    topic: Mapped[str | None] = mapped_column(String(120))
    expected_concepts: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    criterion_scores: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    overall_score: Mapped[float | None] = mapped_column(Float)
    weaknesses: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    missing_concepts: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    example_answer: Mapped[str | None] = mapped_column(Text)
    evaluation_source: Mapped[GenerationSource | None] = mapped_column(
        str_enum(GenerationSource, "generation_source")
    )
    evaluation_flags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    evaluation_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
