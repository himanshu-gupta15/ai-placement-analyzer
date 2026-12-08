"""Async engine, connection pool and transaction helpers.

One engine (and therefore one connection pool) exists per process: the API
creates it in the FastAPI lifespan, the worker in its startup hook. Nothing here
is a module-level global, so tests can build engines for a test database.

Transaction rule: a unit of work (one HTTP request, one background job) runs in
exactly one transaction opened by `session_scope`. Services may `flush()` but
never `commit()`; the scope commits on success and rolls back on any exception.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings
from app.core.errors import DatabaseUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)

CONNECT_TIMEOUT_S = 10.0


def create_engine(settings: Settings, *, database_url: str | None = None) -> AsyncEngine:
    url = make_url(database_url or settings.database_url)
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    server_settings = {
        "application_name": f"apa-{settings.env.value}",
        "statement_timeout": str(settings.db_statement_timeout_ms),
        "idle_in_transaction_session_timeout": str(settings.db_statement_timeout_ms * 2),
    }

    async def connect() -> Any:
        # asyncpg raises bare OSError / TimeoutError when the server is unreachable;
        # translate those here so callers get a typed, user-safe error.
        try:
            return await asyncpg.connect(
                dsn,
                timeout=CONNECT_TIMEOUT_S,
                command_timeout=settings.db_statement_timeout_ms / 1000 + 5,
                server_settings=server_settings,
            )
        except (TimeoutError, OSError, asyncpg.CannotConnectNowError) as exc:
            logger.error("database_connect_failed", error_type=type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    return create_async_engine(
        url,
        async_creator=connect,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_s,
        pool_recycle=settings.db_pool_recycle_s,
        pool_pre_ping=True,
        echo=settings.db_echo,
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


AfterCommitCallback = Callable[[], Awaitable[None]]
_AFTER_COMMIT_KEY = "after_commit_callbacks"


def run_after_commit(session: AsyncSession, callback: AfterCommitCallback) -> None:
    """Run `callback` only once the current unit of work has committed.

    Used for side effects that must not happen for rolled-back work, such as
    queuing an email that contains a token which would otherwise not exist.
    """
    session.info.setdefault(_AFTER_COMMIT_KEY, []).append(callback)


@asynccontextmanager
async def session_scope(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Yield a session inside one transaction: commit on success, roll back on error.

    After a successful commit, callbacks registered with `run_after_commit` run
    in order. Their failures are logged, never raised: the data is committed.
    """
    async with sessionmaker() as session:
        try:
            async with session.begin():
                yield session
        except BaseException:
            session.info.pop(_AFTER_COMMIT_KEY, None)
            raise
        for callback in session.info.pop(_AFTER_COMMIT_KEY, []):
            try:
                await callback()
            except Exception as exc:
                logger.error("after_commit_callback_failed", error_type=type(exc).__name__)
