"""Value types shared by the analysis steps (all JSON-serializable via Pydantic).

Graph state holds these as plain dicts (`model_dump(mode="json")`), so
checkpoints never depend on pickling application objects.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import (
    Confidence,
    GapType,
    MatchMethod,
    MatchStatus,
    Priority,
    RecommendationCategory,
    RequirementType,
)

# How strongly a piece of resume text supports a skill:
# demonstrated = used in experience / projects / certifications / achievements;
# listed = only named (skills section, summary, coursework);
# semantic = related content found by vector retrieval, no explicit mention.
EvidenceStrength = Literal["demonstrated", "listed", "semantic"]


class EvidenceItem(BaseModel):
    quote: str
    section_type: str | None
    char_start: int
    char_end: int
    page: int | None = None
    strength: EvidenceStrength
    verified: bool = True  # the quote is exactly text[char_start:char_end]
    similarity: float | None = None
    via: str | None = None  # the skill actually mentioned, if it implies the requested one


class RequirementInput(BaseModel):
    id: str
    category: str
    text: str
    normalized_skill: str | None = None
    min_years: int | None = None
    order_index: int = 0


class SkillResult(BaseModel):
    requirement_id: str | None
    requirement_text: str
    skill: str
    skill_key: str | None
    requirement_type: RequirementType
    status: MatchStatus
    method: MatchMethod
    evidence: list[EvidenceItem] = Field(default_factory=list)
    similarity: float | None = None
    reason: str
    alternatives: list[str] = Field(default_factory=list)


class ComponentResult(BaseModel):
    key: str
    label: str
    weight: float
    evaluable: bool
    score: float | None  # 0..1 when evaluable
    effective_weight: float = 0.0  # after re-normalization; filled in by the engine
    details: dict[str, Any] = Field(default_factory=dict)
    note: str | None = None


class ScoreResult(BaseModel):
    overall: float  # 0..100, two decimals
    confidence: Confidence
    confidence_reasons: list[str]
    components: list[ComponentResult]
    scoring_version: str


class GapResult(BaseModel):
    skill: str
    gap_type: GapType
    priority: Priority
    why_it_matters: str
    roadmap_order: int


class RecommendationResult(BaseModel):
    category: RecommendationCategory
    priority: Priority
    title: str
    detail: str
    related_skill: str | None = None
