"""Model -> response conversions for document endpoints (keeps routers thin)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import Response

from app.ai.rag.retrieval import RetrievalResult, RetrievedChunk
from app.models import JobDescription, ResumeSection, ResumeVersion
from app.schemas.documents import (
    IndexingState,
    JobDetail,
    JobRequirementResponse,
    JobSummary,
    ProcessingState,
    ResumeDetail,
    ResumeSectionResponse,
    ResumeSummary,
    ResumeVersionDetail,
    ResumeVersionSummary,
    extraction_summary,
)
from app.schemas.search import (
    JobEvidenceResponse,
    RequirementEvidence,
    RetrievedChunkResponse,
    SearchResponse,
    SourceReferenceResponse,
)
from app.services.jobs import JobWithRequirements
from app.services.resumes import DownloadableFile, ResumeWithVersions
from app.services.search import JobEvidence


def processing_state(row: ResumeVersion | JobDescription) -> ProcessingState:
    return ProcessingState.model_validate(row)


def indexing_state(row: ResumeVersion | JobDescription) -> IndexingState:
    return IndexingState(
        status=row.embedding_status,
        embedding_model=row.embedding_model,
        embedding_dim=row.embedding_dim,
        chunk_count=row.chunk_count,
        error_code=row.embedding_error,
        attempt_count=row.embedding_attempts,
        embedded_at=row.embedded_at,
    )


def version_summary(version: ResumeVersion) -> ResumeVersionSummary:
    return ResumeVersionSummary(
        id=version.id,
        resume_id=version.resume_id,
        version_number=version.version_number,
        original_filename=version.original_filename,
        mime_type=version.mime_type,
        file_size=version.file_size,
        page_count=version.page_count,
        sha256=version.sha256,
        created_at=version.created_at,
        processing=processing_state(version),
        indexing=indexing_state(version),
    )


def version_detail(
    version: ResumeVersion, sections: list[ResumeSection], *, include_text: bool
) -> ResumeVersionDetail:
    return ResumeVersionDetail(
        **version_summary(version).model_dump(),
        sections=[ResumeSectionResponse.model_validate(s) for s in sections],
        parsed=version.parsed or {},
        pages=version.pages or [],
        extraction=extraction_summary(version.extraction_metadata or {}),
        normalized_text=version.normalized_text if include_text else None,
    )


def resume_summary(item: ResumeWithVersions) -> ResumeSummary:
    current = next((v for v in item.versions if v.id == item.resume.current_version_id), None)
    return ResumeSummary(
        id=item.resume.id,
        title=item.resume.title,
        current_version=version_summary(current) if current else None,
        version_count=len(item.versions),
        created_at=item.resume.created_at,
        updated_at=item.resume.updated_at,
    )


def resume_detail(item: ResumeWithVersions) -> ResumeDetail:
    return ResumeDetail(
        id=item.resume.id,
        title=item.resume.title,
        current_version_id=item.resume.current_version_id,
        versions=[version_summary(v) for v in item.versions],
        created_at=item.resume.created_at,
        updated_at=item.resume.updated_at,
    )


def job_summary(job: JobDescription) -> JobSummary:
    return JobSummary(
        id=job.id,
        title=job.title,
        company_name=job.company_name,
        location=job.location,
        experience_level=job.experience_level,
        seniority_inferred=job.seniority_inferred,
        source=job.source,
        original_filename=job.original_filename,
        mime_type=job.mime_type,
        file_size=job.file_size,
        page_count=job.page_count,
        requirements_revision=job.requirements_revision,
        created_at=job.created_at,
        updated_at=job.updated_at,
        processing=processing_state(job),
        indexing=indexing_state(job),
    )


def job_detail(item: JobWithRequirements, *, include_text: bool) -> JobDetail:
    return JobDetail(
        **job_summary(item.job).model_dump(),
        requirements=[JobRequirementResponse.model_validate(r) for r in item.requirements],
        parsed=item.job.parsed or {},
        extraction=extraction_summary(item.job.extraction_metadata or {}),
        normalized_text=item.job.normalized_text if include_text else None,
    )


def file_response(file: DownloadableFile) -> Response:
    """Always a download (never rendered inline), never cached, never sniffed."""
    ascii_name = file.filename.encode("ascii", "ignore").decode().replace('"', "").replace("\\", "")
    ascii_name = ascii_name.strip() or "document"
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file.filename)}"
    return Response(
        content=file.data,
        media_type=file.mime_type,
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


def retrieved_chunk(chunk: RetrievedChunk) -> RetrievedChunkResponse:
    src = chunk.source
    return RetrievedChunkResponse(
        content=chunk.content,
        source=SourceReferenceResponse(
            chunk_id=src.chunk_id,
            document_type=src.document_type,
            resume_version_id=src.resume_version_id,
            job_description_id=src.job_description_id,
            section_type=src.section_type,
            section_name=src.section_name,
            chunk_index=src.chunk_index,
            page_start=src.page_start,
            page_end=src.page_end,
            char_start=src.char_start,
            char_end=src.char_end,
        ),
        score=chunk.score,
        similarity=chunk.similarity,
        methods=chunk.methods,
        matched_terms=chunk.matched_terms,
    )


def search_response(result: RetrievalResult) -> SearchResponse:
    return SearchResponse(
        query=result.query,
        results=[retrieved_chunk(c) for c in result.chunks],
        embedding_model=result.embedding_model,
        embedding_dim=result.embedding_dim,
        degraded=result.degraded,
    )


def job_evidence_response(evidence: JobEvidence, *, model: str, dim: int) -> JobEvidenceResponse:
    return JobEvidenceResponse(
        job_description_id=evidence.job.id,
        resume_version_id=evidence.resume_version.id,
        requirements=[
            RequirementEvidence(
                requirement_id=req.id,
                requirement_text=req.text,
                normalized_skill=req.normalized_skill,
                evidence=[retrieved_chunk(c) for c in result.chunks],
            )
            for req, result in evidence.items
        ],
        embedding_model=model,
        embedding_dim=dim,
        degraded=evidence.degraded,
    )
