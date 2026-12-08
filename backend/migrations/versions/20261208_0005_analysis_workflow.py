"""Analysis workflow: LangGraph checkpoint schema and a recovery index.

* Schema `langgraph` holds the LangGraph Postgres checkpointer's tables. The
  worker creates and migrates those tables itself (`AsyncPostgresSaver.setup()`);
  they are kept out of the application schema and its Alembic models.
* A partial index on unfinished analyses for the recovery cron.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08 21:10:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE = "status IN ('pending', 'processing')"


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
    op.create_index(
        "ix_analyses_unfinished",
        "analyses",
        ["status", "updated_at"],
        unique=False,
        postgresql_where=sa.text(ACTIVE),
    )


def downgrade() -> None:
    op.drop_index("ix_analyses_unfinished", table_name="analyses", postgresql_where=sa.text(ACTIVE))
    op.execute("DROP SCHEMA IF EXISTS langgraph CASCADE")
