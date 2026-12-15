"""Run migrations, then the API and the worker, in one container.

    python -m app.all_in_one

For hosts that offer a single free instance (render.free.yaml). The normal deployment
runs the API and the worker as separate services, which scale and fail independently.

Services stay separate processes and start one after the other, each when the previous
one answers: on a small instance, starting together would only slow the API down while a
visitor waits. If any of them exits, the others are stopped and this process exits
non-zero, so the platform restarts the container instead of leaving it half alive.
SIGTERM stops them in reverse order, and the API and worker drain as usual.

When REDIS_URL points at this machine, Redis runs here too, reachable only from inside
the container and without persistence. A restart then empties the queue: recovery jobs
re-queue documents and analyses from the database, but an email that was still waiting
is lost and rate-limit counters start again.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import FrameType
from urllib.parse import urlsplit

POLL_INTERVAL_S = 0.2
# Longer than uvicorn's 20 s and the worker's WORKER_SHUTDOWN_GRACE_S default of 25 s,
# shorter than Render's 30 s before SIGKILL.
STOP_TIMEOUT_S = 28.0
# The next service starts after this long even if the previous one does not answer yet.
READY_WAIT_S = 120.0

MIGRATE = ("alembic", "upgrade", "head")
LOOPBACK = "127.0.0.1"


def port_answers(port: int) -> bool:
    try:
        with socket.create_connection((LOOPBACK, port), 1):
            return True
    except OSError:
        return False


@dataclass(frozen=True)
class Service:
    command: Sequence[str]
    is_up: Callable[[], bool] = lambda: True
    # Stopped only after every other service has finished draining.
    stop_last: bool = False


def services() -> list[Service]:
    port = int(os.environ.get("PORT", "8000"))
    api = Service(
        (
            "uvicorn",
            "app.main:create_app",
            "--factory",
            "--host",
            "0.0.0.0",  # noqa: S104 - container-internal listener
            "--port",
            str(port),
            "--proxy-headers",
            "--no-server-header",
            "--timeout-graceful-shutdown",
            "20",
        ),
        is_up=lambda: port_answers(port),
    )
    worker = Service(("arq", "app.tasks.worker.WorkerSettings"))
    redis_url = urlsplit(os.environ.get("REDIS_URL", ""))
    if redis_url.hostname not in {LOOPBACK, "localhost"}:
        return [api, worker]
    redis_port = redis_url.port or 6379
    redis = Service(
        (
            "redis-server",
            "--bind",
            LOOPBACK,
            "--port",
            str(redis_port),
            "--save",
            "",
            "--appendonly",
            "no",
            "--maxmemory",
            "48mb",
            "--maxmemory-policy",
            "noeviction",
        ),
        is_up=lambda: port_answers(redis_port),
        stop_last=True,
    )
    return [redis, api, worker]


class Supervisor:
    def __init__(
        self, *, stop_timeout_s: float = STOP_TIMEOUT_S, ready_wait_s: float = READY_WAIT_S
    ) -> None:
        self._stop_timeout_s = stop_timeout_s
        self._ready_wait_s = ready_wait_s
        self._stopping = False

    def request_stop(self, _signum: int = 0, _frame: FrameType | None = None) -> None:
        self._stopping = True

    def run(self, before: Sequence[str], to_run: Sequence[Service]) -> int:
        """Run `before` to completion, then the services until one exits or we are stopped."""
        code = self._supervise([Service(before)], until_success=True)
        if code != 0 or self._stopping:
            return code
        return self._supervise(to_run)

    def _supervise(self, to_run: Sequence[Service], *, until_success: bool = False) -> int:
        running: list[tuple[Service, subprocess.Popen[bytes]]] = []
        next_at = 0.0
        try:
            while not self._stopping:
                if len(running) < len(to_run) and (
                    not running or running[-1][0].is_up() or time.monotonic() >= next_at
                ):
                    service = to_run[len(running)]
                    # Fixed commands from this module, no shell.
                    running.append((service, subprocess.Popen(list(service.command))))  # noqa: S603
                    next_at = time.monotonic() + self._ready_wait_s
                for service, process in running:
                    code = process.poll()
                    if code is not None:
                        if until_success and code == 0:
                            return 0
                        print(
                            f"all_in_one: {service.command[0]} exited with {code}; stopping",
                            file=sys.stderr,
                            flush=True,
                        )
                        return code if code > 0 else 1
                time.sleep(POLL_INTERVAL_S)
            return 0
        finally:
            deadline = time.monotonic() + self._stop_timeout_s
            for last in (False, True):
                self._stop([p for s, p in running if s.stop_last is last], deadline)

    @staticmethod
    def _stop(processes: Sequence[subprocess.Popen[bytes]], deadline: float) -> None:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=max(0.5, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main() -> int:
    supervisor = Supervisor()
    signal.signal(signal.SIGTERM, supervisor.request_stop)
    signal.signal(signal.SIGINT, supervisor.request_stop)
    return supervisor.run(MIGRATE, services())


if __name__ == "__main__":
    sys.exit(main())
