"""RAG indexing: chunk metadata, keyword search column, embedding state.

* document_chunks: section name, page range, content hash (vector re-use and
  duplicate detection) and a generated `tsvector` (GIN-indexed) for hybrid
  keyword retrieval.
* resume_versions / job_descriptions: embedding state (separate from
  processing, so an embedding outage never fails a document). Documents that
  already finished processing are marked `pending` so the indexing recovery
  cron embeds them.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-08 19:44:40.832248

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("resume_versions", "job_descriptions")
EMBEDDING_STATUS_VALUES = ("pending", "processing", "completed", "failed")
UNFINISHED = "embedding_status IN ('pending', 'processing')"
TSV = "to_tsvector('english', coalesce(section_name, '') || ' ' || content)"


def upgrade() -> None:
    op.add_column("document_chunks", sa.Column("section_name", sa.String(120), nullable=True))
    op.add_column("document_chunks", sa.Column("page_start", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("page_end", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("content_hash", sa.String(64), nullable=True))
    op.add_column(
        "document_chunks",
        sa.Column("content_tsv", postgresql.TSVECTOR(), sa.Computed(TSV, persisted=True)),
    )
    op.create_check_constraint(
        op.f("ck_document_chunks_page_range_valid"),
        "document_chunks",
        "page_start IS NULL OR page_end IS NULL OR page_start <= page_end",
    )
    op.create_index(
        "ix_document_chunks_content_tsv",
        "document_chunks",
        ["content_tsv"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        op.f("ix_document_chunks_user_id_content_hash_embedding_model"),
        "document_chunks",
        ["user_id", "content_hash", "embedding_model"],
        unique=False,
    )

    for table in TABLES:
        op.add_column(table, sa.Column("embedding_status", sa.String(32), nullable=True))
        op.add_column(table, sa.Column("embedding_model", sa.String(160), nullable=True))
        op.add_column(table, sa.Column("embedding_dim", sa.Integer(), nullable=True))
        op.add_column(table, sa.Column("embedding_text_sha256", sa.String(64), nullable=True))
        op.add_column(
            table,
            sa.Column(
                "embedding_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
            ),
        )
        op.add_column(table, sa.Column("embedding_error", sa.String(64), nullable=True))
        for column in ("embedding_queued_at", "embedding_started_at", "embedded_at"):
            op.add_column(table, sa.Column(column, sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("chunk_count", sa.Integer(), nullable=True))
        op.create_check_constraint(
            op.f(f"ck_{table}_embedding_status"),
            table,
            "embedding_status IN (" + ", ".join(f"'{v}'" for v in EMBEDDING_STATUS_VALUES) + ")",
        )
        op.create_index(
            f"ix_{table}_embedding_unfinished",
            table,
            ["embedding_status", "embedding_queued_at"],
            unique=False,
            postgresql_where=sa.text(UNFINISHED),
        )
        # Index everything that already finished processing.
        op.execute(
            f"UPDATE {table} SET embedding_status = 'pending' "
            "WHERE status = 'completed' AND normalized_text IS NOT NULL"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_index(
            f"ix_{table}_embedding_unfinished",
            table_name=table,
            postgresql_where=sa.text(UNFINISHED),
        )
        op.drop_constraint(op.f(f"ck_{table}_embedding_status"), table, type_="check")
        for column in (
            "chunk_count",
            "embedded_at",
            "embedding_started_at",
            "embedding_queued_at",
            "embedding_error",
            "embedding_attempts",
            "embedding_text_sha256",
            "embedding_dim",
            "embedding_model",
            "embedding_status",
        ):
            op.drop_column(table, column)
    op.drop_index(
        op.f("ix_document_chunks_user_id_content_hash_embedding_model"),
        table_name="document_chunks",
    )
    op.drop_index(
        "ix_document_chunks_content_tsv", table_name="document_chunks", postgresql_using="gin"
    )
    op.drop_constraint(
        op.f("ck_document_chunks_page_range_valid"), "document_chunks", type_="check"
    )
    for column in ("content_tsv", "content_hash", "page_end", "page_start", "section_name"):
        op.drop_column("document_chunks", column)
