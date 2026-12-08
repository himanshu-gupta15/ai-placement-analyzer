from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import ExtractionStatus, SectionType


class Resume(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A logical resume (e.g. "Backend resume") with one or more uploaded versions."""

    __tablename__ = "resumes"
    __table_args__ = (
        UniqueConstraint("user_id", "title"),
        # Target for composite FKs that guarantee children belong to the same user.
        UniqueConstraint("id", "user_id"),
    )

    # Indexed by uq_resumes_user_id_title (user_id is its leading column).
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "resume_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_resumes_current_version_id_resume_versions",
        ),
    )


class ResumeVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One uploaded file. The original lives in file storage; extracted text lives here."""

    __tablename__ = "resume_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resume_id", "user_id"], ["resumes.id", "resumes.user_id"], ondelete="CASCADE"
        ),
        UniqueConstraint("resume_id", "version_number"),
        UniqueConstraint("id", "user_id"),
        Index(None, "user_id", "sha256"),
        CheckConstraint("version_number >= 1", name="version_number_positive"),
        CheckConstraint("file_size > 0", name="file_size_positive"),
    )

    resume_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(127), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    extraction_status: Mapped[ExtractionStatus] = mapped_column(
        str_enum(ExtractionStatus, "extraction_status"),
        nullable=False,
        default=ExtractionStatus.PENDING,
        server_default=ExtractionStatus.PENDING.value,
    )
    extraction_error_code: Mapped[str | None] = mapped_column(String(64))
    raw_text: Mapped[str | None] = mapped_column(Text)
    normalized_text: Mapped[str | None] = mapped_column(Text)
    normalized_text_sha256: Mapped[str | None] = mapped_column(String(64))
    # Contact details and parser confidence only; sections live in resume_sections.
    parsed: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    parser_version: Mapped[str | None] = mapped_column(String(32))


class ResumeSection(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "resume_sections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resume_version_id", "user_id"],
            ["resume_versions.id", "resume_versions.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("resume_version_id", "order_index"),
        Index(None, "resume_version_id", "section_type"),
        CheckConstraint(
            "char_start IS NULL OR char_end IS NULL OR char_start <= char_end",
            name="char_range_valid",
        ),
    )

    resume_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    section_type: Mapped[SectionType] = mapped_column(
        str_enum(SectionType, "section_type"), nullable=False
    )
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    heading_raw: Mapped[str | None] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
