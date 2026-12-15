"""Room for real model names in resume_versions.parser_version ("<model>:<prompt version>").

At 32 characters, resume processing failed for models such as gemini-3.5-flash-lite.
Widening a varchar only changes the catalog; the table is not rewritten.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-15 17:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "resume_versions",
        "parser_version",
        existing_type=sa.String(length=32),
        type_=sa.String(length=160),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "resume_versions",
        "parser_version",
        existing_type=sa.String(length=160),
        type_=sa.String(length=32),
        existing_nullable=True,
        postgresql_using="left(parser_version, 32)",
    )
