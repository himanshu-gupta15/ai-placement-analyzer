"""Structured job description data the LLM returns."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.schemas.common import Evidenced

SCHEMA_VERSION = "job.v1"

ExperienceLevelLiteral = Literal["intern", "entry", "mid", "senior", "lead"]


class JobRequirementItem(Evidenced):
    text: str = Field(max_length=1000, description="The requirement, concise, as stated")
    skill: str | None = Field(
        default=None, max_length=120, description="The single skill/tool named, if any"
    )
    min_years: int | None = Field(default=None, ge=0, le=50)


class JobExtraction(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    title: str | None = Field(default=None, max_length=200)
    company_name: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    experience_level: ExperienceLevelLiteral | None = None
    required_skills: list[JobRequirementItem] = Field(default_factory=list)
    preferred_skills: list[JobRequirementItem] = Field(default_factory=list)
    responsibilities: list[JobRequirementItem] = Field(default_factory=list)
    experience_requirements: list[JobRequirementItem] = Field(default_factory=list)
    education_requirements: list[JobRequirementItem] = Field(default_factory=list)
    tools: list[JobRequirementItem] = Field(default_factory=list)
    soft_skills: list[JobRequirementItem] = Field(default_factory=list)
