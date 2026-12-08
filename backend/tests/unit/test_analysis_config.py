from __future__ import annotations

import uuid

import pytest

from app.ai.config import AnalysisConfig, compute_input_hash, compute_request_fingerprint
from app.ai.prompts import PROMPT_VERSION
from app.ai.scoring import SCORING_VERSION
from tests.conftest import make_settings

RESUME_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
JD_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")


def _input_hash(config_hash: str, **overrides: object) -> str:
    args: dict[str, object] = {
        "resume_version_id": RESUME_ID,
        "resume_text_sha256": "a" * 64,
        "job_description_id": JD_ID,
        "jd_requirements_revision": 1,
        "config_hash": config_hash,
    }
    args.update(overrides)
    return compute_input_hash(**args)  # type: ignore[arg-type]


def test_snapshot_contains_all_reproducibility_fields() -> None:
    config = AnalysisConfig.from_settings(make_settings())
    data = config.model_dump()
    assert data["prompt_version"] == PROMPT_VERSION
    assert data["scoring_version"] == SCORING_VERSION
    for field in (
        "llm_provider",
        "llm_model",
        "llm_temperature",
        "embedding_provider",
        "embedding_model",
        "embedding_dim",
        "chunk_size",
        "chunk_overlap",
        "retrieval_top_k",
        "retrieval_min_similarity",
        "chunking_strategy",
        "retrieval_hybrid",
        "retrieval_candidate_k",
        "retrieval_reranker",
        "taxonomy_version",
        "scoring_weights",
        "analysis_semantic_min_similarity",
    ):
        assert field in data


def test_config_hash_is_stable_for_same_settings() -> None:
    first = AnalysisConfig.from_settings(make_settings()).config_hash
    second = AnalysisConfig.from_settings(make_settings()).config_hash
    assert first == second
    assert len(first) == 64


@pytest.mark.parametrize(
    "change",
    [
        {"llm_model": "another-llm"},
        {"llm_temperature": 0.2},
        {"embedding_model": "another-embedding"},
        {"embedding_dim": 16},
        {"chunk_size": 900},
        {"retrieval_top_k": 7},
        {"retrieval_min_similarity": 0.5},
        {"chunking_strategy": "recursive"},
        {"retrieval_hybrid": False},
        {"retrieval_candidate_k": 40},
        {"retrieval_reranker": "none"},
        {"analysis_semantic_min_similarity": 0.7},
    ],
)
def test_any_config_change_changes_config_and_input_hash(change: dict[str, object]) -> None:
    base = AnalysisConfig.from_settings(make_settings())
    changed = AnalysisConfig.from_settings(make_settings(**change))
    assert base.config_hash != changed.config_hash
    assert _input_hash(base.config_hash) != _input_hash(changed.config_hash)


def test_version_bumps_change_config_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    base = AnalysisConfig.from_settings(make_settings()).config_hash
    monkeypatch.setattr("app.ai.config.PROMPT_VERSION", "p9.9.9")
    assert AnalysisConfig.from_settings(make_settings()).config_hash != base
    monkeypatch.setattr("app.ai.config.PROMPT_VERSION", PROMPT_VERSION)
    monkeypatch.setattr("app.ai.config.SCORING_VERSION", "s9.9.9")
    assert AnalysisConfig.from_settings(make_settings()).config_hash != base


@pytest.mark.parametrize(
    "change",
    [
        {"resume_text_sha256": "b" * 64},
        {"jd_requirements_revision": 2},
        {"resume_version_id": uuid.uuid4()},
        {"job_description_id": uuid.uuid4()},
    ],
)
def test_input_hash_changes_with_documents(change: dict[str, object]) -> None:
    assert _input_hash("c" * 64) != _input_hash("c" * 64, **change)


def test_request_fingerprint_binds_body_and_configuration() -> None:
    body = {"resume_version_id": str(RESUME_ID), "job_description_id": str(JD_ID)}
    fp = compute_request_fingerprint(body, "x" * 64)
    # Same key order independence (canonical JSON).
    assert fp == compute_request_fingerprint(dict(reversed(body.items())), "x" * 64)
    # Same body under a new configuration must not match the stored fingerprint.
    assert fp != compute_request_fingerprint(body, "y" * 64)
    assert fp != compute_request_fingerprint({**body, "force": True}, "x" * 64)


def test_snapshot_records_the_weights_that_sum_to_100() -> None:
    weights = AnalysisConfig.from_settings(make_settings()).scoring_weights
    assert weights == {
        "required_skills": 40.0,
        "preferred_skills": 10.0,
        "experience": 20.0,
        "projects": 15.0,
        "education": 10.0,
        "ats": 5.0,
    }
    assert sum(weights.values()) == 100.0
