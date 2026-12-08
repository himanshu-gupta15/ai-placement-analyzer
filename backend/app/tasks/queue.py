"""Thin wrapper over ARQ used by services to enqueue background jobs."""

from __future__ import annotations

from typing import Any

from arq.connections import ArqRedis
from redis.exceptions import RedisError

from app.core.errors import QueueUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)


class TaskQueue:
    def __init__(self, redis: ArqRedis, queue_name: str) -> None:
        self._redis = redis
        self._queue_name = queue_name

    async def enqueue(self, function: str, *args: Any, job_id: str | None = None) -> str | None:
        """Enqueue `function(*args)`.

        With a `job_id`, ARQ refuses to enqueue a second job with the same id
        while the first is queued, running or its result is retained, so the
        same piece of work can never run twice concurrently. Returns the job id,
        or None if a job with that id already exists.
        """
        try:
            job = await self._redis.enqueue_job(
                function, *args, _job_id=job_id, _queue_name=self._queue_name
            )
        except (RedisError, OSError) as exc:
            logger.error("enqueue_failed", function=function, error_type=type(exc).__name__)
            raise QueueUnavailableError() from exc
        if job is None:
            logger.info("enqueue_duplicate", function=function, job_id=job_id)
            return None
        logger.info("enqueued", function=function, job_id=job.job_id)
        return job.job_id
