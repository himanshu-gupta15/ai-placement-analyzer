"""document processing pipeline

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08 16:49:39.174249

* resume_versions / job_descriptions: processing state machine (status, stage,
  error, retryable, attempts, lease, timestamps), page map and extraction
  metadata. The old ``extraction_status`` values are carried over:
  pending -> uploaded, succeeded -> completed, failed -> failed,
  ocr_required -> failed with error_code OCR_REQUIRED.
* job_descriptions: file metadata, normalized text hash and structured result;
  ``title`` and ``raw_text`` become nullable (unknown until a file is processed).
* job_requirements: evidence span and provenance.
* New tables: document_processing_errors (failure history) and file_deletions
  (outbox for physical file deletion).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROCESSED_TABLES = ("resume_versions", "job_descriptions")
STATUS_VALUES = ("uploaded", "pending", "processing", "completed", "failed")
UNFINISHED = "status IN ('uploaded', 'pending', 'processing')"


def _processing_columns() -> list[sa.Column]:  # type: ignore[type-arg]
    return [
        sa.Column("processing_stage", sa.String(length=32), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("retryable", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "processing_generation", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_job_id", sa.String(length=128), nullable=True),
        sa.Column(
            "pages",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "extraction_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "file_deletions",
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column(
            "not_before",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.String(length=64), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_file_deletions")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_file_deletions_storage_key")),
    )
    op.create_index(
        op.f("ix_file_deletions_not_before"), "file_deletions", ["not_before"], unique=False
    )

    # --- processing state on both document tables -------------------------------
    for table in PROCESSED_TABLES:
        for column in _processing_columns():
            op.add_column(table, column)
        op.add_column(
            table,
            sa.Column(
                "status",
                sa.String(length=32),
                server_default="uploaded",
                nullable=False,
            ),
        )
        op.alter_column(table, "extraction_error_code", new_column_name="error_code")
        op.execute(
            f"""
            UPDATE {table} SET
              status = CASE extraction_status
                         WHEN 'succeeded' THEN 'completed'
                         WHEN 'failed' THEN 'failed'
                         WHEN 'ocr_required' THEN 'failed'
                         ELSE 'uploaded' END,
              error_code = CASE WHEN extraction_status = 'ocr_required'
                                THEN 'OCR_REQUIRED' ELSE error_code END
            """
        )
        op.drop_column(table, "extraction_status")  # also drops its CHECK constraint
        op.create_check_constraint(
            op.f(f"ck_{table}_processing_status"),
            table,
            "status IN (" + ", ".join(f"'{v}'" for v in STATUS_VALUES) + ")",
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_attempt_count_non_negative"), table, "attempt_count >= 0"
        )
        op.create_index(
            f"ix_{table}_unfinished",
            table,
            ["status", "queued_at"],
            unique=False,
            postgresql_where=sa.text(UNFINISHED),
        )

    # --- job descriptions: file metadata and structured result -------------------
    op.add_column("job_descriptions", sa.Column("mime_type", sa.String(length=127)))
    op.add_column("job_descriptions", sa.Column("file_size", sa.Integer()))
    op.add_column("job_descriptions", sa.Column("sha256", sa.String(length=64)))
    op.add_column("job_descriptions", sa.Column("page_count", sa.Integer()))
    op.add_column("job_descriptions", sa.Column("normalized_text_sha256", sa.String(length=64)))
    op.add_column(
        "job_descriptions",
        sa.Column(
            "parsed",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.alter_column("job_descriptions", "title", existing_type=sa.String(200), nullable=True)
    op.alter_column("job_descriptions", "raw_text", existing_type=sa.Text(), nullable=True)
    op.create_index(
        op.f("ix_job_descriptions_user_id_sha256"),
        "job_descriptions",
        ["user_id", "sha256"],
        unique=False,
    )
    op.create_check_constraint(
        op.f("ck_job_descriptions_file_source_has_file"),
        "job_descriptions",
        "source <> 'file' OR (storage_key IS NOT NULL AND sha256 IS NOT NULL "
        "AND mime_type IS NOT NULL AND file_size IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_job_descriptions_paste_has_text"),
        "job_descriptions",
        "source <> 'paste' OR raw_text IS NOT NULL",
    )
    op.create_check_constraint(
        op.f("ck_job_descriptions_file_size_positive"),
        "job_descriptions",
        "file_size IS NULL OR file_size > 0",
    )

    op.add_column(
        "job_requirements",
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "job_requirements",
        sa.Column(
            "provenance",
            sa.Enum(
                "explicit",
                "inferred",
                name="provenance",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )

    # --- processing failure history --------------------------------------------
    op.create_table(
        "document_processing_errors",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "document_type",
            sa.Enum(
                "resume",
                "job_description",
                name="document_type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("resume_version_id", sa.UUID(), nullable=True),
        sa.Column("job_description_id", sa.UUID(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=False),
        sa.Column("message", sa.String(length=500), nullable=False),
        sa.Column("transient", sa.Boolean(), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(document_type = 'resume' AND resume_version_id IS NOT NULL "
            "AND job_description_id IS NULL) OR "
            "(document_type = 'job_description' AND job_description_id IS NOT NULL "
            "AND resume_version_id IS NULL)",
            name=op.f("ck_document_processing_errors_document_reference"),
        ),
        sa.ForeignKeyConstraint(
            ["job_description_id", "user_id"],
            ["job_descriptions.id", "job_descriptions.user_id"],
            name=op.f("fk_document_processing_errors_job_description_id_user_id_job_descriptions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["resume_version_id", "user_id"],
            ["resume_versions.id", "resume_versions.user_id"],
            name=op.f("fk_document_processing_errors_resume_version_id_user_id_resume_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_document_processing_errors_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_processing_errors")),
    )
    for column in ("job_description_id", "resume_version_id", "user_id"):
        op.create_index(
            op.f(f"ix_document_processing_errors_{column}"),
            "document_processing_errors",
            [column],
            unique=False,
        )


def downgrade() -> None:
    for column in ("job_description_id", "resume_version_id", "user_id"):
        op.drop_index(
            op.f(f"ix_document_processing_errors_{column}"),
            table_name="document_processing_errors",
        )
    op.drop_table("document_processing_errors")

    op.drop_column("job_requirements", "provenance")
    op.drop_column("job_requirements", "evidence")

    op.drop_constraint(
        op.f("ck_job_descriptions_file_size_positive"), "job_descriptions", type_="check"
    )
    op.drop_constraint(
        op.f("ck_job_descriptions_paste_has_text"), "job_descriptions", type_="check"
    )
    op.drop_constraint(
        op.f("ck_job_descriptions_file_source_has_file"), "job_descriptions", type_="check"
    )
    op.drop_index(op.f("ix_job_descriptions_user_id_sha256"), table_name="job_descriptions")
    # Rows created after the upgrade may lack these; give them the old non-null shape.
    op.execute(
        "UPDATE job_descriptions SET "
        "title = COALESCE(title, original_filename, 'Untitled job'), "
        "raw_text = COALESCE(raw_text, '')"
    )
    op.alter_column("job_descriptions", "raw_text", existing_type=sa.Text(), nullable=False)
    op.alter_column("job_descriptions", "title", existing_type=sa.String(200), nullable=False)
    for column in (
        "parsed",
        "normalized_text_sha256",
        "page_count",
        "sha256",
        "file_size",
        "mime_type",
    ):
        op.drop_column("job_descriptions", column)

    for table in PROCESSED_TABLES:
        op.drop_index(f"ix_{table}_unfinished", table_name=table)
        op.drop_constraint(op.f(f"ck_{table}_attempt_count_non_negative"), table, type_="check")
        op.drop_constraint(op.f(f"ck_{table}_processing_status"), table, type_="check")
        op.add_column(
            table,
            sa.Column(
                "extraction_status",
                sa.String(length=32),
                server_default="pending",
                nullable=False,
            ),
        )
        op.execute(
            f"""
            UPDATE {table} SET extraction_status = CASE
              WHEN status = 'completed' THEN 'succeeded'
              WHEN status = 'failed' AND error_code = 'OCR_REQUIRED' THEN 'ocr_required'
              WHEN status = 'failed' THEN 'failed'
              ELSE 'pending' END
            """
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_extraction_status"),
            table,
            "extraction_status IN ('pending', 'succeeded', 'failed', 'ocr_required')",
        )
        op.alter_column(table, "error_code", new_column_name="extraction_error_code")
        op.drop_column(table, "status")
        for column in reversed(_processing_columns()):
            op.drop_column(table, column.name)

    op.drop_index(op.f("ix_file_deletions_not_before"), table_name="file_deletions")
    op.drop_table("file_deletions")
