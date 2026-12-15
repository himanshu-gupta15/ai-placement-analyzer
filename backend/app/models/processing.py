"""Columns and tables shared by processed documents (resume versions and JDs)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.db.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import DocumentType, EmbeddingStatus, ProcessingStatus


class ProcessingStateMixin:
    """State machine + checkpoint columns for background document processing."""

    @declared_attr
    @classmethod
    def status(cls) -> Mapped[ProcessingStatus]:
        return mapped_column(
            str_enum(ProcessingStatus, "processing_status"),
            nullable=False,
            default=ProcessingStatus.UPLOADED,
            server_default=ProcessingStatus.UPLOADED.value,
        )

    processing_stage: Mapped[str | None] = mapped_column(String(32))
    error_code: Mapped[str | None] = mapped_column(String(64))
    # Safe, user-facing explanation; never contains stack traces or provider output.
    error_message: Mapped[str | None] = mapped_column(String(500))
    retryable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    # Incremented on every dispatch; part of the queue job id so a deliberate
    # re-dispatch is never mistaken for a duplicate of an earlier job.
    processing_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A worker owns a `processing` row until the lease expires; a crashed
    # worker's row is reclaimed after that.
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_job_id: Mapped[str | None] = mapped_column(String(128))
    # Per page: number, char_start/char_end in normalized_text, flags.
    pages: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # Extractor/model/prompt versions, warnings and verification stats.
    extraction_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class EmbeddingStateMixin:
    """Chunking + embedding state; runs after processing completes (see app.services.indexing).

    NULL status means "not indexed yet" (the document has not finished processing).
    `embedding_model`/`embedding_dim`/`embedding_text_sha256` describe the chunks
    currently stored, so a model or text change is detectable.
    """

    @declared_attr
    @classmethod
    def embedding_status(cls) -> Mapped[EmbeddingStatus | None]:
        return mapped_column(str_enum(EmbeddingStatus, "embedding_status"))

    embedding_model: Mapped[str | None] = mapped_column(String(160))
    embedding_dim: Mapped[int | None] = mapped_column(Integer)
    embedding_text_sha256: Mapped[str | None] = mapped_column(String(64))
    embedding_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    embedding_error: Mapped[str | None] = mapped_column(String(64))
    embedding_queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chunk_count: Mapped[int | None] = mapped_column(Integer)


def processing_indexes(table: str) -> tuple[Any, ...]:
    return (
        # The recovery sweeper scans only unfinished rows.
        Index(
            f"ix_{table}_unfinished",
            "status",
            "queued_at",
            postgresql_where=text("status IN ('uploaded', 'pending', 'processing')"),
        ),
        CheckConstraint("attempt_count >= 0", name="attempt_count_non_negative"),
        Index(
            f"ix_{table}_embedding_unfinished",
            "embedding_status",
            "embedding_queued_at",
            postgresql_where=text("embedding_status IN ('pending', 'processing')"),
        ),
    )


class DocumentProcessingError(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """History of processing failures (transient ones included) for diagnosis."""

    __tablename__ = "document_processing_errors"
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
        Index(None, "resume_version_id"),
        Index(None, "job_description_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_type: Mapped[DocumentType] = mapped_column(
        str_enum(DocumentType, "document_type"), nullable=False
    )
    resume_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    job_description_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str | None] = mapped_column(String(32))
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    transient: Mapped[bool] = mapped_column(Boolean, nullable=False)


class FileDeletion(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Transactional outbox for physical file deletion.

    Rows are written in the same transaction that deletes (or, for upload
    intents, will adopt) the database record, and are removed once the object
    is gone from storage. No user FK: rows must outlive the account they
    belonged to. Only the generated storage key is kept (no names, no content).
    """

    __tablename__ = "file_deletions"

    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    # Upload intents become due only after a grace period; deletions immediately.
    not_before: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()"), index=True
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(String(64))


class StoredFile(Base):
    """File contents when STORAGE_BACKEND=database; used only by `app.storage.database`.

    No user FK, like every storage backend: files are owned through the document that
    holds the key, and removed through the `file_deletions` outbox.
    """

    __tablename__ = "stored_files"

    key: Mapped[str] = mapped_column(String(512), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
