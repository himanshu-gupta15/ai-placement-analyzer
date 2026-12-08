from __future__ import annotations

import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import DocumentType, SectionType


class DocumentChunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A chunk of a resume or JD plus its embedding.

    `embedding` is deliberately unsized (see app.db.vector): the dimension is
    recorded per row and enforced by `ck_document_chunks_embedding_consistent`.
    The per-dimension HNSW indexes are managed outside the ORM metadata.
    """

    __tablename__ = "document_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resume_version_id", "user_id"],
            ["resume_versions.id", "resume_versions.user_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["job_description_id", "user_id"],
            ["job_descriptions.id", "job_descriptions.user_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "(document_type = 'resume' AND resume_version_id IS NOT NULL "
            "AND job_description_id IS NULL) OR "
            "(document_type = 'job_description' AND job_description_id IS NOT NULL "
            "AND resume_version_id IS NULL)",
            name="document_reference",
        ),
        CheckConstraint(
            "(embedding IS NULL AND embedding_dim IS NULL AND embedding_model IS NULL) OR "
            "(embedding IS NOT NULL AND embedding_dim IS NOT NULL "
            "AND embedding_model IS NOT NULL AND vector_dims(embedding) = embedding_dim)",
            name="embedding_consistent",
        ),
        CheckConstraint("char_start <= char_end", name="char_range_valid"),
        UniqueConstraint("resume_version_id", "chunk_index"),
        UniqueConstraint("job_description_id", "chunk_index"),
        Index(None, "user_id", "document_type", "resume_version_id"),
        Index(None, "user_id", "document_type", "job_description_id"),
        Index(None, "embedding_model", "embedding_dim"),
        # Re-use of vectors already computed for identical text (same owner and model).
        Index(None, "user_id", "content_hash", "embedding_model"),
        Index("ix_document_chunks_content_tsv", "content_tsv", postgresql_using="gin"),
        CheckConstraint(
            "page_start IS NULL OR page_end IS NULL OR page_start <= page_end",
            name="page_range_valid",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    document_type: Mapped[DocumentType] = mapped_column(
        str_enum(DocumentType, "document_type"), nullable=False
    )
    resume_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    job_description_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    section_type: Mapped[SectionType | None] = mapped_column(str_enum(SectionType, "section_type"))
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int | None] = mapped_column(Integer)
    section_name: Mapped[str | None] = mapped_column(String(120))
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    # SHA-256 of the exact text that was embedded (section name + content).
    content_hash: Mapped[str | None] = mapped_column(String(64))
    # Maintained by PostgreSQL for keyword retrieval (hybrid search).
    content_tsv: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', coalesce(section_name, '') || ' ' || content)", persisted=True
        ),
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector())
    embedding_dim: Mapped[int | None] = mapped_column(Integer)
    embedding_model: Mapped[str | None] = mapped_column(String(160))
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
