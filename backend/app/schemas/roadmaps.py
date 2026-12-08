"""Request/response models for skill-gap reports and learning roadmaps."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import GapType, GenerationSource, MilestoneLevel, MilestoneStatus, Priority

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class Resource(BaseModel):
    title: str
    url: str | None
    kind: str  # official_documentation | search_suggestion
    checked_on: str | None = None


class MilestonePlanResponse(BaseModel):
    level: MilestoneLevel
    title: str
    objectives: list[str]
    exercises: list[str]
    project: str
    estimated_hours: int


class GapDetail(BaseModel):
    skill: str
    gap_type: GapType
    priority: Priority
    why_it_matters: str
    job_evidence: list[str]
    current_status: str
    current_evidence: str
    resources: list[Resource]
    project_ideas: list[str]
    estimated_hours: int = Field(description="Sum of the suggested milestones (an estimate)")
    milestones: list[MilestonePlanResponse]


class ExistingSkill(BaseModel):
    skill: str
    requirement_type: str
    evidence: str | None


class SkillGapReportResponse(BaseModel):
    analysis_id: uuid.UUID
    target_role: str | None
    candidate_level: str | None
    existing_skills: list[ExistingSkill]
    missing_required: list[GapDetail]
    missing_preferred: list[GapDetail]
    partial: list[GapDetail]
    needs_evidence: list[GapDetail]
    suggested_to_learn: list[str] = Field(description="Top gaps in priority order")
    catalog_version: str
    disclaimer: str


class CreateRoadmapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: uuid.UUID
    title: Title | None = None


class MilestoneResponse(BaseModel):
    id: uuid.UUID
    skill: str
    level: MilestoneLevel
    priority: Priority
    order_index: int
    title: str
    objectives: list[str]
    current_evidence: str | None
    reason: str | None
    exercises: list[str]
    project: str | None
    estimated_hours: int | None
    resources: list[Resource]
    status: MilestoneStatus
    completed_at: datetime | None
    notes: str | None
    source: GenerationSource


class LevelProgress(BaseModel):
    level: MilestoneLevel
    completed: int
    total: int


class RoadmapSummary(BaseModel):
    id: uuid.UUID
    analysis_id: uuid.UUID | None
    title: str
    target_role: str | None
    candidate_level: str | None
    completed: int
    total: int
    progress: float | None = Field(description="0-1, null when there are no milestones")
    created_at: datetime
    updated_at: datetime


class RoadmapDetailResponse(RoadmapSummary):
    note: str | None
    estimated_hours_total: int
    estimated_hours_remaining: int
    levels: list[LevelProgress]
    milestones: list[MilestoneResponse]
    reused: bool = False


class UpdateMilestoneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: MilestoneStatus | None = None
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None
    title: Title | None = None
    estimated_hours: int | None = Field(default=None, ge=1, le=500)

    def has_changes(self) -> bool:
        return bool(self.model_fields_set)


class CreateMilestoneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    level: MilestoneLevel
    title: Title
    objectives: list[Line] = Field(default_factory=list, max_length=10)
    estimated_hours: int | None = Field(default=None, ge=1, le=500)
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None


def resources(items: list[dict[str, Any]]) -> list[Resource]:
    return [Resource.model_validate(i) for i in items]
