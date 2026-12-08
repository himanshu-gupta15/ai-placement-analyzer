"""Shared fixtures.

Unit tests build settings in-process and need no services. Integration tests
(marked `integration`) need PostgreSQL with pgvector and Redis; they use
TEST_DATABASE_URL / TEST_REDIS_URL (from the environment or the repo-root .env)
and are skipped when those are unreachable, unless REQUIRE_INTEGRATION=1, in
which case they fail (used in CI).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings, load_settings

REPO_ROOT = Path(__file__).resolve().parents[2]

# AI providers are always faked in tests: no API keys needed.
TEST_ENV: dict[str, str] = {
    "ENV": "test",
    "LOG_LEVEL": "WARNING",
    "LLM_PROVIDER": "fake",
    "LLM_MODEL": "fake-llm",
    "EMBEDDING_PROVIDER": "fake",
    "EMBEDDING_MODEL": "fake-embedding",
    "EMBEDDING_DIM": "8",
    "QUEUE_NAME": "apa-test:queue",
}


def make_settings(**overrides: Any) -> Settings:
    """Settings for unit tests: ignores .env so results don't depend on the machine."""
    base: dict[str, Any] = {
        "_env_file": None,
        "env": "test",
        "database_url": "postgresql+asyncpg://user:pass@127.0.0.1:1/unit",
        "redis_url": "redis://127.0.0.1:1/0",
        "llm_provider": "fake",
        "llm_model": "fake-llm",
        "embedding_provider": "fake",
        "embedding_model": "fake-embedding",
        "embedding_dim": 8,
        "log_level": "WARNING",
    }
    base.update(overrides)
    return load_settings(**base)


@pytest.fixture
def unit_settings() -> Settings:
    return make_settings()


def _dotenv() -> dict[str, str]:
    from dotenv import dotenv_values

    values = dotenv_values(REPO_ROOT / ".env")
    return {k: v for k, v in values.items() if v is not None}


def integration_urls() -> tuple[str | None, str | None]:
    file_values = _dotenv()
    db = os.environ.get("TEST_DATABASE_URL") or file_values.get("TEST_DATABASE_URL")
    redis = os.environ.get("TEST_REDIS_URL") or file_values.get("TEST_REDIS_URL")
    return db, redis


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.fspath).replace(os.sep, "/"):
            item.add_marker(pytest.mark.integration)
