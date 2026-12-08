from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import (
    AnalysisStatus,
    Confidence,
    GapType,
    MatchMethod,
    MatchStatus,
    Priority,
    RecommendationCategory,
    RequirementType,
)

_ACTIVE = "status IN ('pending', 'processing')"


class Analysis(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One resume-vs-JD analysis run.

    Reproducibility: every model, version and tunable that can change the result
    is stored (`analysis_config` holds the full snapshot; the scalar columns are
    the commonly-filtered subset). `config_hash` is the SHA-256 of that snapshot
    and is part of `input_hash`, so changing any configuration produces a new
    input hash and can never return a result computed under the old configuration.
    """

    __tablename__ = "analyses"
    __table_args__ = (
        UniqueConstraint("id", "user_id"),
        # NO ACTION (checked at end of statement) rather than RESTRICT: deleting a
        # document that analyses use is refused, but deleting a whole account,
        # which cascades to analyses in the same statement, still works.
        ForeignKeyConstraint(
            ["resume_version_id", "user_id"],
            ["resume_versions.id", "resume_versions.user_id"],
            ondelete="NO ACTION",
        ),
        ForeignKeyConstraint(
            ["job_description_id", "user_id"],
            ["job_descriptions.id", "job_descriptions.user_id"],
            ondelete="NO ACTION",
        ),
        # At most one in-flight analysis per identical input.
        Index(
            "uq_analyses_user_id_input_hash_active",
            "user_id",
            "input_hash",
            unique=True,
            postgresql_where=text(_ACTIVE),
        ),
        Index(
            "uq_analyses_user_id_idempotency_key",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_analyses_user_id_created_at", "user_id", text("created_at DESC")),
        Index("ix_analyses_unfinished", "status", "updated_at", postgresql_where=text(_ACTIVE)),
        Index(None, "user_id", "input_hash", "status"),
        CheckConstraint(
            "overall_score IS NULL OR (overall_score >= 0 AND overall_score <= 100)",
            name="overall_score_range",
        ),
        CheckConstraint(
            "status <> 'completed' OR (overall_score IS NOT NULL AND completed_at IS NOT NULL)",
            name="completed_has_result",
        ),
        CheckConstraint("embedding_dim > 0", name="embedding_dim_positive"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    resume_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_description_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    status: Mapped[AnalysisStatus] = mapped_column(
        str_enum(AnalysisStatus, "analysis_status"),
        nullable=False,
        default=AnalysisStatus.PENDING,
        server_default=AnalysisStatus.PENDING.value,
    )
    progress_step: Mapped[str | None] = mapped_column(String(64))
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    # --- Inputs and reproducibility metadata ---
    resume_text_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    jd_requirements_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    analysis_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    llm_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    llm_model: Mapped[str] = mapped_column(String(120), nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    scoring_version: Mapped[str] = mapped_column(String(32), nullable=False)

    # --- Idempotency ---
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    # Hash of the request body + config_hash; reusing a key with a different
    # fingerprint is rejected instead of returning an unrelated result.
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))

    # --- Results ---
    overall_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    confidence: Mapped[Confidence | None] = mapped_column(str_enum(Confidence, "confidence"))
    summary: Mapped[str | None] = mapped_column(Text)
    degraded_steps: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message_safe: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _analysis_child_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["analysis_id", "user_id"], ["analyses.id", "analyses.user_id"], ondelete="CASCADE"
    )


class SkillMatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "skill_matches"
    __table_args__ = (
        _analysis_child_fk(),
        Index(None, "analysis_id", "match_status"),
        CheckConstraint(
            "similarity IS NULL OR (similarity >= -1 AND similarity <= 1)",
            name="similarity_range",
        ),
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    job_requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("job_requirements.id", ondelete="SET NULL")
    )
    skill: Mapped[str] = mapped_column(String(120), nullable=False)
    requirement_type: Mapped[RequirementType] = mapped_column(
        str_enum(RequirementType, "requirement_type"), nullable=False
    )
    match_status: Mapped[MatchStatus] = mapped_column(
        str_enum(MatchStatus, "match_status"), nullable=False
    )
    match_method: Mapped[MatchMethod] = mapped_column(
        str_enum(MatchMethod, "match_method"), nullable=False
    )
    # [{quote, section_type, char_start, char_end, verified}]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    similarity: Mapped[float | None] = mapped_column(Float)
    explanation: Mapped[str | None] = mapped_column(Text)


class SkillGap(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "skill_gaps"
    __table_args__ = (
        _analysis_child_fk(),
        UniqueConstraint("analysis_id", "skill"),
        Index(None, "analysis_id", "roadmap_order"),
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    skill: Mapped[str] = mapped_column(String(120), nullable=False)
    gap_type: Mapped[GapType] = mapped_column(str_enum(GapType, "gap_type"), nullable=False)
    priority: Mapped[Priority] = mapped_column(str_enum(Priority, "priority"), nullable=False)
    why_it_matters: Mapped[str | None] = mapped_column(Text)
    learning_resources: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    project_ideas: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # Always presented to users as an estimate.
    effort_estimate: Mapped[str | None] = mapped_column(String(120))
    roadmap_order: Mapped[int] = mapped_column(Integer, nullable=False)


class Recommendation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "recommendations"
    __table_args__ = (_analysis_child_fk(), Index(None, "analysis_id", "priority"))

    analysis_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    category: Mapped[RecommendationCategory] = mapped_column(
        str_enum(RecommendationCategory, "recommendation_category"), nullable=False
    )
    priority: Mapped[Priority] = mapped_column(str_enum(Priority, "priority"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    related_skill: Mapped[str | None] = mapped_column(String(120))
