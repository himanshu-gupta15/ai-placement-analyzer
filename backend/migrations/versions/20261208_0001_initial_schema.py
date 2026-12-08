"""initial schema

Creates all application tables, the pgvector and citext extensions, and the
HNSW index for the embedding dimension configured at migration time
(EMBEDDING_DIM). Indexes for other dimensions are added with
`python -m app.cli ensure-vector-index --dim N` (see docs/EMBEDDINGS.md).

Revision ID: 0001
Revises: 
Create Date: 2026-12-08 14:23:40.168524

"""
from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings
from app.db.vector import create_hnsw_index_sql, indexed_dimensions_sql

# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.create_table('users',
    sa.Column('email', postgresql.CITEXT(), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('full_name', sa.String(length=120), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('is_verified', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('email_verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failed_login_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('theme_preference', sa.Enum('system', 'light', 'dark', name='theme_preference', native_enum=False, create_constraint=True, length=32), server_default='system', nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email'))
    )
    op.create_table('audit_logs',
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.Column('resource_type', sa.String(length=64), nullable=True),
    sa.Column('resource_id', sa.UUID(), nullable=True),
    sa.Column('ip_address', postgresql.INET(), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_audit_logs_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs'))
    )
    op.create_index(op.f('ix_audit_logs_action_created_at'), 'audit_logs', ['action', 'created_at'], unique=False)
    op.create_index(op.f('ix_audit_logs_user_id_created_at'), 'audit_logs', ['user_id', 'created_at'], unique=False)
    op.create_table('job_descriptions',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('company_name', sa.String(length=200), nullable=True),
    sa.Column('location', sa.String(length=200), nullable=True),
    sa.Column('experience_level', sa.Enum('intern', 'entry', 'mid', 'senior', 'lead', 'unspecified', name='experience_level', native_enum=False, create_constraint=True, length=32), server_default='unspecified', nullable=False),
    sa.Column('seniority_inferred', sa.Enum('intern', 'entry', 'mid', 'senior', 'lead', 'unspecified', name='seniority_inferred', native_enum=False, create_constraint=True, length=32), nullable=True),
    sa.Column('source', sa.Enum('paste', 'file', name='job_source', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('original_filename', sa.String(length=255), nullable=True),
    sa.Column('storage_key', sa.String(length=512), nullable=True),
    sa.Column('raw_text', sa.Text(), nullable=False),
    sa.Column('normalized_text', sa.Text(), nullable=True),
    sa.Column('requirements_revision', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('extraction_status', sa.Enum('pending', 'succeeded', 'failed', 'ocr_required', name='extraction_status', native_enum=False, create_constraint=True, length=32), server_default='pending', nullable=False),
    sa.Column('extraction_error_code', sa.String(length=64), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('requirements_revision >= 1', name=op.f('ck_job_descriptions_requirements_revision_positive')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_job_descriptions_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_job_descriptions')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('uq_job_descriptions_id_user_id')),
    sa.UniqueConstraint('storage_key', name=op.f('uq_job_descriptions_storage_key'))
    )
    op.create_index('ix_job_descriptions_user_id_created_at', 'job_descriptions', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_table('password_reset_tokens',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_password_reset_tokens_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_password_reset_tokens')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_password_reset_tokens_token_hash'))
    )
    op.create_index(op.f('ix_password_reset_tokens_expires_at'), 'password_reset_tokens', ['expires_at'], unique=False)
    op.create_index(op.f('ix_password_reset_tokens_user_id'), 'password_reset_tokens', ['user_id'], unique=False)
    op.create_table('refresh_tokens',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('family_id', sa.UUID(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('replaced_by_id', sa.UUID(), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('ip_address', postgresql.INET(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['replaced_by_id'], ['refresh_tokens.id'], name=op.f('fk_refresh_tokens_replaced_by_id_refresh_tokens'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_refresh_tokens_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_refresh_tokens')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_refresh_tokens_token_hash'))
    )
    op.create_index(op.f('ix_refresh_tokens_expires_at'), 'refresh_tokens', ['expires_at'], unique=False)
    op.create_index(op.f('ix_refresh_tokens_family_id'), 'refresh_tokens', ['family_id'], unique=False)
    op.create_index(op.f('ix_refresh_tokens_user_id'), 'refresh_tokens', ['user_id'], unique=False)
    op.create_table('resumes',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('current_version_id', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_resumes_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_resumes')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('uq_resumes_id_user_id')),
    sa.UniqueConstraint('user_id', 'title', name=op.f('uq_resumes_user_id_title'))
    )
    op.create_table('job_requirements',
    sa.Column('job_description_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('category', sa.Enum('required_skill', 'preferred_skill', 'soft_skill', 'experience', 'education', 'responsibility', 'tool', name='requirement_category', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('normalized_skill', sa.String(length=120), nullable=True),
    sa.Column('min_years', sa.Integer(), nullable=True),
    sa.Column('source', sa.Enum('extracted', 'user_added', 'user_edited', name='requirement_source', native_enum=False, create_constraint=True, length=32), server_default='extracted', nullable=False),
    sa.Column('is_deleted_by_user', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('order_index', sa.Integer(), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('min_years IS NULL OR min_years >= 0', name=op.f('ck_job_requirements_min_years_non_negative')),
    sa.ForeignKeyConstraint(['job_description_id', 'user_id'], ['job_descriptions.id', 'job_descriptions.user_id'], name=op.f('fk_job_requirements_job_description_id_user_id_job_descriptions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_job_requirements'))
    )
    op.create_index(op.f('ix_job_requirements_job_description_id_category'), 'job_requirements', ['job_description_id', 'category'], unique=False)
    op.create_index(op.f('ix_job_requirements_user_id'), 'job_requirements', ['user_id'], unique=False)
    op.create_table('resume_versions',
    sa.Column('resume_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('version_number', sa.Integer(), nullable=False),
    sa.Column('original_filename', sa.String(length=255), nullable=False),
    sa.Column('storage_key', sa.String(length=512), nullable=False),
    sa.Column('mime_type', sa.String(length=127), nullable=False),
    sa.Column('file_size', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('page_count', sa.Integer(), nullable=True),
    sa.Column('extraction_status', sa.Enum('pending', 'succeeded', 'failed', 'ocr_required', name='extraction_status', native_enum=False, create_constraint=True, length=32), server_default='pending', nullable=False),
    sa.Column('extraction_error_code', sa.String(length=64), nullable=True),
    sa.Column('raw_text', sa.Text(), nullable=True),
    sa.Column('normalized_text', sa.Text(), nullable=True),
    sa.Column('normalized_text_sha256', sa.String(length=64), nullable=True),
    sa.Column('parsed', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('parser_version', sa.String(length=32), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('file_size > 0', name=op.f('ck_resume_versions_file_size_positive')),
    sa.CheckConstraint('version_number >= 1', name=op.f('ck_resume_versions_version_number_positive')),
    sa.ForeignKeyConstraint(['resume_id', 'user_id'], ['resumes.id', 'resumes.user_id'], name=op.f('fk_resume_versions_resume_id_user_id_resumes'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_resume_versions_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_resume_versions')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('uq_resume_versions_id_user_id')),
    sa.UniqueConstraint('resume_id', 'version_number', name=op.f('uq_resume_versions_resume_id_version_number')),
    sa.UniqueConstraint('storage_key', name=op.f('uq_resume_versions_storage_key'))
    )
    op.create_index(op.f('ix_resume_versions_user_id_sha256'), 'resume_versions', ['user_id', 'sha256'], unique=False)
    op.create_table('analyses',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('resume_version_id', sa.UUID(), nullable=False),
    sa.Column('job_description_id', sa.UUID(), nullable=False),
    sa.Column('status', sa.Enum('pending', 'processing', 'completed', 'failed', name='analysis_status', native_enum=False, create_constraint=True, length=32), server_default='pending', nullable=False),
    sa.Column('progress_step', sa.String(length=64), nullable=True),
    sa.Column('attempt_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('resume_text_sha256', sa.String(length=64), nullable=False),
    sa.Column('jd_requirements_revision', sa.Integer(), nullable=False),
    sa.Column('config_hash', sa.String(length=64), nullable=False),
    sa.Column('input_hash', sa.String(length=64), nullable=False),
    sa.Column('analysis_config', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('llm_provider', sa.String(length=32), nullable=False),
    sa.Column('llm_model', sa.String(length=120), nullable=False),
    sa.Column('embedding_provider', sa.String(length=32), nullable=False),
    sa.Column('embedding_model', sa.String(length=120), nullable=False),
    sa.Column('embedding_dim', sa.Integer(), nullable=False),
    sa.Column('prompt_version', sa.String(length=32), nullable=False),
    sa.Column('scoring_version', sa.String(length=32), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128), nullable=True),
    sa.Column('request_fingerprint', sa.String(length=64), nullable=True),
    sa.Column('overall_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('score_breakdown', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('confidence', sa.Enum('high', 'medium', 'low', name='confidence', native_enum=False, create_constraint=True, length=32), nullable=True),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('degraded_steps', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_message_safe', sa.String(length=500), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status <> 'completed' OR (overall_score IS NOT NULL AND completed_at IS NOT NULL)", name=op.f('ck_analyses_completed_has_result')),
    sa.CheckConstraint('embedding_dim > 0', name=op.f('ck_analyses_embedding_dim_positive')),
    sa.CheckConstraint('overall_score IS NULL OR (overall_score >= 0 AND overall_score <= 100)', name=op.f('ck_analyses_overall_score_range')),
    sa.ForeignKeyConstraint(['job_description_id', 'user_id'], ['job_descriptions.id', 'job_descriptions.user_id'], name=op.f('fk_analyses_job_description_id_user_id_job_descriptions'), ondelete='NO ACTION'),
    sa.ForeignKeyConstraint(['resume_version_id', 'user_id'], ['resume_versions.id', 'resume_versions.user_id'], name=op.f('fk_analyses_resume_version_id_user_id_resume_versions'), ondelete='NO ACTION'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_analyses_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analyses')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('uq_analyses_id_user_id'))
    )
    op.create_index('ix_analyses_user_id_created_at', 'analyses', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index(op.f('ix_analyses_user_id_input_hash_status'), 'analyses', ['user_id', 'input_hash', 'status'], unique=False)
    op.create_index('uq_analyses_user_id_idempotency_key', 'analyses', ['user_id', 'idempotency_key'], unique=True, postgresql_where=sa.text('idempotency_key IS NOT NULL'))
    op.create_index('uq_analyses_user_id_input_hash_active', 'analyses', ['user_id', 'input_hash'], unique=True, postgresql_where=sa.text("status IN ('pending', 'processing')"))
    op.create_table('document_chunks',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('document_type', sa.Enum('resume', 'job_description', name='document_type', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('resume_version_id', sa.UUID(), nullable=True),
    sa.Column('job_description_id', sa.UUID(), nullable=True),
    sa.Column('section_type', sa.Enum('contact', 'summary', 'education', 'experience', 'projects', 'skills', 'certifications', 'achievements', 'other', name='section_type', native_enum=False, create_constraint=True, length=32), nullable=True),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('char_start', sa.Integer(), nullable=False),
    sa.Column('char_end', sa.Integer(), nullable=False),
    sa.Column('token_count', sa.Integer(), nullable=True),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(), nullable=True),
    sa.Column('embedding_dim', sa.Integer(), nullable=True),
    sa.Column('embedding_model', sa.String(length=160), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(document_type = 'resume' AND resume_version_id IS NOT NULL AND job_description_id IS NULL) OR (document_type = 'job_description' AND job_description_id IS NOT NULL AND resume_version_id IS NULL)", name=op.f('ck_document_chunks_document_reference')),
    sa.CheckConstraint('(embedding IS NULL AND embedding_dim IS NULL AND embedding_model IS NULL) OR (embedding IS NOT NULL AND embedding_dim IS NOT NULL AND embedding_model IS NOT NULL AND vector_dims(embedding) = embedding_dim)', name=op.f('ck_document_chunks_embedding_consistent')),
    sa.CheckConstraint('char_start <= char_end', name=op.f('ck_document_chunks_char_range_valid')),
    sa.ForeignKeyConstraint(['job_description_id', 'user_id'], ['job_descriptions.id', 'job_descriptions.user_id'], name=op.f('fk_document_chunks_job_description_id_user_id_job_descriptions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['resume_version_id', 'user_id'], ['resume_versions.id', 'resume_versions.user_id'], name=op.f('fk_document_chunks_resume_version_id_user_id_resume_versions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_document_chunks_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_chunks')),
    sa.UniqueConstraint('job_description_id', 'chunk_index', name=op.f('uq_document_chunks_job_description_id_chunk_index')),
    sa.UniqueConstraint('resume_version_id', 'chunk_index', name=op.f('uq_document_chunks_resume_version_id_chunk_index'))
    )
    op.create_index(op.f('ix_document_chunks_embedding_model_embedding_dim'), 'document_chunks', ['embedding_model', 'embedding_dim'], unique=False)
    op.create_index(op.f('ix_document_chunks_user_id_document_type_job_description_id'), 'document_chunks', ['user_id', 'document_type', 'job_description_id'], unique=False)
    op.create_index(op.f('ix_document_chunks_user_id_document_type_resume_version_id'), 'document_chunks', ['user_id', 'document_type', 'resume_version_id'], unique=False)
    op.create_table('resume_sections',
    sa.Column('resume_version_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('section_type', sa.Enum('contact', 'summary', 'education', 'experience', 'projects', 'skills', 'certifications', 'achievements', 'other', name='section_type', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('order_index', sa.Integer(), nullable=False),
    sa.Column('heading_raw', sa.String(length=255), nullable=True),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('char_start', sa.Integer(), nullable=True),
    sa.Column('char_end', sa.Integer(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('char_start IS NULL OR char_end IS NULL OR char_start <= char_end', name=op.f('ck_resume_sections_char_range_valid')),
    sa.ForeignKeyConstraint(['resume_version_id', 'user_id'], ['resume_versions.id', 'resume_versions.user_id'], name=op.f('fk_resume_sections_resume_version_id_user_id_resume_versions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_resume_sections')),
    sa.UniqueConstraint('resume_version_id', 'order_index', name=op.f('uq_resume_sections_resume_version_id_order_index'))
    )
    op.create_index(op.f('ix_resume_sections_resume_version_id_section_type'), 'resume_sections', ['resume_version_id', 'section_type'], unique=False)
    op.create_index(op.f('ix_resume_sections_user_id'), 'resume_sections', ['user_id'], unique=False)
    op.create_table('interview_questions',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('analysis_id', sa.UUID(), nullable=True),
    sa.Column('job_description_id', sa.UUID(), nullable=True),
    sa.Column('category', sa.Enum('technical', 'dsa', 'language', 'framework', 'database', 'system_design', 'project', 'hr', 'behavioral', name='question_category', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('difficulty', sa.Enum('easy', 'medium', 'hard', name='difficulty', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('topic', sa.String(length=120), nullable=False),
    sa.Column('question', sa.Text(), nullable=False),
    sa.Column('question_hash', sa.String(length=64), nullable=False),
    sa.Column('rationale', sa.Text(), nullable=True),
    sa.Column('key_concepts', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('sample_answer', sa.Text(), nullable=True),
    sa.Column('is_saved', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('is_completed', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('generation_batch_id', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['analysis_id'], ['analyses.id'], name=op.f('fk_interview_questions_analysis_id_analyses'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['job_description_id'], ['job_descriptions.id'], name=op.f('fk_interview_questions_job_description_id_job_descriptions'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_interview_questions_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_interview_questions')),
    sa.UniqueConstraint('user_id', 'analysis_id', 'question_hash', name=op.f('uq_interview_questions_user_id_analysis_id_question_hash'), postgresql_nulls_not_distinct=True)
    )
    op.create_index(op.f('ix_interview_questions_analysis_id'), 'interview_questions', ['analysis_id'], unique=False)
    op.create_index(op.f('ix_interview_questions_user_id_category_difficulty'), 'interview_questions', ['user_id', 'category', 'difficulty'], unique=False)
    op.create_index(op.f('ix_interview_questions_user_id_is_saved'), 'interview_questions', ['user_id', 'is_saved'], unique=False)
    op.create_table('interview_sessions',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('analysis_id', sa.UUID(), nullable=True),
    sa.Column('mode', sa.Enum('technical', 'hr', 'mixed', name='interview_mode', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('status', sa.Enum('active', 'completed', 'abandoned', name='session_status', native_enum=False, create_constraint=True, length=32), server_default='active', nullable=False),
    sa.Column('max_questions', sa.Integer(), nullable=False),
    sa.Column('current_index', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('current_index >= 0 AND current_index <= max_questions', name=op.f('ck_interview_sessions_current_index_range')),
    sa.CheckConstraint('max_questions BETWEEN 1 AND 50', name=op.f('ck_interview_sessions_max_questions_range')),
    sa.ForeignKeyConstraint(['analysis_id'], ['analyses.id'], name=op.f('fk_interview_sessions_analysis_id_analyses'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_interview_sessions_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_interview_sessions')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('uq_interview_sessions_id_user_id'))
    )
    op.create_index('ix_interview_sessions_user_id_created_at', 'interview_sessions', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_table('recommendations',
    sa.Column('analysis_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('category', sa.Enum('skills', 'experience', 'projects', 'formatting', 'ats', 'education', name='recommendation_category', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('priority', sa.Enum('high', 'medium', 'low', name='priority', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('detail', sa.Text(), nullable=False),
    sa.Column('related_skill', sa.String(length=120), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['analysis_id', 'user_id'], ['analyses.id', 'analyses.user_id'], name=op.f('fk_recommendations_analysis_id_user_id_analyses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_recommendations'))
    )
    op.create_index(op.f('ix_recommendations_analysis_id_priority'), 'recommendations', ['analysis_id', 'priority'], unique=False)
    op.create_index(op.f('ix_recommendations_user_id'), 'recommendations', ['user_id'], unique=False)
    op.create_table('skill_gaps',
    sa.Column('analysis_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('skill', sa.String(length=120), nullable=False),
    sa.Column('gap_type', sa.Enum('missing_required', 'missing_preferred', 'needs_evidence', 'partial', name='gap_type', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('priority', sa.Enum('high', 'medium', 'low', name='priority', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('why_it_matters', sa.Text(), nullable=True),
    sa.Column('learning_resources', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('project_ideas', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('effort_estimate', sa.String(length=120), nullable=True),
    sa.Column('roadmap_order', sa.Integer(), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['analysis_id', 'user_id'], ['analyses.id', 'analyses.user_id'], name=op.f('fk_skill_gaps_analysis_id_user_id_analyses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_skill_gaps')),
    sa.UniqueConstraint('analysis_id', 'skill', name=op.f('uq_skill_gaps_analysis_id_skill'))
    )
    op.create_index(op.f('ix_skill_gaps_analysis_id_roadmap_order'), 'skill_gaps', ['analysis_id', 'roadmap_order'], unique=False)
    op.create_index(op.f('ix_skill_gaps_user_id'), 'skill_gaps', ['user_id'], unique=False)
    op.create_table('skill_matches',
    sa.Column('analysis_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('job_requirement_id', sa.UUID(), nullable=True),
    sa.Column('skill', sa.String(length=120), nullable=False),
    sa.Column('requirement_type', sa.Enum('required', 'preferred', 'soft', name='requirement_type', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('match_status', sa.Enum('matched', 'partial', 'missing', 'unverifiable', name='match_status', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('match_method', sa.Enum('exact', 'alias', 'family', 'semantic', 'none', name='match_method', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('similarity', sa.Float(), nullable=True),
    sa.Column('explanation', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('similarity IS NULL OR (similarity >= -1 AND similarity <= 1)', name=op.f('ck_skill_matches_similarity_range')),
    sa.ForeignKeyConstraint(['analysis_id', 'user_id'], ['analyses.id', 'analyses.user_id'], name=op.f('fk_skill_matches_analysis_id_user_id_analyses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['job_requirement_id'], ['job_requirements.id'], name=op.f('fk_skill_matches_job_requirement_id_job_requirements'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_skill_matches'))
    )
    op.create_index(op.f('ix_skill_matches_analysis_id_match_status'), 'skill_matches', ['analysis_id', 'match_status'], unique=False)
    op.create_index(op.f('ix_skill_matches_user_id'), 'skill_matches', ['user_id'], unique=False)
    op.create_table('interview_responses',
    sa.Column('session_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('question_id', sa.UUID(), nullable=True),
    sa.Column('question_text', sa.Text(), nullable=False),
    sa.Column('order_index', sa.Integer(), nullable=False),
    sa.Column('answer_text', sa.Text(), nullable=True),
    sa.Column('technical_score', sa.Float(), nullable=True),
    sa.Column('communication_score', sa.Float(), nullable=True),
    sa.Column('feedback', sa.Text(), nullable=True),
    sa.Column('strengths', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('improvements', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('communication_score IS NULL OR (communication_score >= 0 AND communication_score <= 10)', name=op.f('ck_interview_responses_communication_score_range')),
    sa.CheckConstraint('technical_score IS NULL OR (technical_score >= 0 AND technical_score <= 10)', name=op.f('ck_interview_responses_technical_score_range')),
    sa.ForeignKeyConstraint(['question_id'], ['interview_questions.id'], name=op.f('fk_interview_responses_question_id_interview_questions'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['session_id', 'user_id'], ['interview_sessions.id', 'interview_sessions.user_id'], name=op.f('fk_interview_responses_session_id_user_id_interview_sessions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_interview_responses')),
    sa.UniqueConstraint('session_id', 'order_index', name=op.f('uq_interview_responses_session_id_order_index'))
    )
    op.create_index(op.f('ix_interview_responses_user_id'), 'interview_responses', ['user_id'], unique=False)
    # resumes <-> resume_versions is circular; add this FK once both tables exist.
    op.create_foreign_key(
        'fk_resumes_current_version_id_resume_versions',
        'resumes', 'resume_versions',
        ['current_version_id'], ['id'],
        ondelete='SET NULL',
    )
    op.execute(create_hnsw_index_sql(get_settings().embedding_dim))


def downgrade() -> None:
    """Downgrade schema."""
    # Drops every per-dimension HNSW index, whichever dimensions were added later.
    bind = op.get_bind()
    for (name,) in bind.execute(sa.text(indexed_dimensions_sql())):
        op.execute(f'DROP INDEX IF EXISTS "{name}"')
    op.drop_constraint('fk_resumes_current_version_id_resume_versions', 'resumes', type_='foreignkey')
    op.drop_index(op.f('ix_interview_responses_user_id'), table_name='interview_responses')
    op.drop_table('interview_responses')
    op.drop_index(op.f('ix_skill_matches_user_id'), table_name='skill_matches')
    op.drop_index(op.f('ix_skill_matches_analysis_id_match_status'), table_name='skill_matches')
    op.drop_table('skill_matches')
    op.drop_index(op.f('ix_skill_gaps_user_id'), table_name='skill_gaps')
    op.drop_index(op.f('ix_skill_gaps_analysis_id_roadmap_order'), table_name='skill_gaps')
    op.drop_table('skill_gaps')
    op.drop_index(op.f('ix_recommendations_user_id'), table_name='recommendations')
    op.drop_index(op.f('ix_recommendations_analysis_id_priority'), table_name='recommendations')
    op.drop_table('recommendations')
    op.drop_index('ix_interview_sessions_user_id_created_at', table_name='interview_sessions')
    op.drop_table('interview_sessions')
    op.drop_index(op.f('ix_interview_questions_user_id_is_saved'), table_name='interview_questions')
    op.drop_index(op.f('ix_interview_questions_user_id_category_difficulty'), table_name='interview_questions')
    op.drop_index(op.f('ix_interview_questions_analysis_id'), table_name='interview_questions')
    op.drop_table('interview_questions')
    op.drop_index(op.f('ix_resume_sections_user_id'), table_name='resume_sections')
    op.drop_index(op.f('ix_resume_sections_resume_version_id_section_type'), table_name='resume_sections')
    op.drop_table('resume_sections')
    op.drop_index(op.f('ix_document_chunks_user_id_document_type_resume_version_id'), table_name='document_chunks')
    op.drop_index(op.f('ix_document_chunks_user_id_document_type_job_description_id'), table_name='document_chunks')
    op.drop_index(op.f('ix_document_chunks_embedding_model_embedding_dim'), table_name='document_chunks')
    op.drop_table('document_chunks')
    op.drop_index('uq_analyses_user_id_input_hash_active', table_name='analyses', postgresql_where=sa.text("status IN ('pending', 'processing')"))
    op.drop_index('uq_analyses_user_id_idempotency_key', table_name='analyses', postgresql_where=sa.text('idempotency_key IS NOT NULL'))
    op.drop_index(op.f('ix_analyses_user_id_input_hash_status'), table_name='analyses')
    op.drop_index('ix_analyses_user_id_created_at', table_name='analyses')
    op.drop_table('analyses')
    op.drop_index(op.f('ix_resume_versions_user_id_sha256'), table_name='resume_versions')
    op.drop_table('resume_versions')
    op.drop_index(op.f('ix_job_requirements_user_id'), table_name='job_requirements')
    op.drop_index(op.f('ix_job_requirements_job_description_id_category'), table_name='job_requirements')
    op.drop_table('job_requirements')
    op.drop_table('resumes')
    op.drop_index(op.f('ix_refresh_tokens_user_id'), table_name='refresh_tokens')
    op.drop_index(op.f('ix_refresh_tokens_family_id'), table_name='refresh_tokens')
    op.drop_index(op.f('ix_refresh_tokens_expires_at'), table_name='refresh_tokens')
    op.drop_table('refresh_tokens')
    op.drop_index(op.f('ix_password_reset_tokens_user_id'), table_name='password_reset_tokens')
    op.drop_index(op.f('ix_password_reset_tokens_expires_at'), table_name='password_reset_tokens')
    op.drop_table('password_reset_tokens')
    op.drop_index('ix_job_descriptions_user_id_created_at', table_name='job_descriptions')
    op.drop_table('job_descriptions')
    op.drop_index(op.f('ix_audit_logs_user_id_created_at'), table_name='audit_logs')
    op.drop_index(op.f('ix_audit_logs_action_created_at'), table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_table('users')
