"""The single-container mode: migrations first, then both services live and die together."""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest

from app.all_in_one import Service, Supervisor, services
from app.db.session import asyncpg_dsn


def _py(code: str) -> tuple[str, ...]:
    return (sys.executable, "-c", code)


def test_failed_migrations_stop_the_start(tmp_path: Path) -> None:
    marker = tmp_path / "started"
    service = _py(f"open({str(marker)!r}, 'w').close()")
    assert Supervisor().run(_py("raise SystemExit(3)"), [Service(service)]) == 3
    assert not marker.exists()


@pytest.mark.parametrize("exit_code", [0, 4])
def test_one_service_exiting_stops_the_other_and_fails(tmp_path: Path, exit_code: int) -> None:
    stopped = tmp_path / "stopped"
    survivor = _py(
        "import signal, sys, time\n"
        f"def stop(*_): open({str(stopped)!r}, 'w').close(); sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "time.sleep(60)"
    )
    dying = _py(f"import time; time.sleep(1.5); raise SystemExit({exit_code})")
    code = Supervisor().run(_py("pass"), [Service(survivor), Service(dying)])
    assert code == (exit_code or 1)  # even a clean exit of one service is a failure
    assert stopped.exists()


def test_a_service_that_ignores_sigterm_is_killed() -> None:
    stubborn = _py(
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    )
    started = time.monotonic()
    code = Supervisor(stop_timeout_s=0.5).run(
        _py("pass"),
        [Service(stubborn), Service(_py("import time; time.sleep(1); raise SystemExit(1)"))],
    )
    assert code == 1
    assert time.monotonic() - started < 20


def test_sigterm_stops_both_services_cleanly(tmp_path: Path) -> None:
    ready = tmp_path / "ready"
    child = f"import time; open({str(ready)!r}, 'w').close(); time.sleep(60)"
    script = (
        "import signal, sys\n"
        "from app.all_in_one import Service, Supervisor\n"
        "s = Supervisor()\n"
        "signal.signal(signal.SIGTERM, s.request_stop)\n"
        f"child = Service([sys.executable, '-c', {child!r}])\n"
        "sys.exit(s.run([sys.executable, '-c', 'pass'], [child]))"
    )
    process = subprocess.Popen([sys.executable, "-c", script])  # noqa: S603
    try:
        deadline = time.monotonic() + 20
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists()
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=20) == 0
    finally:
        process.kill()
        process.wait()


@pytest.mark.parametrize(("is_up", "wait_s"), [(True, 60.0), (False, 0.5)])
def test_worker_follows_the_api_or_the_timeout(tmp_path: Path, is_up: bool, wait_s: float) -> None:
    api_started, worker_started = tmp_path / "api", tmp_path / "worker"
    api = _py(f"import time; open({str(api_started)!r}, 'w').close(); time.sleep(60)")
    worker = _py(f"open({str(worker_started)!r}, 'w').close(); raise SystemExit(5)")
    code = Supervisor(ready_wait_s=wait_s).run(
        _py("pass"),
        [Service(api, is_up=lambda: is_up and api_started.exists()), Service(worker)],
    )
    assert code == 5
    assert worker_started.exists()


def test_redis_outlives_the_services_that_drain_through_it(tmp_path: Path) -> None:
    log = tmp_path / "log"

    def logs_on_stop(name: str, drain_s: float) -> tuple[str, ...]:
        return _py(
            "import signal, sys, time\n"
            "def stop(*_):\n"
            f"    time.sleep({drain_s})\n"
            f"    open({str(log)!r}, 'a').write('{name} ')\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, stop)\n"
            "time.sleep(60)"
        )

    Supervisor().run(
        _py("pass"),
        [
            Service(logs_on_stop("redis", 0), stop_last=True),
            Service(logs_on_stop("worker", 0.8)),
            Service(_py("import time; time.sleep(1.5)")),
        ],
    )
    assert log.read_text().split() == ["worker", "redis"]


def test_api_listens_on_the_platform_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setenv("REDIS_URL", "rediss://default:secret@redis.example.com:6379")
    api, worker = services()
    assert api.command[api.command.index("--port") + 1] == "10000"
    assert worker.command == ("arq", "app.tasks.worker.WorkerSettings")


def test_a_loopback_redis_url_adds_a_private_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6380/0")
    redis, api, _worker = services()
    command = redis.command
    assert command[0] == "redis-server"
    assert command[command.index("--bind") + 1] == "127.0.0.1"
    assert command[command.index("--port") + 1] == "6380"
    assert command[command.index("--maxmemory-policy") + 1] == "noeviction"
    assert redis.stop_last and not api.stop_last


@pytest.mark.parametrize("poll_delay", [0.1, 0.5, 1, 2, 5, 7, 10, 30])
def test_heartbeat_never_expires_between_polls(worker: ModuleType, poll_delay: float) -> None:
    interval = worker.heartbeat_interval(poll_delay)
    polls = 1
    while polls * poll_delay < interval:
        polls += 1
    # Written again at this poll; ARQ expires the key `interval + 1` seconds after a write.
    assert polls * poll_delay < interval + 1


def test_channel_binding_is_removed_and_tls_kept() -> None:
    dsn = asyncpg_dsn("postgresql+asyncpg://u:p@h/db?sslmode=require&channel_binding=require")
    assert dsn == "postgresql://u:p@h/db?sslmode=require"
