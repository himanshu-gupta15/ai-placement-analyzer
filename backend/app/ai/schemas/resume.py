"""Structured resume data the LLM returns (all fields optional: never invent)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.schemas.common import Evidenced

SCHEMA_VERSION = "resume.v1"

SkillCategory = Literal[
    "language", "framework", "library", "database", "cloud", "devops", "tool", "concept", "other"
]


class PersonalInfo(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    full_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    location: str | None = Field(default=None, max_length=200)
    links: list[str] = Field(default_factory=list, description="Profile/portfolio URLs as written")


class EducationEntry(Evidenced):
    institution: str | None = Field(default=None, max_length=300)
    degree: str | None = Field(default=None, max_length=300)
    field_of_study: str | None = Field(default=None, max_length=300)
    start_date: str | None = Field(default=None, max_length=50, description="As written")
    end_date: str | None = Field(default=None, max_length=50, description="As written")
    grade: str | None = Field(default=None, max_length=100, description="GPA/CGPA/percentage")


class Responsibility(Evidenced):
    description: str = Field(max_length=1000)


class ExperienceEntry(Evidenced):
    title: str | None = Field(default=None, max_length=300)
    organization: str | None = Field(default=None, max_length=300)
    location: str | None = Field(default=None, max_length=200)
    start_date: str | None = Field(default=None, max_length=50)
    end_date: str | None = Field(default=None, max_length=50)
    is_current: bool | None = None
    employment_type: str | None = Field(
        default=None, max_length=50, description="e.g. internship, full-time, part-time"
    )
    responsibilities: list[Responsibility] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)


class Skill(Evidenced):
    name: str = Field(max_length=100)
    category: SkillCategory = "other"


class Project(Evidenced):
    name: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=2000)
    technologies: list[str] = Field(default_factory=list)
    url: str | None = Field(default=None, max_length=500)


class Certification(Evidenced):
    name: str = Field(max_length=300)
    issuer: str | None = Field(default=None, max_length=200)
    date: str | None = Field(default=None, max_length=50)


class Achievement(Evidenced):
    description: str = Field(max_length=1000)


class ResumeExtraction(BaseModel):
    """Everything extracted from one resume. Missing information stays empty."""

    model_config = ConfigDict(extra="ignore")

    personal_info: PersonalInfo = Field(default_factory=PersonalInfo)
    education: list[EducationEntry] = Field(default_factory=list)
    experience: list[ExperienceEntry] = Field(default_factory=list)
    technical_skills: list[Skill] = Field(default_factory=list)
    soft_skills: list[Skill] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    achievements: list[Achievement] = Field(default_factory=list)
    responsibilities: list[Responsibility] = Field(
        default_factory=list,
        description="Positions of responsibility / leadership roles outside work experience",
    )
