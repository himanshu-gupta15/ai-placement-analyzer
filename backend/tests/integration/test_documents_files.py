"""Physical files: owner-scoped storage, reliable deletion, orphan cleanup, account deletion."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import utcnow
from app.core.config import Settings
from app.models import FileDeletion, JobDescription, Resume, ResumeVersion, User
from app.repositories.resumes import ResumeRepository
from app.services.files import FileLifecycle
from app.storage import DocumentKind, FileStorage, StorageUnavailableError, new_storage_key
from app.storage.local import LocalFileStorage
from tests.document_fixtures import DOCX_MIME, PDF_MIME, fixture_bytes, job_text
from tests.integration.auth_helpers import STRONG_PASSWORD, use
from tests.integration.conftest import make_user
from tests.integration.document_helpers import (
    JOBS,
    RESUMES,
    pending_deletions,
    run_document_jobs,
    stored_files,
    upload_resume,
    verified_user,
)


class BrokenStorage:
    """Local storage whose writes and/or deletes fail (an outage)."""

    backend_name = "broken"

    def __init__(self, inner: FileStorage, *, put: bool = False, delete: bool = False) -> None:
        self._inner = inner
        self._put, self._delete = put, delete

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        if self._put:
            raise StorageUnavailableError()
        await self._inner.put(key, data, content_type=content_type)

    async def delete(self, key: str) -> None:
        if self._delete:
            raise StorageUnavailableError()
        await self._inner.delete(key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _lifecycle(settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]) -> FileLifecycle:
    return FileLifecycle(
        sessionmaker=sessionmaker,
        storage=LocalFileStorage(settings.storage_local_root),
        orphan_grace=timedelta(minutes=settings.upload_orphan_grace_minutes),
    )


async def _make_due(db: AsyncSession) -> None:
    await db.execute(update(FileDeletion).values(not_before=utcnow() - timedelta(seconds=1)))
    await db.commit()


async def _count(db: AsyncSession, model: Any, user_id: Any) -> int:
    return int(
        await db.scalar(select(func.count()).select_from(model).where(model.user_id == user_id))
        or 0
    )


# --- account deletion ---------------------------------------------------------------


async def test_account_deletion_removes_every_stored_file_of_the_user_only(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    other_id, other = await verified_user(client, session)
    assert (await upload_resume(client, other, "resume_template.docx")).status_code == 202
    other_files = stored_files(settings)

    user_id, s = await verified_user(client, session)
    first = (await upload_resume(client, s, "resume_standard.pdf")).json()
    await upload_resume(client, s, "resume_multipage.pdf", resume_id=first["resume_id"])
    await upload_resume(client, s, "resume_unusual.docx")
    jd = await client.post(
        f"{JOBS}/upload",
        files={"file": ("jd.docx", fixture_bytes("job_backend.docx"), DOCX_MIME)},
        headers=s.headers(),
    )
    assert jd.status_code == 202
    assert (
        await client.post(JOBS, json={"text": job_text()}, headers=s.headers())
    ).status_code == 202
    await run_document_jobs(settings, sessionmaker)

    mine = [f for f in stored_files(settings) if f.startswith(f"users/{user_id}/")]
    assert len(mine) == 4  # 3 resume versions + 1 JD file (the pasted JD has no file)

    deleted = await client.request(
        "DELETE", "/api/v1/users/me", json={"password": STRONG_PASSWORD}, headers=s.headers()
    )
    assert deleted.status_code == 204, deleted.text

    assert stored_files(settings) == other_files  # every file of the user is gone, others kept
    assert await pending_deletions(session) == []
    session.expire_all()
    assert await session.get(User, user_id) is None
    for model in (Resume, ResumeVersion, JobDescription):
        assert await _count(session, model, user_id) == 0
    assert await _count(session, ResumeVersion, other_id) == 1


async def test_account_deletion_during_storage_outage_finishes_later(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    user_id, s = await verified_user(client, session)
    await upload_resume(client, s)
    await upload_resume(client, s, "resume_template.docx")
    assert len(stored_files(settings)) == 2

    healthy = app.state.storage
    app.state.storage = BrokenStorage(healthy, delete=True)
    try:
        deleted = await client.request(
            "DELETE", "/api/v1/users/me", json={"password": STRONG_PASSWORD}, headers=s.headers()
        )
    finally:
        app.state.storage = healthy
    # The account is gone immediately; the files are queued, not forgotten.
    assert deleted.status_code == 204
    assert await session.get(User, user_id) is None
    assert len(stored_files(settings)) == 2
    session.expire_all()
    queued = (await session.execute(select(FileDeletion))).scalars().all()
    assert len(queued) == 2
    assert all(row.attempts == 1 and row.last_error == "StorageUnavailableError" for row in queued)

    assert await _lifecycle(settings, sessionmaker).purge_due() == 2  # the cron job
    assert stored_files(settings) == []
    assert await pending_deletions(session) == []


async def test_failed_password_check_deletes_nothing(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    _, s = await verified_user(client, session)
    await upload_resume(client, s)
    response = await client.request(
        "DELETE", "/api/v1/users/me", json={"password": "wrong-password-123"}, headers=s.headers()
    )
    assert response.status_code == 400
    assert len(stored_files(settings)) == 1
    assert await pending_deletions(session) == []


# --- document deletion ---------------------------------------------------------------


async def test_interrupted_document_deletion_is_completed_by_the_cron(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    body = (await upload_resume(client, s)).json()
    healthy = app.state.storage
    app.state.storage = BrokenStorage(healthy, delete=True)
    try:
        response = await client.delete(f"{RESUMES}/{body['resume_id']}", headers=s.headers())
    finally:
        app.state.storage = healthy
    assert response.status_code == 204
    assert (await client.get(f"{RESUMES}/{body['resume_id']}")).status_code == 404
    assert len(stored_files(settings)) == 1
    assert len(await pending_deletions(session)) == 1

    assert await _lifecycle(settings, sessionmaker).purge_due() == 1
    assert stored_files(settings) == []
    assert await _lifecycle(settings, sessionmaker).purge_due() == 0


# --- uploads that do not complete ----------------------------------------------------


async def test_storage_outage_on_upload_returns_503_and_creates_nothing(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    user_id, s = await verified_user(client, session)
    healthy = app.state.storage
    app.state.storage = BrokenStorage(healthy, put=True)
    try:
        response = await upload_resume(client, s)
    finally:
        app.state.storage = healthy
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "STORAGE_UNAVAILABLE"
    assert await _count(session, Resume, user_id) == 0
    assert stored_files(settings) == []
    # The upload intent is cleaned up by the cron once its grace period passes.
    assert len(await pending_deletions(session)) == 1
    assert await _lifecycle(settings, sessionmaker).purge_due() == 0  # still in its grace period
    await _make_due(session)
    assert await _lifecycle(settings, sessionmaker).purge_due() == 1
    assert await pending_deletions(session) == []


async def test_database_failure_after_storing_removes_the_file(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id, s = await verified_user(client, session)
    original = ResumeRepository.add

    async def failing_add(self: ResumeRepository, row: Any) -> Any:
        if isinstance(row, ResumeVersion):
            raise OperationalError("INSERT", {}, ConnectionResetError("connection reset"))
        return await original(self, row)

    monkeypatch.setattr(ResumeRepository, "add", failing_add)
    response = await upload_resume(client, s)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert stored_files(settings) == []  # removed by the rollback hook
    assert await pending_deletions(session) == []
    assert await _count(session, Resume, user_id) == 0


async def test_crash_between_storing_and_commit_leaves_no_orphan(
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """The process dies after the file is written but before the row is committed."""
    user = await make_user(session)
    await session.commit()
    lifecycle = _lifecycle(settings, sessionmaker)
    key = new_storage_key(user.id, DocumentKind.RESUME)
    async with sessionmaker() as doomed:
        await lifecycle.store_for(doomed, key, b"%PDF-1.7 orphan", content_type=PDF_MIME)
        # No commit and no rollback hooks: the transaction just disappears with the process.
    assert stored_files(settings) == [key]
    assert await lifecycle.purge_due() == 0  # within the grace period: may still be adopted
    await _make_due(session)
    assert await lifecycle.purge_due() == 1
    assert stored_files(settings) == []


async def test_committed_uploads_are_never_purged(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    assert (await upload_resume(client, s)).status_code == 202
    assert await pending_deletions(session) == []  # the intent was cancelled with the commit
    await _make_due(session)
    assert await _lifecycle(settings, sessionmaker).purge_due() == 0
    assert len(stored_files(settings)) == 1


async def test_files_of_different_users_never_share_a_prefix(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    first_id, first = await verified_user(client, session)
    await upload_resume(client, first)
    second_id, second = await verified_user(client, session)
    use(client, second)
    await upload_resume(client, second)
    prefixes = {f.split("/")[1] for f in stored_files(settings)}
    assert prefixes == {str(first_id), str(second_id)}
