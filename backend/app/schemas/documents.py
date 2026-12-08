"""Request/response models for resumes and job descriptions."""

from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.models.enums import (
    EmbeddingStatus,
    ExperienceLevel,
    JobSource,
    ProcessingStatus,
    Provenance,
    RequirementCategory,
    RequirementSource,
    SectionType,
)


def _clean_line(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    if any(unicodedata.category(ch) in {"Cc", "Cf"} for ch in value):
        raise ValueError("must not contain control characters")
    value = " ".join(value.split())
    if not value:
        raise ValueError("must not be empty")
    return value


def _clean_text(value: str) -> str:
    # Keep newlines and tabs (structure matters); drop other control characters.
    value = unicodedata.normalize("NFKC", value)
    return "".join(ch for ch in value if ch in "\n\t" or unicodedata.category(ch) != "Cc").strip()


Title = Annotated[str, Field(min_length=1, max_length=120), AfterValidator(_clean_line)]
JobTitle = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_clean_line)]
ShortLine = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_clean_line)]
RequirementText = Annotated[str, Field(min_length=1, max_length=1000), AfterValidator(_clean_line)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- shared


class ProcessingState(BaseModel):
    """What the client polls while a document is processed."""

    model_config = ConfigDict(from_attributes=True)

    status: ProcessingStatus
    processing_stage: str | None
    error_code: str | None
    error_message: str | None
    retryable: bool
    attempt_count: int
    queued_at: datetime | None
    processed_at: datetime | None


class IndexingState(BaseModel):
    """Chunking/embedding for retrieval; separate from processing (never fails a document)."""

    status: EmbeddingStatus | None = Field(
        description="null until processing completes; then pending/processing/completed/failed"
    )
    embedding_model: str | None
    embedding_dim: int | None
    chunk_count: int | None
    error_code: str | None
    attempt_count: int
    embedded_at: datetime | None


class EvidenceSpan(BaseModel):
    quote: str
    char_start: int
    char_end: int
    page: int | None


def extraction_summary(metadata: dict[str, Any]) -> dict[str, Any]:
    """The parts of extraction metadata that are safe and useful for clients."""
    text = metadata.get("text", {})
    ai = metadata.get("ai", {})
    return {
        "extractor": text.get("extractor"),
        "warnings": text.get("warnings", []),
        "scanned_pages": text.get("document", {}).get("scanned_pages", []),
        "empty_pages": text.get("document", {}).get("empty_pages", []),
        "ai_provider": ai.get("provider"),
        "ai_model": ai.get("model"),
        "versions": ai.get("versions", {}),
        "input_truncated": ai.get("input_truncated", False),
        "verification": ai.get("verification", {}),
    }


# --------------------------------------------------------------------------- resumes


class ResumeVersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    resume_id: uuid.UUID
    version_number: int
    original_filename: str
    mime_type: str
    file_size: int
    page_count: int | None
    sha256: str
    created_at: datetime
    processing: ProcessingState
    indexing: IndexingState


class ResumeSectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    section_type: SectionType
    order_index: int
    heading_raw: str | None
    content: str
    items: list[dict[str, Any]]
    char_start: int | None
    char_end: int | None


class ResumeVersionDetail(ResumeVersionSummary):
    sections: list[ResumeSectionResponse]
    parsed: dict[str, Any]
    pages: list[dict[str, Any]]
    extraction: dict[str, Any]
    normalized_text: str | None = Field(
        default=None, description="Present only with ?include_text=true"
    )


class ResumeSummary(BaseModel):
    id: uuid.UUID
    title: str
    current_version: ResumeVersionSummary | None
    version_count: int
    created_at: datetime
    updated_at: datetime


class ResumeDetail(BaseModel):
    id: uuid.UUID
    title: str
    current_version_id: uuid.UUID | None
    versions: list[ResumeVersionSummary]
    created_at: datetime
    updated_at: datetime


class UploadAccepted(BaseModel):
    """202 response: the file is stored; processing continues in the background."""

    resume_id: uuid.UUID
    version: ResumeVersionSummary


class RenameResumeRequest(_Request):
    title: Title


# --------------------------------------------------------------------------- jobs


class CreateJobFromTextRequest(_Request):
    text: Annotated[str, Field(min_length=50), AfterValidator(_clean_text)]
    title: JobTitle | None = None
    company_name: ShortLine | None = None


class UpdateJobRequest(_Request):
    title: JobTitle | None = None
    company_name: ShortLine | None = None
    location: ShortLine | None = None
    experience_level: ExperienceLevel | None = None


class RequirementInput(_Request):
    id: uuid.UUID | None = Field(default=None, description="Omit for a new requirement")
    category: RequirementCategory
    text: RequirementText
    min_years: int | None = Field(default=None, ge=0, le=50)


class ReplaceRequirementsRequest(_Request):
    requirements: list[RequirementInput] = Field(max_length=300)


class JobRequirementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    category: RequirementCategory
    text: str
    normalized_skill: str | None
    min_years: int | None
    source: RequirementSource
    provenance: Provenance | None
    evidence: EvidenceSpan | None
    order_index: int


class JobSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    company_name: str | None
    location: str | None
    experience_level: ExperienceLevel
    seniority_inferred: ExperienceLevel | None
    source: JobSource
    original_filename: str | None
    mime_type: str | None
    file_size: int | None
    page_count: int | None
    requirements_revision: int
    created_at: datetime
    updated_at: datetime
    processing: ProcessingState
    indexing: IndexingState


class JobDetail(JobSummary):
    requirements: list[JobRequirementResponse]
    parsed: dict[str, Any]
    extraction: dict[str, Any]
    normalized_text: str | None = None
