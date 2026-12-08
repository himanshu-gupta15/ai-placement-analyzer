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
from app.models.enums import Difficulty, InterviewMode, QuestionCategory, SessionStatus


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


class InterviewSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "interview_sessions"
    __table_args__ = (
        UniqueConstraint("id", "user_id"),
        Index("ix_interview_sessions_user_id_created_at", "user_id", text("created_at DESC")),
        CheckConstraint("max_questions BETWEEN 1 AND 50", name="max_questions_range"),
        CheckConstraint(
            "current_index >= 0 AND current_index <= max_questions", name="current_index_range"
        ),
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
