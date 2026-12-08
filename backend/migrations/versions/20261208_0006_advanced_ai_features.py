"""Advanced AI features: roadmaps, interview question bank, mock interview sessions.

* roadmaps + roadmap_milestones (owner-scoped; milestones unique per level/title).
* interview_questions: 19 categories (old placeholder values are mapped; no API ever
  wrote them), follow-up questions, generation source.
* interview_sessions: role, category, difficulty, duration, follow-up budget, plan.
* interview_responses: per-criterion evaluation, status machine (an unanswered or
  skipped question can never carry a score), follow-up linkage.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08 21:28:43.864074

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "roadmaps",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("analysis_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("target_role", sa.String(length=200), nullable=True),
        sa.Column("candidate_level", sa.String(length=32), nullable=True),
        sa.Column(
            "summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["analyses.id"],
            name=op.f("fk_roadmaps_analysis_id_analyses"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_roadmaps_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_roadmaps")),
        sa.UniqueConstraint("id", "user_id", name=op.f("uq_roadmaps_id_user_id")),
        sa.UniqueConstraint("user_id", "analysis_id", name=op.f("uq_roadmaps_user_id_analysis_id")),
    )
    op.create_index(
        "ix_roadmaps_user_id_created_at",
        "roadmaps",
        ["user_id", sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_table(
        "roadmap_milestones",
        sa.Column("roadmap_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("skill", sa.String(length=120), nullable=False),
        sa.Column("skill_key", sa.String(length=64), nullable=True),
        sa.Column(
            "level",
            sa.Enum(
                "beginner",
                "intermediate",
                "advanced",
                name="milestone_level",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "priority",
            sa.Enum(
                "high",
                "medium",
                "low",
                name="priority",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("title_key", sa.String(length=200), nullable=False),
        sa.Column(
            "objectives",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("current_evidence", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "exercises",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("project", sa.Text(), nullable=True),
        sa.Column("estimated_hours", sa.Integer(), nullable=True),
        sa.Column(
            "resources",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "completed",
                name="milestone_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="open",
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "source",
            sa.Enum(
                "llm",
                "template",
                "user",
                name="generation_source",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)",
            name=op.f("ck_roadmap_milestones_completed_at_matches"),
        ),
        sa.CheckConstraint(
            "estimated_hours IS NULL OR estimated_hours BETWEEN 1 AND 500",
            name=op.f("ck_roadmap_milestones_estimated_hours_range"),
        ),
        sa.ForeignKeyConstraint(
            ["roadmap_id", "user_id"],
            ["roadmaps.id", "roadmaps.user_id"],
            name=op.f("fk_roadmap_milestones_roadmap_id_user_id_roadmaps"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_roadmap_milestones")),
        sa.UniqueConstraint(
            "roadmap_id",
            "level",
            "title_key",
            name=op.f("uq_roadmap_milestones_roadmap_id_level_title_key"),
        ),
    )
    op.create_index(
        op.f("ix_roadmap_milestones_roadmap_id_order_index"),
        "roadmap_milestones",
        ["roadmap_id", "order_index"],
        unique=False,
    )
    op.create_index(
        op.f("ix_roadmap_milestones_user_id"), "roadmap_milestones", ["user_id"], unique=False
    )
    op.add_column(
        "interview_questions",
        sa.Column(
            "follow_up_questions",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )
    op.add_column(
        "interview_questions",
        sa.Column(
            "source",
            sa.Enum(
                "llm",
                "template",
                "user",
                name="generation_source",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="template",
            nullable=False,
        ),
    )
    op.add_column(
        "interview_responses",
        sa.Column(
            "kind",
            sa.Enum(
                "question",
                "follow_up",
                name="response_kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="question",
            nullable=False,
        ),
    )
    op.add_column("interview_responses", sa.Column("parent_response_id", sa.UUID(), nullable=True))
    op.add_column(
        "interview_responses",
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "evaluated",
                "evaluation_failed",
                "skipped",
                name="response_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="pending",
            nullable=False,
        ),
    )
    op.add_column(
        "interview_responses",
        sa.Column(
            "category",
            sa.Enum(
                "dsa",
                "cpp",
                "java",
                "python",
                "javascript",
                "react",
                "nextjs",
                "nodejs",
                "fastapi",
                "sql",
                "dbms",
                "operating_systems",
                "computer_networks",
                "system_design",
                "ai_ml",
                "rag_llm",
                "project",
                "hr",
                "behavioral",
                name="question_category",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "interview_responses",
        sa.Column(
            "difficulty",
            sa.Enum(
                "easy",
                "medium",
                "hard",
                name="difficulty",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.add_column("interview_responses", sa.Column("topic", sa.String(length=120), nullable=True))
    op.add_column(
        "interview_responses",
        sa.Column(
            "expected_concepts",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )
    op.add_column(
        "interview_responses",
        sa.Column(
            "criterion_scores",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("interview_responses", sa.Column("overall_score", sa.Float(), nullable=True))
    op.add_column(
        "interview_responses",
        sa.Column(
            "weaknesses",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )
    op.add_column(
        "interview_responses",
        sa.Column(
            "missing_concepts",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )
    op.add_column("interview_responses", sa.Column("example_answer", sa.Text(), nullable=True))
    op.add_column(
        "interview_responses",
        sa.Column(
            "evaluation_source",
            sa.Enum(
                "llm",
                "template",
                "user",
                name="generation_source",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "interview_responses",
        sa.Column(
            "evaluation_flags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )
    op.add_column(
        "interview_responses",
        sa.Column("evaluation_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "interview_responses", sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "interview_responses", sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        op.f("ix_interview_responses_session_id_status"),
        "interview_responses",
        ["session_id", "status"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_interview_responses_parent_response_id_interview_responses"),
        "interview_responses",
        "interview_responses",
        ["parent_response_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("interview_sessions", sa.Column("job_description_id", sa.UUID(), nullable=True))
    op.add_column(
        "interview_sessions",
        sa.Column("target_role", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "interview_sessions",
        sa.Column(
            "category",
            sa.Enum(
                "dsa",
                "cpp",
                "java",
                "python",
                "javascript",
                "react",
                "nextjs",
                "nodejs",
                "fastapi",
                "sql",
                "dbms",
                "operating_systems",
                "computer_networks",
                "system_design",
                "ai_ml",
                "rag_llm",
                "project",
                "hr",
                "behavioral",
                name="question_category",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "interview_sessions",
        sa.Column(
            "difficulty",
            sa.Enum(
                "easy",
                "medium",
                "hard",
                name="difficulty",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="medium",
            nullable=False,
        ),
    )
    op.add_column(
        "interview_sessions",
        sa.Column("duration_minutes", sa.Integer(), server_default=sa.text("30"), nullable=False),
    )
    op.add_column(
        "interview_sessions",
        sa.Column("max_follow_ups", sa.Integer(), server_default=sa.text("2"), nullable=False),
    )
    op.add_column(
        "interview_sessions",
        sa.Column(
            "question_plan",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_foreign_key(
        op.f("fk_interview_sessions_job_description_id_job_descriptions"),
        "interview_sessions",
        "job_descriptions",
        ["job_description_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- question categories: 9 placeholders -> the 19 supported categories
    op.drop_constraint("ck_interview_questions_question_category", "interview_questions")
    op.execute(
        "UPDATE interview_questions SET category = CASE category "
        "WHEN 'technical' THEN 'system_design' WHEN 'language' THEN 'python' "
        "WHEN 'framework' THEN 'fastapi' WHEN 'database' THEN 'dbms' ELSE category END"
    )
    op.create_check_constraint(
        op.f("ck_interview_questions_question_category"),
        "interview_questions",
        "category IN ('dsa', 'cpp', 'java', 'python', 'javascript', 'react', 'nextjs', 'nodejs', 'fastapi', 'sql', 'dbms', 'operating_systems', 'computer_networks', 'system_design', 'ai_ml', 'rag_llm', 'project', 'hr', 'behavioral')",
    )
    # --- session / response invariants
    op.drop_constraint("ck_interview_sessions_current_index_range", "interview_sessions")
    op.create_check_constraint(
        op.f("ck_interview_sessions_current_index_range"),
        "interview_sessions",
        "current_index >= 0",
    )
    op.create_check_constraint(
        op.f("ck_interview_sessions_duration_range"),
        "interview_sessions",
        "duration_minutes BETWEEN 5 AND 120",
    )
    op.create_check_constraint(
        op.f("ck_interview_sessions_max_follow_ups_range"),
        "interview_sessions",
        "max_follow_ups BETWEEN 0 AND 10",
    )
    op.create_check_constraint(
        op.f("ck_interview_responses_overall_score_range"),
        "interview_responses",
        "overall_score IS NULL OR (overall_score >= 0 AND overall_score <= 10)",
    )
    op.create_check_constraint(
        op.f("ck_interview_responses_score_only_when_evaluated"),
        "interview_responses",
        "status = 'evaluated' OR overall_score IS NULL",
    )
    op.create_check_constraint(
        op.f("ck_interview_responses_answer_required_unless_pending"),
        "interview_responses",
        "status IN ('pending', 'skipped') OR answer_text IS NOT NULL",
    )


def downgrade() -> None:
    """Downgrade schema."""

    op.drop_constraint(
        "ck_interview_responses_answer_required_unless_pending", "interview_responses"
    )
    op.drop_constraint("ck_interview_responses_score_only_when_evaluated", "interview_responses")
    op.drop_constraint("ck_interview_responses_overall_score_range", "interview_responses")
    op.drop_constraint("ck_interview_sessions_max_follow_ups_range", "interview_sessions")
    op.drop_constraint("ck_interview_sessions_duration_range", "interview_sessions")
    op.drop_constraint("ck_interview_sessions_current_index_range", "interview_sessions")
    op.create_check_constraint(
        op.f("ck_interview_sessions_current_index_range"),
        "interview_sessions",
        "current_index >= 0 AND current_index <= max_questions",
    )
    op.drop_constraint("ck_interview_questions_question_category", "interview_questions")
    op.execute(
        "UPDATE interview_questions SET category = CASE "
        "WHEN category IN ('cpp', 'java', 'python', 'javascript') THEN 'language' "
        "WHEN category IN ('react', 'nextjs', 'nodejs', 'fastapi') THEN 'framework' "
        "WHEN category IN ('sql', 'dbms') THEN 'database' "
        "WHEN category IN ('operating_systems', 'computer_networks', 'ai_ml', 'rag_llm') "
        "THEN 'technical' ELSE category END"
    )
    op.create_check_constraint(
        op.f("ck_interview_questions_question_category"),
        "interview_questions",
        "category IN ('technical', 'dsa', 'language', 'framework', 'database', 'system_design', 'project', 'hr', 'behavioral')",
    )
    op.drop_constraint(
        op.f("fk_interview_sessions_job_description_id_job_descriptions"),
        "interview_sessions",
        type_="foreignkey",
    )
    op.drop_column("interview_sessions", "question_plan")
    op.drop_column("interview_sessions", "max_follow_ups")
    op.drop_column("interview_sessions", "duration_minutes")
    op.drop_column("interview_sessions", "difficulty")
    op.drop_column("interview_sessions", "category")
    op.drop_column("interview_sessions", "target_role")
    op.drop_column("interview_sessions", "job_description_id")
    op.drop_constraint(
        op.f("fk_interview_responses_parent_response_id_interview_responses"),
        "interview_responses",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_interview_responses_session_id_status"), table_name="interview_responses"
    )
    op.drop_column("interview_responses", "evaluated_at")
    op.drop_column("interview_responses", "answered_at")
    op.drop_column("interview_responses", "evaluation_attempts")
    op.drop_column("interview_responses", "evaluation_flags")
    op.drop_column("interview_responses", "evaluation_source")
    op.drop_column("interview_responses", "example_answer")
    op.drop_column("interview_responses", "missing_concepts")
    op.drop_column("interview_responses", "weaknesses")
    op.drop_column("interview_responses", "overall_score")
    op.drop_column("interview_responses", "criterion_scores")
    op.drop_column("interview_responses", "expected_concepts")
    op.drop_column("interview_responses", "topic")
    op.drop_column("interview_responses", "difficulty")
    op.drop_column("interview_responses", "category")
    op.drop_column("interview_responses", "status")
    op.drop_column("interview_responses", "parent_response_id")
    op.drop_column("interview_responses", "kind")
    op.drop_column("interview_questions", "source")
    op.drop_column("interview_questions", "follow_up_questions")
    op.drop_index(op.f("ix_roadmap_milestones_user_id"), table_name="roadmap_milestones")
    op.drop_index(
        op.f("ix_roadmap_milestones_roadmap_id_order_index"), table_name="roadmap_milestones"
    )
    op.drop_table("roadmap_milestones")
    op.drop_index("ix_roadmaps_user_id_created_at", table_name="roadmaps")
    op.drop_table("roadmaps")
