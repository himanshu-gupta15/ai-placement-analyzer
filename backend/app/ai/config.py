"""Analysis configuration snapshot and the hashes built from it.

Everything that can change an analysis result goes into `AnalysisConfig`. Its
canonical-JSON SHA-256 (`config_hash`) is stored on each analysis and folded into:

* `input_hash` - identifies "these documents under this configuration". Reuse of
  completed results and the one-active-job-per-input guarantee both key on it,
  so a model, prompt, scoring or retrieval change always yields a fresh analysis.
* `request_fingerprint` - stored next to an `Idempotency-Key`. A retried request
  with the same key returns the original analysis only if the fingerprint also
  matches; otherwise the key reuse is rejected instead of returning stale data.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.ai.prompts import PROMPT_VERSION
from app.ai.scoring import SCORING_VERSION
from app.ai.scoring.engine import DEFAULT_WEIGHTS
from app.ai.skills.taxonomy import get_taxonomy
from app.core.config import Settings


class AnalysisConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    llm_provider: str
    llm_model: str
    llm_temperature: float
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    prompt_version: str
    scoring_version: str
    chunk_size: int
    chunk_overlap: int
    retrieval_top_k: int
    retrieval_min_similarity: float
    chunking_strategy: str
    retrieval_hybrid: bool
    retrieval_candidate_k: int
    retrieval_reranker: str
    taxonomy_version: str
    analysis_semantic_min_similarity: float
    scoring_weights: dict[str, float]

    @classmethod
    def from_settings(cls, settings: Settings) -> AnalysisConfig:
        return cls(
            llm_provider=settings.llm_provider.value,
            llm_model=settings.llm_model,
            llm_temperature=settings.llm_temperature,
            embedding_provider=settings.embedding_provider.value,
            embedding_model=settings.embedding_model,
            embedding_dim=settings.embedding_dim,
            prompt_version=PROMPT_VERSION,
            scoring_version=SCORING_VERSION,
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
            retrieval_top_k=settings.retrieval_top_k,
            retrieval_min_similarity=settings.retrieval_min_similarity,
            chunking_strategy=settings.chunking_strategy.value,
            retrieval_hybrid=settings.retrieval_hybrid,
            retrieval_candidate_k=settings.retrieval_candidate_k,
            retrieval_reranker=settings.retrieval_reranker.value,
            taxonomy_version=get_taxonomy().version,
            analysis_semantic_min_similarity=settings.analysis_semantic_min_similarity,
            scoring_weights=DEFAULT_WEIGHTS.as_dict(),
        )

    @property
    def config_hash(self) -> str:
        return sha256_json(self.model_dump(mode="json"))


def sha256_json(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_input_hash(
    *,
    resume_version_id: uuid.UUID,
    resume_text_sha256: str,
    job_description_id: uuid.UUID,
    jd_requirements_revision: int,
    config_hash: str,
) -> str:
    return sha256_json(
        {
            "resume_version_id": str(resume_version_id),
            "resume_text_sha256": resume_text_sha256,
            "job_description_id": str(job_description_id),
            "jd_requirements_revision": jd_requirements_revision,
            "config_hash": config_hash,
        }
    )


def compute_request_fingerprint(request_body: dict[str, Any], config_hash: str) -> str:
    return sha256_json({"body": request_body, "config_hash": config_hash})
