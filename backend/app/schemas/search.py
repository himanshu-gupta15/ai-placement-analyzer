"""Request/response models for retrieval (search and requirement evidence)."""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.models.enums import DocumentType, SectionType
from app.schemas.documents import _clean_line

SearchQuery = Annotated[str, Field(min_length=1, max_length=1000), AfterValidator(_clean_line)]


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchQuery
    document_type: DocumentType | None = None
    resume_version_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    job_description_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    section_types: list[SectionType] | None = Field(default=None, max_length=20)
    top_k: int | None = Field(default=None, ge=1, le=50)


class SourceReferenceResponse(BaseModel):
    chunk_id: uuid.UUID
    document_type: DocumentType
    resume_version_id: uuid.UUID | None
    job_description_id: uuid.UUID | None
    section_type: SectionType | None
    section_name: str | None
    chunk_index: int
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int


class RetrievedChunkResponse(BaseModel):
    content: str
    source: SourceReferenceResponse
    score: float = Field(description="Ranking score within this result (fused + reranked)")
    similarity: float | None = Field(description="Cosine similarity, if found by vector search")
    methods: list[str] = Field(description="Which searches found it: vector, keyword, exact")
    matched_terms: list[str]


class SearchResponse(BaseModel):
    query: str
    results: list[RetrievedChunkResponse]
    embedding_model: str
    embedding_dim: int
    degraded: list[str] = Field(
        description="e.g. vector_unavailable: answered from keyword search only"
    )


class RequirementEvidence(BaseModel):
    requirement_id: uuid.UUID
    requirement_text: str
    normalized_skill: str | None
    evidence: list[RetrievedChunkResponse]


class JobEvidenceResponse(BaseModel):
    job_description_id: uuid.UUID
    resume_version_id: uuid.UUID
    requirements: list[RequirementEvidence]
    embedding_model: str
    embedding_dim: int
    degraded: list[str]
