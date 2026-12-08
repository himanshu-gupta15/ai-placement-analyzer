"""Helpers for document integration tests: verified users, uploads, a real worker."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx
from arq.worker import Worker
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.redis import create_arq_redis
from app.models import FileDeletion, User
from app.tasks.documents import (
    index_document,
    process_document,
    purge_deleted_files,
    recover_stalled_documents,
)
from tests.document_fixtures import DOCX_MIME, PDF_MIME, fixture_bytes
from tests.integration.auth_helpers import Session, register_and_login, use

RESUMES = "/api/v1/resumes"
JOBS = "/api/v1/jobs"


async def verified_user(client: httpx.AsyncClient, db: AsyncSession) -> tuple[uuid.UUID, Session]:
    """Register and log in, then mark the email as verified (the flow is tested elsewhere)."""
    email, session = await register_and_login(client)
    user_id = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
    await db.execute(update(User).where(User.id == user_id).values(is_verified=True))
    await db.commit()
    use(client, session)
    return user_id, session


def mime_for(name: str) -> str:
    return PDF_MIME if name.endswith(".pdf") else DOCX_MIME


async def upload_resume(
    client: httpx.AsyncClient,
    session: Session,
    fixture: str = "resume_standard.pdf",
    *,
    data: bytes | None = None,
    filename: str | None = None,
    content_type: str | None = None,
    title: str | None = None,
    resume_id: uuid.UUID | str | None = None,
) -> httpx.Response:
    files = {
        "file": (
            filename or fixture,
            data if data is not None else fixture_bytes(fixture),
            content_type or mime_for(filename or fixture),
        )
    }
    url = f"{RESUMES}/{resume_id}/versions" if resume_id else RESUMES
    return await client.post(
        url,
        files=files,
        data={"title": title} if title else None,
        headers=session.headers(),
    )


async def run_document_jobs(
    settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> dict[str, Any]:
    """Run a real ARQ worker (burst mode) until every queued job is done.

    Covers document processing/indexing and analyses (with the real Postgres
    LangGraph checkpointer).
    """
    from app.tasks.analyses import (
        build_analysis_context,
        close_checkpointer,
        open_checkpointer,
        recover_analyses,
        run_analysis,
    )

    redis = create_arq_redis(settings)
    ctx = document_context(settings, sessionmaker, redis)
    build_analysis_context(ctx, settings, await open_checkpointer(ctx, settings))
    worker = Worker(
        functions=[
            process_document,
            index_document,
            recover_stalled_documents,
            purge_deleted_files,
            run_analysis,
            recover_analyses,
        ],
        redis_pool=redis,
        queue_name=settings.queue_name,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
        max_tries=1,
        ctx=ctx,
    )
    try:
        await worker.main()
    finally:
        await close_checkpointer(ctx)
        await redis.aclose()
    return ctx


def document_context(
    settings: Settings, sessionmaker: async_sessionmaker[AsyncSession], redis: Any
) -> dict[str, Any]:
    # Imported here: app.tasks.worker reads settings at import time, which must
    # happen after the integration environment is in place.
    from app.tasks.worker import build_document_context

    ctx: dict[str, Any] = {"redis": redis, "sessionmaker": sessionmaker, "settings": settings}
    build_document_context(ctx, settings)
    return ctx


def stored_files(settings: Settings) -> list[str]:
    """Storage keys of every file currently on disk (temp files included)."""
    root = Path(settings.storage_local_root)
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


async def pending_deletions(db: AsyncSession) -> list[str]:
    db.expire_all()
    return list((await db.execute(select(FileDeletion.storage_key))).scalars())
