from __future__ import annotations

import uuid
from typing import Any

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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import (
    ExperienceLevel,
    JobSource,
    Provenance,
    RequirementCategory,
    RequirementSource,
)
from app.models.processing import (
    EmbeddingStateMixin,
    ProcessingStateMixin,
    processing_indexes,
)


class JobDescription(
    ProcessingStateMixin, EmbeddingStateMixin, UUIDPrimaryKeyMixin, TimestampMixin, Base
):
    __tablename__ = "job_descriptions"
    __table_args__ = (
        UniqueConstraint("id", "user_id"),
        Index("ix_job_descriptions_user_id_created_at", "user_id", sql_text("created_at DESC")),
        CheckConstraint("requirements_revision >= 1", name="requirements_revision_positive"),
        # A file-sourced JD always has its stored file and file metadata; a pasted
        # JD always has its text.
        CheckConstraint(
            "source <> 'file' OR (storage_key IS NOT NULL AND sha256 IS NOT NULL "
            "AND mime_type IS NOT NULL AND file_size IS NOT NULL)",
            name="file_source_has_file",
        ),
        CheckConstraint("source <> 'paste' OR raw_text IS NOT NULL", name="paste_has_text"),
        CheckConstraint("file_size IS NULL OR file_size > 0", name="file_size_positive"),
        Index(None, "user_id", "sha256"),
        *processing_indexes("job_descriptions"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Null until the user names it or extraction finds a title in the document.
    title: Mapped[str | None] = mapped_column(String(200))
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
    mime_type: Mapped[str | None] = mapped_column(String(127))
    file_size: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64))
    page_count: Mapped[int | None] = mapped_column(Integer)
    # Pasted text, or the text extracted from the file once processed.
    raw_text: Mapped[str | None] = mapped_column(Text)
    normalized_text: Mapped[str | None] = mapped_column(Text)
    normalized_text_sha256: Mapped[str | None] = mapped_column(String(64))
    # Verified structured extraction (schema "job.v1") with evidence spans.
    parsed: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    # Incremented on every user edit of the requirement list; part of the analysis input hash.
    requirements_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=sql_text("1")
    )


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
    # Where the requirement was found ({quote, char_start, char_end, page});
    # null for requirements the user added.
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    provenance: Mapped[Provenance | None] = mapped_column(str_enum(Provenance, "provenance"))
