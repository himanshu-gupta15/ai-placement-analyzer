"""Fixtures shared by unit tests."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator
from types import ModuleType

import pytest

from app.core.config import get_settings
from tests.conftest import TEST_ENV

WORKER_MODULE = "app.tasks.worker"


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """The worker module, which reads settings when imported.

    Unit tests have no .env (CI): give the import a test environment, and un-import the
    module afterwards so integration tests import it again with their own settings.
    """
    imported_before = WORKER_MODULE in sys.modules
    if not imported_before:
        env = {
            **TEST_ENV,
            "DATABASE_URL": "postgresql+asyncpg://user:pass@127.0.0.1:1/unit",
            "REDIS_URL": "redis://127.0.0.1:1/0",
        }
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()
    yield importlib.import_module(WORKER_MODULE)
    if not imported_before:
        sys.modules.pop(WORKER_MODULE, None)
        get_settings.cache_clear()
