"""Per-job metrics for the ARQ worker.

ARQ's job hooks do not see a job's outcome, so each registered job function is
wrapped: the wrapper records its run time and outcome (ok, error, retry, cancelled)
and re-raises unchanged, so ARQ's retry and failure handling is untouched. The
function label is the job's name, a small fixed set.
"""

from __future__ import annotations

import asyncio
import functools
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast

from arq import Retry
from arq.typing import WorkerCoroutine

from app.core import metrics

JobFunction = Callable[..., Awaitable[Any]]


def instrumented(fn: JobFunction) -> WorkerCoroutine:
    name = fn.__name__

    @functools.wraps(fn)  # keeps __name__/__qualname__: ARQ registers jobs by name
    async def wrapper(ctx: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        outcome = "error"
        try:
            result = await fn(ctx, *args, **kwargs)
        except Retry:
            outcome = "retry"
            raise
        except asyncio.CancelledError:  # job timeout or worker shutdown
            outcome = "cancelled"
            raise
        else:
            outcome = "ok"
            return result
        finally:
            metrics.WORKER_JOBS.labels(name, outcome).inc()
            metrics.WORKER_JOB_DURATION.labels(name).observe(time.perf_counter() - started)

    return cast(WorkerCoroutine, wrapper)
