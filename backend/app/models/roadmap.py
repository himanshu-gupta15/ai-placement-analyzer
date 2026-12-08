"""Personalized learning roadmaps and their milestones."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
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
    GenerationSource,
    MilestoneLevel,
    MilestoneStatus,
    Priority,
)


class Roadmap(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "roadmaps"
    __table_args__ = (
        UniqueConstraint("id", "user_id"),
        # One roadmap per analysis (creating it again returns the existing one).
        UniqueConstraint("user_id", "analysis_id"),
        Index("ix_roadmaps_user_id_created_at", "user_id", text("created_at DESC")),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("analyses.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    target_role: Mapped[str | None] = mapped_column(String(200))
    candidate_level: Mapped[str | None] = mapped_column(String(32))
    # How the roadmap was built (catalog version, inputs), for transparency.
    summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class RoadmapMilestone(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "roadmap_milestones"
    __table_args__ = (
        ForeignKeyConstraint(
            ["roadmap_id", "user_id"], ["roadmaps.id", "roadmaps.user_id"], ondelete="CASCADE"
        ),
        # title_key = casefolded, whitespace-collapsed title: no duplicate milestones.
        UniqueConstraint("roadmap_id", "level", "title_key"),
        Index(None, "roadmap_id", "order_index"),
        CheckConstraint(
            "estimated_hours IS NULL OR estimated_hours BETWEEN 1 AND 500",
            name="estimated_hours_range",
        ),
        CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)", name="completed_at_matches"
        ),
    )

    roadmap_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    skill: Mapped[str] = mapped_column(String(120), nullable=False)
    skill_key: Mapped[str | None] = mapped_column(String(64))
    level: Mapped[MilestoneLevel] = mapped_column(
        str_enum(MilestoneLevel, "milestone_level"), nullable=False
    )
    priority: Mapped[Priority] = mapped_column(str_enum(Priority, "priority"), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    title_key: Mapped[str] = mapped_column(String(200), nullable=False)
    objectives: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    current_evidence: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    exercises: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    project: Mapped[str | None] = mapped_column(Text)
    estimated_hours: Mapped[int | None] = mapped_column(Integer)
    resources: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    status: Mapped[MilestoneStatus] = mapped_column(
        str_enum(MilestoneStatus, "milestone_status"),
        nullable=False,
        default=MilestoneStatus.OPEN,
        server_default=MilestoneStatus.OPEN.value,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[GenerationSource] = mapped_column(
        str_enum(GenerationSource, "generation_source"), nullable=False
    )
