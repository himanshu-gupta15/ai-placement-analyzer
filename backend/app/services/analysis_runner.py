"""Runs analyses in the ARQ worker: claim, run/resume the graph, finish or fail.

* **Claim**: atomic `pending -> processing` with a 15-minute lease; a duplicate
  or late job finds nothing to claim and returns "skipped".
* **Checkpoints** (LangGraph, Postgres): a transient failure (database, provider
  timeout) releases the analysis and the ARQ job is retried; the next run
  resumes after the last completed node. Checkpoints are deleted once the
  analysis completes (they contain resume excerpts) and orphans are purged.
* **Permanent failures** (inputs missing/changed, unexpected errors) mark the
  analysis failed with a safe message; `POST /analyses/{id}/retry` resumes it.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.graphs.analysis import AnalysisInputError, AnalysisWorkflow, ClaimLostError
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import DatabaseUnavailableError, QueueUnavailableError
from app.core.logging import get_logger
from app.db.session import session_scope
from app.repositories.analyses import AnalysisClaim, AnalysisRepository
from app.services.processing import RETRY_DELAYS_S, RetryLater, retry_delay
from app.tasks.queue import TaskQueue

logger = get_logger(__name__)

RUN_ANALYSIS_JOB = "run_analysis"
ANALYSIS_LEASE_SECONDS = 900
STALE_AFTER = timedelta(minutes=10)
_TRANSIENT = (
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
    DatabaseUnavailableError,
    TimeoutError,
    ConnectionError,
)


def analysis_job_id(analysis_id: uuid.UUID) -> str:
    return f"analysis:{analysis_id}:{int(utcnow().timestamp() * 1000)}"


async def enqueue_analysis(queue: TaskQueue, analysis_id: uuid.UUID) -> bool:
    try:
        await queue.enqueue(RUN_ANALYSIS_JOB, str(analysis_id), job_id=analysis_job_id(analysis_id))
    except QueueUnavailableError:
        logger.warning("analysis_dispatch_deferred_to_recovery")
        return False
    return True


def checkpoint_conninfo(settings: Settings) -> str:
    """psycopg connection string for the same database as SQLAlchemy."""
    url = settings.database_url
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


@asynccontextmanager
async def postgres_checkpointer(settings: Settings) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    """LangGraph's Postgres checkpointer, in schema `langgraph` (created by migration 0005)."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        checkpoint_conninfo(settings),
        min_size=1,
        max_size=4,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": "-c search_path=langgraph",
        },
    )
    await pool.open()
    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver
    finally:
        await pool.close()


class AnalysisRunner:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        workflow: AnalysisWorkflow,
        checkpointer: BaseCheckpointSaver[Any] | None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._settings = settings
        self._workflow = workflow
        self._checkpointer = checkpointer
        self._graph = workflow.build(checkpointer)

    async def run(self, analysis_id: uuid.UUID) -> str:
        try:
            async with session_scope(self._sessionmaker) as session:
                claim = await AnalysisRepository(session).claim(
                    analysis_id, now=utcnow(), lease_s=ANALYSIS_LEASE_SECONDS
                )
        except _TRANSIENT as exc:
            raise RetryLater(RETRY_DELAYS_S[0]) from exc
        if claim is None:
            return "skipped"
        log = logger.bind(analysis_id=str(analysis_id), attempt=claim.attempt)
        log.info("analysis_started")
        try:
            await self._invoke(claim)
        except ClaimLostError:
            log.info("analysis_abandoned")
            return "abandoned"
        except AnalysisInputError as exc:
            log.info("analysis_input_rejected", code=exc.code)
            await self._fail(claim, exc.code, exc.message)
            return "failed"
        except _TRANSIENT as exc:
            return await self._transient(claim, exc)
        except Exception as exc:
            log.exception("analysis_unexpected_error", error_type=type(exc).__name__)
            await self._fail(
                claim, "ANALYSIS_FAILED", "The analysis failed unexpectedly. You can retry it."
            )
            return "failed"
        finally:
            self._workflow.forget(analysis_id)
        await self._drop_checkpoints(analysis_id)
        log.info("analysis_completed")
        return "completed"

    async def _invoke(self, claim: AnalysisClaim) -> None:
        config: RunnableConfig = {
            "configurable": {"thread_id": str(claim.id), "claim": claim},
            "recursion_limit": 40,
        }
        if self._checkpointer is not None:
            snapshot = await self._graph.aget_state(config)
            if snapshot.next:
                logger.info("analysis_resumed", next=list(snapshot.next))
                await self._graph.ainvoke(None, config)
                return
            if snapshot.values:
                # A finished run whose save did not stick (lease lost): start over.
                await self._drop_checkpoints(claim.id)
        await self._graph.ainvoke({"degraded_steps": []}, config)

    async def _transient(self, claim: AnalysisClaim, exc: Exception) -> str:
        logger.warning(
            "analysis_transient_failure",
            analysis_id=str(claim.id),
            attempt=claim.attempt,
            error_type=type(exc).__name__,
        )
        if claim.attempt >= self._settings.processing_max_attempts:
            await self._fail(
                claim,
                "ANALYSIS_UNAVAILABLE",
                "A required service was unavailable. You can retry the analysis.",
            )
            return "failed"
        try:
            async with session_scope(self._sessionmaker) as session:
                await AnalysisRepository(session).release(claim, error=type(exc).__name__)
        except _TRANSIENT:
            pass  # the lease expires and recovery re-queues it
        raise RetryLater(retry_delay(claim.attempt)) from exc

    async def _fail(self, claim: AnalysisClaim, code: str, message: str) -> None:
        try:
            async with session_scope(self._sessionmaker) as session:
                await AnalysisRepository(session).mark_failed(claim, claim.id, code, message)
        except _TRANSIENT as exc:
            raise RetryLater(RETRY_DELAYS_S[1]) from exc

    async def _drop_checkpoints(self, analysis_id: uuid.UUID) -> None:
        if self._checkpointer is None:
            return
        try:
            await self._checkpointer.adelete_thread(str(analysis_id))
        except Exception as exc:  # the orphan purge cron retries
            logger.warning("checkpoint_delete_failed", error_type=type(exc).__name__)


class AnalysisRecovery:
    """Cron: re-queue lost or stalled analyses; fail those out of attempts; purge checkpoints."""

    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        queue: TaskQueue,
        settings: Settings,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._queue = queue
        self._settings = settings

    async def run(self) -> dict[str, int]:
        now = utcnow()
        counts = {"requeued": 0, "failed": 0, "checkpoints_purged": 0}
        to_enqueue: list[uuid.UUID] = []
        async with session_scope(self._sessionmaker) as session:
            repo = AnalysisRepository(session)
            for analysis_id, attempts in await repo.stalled(
                now=now,
                queued_before=now - STALE_AFTER,
                lease_s=ANALYSIS_LEASE_SECONDS,
                limit=100,
            ):
                if attempts >= self._settings.processing_max_attempts:
                    await repo.mark_failed(
                        None,
                        analysis_id,
                        "ANALYSIS_UNAVAILABLE",
                        "The analysis did not finish. You can retry it.",
                    )
                    counts["failed"] += 1
                else:
                    await repo.touch(analysis_id)
                    to_enqueue.append(analysis_id)
            orphans = await repo.orphan_checkpoint_threads(limit=500)
            await repo.delete_checkpoints(orphans)
            counts["checkpoints_purged"] = len(orphans)
        for analysis_id in to_enqueue:
            if await enqueue_analysis(self._queue, analysis_id):
                counts["requeued"] += 1
        if any(counts.values()):
            logger.info("analyses_recovered", **counts)
        return counts
