"""Request/response models for analyses."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    AnalysisStatus,
    Confidence,
    GapType,
    MatchMethod,
    MatchStatus,
    Priority,
    RecommendationCategory,
    RequirementType,
)


class CreateAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_version_id: uuid.UUID
    job_description_id: uuid.UUID
    force: bool = Field(
        default=False,
        description="Run again even if an identical completed analysis exists",
    )


class AnalysisSummary(BaseModel):
    id: uuid.UUID
    status: AnalysisStatus
    progress_step: str | None
    resume_version_id: uuid.UUID
    job_description_id: uuid.UUID
    overall_score: float | None
    confidence: Confidence | None
    degraded_steps: list[str]
    error_code: str | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None
    reused: bool = Field(
        default=False, description="True if an existing analysis was returned instead of a new one"
    )


class EvidenceResponse(BaseModel):
    quote: str
    section_type: str | None
    char_start: int
    char_end: int
    page: int | None = None
    strength: str
    verified: bool = True
    similarity: float | None = None
    via: str | None = None


class SkillMatchResponse(BaseModel):
    id: uuid.UUID
    job_requirement_id: uuid.UUID | None
    skill: str
    requirement_type: RequirementType
    status: MatchStatus
    method: MatchMethod
    explanation: str | None
    similarity: float | None
    evidence: list[EvidenceResponse]


class SkillGapResponse(BaseModel):
    skill: str
    gap_type: GapType
    priority: Priority
    why_it_matters: str | None
    roadmap_order: int


class RecommendationResponse(BaseModel):
    category: RecommendationCategory
    priority: Priority
    title: str
    detail: str
    related_skill: str | None


class AnalysisDocuments(BaseModel):
    resume_title: str | None
    resume_version_number: int | None
    job_title: str | None
    company_name: str | None


class AnalysisListItem(AnalysisSummary):
    documents: AnalysisDocuments


class Reproducibility(BaseModel):
    llm_provider: str
    llm_model: str
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    prompt_version: str
    scoring_version: str
    config_hash: str
    input_hash: str


class AnalysisDetailResponse(AnalysisSummary):
    summary: str | None
    score_breakdown: dict[str, Any]
    documents: AnalysisDocuments
    skills: list[SkillMatchResponse]
    gaps: list[SkillGapResponse]
    recommendations: list[RecommendationResponse]
    reproducibility: Reproducibility


class ComparedComponent(BaseModel):
    key: str
    label: str
    scores: list[float | None]


class ComparedSkill(BaseModel):
    skill: str
    requirement_type: RequirementType
    statuses: list[MatchStatus | None]


class CompareResponse(BaseModel):
    analyses: list[AnalysisSummary]
    documents: list[AnalysisDocuments]
    components: list[ComparedComponent]
    skills: list[ComparedSkill]
