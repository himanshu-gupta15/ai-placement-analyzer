from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import (
    ExperienceLevel,
    ExtractionStatus,
    JobSource,
    RequirementCategory,
    RequirementSource,
)


class JobDescription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "job_descriptions"
    __table_args__ = (
        UniqueConstraint("id", "user_id"),
        Index("ix_job_descriptions_user_id_created_at", "user_id", sql_text("created_at DESC")),
        CheckConstraint("requirements_revision >= 1", name="requirements_revision_positive"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(200))
    experience_level: Mapped[ExperienceLevel] = mapped_column(
        str_enum(ExperienceLevel, "experience_level"),
        nullable=False,
        default=ExperienceLevel.UNSPECIFIED,
        server_default=ExperienceLevel.UNSPECIFIED.value,
    )
    seniority_inferred: Mapped[ExperienceLevel | None] = mapped_column(
        str_enum(ExperienceLevel, "seniority_inferred")
    )
    source: Mapped[JobSource] = mapped_column(str_enum(JobSource, "job_source"), nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    storage_key: Mapped[str | None] = mapped_column(String(512), unique=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str | None] = mapped_column(Text)
    # Incremented on every user edit of the requirement list; part of the analysis input hash.
    requirements_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=sql_text("1")
    )
    extraction_status: Mapped[ExtractionStatus] = mapped_column(
        str_enum(ExtractionStatus, "extraction_status"),
        nullable=False,
        default=ExtractionStatus.PENDING,
        server_default=ExtractionStatus.PENDING.value,
    )
    extraction_error_code: Mapped[str | None] = mapped_column(String(64))


class JobRequirement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One requirement per row so users can edit, add or remove them individually."""

    __tablename__ = "job_requirements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_description_id", "user_id"],
            ["job_descriptions.id", "job_descriptions.user_id"],
            ondelete="CASCADE",
        ),
        Index(None, "job_description_id", "category"),
        CheckConstraint("min_years IS NULL OR min_years >= 0", name="min_years_non_negative"),
    )

    job_description_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    category: Mapped[RequirementCategory] = mapped_column(
        str_enum(RequirementCategory, "requirement_category"), nullable=False
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_skill: Mapped[str | None] = mapped_column(String(120))
    min_years: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[RequirementSource] = mapped_column(
        str_enum(RequirementSource, "requirement_source"),
        nullable=False,
        default=RequirementSource.EXTRACTED,
        server_default=RequirementSource.EXTRACTED.value,
    )
    is_deleted_by_user: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
