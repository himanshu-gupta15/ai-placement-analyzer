"""ARQ queue and worker jobs against real Redis and PostgreSQL."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from arq.jobs import Job
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.redis import create_arq_redis
from app.models import PasswordResetToken, RefreshToken
from app.tasks.queue import TaskQueue
from tests.integration.conftest import make_user


async def test_enqueue_returns_job_id_and_job_is_queued(settings: Settings) -> None:
    redis = create_arq_redis(settings)
    try:
        queue = TaskQueue(redis, settings.queue_name)
        job_id = await queue.enqueue("purge_expired_tokens", job_id="purge-1")
        assert job_id == "purge-1"
        job = Job(job_id, redis, _queue_name=settings.queue_name)
        assert (await job.status()).value == "queued"
    finally:
        await redis.aclose()


async def test_same_job_id_is_never_enqueued_twice(settings: Settings) -> None:
    redis = create_arq_redis(settings)
    try:
        queue = TaskQueue(redis, settings.queue_name)
        analysis_id = str(uuid.uuid4())
        assert await queue.enqueue("purge_expired_tokens", job_id=analysis_id) == analysis_id
        assert await queue.enqueue("purge_expired_tokens", job_id=analysis_id) is None
    finally:
        await redis.aclose()


async def test_worker_lifecycle_and_purge_job(settings: Settings, session: AsyncSession) -> None:
    from app.tasks.worker import WorkerSettings, shutdown, startup

    assert WorkerSettings.queue_name == settings.queue_name

    now = datetime.now(UTC)
    user = await make_user(session)
    family = uuid.uuid4()

    def refresh(expires_at: datetime, revoked: bool = False) -> RefreshToken:
        return RefreshToken(
            user_id=user.id,
            token_hash=uuid.uuid4().hex * 2,
            family_id=family,
            session_started_at=now,
            expires_at=expires_at,
            revoked_at=now if revoked else None,
        )

    def reset(expires_at: datetime, used_at: datetime | None = None) -> PasswordResetToken:
        return PasswordResetToken(
            user_id=user.id,
            token_hash=uuid.uuid4().hex * 2,
            expires_at=expires_at,
            used_at=used_at,
        )

    expired_refresh = refresh(now - timedelta(minutes=1))
    # Revoked but unexpired tokens are kept for reuse detection.
    revoked_live_refresh = refresh(now + timedelta(days=1), revoked=True)
    live_refresh = refresh(now + timedelta(days=1))
    expired_reset = reset(now - timedelta(minutes=1))
    old_used_reset = reset(now + timedelta(minutes=10), used_at=now - timedelta(days=2))
    live_reset = reset(now + timedelta(minutes=10))
    session.add_all(
        [
            expired_refresh,
            revoked_live_refresh,
            live_refresh,
            expired_reset,
            old_used_reset,
            live_reset,
        ]
    )
    await session.commit()

    kept_refresh = {revoked_live_refresh.id, live_refresh.id}
    kept_reset = {live_reset.id}

    # ARQ puts its Redis pool in ctx before calling startup.
    arq_redis = create_arq_redis(settings)
    ctx: dict[str, Any] = {"redis": arq_redis}
    await startup(ctx)
    try:
        from app.tasks.maintenance import purge_expired_tokens

        result = await purge_expired_tokens(ctx)
    finally:
        await shutdown(ctx)
        await arq_redis.aclose()

    assert result == {
        "refresh_tokens": 1,
        "password_reset_tokens": 2,
        "email_verification_tokens": 0,
    }
    session.expire_all()
    remaining_refresh = set((await session.execute(select(RefreshToken.id))).scalars())
    remaining_reset = set((await session.execute(select(PasswordResetToken.id))).scalars())
    assert remaining_refresh == kept_refresh
    assert remaining_reset == kept_reset
