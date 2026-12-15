"""Run migrations, then the API and the worker, in one container.

    python -m app.all_in_one

For hosts that offer a single free instance (render.free.yaml). The normal deployment
runs the API and the worker as separate services, which scale and fail independently.

The API and the worker stay separate processes, started exactly as in the normal
deployment. If either one exits, the other is stopped and this process exits non-zero,
so the platform restarts the container instead of leaving it half alive. SIGTERM is
passed on, and both drain as usual. The worker starts once the API answers: on a small
instance two starting processes would slow each other down while a visitor waits.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from types import FrameType

POLL_INTERVAL_S = 0.2
# Longer than uvicorn's 20 s and the worker's WORKER_SHUTDOWN_GRACE_S default of 25 s,
# shorter than Render's 30 s before SIGKILL.
STOP_TIMEOUT_S = 28.0
# The worker starts after this long even if the API does not answer yet.
API_WAIT_S = 120.0

MIGRATE = ("alembic", "upgrade", "head")


def service_commands() -> list[tuple[str, ...]]:
    return [
        (
            "uvicorn",
            "app.main:create_app",
            "--factory",
            "--host",
            "0.0.0.0",  # noqa: S104 - container-internal listener
            "--port",
            os.environ.get("PORT", "8000"),
            "--proxy-headers",
            "--no-server-header",
            "--timeout-graceful-shutdown",
            "20",
        ),
        ("arq", "app.tasks.worker.WorkerSettings"),
    ]


def api_is_listening() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(os.environ.get("PORT", "8000"))), 1):
            return True
    except OSError:
        return False


class Supervisor:
    def __init__(self, *, stop_timeout_s: float = STOP_TIMEOUT_S) -> None:
        self._stop_timeout_s = stop_timeout_s
        self._stopping = False

    def request_stop(self, _signum: int = 0, _frame: FrameType | None = None) -> None:
        self._stopping = True

    def run(
        self,
        before: Sequence[str],
        services: Sequence[Sequence[str]],
        *,
        first_is_up: Callable[[], bool] = lambda: True,
        wait_s: float = API_WAIT_S,
    ) -> int:
        """Run `before` to completion, then all services until one exits or we are stopped.

        The first service starts alone; the others follow when `first_is_up` says so, or
        after `wait_s`.
        """
        code = self._supervise([before], lambda: True, 0, until_success=True)
        if code != 0 or self._stopping:
            return code
        return self._supervise(services, first_is_up, wait_s)

    def _supervise(
        self,
        commands: Sequence[Sequence[str]],
        first_is_up: Callable[[], bool],
        wait_s: float,
        *,
        until_success: bool = False,
    ) -> int:
        children: list[subprocess.Popen[bytes]] = []
        rest_at = time.monotonic() + wait_s
        try:
            # Fixed commands from this module, no shell.
            children.append(subprocess.Popen(list(commands[0])))  # noqa: S603
            while not self._stopping:
                if len(children) < len(commands) and (first_is_up() or time.monotonic() >= rest_at):
                    for command in commands[1:]:
                        children.append(subprocess.Popen(list(command)))  # noqa: S603
                for command, child in zip(commands, children, strict=False):
                    code = child.poll()
                    if code is not None:
                        if until_success and code == 0:
                            return 0
                        print(
                            f"all_in_one: {command[0]} exited with {code}; stopping",
                            file=sys.stderr,
                            flush=True,
                        )
                        return code if code > 0 else 1
                time.sleep(POLL_INTERVAL_S)
            return 0
        finally:
            self._stop(children)

    def _stop(self, children: Sequence[subprocess.Popen[bytes]]) -> None:
        for child in children:
            if child.poll() is None:
                child.terminate()
        deadline = time.monotonic() + self._stop_timeout_s
        for child in children:
            try:
                child.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main() -> int:
    supervisor = Supervisor()
    signal.signal(signal.SIGTERM, supervisor.request_stop)
    signal.signal(signal.SIGINT, supervisor.request_stop)
    return supervisor.run(MIGRATE, service_commands(), first_is_up=api_is_listening)


if __name__ == "__main__":
    sys.exit(main())
