"""ARQ worker entry point.

Run with:  arq app.tasks.worker.WorkerSettings

The worker owns its own database engine and Redis client (created in
`startup`, closed in `shutdown`) and runs every job inside `session_scope`, so
jobs follow the same one-transaction-per-unit-of-work rule as HTTP requests.
"""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Any, ClassVar

import structlog
from arq import cron
from arq.connections import RedisSettings

from app.ai.embeddings import create_embedding_provider
from app.ai.providers import create_extractor
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.redis import arq_redis_settings, create_redis
from app.db.session import create_engine, create_sessionmaker
from app.documents.ocr import create_ocr_engine
from app.services.dispatch import ProcessingDispatcher
from app.services.email import SmtpEmailSender
from app.services.files import FileLifecycle
from app.services.indexing import DocumentIndexer
from app.services.processing import DocumentProcessor
from app.services.recovery import DocumentRecovery
from app.storage import create_storage
from app.tasks.analyses import (
    build_analysis_context,
    close_checkpointer,
    open_checkpointer,
    recover_analyses,
    run_analysis,
)
from app.tasks.documents import (
    index_document,
    process_document,
    purge_deleted_files,
    recover_stalled_documents,
)
from app.tasks.email import send_email
from app.tasks.instrumentation import instrumented
from app.tasks.maintenance import purge_expired_tokens
from app.tasks.metrics_server import create_metrics_server
from app.tasks.queue import TaskQueue

logger = get_logger(__name__)
_settings = get_settings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(_settings.log_level, _settings.log_json)
    engine = create_engine(_settings)
    ctx["settings"] = _settings
    ctx["engine"] = engine
    ctx["sessionmaker"] = create_sessionmaker(engine)
    ctx["app_redis"] = create_redis(_settings)
    ctx["email_sender"] = SmtpEmailSender(_settings)
    build_document_context(ctx)
    build_analysis_context(ctx, _settings, await open_checkpointer(ctx, _settings))
    server = create_metrics_server(_settings, ctx["redis"])
    if server is not None:
        await server.start()
    ctx["metrics_server"] = server
    logger.info("worker_started", queue=_settings.queue_name)


def build_document_context(ctx: dict[str, Any], settings: Any = None) -> None:
    """Document-processing collaborators; `ctx` must hold sessionmaker and redis."""
    settings = settings or _settings
    storage = create_storage(settings)
    sessionmaker = ctx["sessionmaker"]
    dispatcher = ProcessingDispatcher(
        sessionmaker=sessionmaker, queue=TaskQueue(ctx["redis"], settings.queue_name)
    )
    ctx["storage"] = storage
    ctx["file_lifecycle"] = FileLifecycle(
        sessionmaker=sessionmaker,
        storage=storage,
        orphan_grace=timedelta(minutes=settings.upload_orphan_grace_minutes),
    )
    ctx["document_processor"] = DocumentProcessor(
        sessionmaker=sessionmaker,
        storage=storage,
        extractor=create_extractor(settings),
        ocr=create_ocr_engine(settings),
        settings=settings,
        on_completed=dispatcher.enqueue_indexing,
    )
    ctx["document_indexer"] = DocumentIndexer(
        sessionmaker=sessionmaker,
        embeddings=create_embedding_provider(settings),
        settings=settings,
    )
    ctx["document_recovery"] = DocumentRecovery(
        sessionmaker=sessionmaker, dispatcher=dispatcher, settings=settings
    )


async def shutdown(ctx: dict[str, Any]) -> None:
    if ctx.get("metrics_server") is not None:
        await ctx["metrics_server"].stop()
    await close_checkpointer(ctx)
    await ctx["app_redis"].aclose()
    await ctx["engine"].dispose()
    logger.info("worker_stopped")


async def on_job_start(ctx: dict[str, Any]) -> None:
    """Every log line a job writes carries its id and attempt (each job is its own task,
    so these context variables never leak between concurrent jobs)."""
    structlog.contextvars.bind_contextvars(job_id=ctx.get("job_id"), job_try=ctx.get("job_try"))


async def on_job_end(ctx: dict[str, Any]) -> None:
    structlog.contextvars.unbind_contextvars("job_id", "job_try")


def heartbeat_interval(poll_delay_s: float) -> float:
    """Seconds between heartbeats, about 30.

    ARQ writes the heartbeat on the first poll after this interval and lets the key
    expire one second after it. With slow polling, 30 s would expire between two polls
    and the worker would look down; half a second below a multiple of the poll delay
    always lands on the next poll in time.
    """
    if poll_delay_s <= 0.5:
        return 30.0
    return math.ceil(30 / poll_delay_s) * poll_delay_s - 0.5


# Every job is wrapped for metrics (outcome and run time); names are unchanged.
_jobs = {
    fn.__name__: instrumented(fn)
    for fn in (
        purge_expired_tokens,
        send_email,
        process_document,
        index_document,
        recover_stalled_documents,
        purge_deleted_files,
        run_analysis,
        recover_analyses,
    )
}


class WorkerSettings:
    functions: ClassVar[list[Any]] = list(_jobs.values())
    cron_jobs: ClassVar[list[Any]] = [
        cron(_jobs["purge_expired_tokens"], minute={7}, run_at_startup=False, unique=True),
        cron(_jobs["recover_stalled_documents"], minute=set(range(2, 60, 5)), unique=True),
        cron(_jobs["purge_deleted_files"], minute=set(range(4, 60, 10)), unique=True),
        cron(_jobs["recover_analyses"], minute=set(range(3, 60, 5)), unique=True),
    ]
    on_startup = startup
    on_shutdown = shutdown
    on_job_start = on_job_start
    on_job_end = on_job_end
    redis_settings: RedisSettings = arq_redis_settings(_settings)
    queue_name: str = _settings.queue_name
    max_jobs: int = _settings.worker_max_jobs
    job_timeout: int = _settings.worker_job_timeout_s
    # Graceful shutdown: on SIGTERM stop taking jobs and let running ones finish.
    job_completion_wait: int = _settings.worker_shutdown_grace_s
    # send_email retries up to 3 times; process_document up to
    # PROCESSING_MAX_ATTEMPTS (its attempt budget is enforced in the database).
    max_tries: int = max(4, _settings.processing_max_attempts + 1)
    keep_result: int = 3600
    poll_delay: float = _settings.worker_poll_delay_s
    health_check_interval: float = heartbeat_interval(_settings.worker_poll_delay_s)
    health_check_key: str = f"{_settings.queue_name}:health-check"
