"""Database-level guarantees: ownership, integrity, idempotency and vector consistency."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.config import AnalysisConfig, compute_input_hash
from app.core.config import Settings
from app.db.vector import validate_embedding
from app.models import (
    Analysis,
    DocumentChunk,
    InterviewQuestion,
    JobDescription,
    Resume,
    ResumeVersion,
    SkillMatch,
    User,
)
from app.models.enums import (
    AnalysisStatus,
    Difficulty,
    DocumentType,
    JobSource,
    MatchMethod,
    MatchStatus,
    QuestionCategory,
    RequirementType,
)
from tests.integration.conftest import make_user


async def _resume_version(db: AsyncSession, user: User, **overrides: Any) -> ResumeVersion:
    resume = Resume(user_id=user.id, title=f"Resume {uuid.uuid4().hex[:6]}")
    db.add(resume)
    await db.flush()
    version = ResumeVersion(
        resume_id=resume.id,
        user_id=overrides.pop("user_id", user.id),
        version_number=1,
        original_filename="cv.pdf",
        storage_key=f"resumes/{uuid.uuid4()}",
        mime_type="application/pdf",
        file_size=1024,
        sha256="0" * 64,
        normalized_text="Python developer",
        normalized_text_sha256=hashlib.sha256(b"Python developer").hexdigest(),
        **overrides,
    )
    db.add(version)
    await db.flush()
    return version


async def _job(db: AsyncSession, user: User) -> JobDescription:
    job = JobDescription(
        user_id=user.id, title="Backend Engineer", source=JobSource.PASTE, raw_text="Need Python"
    )
    db.add(job)
    await db.flush()
    return job


def _analysis(
    settings: Settings, user: User, version: ResumeVersion, job: JobDescription, **overrides: Any
) -> Analysis:
    config = AnalysisConfig.from_settings(settings)
    values: dict[str, Any] = {
        "user_id": user.id,
        "resume_version_id": version.id,
        "job_description_id": job.id,
        "resume_text_sha256": version.normalized_text_sha256,
        "jd_requirements_revision": job.requirements_revision or 1,
        "config_hash": config.config_hash,
        "input_hash": compute_input_hash(
            resume_version_id=version.id,
            resume_text_sha256=version.normalized_text_sha256 or "",
            job_description_id=job.id,
            jd_requirements_revision=job.requirements_revision or 1,
            config_hash=config.config_hash,
        ),
        "analysis_config": config.model_dump(mode="json"),
        "llm_provider": config.llm_provider,
        "llm_model": config.llm_model,
        "embedding_provider": config.embedding_provider,
        "embedding_model": config.embedding_model,
        "embedding_dim": config.embedding_dim,
        "prompt_version": config.prompt_version,
        "scoring_version": config.scoring_version,
    }
    values.update(overrides)
    return Analysis(**values)


async def _expect_violation(db: AsyncSession, constraint: str) -> None:
    with pytest.raises(IntegrityError) as exc_info:
        await db.flush()
    assert exc_info.value.orig is not None
    assert constraint in str(exc_info.value.orig)
    await db.rollback()


# --- Ownership -------------------------------------------------------------


async def test_resume_version_cannot_attach_to_another_users_resume(session: AsyncSession) -> None:
    owner = await make_user(session)
    intruder = await make_user(session)
    resume = Resume(user_id=owner.id, title="Owner resume")
    session.add(resume)
    await session.flush()
    session.add(
        ResumeVersion(
            resume_id=resume.id,
            user_id=intruder.id,
            version_number=1,
            original_filename="x.pdf",
            storage_key="k-1",
            mime_type="application/pdf",
            file_size=1,
            sha256="0" * 64,
        )
    )
    await _expect_violation(session, "fk_resume_versions_resume_id_user_id_resumes")


async def test_analysis_cannot_reference_another_users_documents(
    session: AsyncSession, settings: Settings
) -> None:
    owner = await make_user(session)
    other = await make_user(session)
    version = await _resume_version(session, owner)
    other_job = await _job(session, other)
    session.add(_analysis(settings, owner, version, other_job))
    await _expect_violation(session, "fk_analyses_job_description_id_user_id_job_descriptions")


async def test_chunk_cannot_reference_another_users_resume(session: AsyncSession) -> None:
    owner = await make_user(session)
    other = await make_user(session)
    version = await _resume_version(session, owner)
    session.add(
        DocumentChunk(
            user_id=other.id,
            document_type=DocumentType.RESUME,
            resume_version_id=version.id,
            chunk_index=0,
            content="x",
            char_start=0,
            char_end=1,
        )
    )
    await _expect_violation(session, "fk_document_chunks_resume_version_id_user_id_resume_versions")


# --- Cascades and deletion --------------------------------------------------


async def test_document_used_by_analysis_cannot_be_deleted_directly(
    session: AsyncSession, settings: Settings
) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    job = await _job(session, user)
    session.add(_analysis(settings, user, version, job))
    await session.flush()
    with pytest.raises(IntegrityError):
        await session.execute(delete(ResumeVersion).where(ResumeVersion.id == version.id))
    await session.rollback()


async def test_deleting_user_removes_all_owned_data(
    session: AsyncSession, settings: Settings
) -> None:
    user = await make_user(session)
    survivor = await make_user(session)
    version = await _resume_version(session, user)
    job = await _job(session, user)
    analysis = _analysis(settings, user, version, job)
    session.add(analysis)
    await session.flush()
    session.add(
        SkillMatch(
            analysis_id=analysis.id,
            user_id=user.id,
            skill="python",
            requirement_type=RequirementType.REQUIRED,
            match_status=MatchStatus.MATCHED,
            match_method=MatchMethod.EXACT,
        )
    )
    session.add(
        DocumentChunk(
            user_id=user.id,
            document_type=DocumentType.RESUME,
            resume_version_id=version.id,
            chunk_index=0,
            content="Python developer",
            char_start=0,
            char_end=16,
            embedding=validate_embedding([0.1] * settings.embedding_dim, settings.embedding_dim),
            embedding_dim=settings.embedding_dim,
            embedding_model=settings.embedding_model,
        )
    )
    await _resume_version(session, survivor)
    await session.commit()

    # Analyses reference documents with NO ACTION; the cascade from users must
    # still succeed because every dependent row is removed in the same statement.
    await session.execute(delete(User).where(User.id == user.id))
    await session.commit()

    for model in (Resume, ResumeVersion, JobDescription, Analysis, SkillMatch, DocumentChunk):
        count = await session.scalar(
            select(func.count()).select_from(model).where(model.user_id == user.id)
        )
        assert count == 0, model.__tablename__
    assert (
        await session.scalar(
            select(func.count())
            .select_from(ResumeVersion)
            .where(ResumeVersion.user_id == survivor.id)
        )
        == 1
    )


# --- Analyses: idempotency and integrity -------------------------------------


async def test_only_one_active_analysis_per_input(
    session: AsyncSession, settings: Settings
) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    job = await _job(session, user)
    session.add(_analysis(settings, user, version, job))
    await session.commit()

    session.add(_analysis(settings, user, version, job, status=AnalysisStatus.PROCESSING))
    await _expect_violation(session, "uq_analyses_user_id_input_hash_active")


async def test_new_analysis_allowed_once_previous_finished(
    session: AsyncSession, settings: Settings
) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    job = await _job(session, user)
    session.add(
        _analysis(
            settings,
            user,
            version,
            job,
            status=AnalysisStatus.COMPLETED,
            overall_score=Decimal("71.50"),
            completed_at=datetime.now(UTC),
        )
    )
    session.add(_analysis(settings, user, version, job, status=AnalysisStatus.FAILED))
    session.add(_analysis(settings, user, version, job))
    await session.flush()


async def test_changed_configuration_is_a_different_active_input(
    session: AsyncSession, settings: Settings
) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    job = await _job(session, user)
    session.add(_analysis(settings, user, version, job))
    changed = settings.model_copy(update={"llm_model": "another-model"})
    session.add(_analysis(changed, user, version, job))
    await session.flush()  # both pending: different config_hash => different input_hash


async def test_idempotency_key_unique_per_user(session: AsyncSession, settings: Settings) -> None:
    user = await make_user(session)
    other = await make_user(session)
    version = await _resume_version(session, user)
    job = await _job(session, user)
    other_version = await _resume_version(session, other)
    other_job = await _job(session, other)
    session.add(_analysis(settings, other, other_version, other_job, idempotency_key="key-1"))
    session.add(
        _analysis(
            settings, user, version, job, idempotency_key="key-1", status=AnalysisStatus.FAILED
        )
    )
    await session.flush()  # same key, different users: allowed
    session.add(
        _analysis(
            settings, user, version, job, idempotency_key="key-1", status=AnalysisStatus.FAILED
        )
    )
    await _expect_violation(session, "uq_analyses_user_id_idempotency_key")


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": AnalysisStatus.COMPLETED}, "ck_analyses_completed_has_result"),
        ({"overall_score": Decimal("100.01")}, "ck_analyses_overall_score_range"),
        ({"status": "unknown"}, "ck_analyses_analysis_status"),
    ],
)
async def test_analysis_check_constraints(
    session: AsyncSession, settings: Settings, overrides: dict[str, Any], constraint: str
) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    job = await _job(session, user)
    analysis = _analysis(settings, user, version, job)
    session.add(analysis)
    await session.flush()
    # Bypass ORM enum validation to prove the database itself enforces the rule.
    assignments = ", ".join(f"{k} = :{k}" for k in overrides)
    with pytest.raises(IntegrityError) as exc_info:
        await session.execute(
            text(f"UPDATE analyses SET {assignments} WHERE id = :id"),
            {
                **{k: str(v) if isinstance(v, str) else v for k, v in overrides.items()},
                "id": analysis.id,
            },
        )
    assert constraint in str(exc_info.value.orig)
    await session.rollback()


# --- Vectors -----------------------------------------------------------------


def _chunk(user: User, version: ResumeVersion, index: int, **overrides: Any) -> DocumentChunk:
    values: dict[str, Any] = {
        "user_id": user.id,
        "document_type": DocumentType.RESUME,
        "resume_version_id": version.id,
        "chunk_index": index,
        "content": f"chunk {index}",
        "char_start": 0,
        "char_end": 7,
    }
    values.update(overrides)
    return DocumentChunk(**values)


async def test_embedding_dimension_must_match_declared_dim(session: AsyncSession) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    session.add(
        _chunk(
            user,
            version,
            0,
            embedding=[0.1, 0.2, 0.3],
            embedding_dim=8,
            embedding_model="fake-embedding",
        )
    )
    await _expect_violation(session, "ck_document_chunks_embedding_consistent")


async def test_embedding_requires_model_and_dim(session: AsyncSession) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    session.add(_chunk(user, version, 0, embedding=[0.1] * 8))
    await _expect_violation(session, "ck_document_chunks_embedding_consistent")


async def test_chunk_must_reference_exactly_its_document_type(session: AsyncSession) -> None:
    user = await make_user(session)
    version = await _resume_version(session, user)
    session.add(_chunk(user, version, 0, document_type=DocumentType.JOB_DESCRIPTION))
    await _expect_violation(session, "ck_document_chunks_document_reference")


async def test_chunks_of_different_dimensions_coexist_and_search_uses_index(
    session: AsyncSession, settings: Settings
) -> None:
    dim = settings.embedding_dim
    user = await make_user(session)
    version = await _resume_version(session, user)
    for i in range(3):
        vector = [0.0] * dim
        vector[i] = 1.0
        session.add(
            _chunk(
                user,
                version,
                i,
                embedding=validate_embedding(vector, dim),
                embedding_dim=dim,
                embedding_model=settings.embedding_model,
            )
        )
    # A chunk from an older model with a different size is still storable.
    session.add(
        _chunk(user, version, 3, embedding=[0.5] * 4, embedding_dim=4, embedding_model="old-model")
    )
    await session.flush()

    query = [0.0] * dim
    query[1] = 1.0
    search = text(
        f"SELECT chunk_index FROM document_chunks "
        f"WHERE user_id = :uid AND embedding_dim = {dim} AND embedding_model = :model "
        f"ORDER BY embedding::vector({dim}) <=> CAST(:q AS vector({dim})) LIMIT 2"
    )
    params = {"uid": user.id, "model": settings.embedding_model, "q": str(query)}
    rows = (await session.execute(search, params)).scalars().all()
    assert rows[0] == 1
    assert 3 not in rows

    # Tiny table: force index use. Without enable_sort=off the planner may pick a btree
    # (user_id) index plus a sort, depending on statistics left by earlier tests.
    await session.execute(text("SET LOCAL enable_seqscan = off"))
    await session.execute(text("SET LOCAL enable_sort = off"))
    plan = "\n".join(
        (await session.execute(text("EXPLAIN " + str(search)), params)).scalars().all()
    )
    assert f"ix_document_chunks_embedding_hnsw_{dim}" in plan
    await session.rollback()


# --- Interview questions ----------------------------------------------------


async def test_duplicate_question_rejected_even_without_analysis(session: AsyncSession) -> None:
    user = await make_user(session)

    def question() -> InterviewQuestion:
        return InterviewQuestion(
            user_id=user.id,
            analysis_id=None,
            category=QuestionCategory.DATABASE,
            difficulty=Difficulty.EASY,
            topic="Indexes",
            question="What is a B-tree index?",
            question_hash=hashlib.sha256(b"what is a b-tree index?").hexdigest(),
        )

    session.add(question())
    await session.flush()
    session.add(question())
    await _expect_violation(session, "uq_interview_questions_user_id_analysis_id_question_hash")


async def test_email_uniqueness_is_case_insensitive(session: AsyncSession) -> None:
    await make_user(session, email="Jane.Doe@Example.com")
    session.add(User(email="jane.doe@example.com", password_hash="x", full_name="Dup"))
    await _expect_violation(session, "uq_users_email")


async def test_concurrent_duplicate_active_analyses_only_one_wins(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    import asyncio

    async with sessionmaker() as db:
        user = await make_user(db)
        version = await _resume_version(db, user)
        job = await _job(db, user)
        await db.commit()

    async def insert() -> bool:
        async with sessionmaker() as db:
            db.add(_analysis(settings, user, version, job))
            try:
                await db.commit()
                return True
            except IntegrityError:
                await db.rollback()
                return False

    results = await asyncio.gather(*(insert() for _ in range(5)))
    assert results.count(True) == 1
