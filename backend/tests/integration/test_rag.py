"""RAG end to end: process -> chunk -> embed -> store -> retrieve, with real Postgres/pgvector.

Embeddings use the offline hashing provider (EMBEDDING_PROVIDER=fake): real
vectors in a real HNSW index, deterministic and without API keys.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from langchain_core.embeddings import Embeddings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.embeddings import HashingEmbeddings, ValidatedEmbeddings
from app.ai.rag.retrieval import OwnedChunkRetriever, Retriever
from app.core.clock import utcnow
from app.core.config import Settings
from app.models import DocumentChunk, JobDescription, ResumeVersion
from app.models.enums import DocumentType, EmbeddingStatus, ProcessingStatus
from app.repositories.chunks import ChunkScope
from app.repositories.indexing import IndexingRepository
from app.services.indexing import DocumentIndexer
from app.services.processing import RetryLater
from tests.document_fixtures import job_text
from tests.integration.auth_helpers import Session, use
from tests.integration.document_helpers import (
    JOBS,
    RESUMES,
    run_document_jobs,
    upload_resume,
    verified_user,
)

SEARCH = "/api/v1/search"
RESUME = DocumentType.RESUME
JD = DocumentType.JOB_DESCRIPTION


async def _resume(
    client: httpx.AsyncClient,
    s: Session,
    fixture: str = "resume_standard.pdf",
    resume_id: str | None = None,
) -> dict[str, Any]:
    response = await upload_resume(client, s, fixture, resume_id=resume_id)
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


async def _job(client: httpx.AsyncClient, s: Session, text: str | None = None) -> dict[str, Any]:
    response = await client.post(JOBS, json={"text": text or job_text()}, headers=s.headers())
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


async def _search(client: httpx.AsyncClient, s: Session, **body: Any) -> httpx.Response:
    return await client.post(SEARCH, json=body, headers=s.headers())


async def _chunks(db: AsyncSession, **where: Any) -> list[DocumentChunk]:
    stmt = (
        select(DocumentChunk)
        .filter_by(**where)
        .order_by(DocumentChunk.chunk_index)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars())


async def _row(db: AsyncSession, model: Any, row_id: str | uuid.UUID) -> Any:
    return await db.get(model, uuid.UUID(str(row_id)), populate_existing=True)


class _Scripted(Embeddings):
    """Hashing vectors, but fails as scripted first; counts embedded texts."""

    def __init__(self, dim: int, errors: Sequence[BaseException] = (), size: int | None = None):
        self._inner = HashingEmbeddings(dim)
        self._size = size
        self.errors = list(errors)
        self.embedded = 0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.errors:
            raise self.errors.pop(0)
        self.embedded += len(texts)
        vectors = self._inner.embed_documents(texts)
        return [v[: self._size] if self._size else v for v in vectors]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def _indexer(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    inner: Embeddings,
    *,
    model: str | None = None,
) -> DocumentIndexer:
    embeddings = ValidatedEmbeddings(
        inner,
        provider="test",
        model=model or settings.embedding_model,
        dimensions=settings.embedding_dim,
        timeout_s=5,
        max_retries=0,
    )
    return DocumentIndexer(sessionmaker=sessionmaker, embeddings=embeddings, settings=settings)


async def _mark_pending(
    sessionmaker: async_sessionmaker[AsyncSession],
    document_type: DocumentType,
    document_id: uuid.UUID,
    settings: Settings,
    model: str | None = None,
) -> None:
    async with sessionmaker() as db, db.begin():
        queued = await IndexingRepository(db, document_type).mark_pending(
            document_id,
            now=utcnow(),
            model=model or settings.embedding_model,
            dim=settings.embedding_dim,
            force=True,
        )
        assert queued is not None


# --------------------------------------------------------------------------- acceptance


async def test_processed_documents_are_indexed_and_searchable(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    user_id, s = await verified_user(client, session)
    uploaded = await _resume(client, s)
    version_id = uploaded["version"]["id"]
    assert uploaded["version"]["indexing"]["status"] is None  # not processed yet
    job = await _job(client, s)

    await run_document_jobs(settings, sessionmaker)

    version = (await client.get(f"{RESUMES}/{uploaded['resume_id']}/versions/{version_id}")).json()
    assert version["processing"]["status"] == "completed"
    indexing = version["indexing"]
    assert indexing["status"] == "completed"
    assert indexing["embedding_model"] == settings.embedding_model
    assert indexing["embedding_dim"] == settings.embedding_dim
    assert indexing["chunk_count"] > 3
    job_detail = (await client.get(f"{JOBS}/{job['id']}")).json()
    assert job_detail["indexing"]["status"] == "completed"

    # Stored chunks carry the metadata retrieval and grounding need.
    chunks = await _chunks(session, resume_version_id=uuid.UUID(version_id))
    assert len(chunks) == indexing["chunk_count"]
    text = (await _row(session, ResumeVersion, version_id)).normalized_text
    for chunk in chunks:
        assert chunk.user_id == user_id
        assert chunk.embedding_dim == settings.embedding_dim
        assert chunk.embedding_model == settings.embedding_model
        assert len(chunk.embedding) == settings.embedding_dim
        assert text[chunk.char_start : chunk.char_end] == chunk.content
        assert chunk.page_start == 1 and chunk.section_name
        assert chunk.content_hash and len(chunk.content_hash) == 64
        assert chunk.metadata_["resume_id"] == uploaded["resume_id"]
        assert chunk.metadata_["version_number"] == 1
    sections = {c.section_type.value for c in chunks if c.section_type}
    assert {"experience", "projects", "skills", "education"} <= sections
    jd_sections = {
        c.section_name for c in await _chunks(session, job_description_id=uuid.UUID(job["id"]))
    }
    assert {"Responsibilities", "Requirements", "Nice to have"} <= jd_sections

    # Grounded search results with source references.
    response = await _search(client, s, query="FastAPI internship report generation")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["degraded"] == []
    assert body["embedding_model"] == settings.embedding_model
    top = body["results"][0]
    assert "FastAPI" in top["content"]
    assert top["source"]["resume_version_id"] == version_id
    assert top["source"]["section_type"] == "experience"
    assert top["source"]["page_start"] == 1
    assert "vector" in top["methods"]
    assert 0 < top["similarity"] <= 1
    assert text[top["source"]["char_start"] : top["source"]["char_end"]] == top["content"]

    # Requirement -> resume evidence.
    response = await client.get(
        f"{JOBS}/{job['id']}/evidence", params={"resume_version_id": version_id}
    )
    assert response.status_code == 200, response.text
    evidence = {r["requirement_text"]: r["evidence"] for r in response.json()["requirements"]}
    postgres = next(v for k, v in evidence.items() if "PostgreSQL" in k and "SQL" in k)
    assert postgres and "PostgreSQL" in postgres[0]["content"]
    docker = next(v for k, v in evidence.items() if "Docker" in k)
    assert any("Docker" in e["content"] for e in docker)
    for items in evidence.values():
        for item in items:
            assert item["source"]["resume_version_id"] == version_id


async def test_exact_skill_terms_and_filters(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    await _resume(client, s, "resume_two_column.pdf")
    job = await _job(client, s)
    await run_document_jobs(settings, sessionmaker)

    body = (await _search(client, s, query="Go")).json()
    assert body["results"], body
    top = body["results"][0]
    assert "exact" in top["methods"] and top["matched_terms"] == ["Go"]
    for result in body["results"]:
        if "exact" in result["methods"]:
            assert "Go" in result["content"]

    only_jobs = (
        await _search(client, s, query="Kubernetes", document_type="job_description")
    ).json()
    assert only_jobs["results"]
    assert {r["source"]["job_description_id"] for r in only_jobs["results"]} == {job["id"]}

    skills_only = (await _search(client, s, query="Kubernetes", section_types=["skills"])).json()
    assert skills_only["results"]
    assert {r["source"]["section_type"] for r in skills_only["results"]} == {"skills"}

    limited = (await _search(client, s, query="Kubernetes", top_k=2)).json()
    assert len(limited["results"]) <= 2


async def test_unrelated_query_returns_nothing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    await _resume(client, s)
    await run_document_jobs(settings, sessionmaker)
    body = (await _search(client, s, query="zxqv wpkj underwater basket weaving")).json()
    assert body["results"] == []


async def test_search_with_nothing_indexed_and_validation(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, s = await verified_user(client, session)
    body = (await _search(client, s, query="python")).json()
    assert body["results"] == [] and body["degraded"] == []
    for bad in [
        {"query": ""},
        {"query": "x" * 1001},
        {"query": "a", "top_k": 0},
        {"query": "a", "extra": 1},
        {"query": "a", "section_types": ["nope"]},
    ]:
        assert (await _search(client, s, **bad)).status_code == 422, bad


async def test_search_requires_verified_user_and_csrf(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    assert (await client.post(SEARCH, json={"query": "python"})).status_code == 401
    await verified_user(client, session)
    response = await client.post(SEARCH, json={"query": "python"})  # no CSRF header
    assert response.status_code == 403


# --------------------------------------------------------------------------- isolation


async def test_users_never_see_each_others_chunks(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    app: FastAPI,
) -> None:
    owner_id, owner = await verified_user(client, session)
    uploaded = await _resume(client, owner)
    job = await _job(client, owner)
    await run_document_jobs(settings, sessionmaker)
    version_id = uploaded["version"]["id"]
    assert (await _search(client, owner, query="FastAPI")).json()["results"]

    intruder_id, intruder = await verified_user(client, session)
    # Same query, and explicitly naming the owner's documents: nothing comes back.
    for body in [
        {"query": "FastAPI"},
        {"query": "FastAPI", "resume_version_ids": [version_id]},
        {"query": "Kubernetes", "job_description_ids": [job["id"]]},
    ]:
        response = await _search(client, intruder, **body)
        assert response.status_code == 200
        assert response.json()["results"] == [], body
    response = await client.get(
        f"{JOBS}/{job['id']}/evidence", params={"resume_version_id": version_id}
    )
    assert response.status_code == 404
    for url in [
        f"{JOBS}/{job['id']}/reindex",
        f"{RESUMES}/{uploaded['resume_id']}/versions/{version_id}/reindex",
    ]:
        assert (await client.post(url, headers=intruder.headers())).status_code == 404

    # Also at the service layer, and through the LangChain retriever adapter.
    retriever: Retriever = app.state.retriever
    async with sessionmaker() as db:
        result = await retriever.retrieve(
            db, user_id=intruder_id, query="FastAPI", scope=ChunkScope()
        )
        assert result.chunks == []
    adapter = OwnedChunkRetriever(
        retriever=retriever, sessionmaker=sessionmaker, user_id=intruder_id
    )
    assert await adapter.ainvoke("FastAPI") == []
    owned = OwnedChunkRetriever(retriever=retriever, sessionmaker=sessionmaker, user_id=owner_id)
    documents = await owned.ainvoke("FastAPI internship")
    assert documents and documents[0].metadata["resume_version_id"] == version_id
    use(client, owner)


# --------------------------------------------------------------------------- versions


async def test_versions_are_indexed_separately_and_scoped(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    first = await _resume(client, s)
    second = await _resume(client, s, "resume_two_column.pdf", resume_id=first["resume_id"])
    await run_document_jobs(settings, sessionmaker)
    v1, v2 = first["version"]["id"], second["version"]["id"]

    v2_chunks = await _chunks(session, resume_version_id=uuid.UUID(v2))
    assert v2_chunks and all(c.metadata_["version_number"] == 2 for c in v2_chunks)

    scoped = (await _search(client, s, query="Kubernetes", resume_version_ids=[v1])).json()
    assert all(r["source"]["resume_version_id"] == v1 for r in scoped["results"])
    scoped = (await _search(client, s, query="Kubernetes", resume_version_ids=[v2])).json()
    assert scoped["results"]
    assert all(r["source"]["resume_version_id"] == v2 for r in scoped["results"])

    # Deleting a version removes its chunks (cascade); the other version is untouched.
    response = await client.delete(
        f"{RESUMES}/{first['resume_id']}/versions/{v2}", headers=s.headers()
    )
    assert response.status_code == 204
    assert await _chunks(session, resume_version_id=uuid.UUID(v2)) == []
    assert await _chunks(session, resume_version_id=uuid.UUID(v1))


async def test_reindex_replaces_chunks_reuses_vectors_and_handles_model_change(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    uploaded = await _resume(client, s)
    await run_document_jobs(settings, sessionmaker)
    version_id = uuid.UUID(uploaded["version"]["id"])
    before = await _chunks(session, resume_version_id=version_id)

    # Re-index through the API: same text and model -> every vector is re-used.
    url = f"{RESUMES}/{uploaded['resume_id']}/versions/{version_id}/reindex"
    response = await client.post(url, headers=s.headers())
    assert response.status_code == 202, response.text
    assert response.json()["indexing"]["status"] == "pending"
    await run_document_jobs(settings, sessionmaker)
    after = await _chunks(session, resume_version_id=version_id)
    assert [c.content_hash for c in after] == [c.content_hash for c in before]
    assert {c.id for c in after}.isdisjoint({c.id for c in before})  # replaced, not duplicated
    stats = (await _row(session, ResumeVersion, version_id)).extraction_metadata["indexing"]
    assert stats["vectors_reused"] == len(after) and stats["vectors_embedded"] == 0

    # A different model: nothing is re-used and the old model's chunks are gone.
    inner = _Scripted(settings.embedding_dim)
    await _mark_pending(sessionmaker, RESUME, version_id, settings, model="other-model")
    assert (
        await _indexer(settings, sessionmaker, inner, model="other-model").index(RESUME, version_id)
        == "completed"
    )
    assert inner.embedded == len(after)
    chunks = await _chunks(session, resume_version_id=version_id)
    assert {c.embedding_model for c in chunks} == {"other-model"}
    # Vector search never compares vectors from different models; the API, still on
    # the configured model, sees no vector hits and says the document is not indexed.
    body = (await _search(client, s, query="FastAPI internship report generation")).json()
    assert all("vector" not in r["methods"] for r in body["results"])
    job = await _job(client, s)
    await run_document_jobs(settings, sessionmaker)
    response = await client.get(
        f"{JOBS}/{job['id']}/evidence", params={"resume_version_id": str(version_id)}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DOCUMENT_NOT_READY"


async def test_reindex_requires_a_processed_document(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, s = await verified_user(client, session)
    job = await _job(client, s)  # not processed yet: no worker has run
    response = await client.post(f"{JOBS}/{job['id']}/reindex", headers=s.headers())
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DOCUMENT_NOT_READY"
    missing = await client.post(f"{JOBS}/{uuid.uuid4()}/reindex", headers=s.headers())
    assert missing.status_code == 404


# --------------------------------------------------------------------------- failures


class ProviderRateLimit(Exception):
    status_code = 429


class ProviderBadRequest(Exception):
    status_code = 400


async def _processed_job(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> uuid.UUID:
    _, s = await verified_user(client, session)
    job = await _job(client, s)
    await run_document_jobs(settings, sessionmaker)
    async with sessionmaker() as db, db.begin():
        await db.execute(DocumentChunk.__table__.delete())
    await _mark_pending(sessionmaker, JD, uuid.UUID(job["id"]), settings)
    return uuid.UUID(job["id"])


async def test_transient_provider_failures_retry_then_fail_without_failing_the_document(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    job_id = await _processed_job(client, session, settings, sessionmaker)
    inner = _Scripted(settings.embedding_dim, errors=[ProviderRateLimit()] * 10)
    indexer = _indexer(settings, sessionmaker, inner)
    for _ in range(settings.processing_max_attempts - 1):
        with pytest.raises(RetryLater):
            await indexer.index(JD, job_id)
        row = await _row(session, JobDescription, job_id)
        assert row.embedding_status is EmbeddingStatus.PENDING
        assert row.embedding_error == "embedding_ProviderRateLimit"
    assert await indexer.index(JD, job_id) == "failed"
    row = await _row(session, JobDescription, job_id)
    assert row.embedding_status is EmbeddingStatus.FAILED
    assert row.embedding_attempts == settings.processing_max_attempts
    assert row.status is ProcessingStatus.COMPLETED  # the document itself is fine
    assert await _chunks(session, job_description_id=job_id) == []


async def test_transient_failure_then_success(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    job_id = await _processed_job(client, session, settings, sessionmaker)
    indexer = _indexer(
        settings, sessionmaker, _Scripted(settings.embedding_dim, errors=[TimeoutError()])
    )
    with pytest.raises(RetryLater):
        await indexer.index(JD, job_id)
    assert await indexer.index(JD, job_id) == "completed"
    row = await _row(session, JobDescription, job_id)
    assert row.embedding_status is EmbeddingStatus.COMPLETED and row.embedding_error is None
    assert len(await _chunks(session, job_description_id=job_id)) == row.chunk_count


@pytest.mark.parametrize(
    ("inner_kwargs", "error"),
    [
        ({"size": 7}, "embedding_invalid_output"),  # wrong vector size
        (
            {"errors": [ProviderBadRequest()]},
            "embedding_permanent",
        ),  # e.g. invalid key / bad request
    ],
)
async def test_bad_embeddings_and_permanent_errors_fail_at_once(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    inner_kwargs: dict[str, Any],
    error: str,
) -> None:
    job_id = await _processed_job(client, session, settings, sessionmaker)
    inner = _Scripted(settings.embedding_dim, **inner_kwargs)
    assert await _indexer(settings, sessionmaker, inner).index(JD, job_id) == "failed"
    row = await _row(session, JobDescription, job_id)
    assert row.embedding_status is EmbeddingStatus.FAILED
    assert row.embedding_error == error
    assert row.embedding_attempts == 1
    assert await _chunks(session, job_description_id=job_id) == []


async def test_duplicate_and_late_index_jobs_are_skipped(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    job_id = await _processed_job(client, session, settings, sessionmaker)
    indexer = _indexer(settings, sessionmaker, _Scripted(settings.embedding_dim))
    assert await indexer.index(JD, job_id) == "completed"
    count = len(await _chunks(session, job_description_id=job_id))
    assert await indexer.index(JD, job_id) == "skipped"  # nothing pending
    assert len(await _chunks(session, job_description_id=job_id)) == count
    assert await indexer.index(JD, uuid.uuid4()) == "skipped"  # deleted / unknown


async def test_search_degrades_to_keyword_when_embeddings_are_down(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    app: FastAPI,
) -> None:
    _, s = await verified_user(client, session)
    await _resume(client, s)
    await run_document_jobs(settings, sessionmaker)
    failing = ValidatedEmbeddings(
        _Scripted(settings.embedding_dim, errors=[ProviderRateLimit()] * 10),
        provider="test",
        model=settings.embedding_model,
        dimensions=settings.embedding_dim,
        max_retries=0,
    )
    app.state.retriever = Retriever(embeddings=failing, settings=settings)
    body = (await _search(client, s, query="PostgreSQL migrations")).json()
    assert body["degraded"] == ["vector_unavailable"]
    assert body["results"]
    assert all("vector" not in r["methods"] and r["similarity"] is None for r in body["results"])
    assert "PostgreSQL" in body["results"][0]["content"]


async def test_search_is_rate_limited(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    app: FastAPI,
) -> None:
    app.state.settings = settings.model_copy(update={"search_requests_per_hour": 2})
    _, s = await verified_user(client, session)
    assert (await _search(client, s, query="a")).status_code == 200
    assert (await _search(client, s, query="a")).status_code == 200
    response = await _search(client, s, query="a")
    assert response.status_code == 429


async def test_reembed_command_queues_outdated_documents(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app.cli import _reembed

    _, s = await verified_user(client, session)
    job = await _job(client, s)
    await run_document_jobs(settings, sessionmaker)
    capsys.readouterr()
    await _reembed(settings, limit=100, dry_run=False)
    assert "job_description: 0 outdated" in capsys.readouterr().out  # all up to date

    # Pretend the configured model changed after indexing.
    job_id = uuid.UUID(job["id"])
    async with sessionmaker() as db, db.begin():
        row = await db.get(JobDescription, job_id)
        assert row is not None
        row.embedding_model = "retired-model"
    await _reembed(settings, limit=100, dry_run=True)
    assert "job_description: 1 outdated, would queue 1" in capsys.readouterr().out
    assert (
        await _row(session, JobDescription, job_id)
    ).embedding_status is EmbeddingStatus.COMPLETED

    await _reembed(settings, limit=100, dry_run=False)
    assert "job_description: 1 outdated, queued 1" in capsys.readouterr().out
    await run_document_jobs(settings, sessionmaker)
    row = await _row(session, JobDescription, job_id)
    assert row.embedding_status is EmbeddingStatus.COMPLETED
    assert row.embedding_model == settings.embedding_model
