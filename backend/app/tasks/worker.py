"""ARQ worker entry point.

Run with:  arq app.tasks.worker.WorkerSettings

The worker owns its own database engine and Redis client (created in
`startup`, closed in `shutdown`) and runs every job inside `session_scope`, so
jobs follow the same one-transaction-per-unit-of-work rule as HTTP requests.
"""

from __future__ import annotations

from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.redis import arq_redis_settings, create_redis
from app.db.session import create_engine, create_sessionmaker
from app.services.email import SmtpEmailSender
from app.tasks.email import send_email
from app.tasks.maintenance import purge_expired_tokens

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
    logger.info("worker_started", queue=_settings.queue_name)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["app_redis"].aclose()
    await ctx["engine"].dispose()
    logger.info("worker_stopped")


class WorkerSettings:
    functions: ClassVar[list[Any]] = [purge_expired_tokens, send_email]
    cron_jobs: ClassVar[list[Any]] = [
        cron(purge_expired_tokens, minute={7}, run_at_startup=False, unique=True),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings: RedisSettings = arq_redis_settings(_settings)
    queue_name: str = _settings.queue_name
    max_jobs: int = _settings.worker_max_jobs
    job_timeout: int = _settings.worker_job_timeout_s
    max_tries: int = 4  # send_email retries up to 3 times
    keep_result: int = 3600
    health_check_interval: int = 30
    health_check_key: str = f"{_settings.queue_name}:health-check"
