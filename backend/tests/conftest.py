"""Shared fixtures.

Unit tests build settings in-process and need no services. Integration tests
(marked `integration`) need PostgreSQL with pgvector and Redis; they use
TEST_DATABASE_URL / TEST_REDIS_URL (from the environment or the repo-root .env)
and are skipped when those are unreachable, unless REQUIRE_INTEGRATION=1, in
which case they fail (used in CI).
"""

from __future__ import annotations

import os
import warnings
from pathlib import Path
from typing import Any

import pytest

# PyMuPDF's SWIG extension emits a DeprecationWarning while its C module is
# being created; if a `-W error::DeprecationWarning` filter turns that into an
# exception inside module init, the interpreter crashes. Import it once here
# with that warning silenced; later imports reuse the loaded module.
with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    import pymupdf  # noqa: F401

from app.core.config import Settings, load_settings

REPO_ROOT = Path(__file__).resolve().parents[2]

TEST_JWT_SECRET = "test-only-jwt-secret-0123456789abcdefghijklmnop"

# AI providers are always faked in tests: no API keys needed.
TEST_ENV: dict[str, str] = {
    "ENV": "test",
    "LOG_LEVEL": "WARNING",
    "LLM_PROVIDER": "fake",
    "LLM_MODEL": "fake-llm",
    "EMBEDDING_PROVIDER": "fake",
    "EMBEDDING_MODEL": "fake-embedding",
    "EMBEDDING_DIM": "256",
    # The hashing provider's cosine scale differs from real models (see docs/RAG.md).
    "RETRIEVAL_MIN_SIMILARITY": "0.15",
    "QUEUE_NAME": "apa-test:queue",
    "JWT_SECRET_KEY": TEST_JWT_SECRET,
    # Cheap Argon2id parameters keep the suite fast; production uses RFC 9106 defaults.
    "ARGON2_TIME_COST": "1",
    "ARGON2_MEMORY_COST_KIB": "1024",
    "ARGON2_PARALLELISM": "1",
    "COOKIE_SECURE": "true",
    "RATE_LIMIT_ENABLED": "true",
    "FRONTEND_URL": "http://localhost:3000",
    "SMTP_HOST": "localhost",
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
        "embedding_dim": 256,
        "retrieval_min_similarity": 0.15,
        "log_level": "WARNING",
        "jwt_secret_key": TEST_JWT_SECRET,
        "argon2_time_cost": 1,
        "argon2_memory_cost_kib": 1024,
        "argon2_parallelism": 1,
    }
    base.update(overrides)
    return load_settings(**base)


# A configuration that passes the production-only checks.
PRODUCTION_OVERRIDES: dict[str, Any] = {
    "env": "production",
    "llm_provider": "openai",
    "embedding_provider": "openai",
    "embedding_model": "text-embedding-3-small",
    "openai_api_key": "sk-test",
    "cors_origins": "https://app.example.com",
    "frontend_url": "https://app.example.com",
    "smtp_starttls": True,
    "storage_local_root": "/var/lib/apa/storage",
    "metrics_token": "scrape-token-for-tests",
}


@pytest.fixture
def unit_settings() -> Settings:
    return make_settings()


def _dotenv() -> dict[str, str]:
    from dotenv import dotenv_values

    values = dotenv_values(REPO_ROOT / ".env")
    return {k: v for k, v in values.items() if v is not None}


def _setting(name: str) -> str | None:
    return os.environ.get(name) or _dotenv().get(name)


def integration_urls() -> tuple[str | None, str | None]:
    return _setting("TEST_DATABASE_URL"), _setting("TEST_REDIS_URL")


def mailpit_settings() -> tuple[str, str]:
    """(Mailpit HTTP API base URL, SMTP port on the host)."""
    return (
        _setting("TEST_MAILPIT_URL") or "http://localhost:8026",
        _setting("MAILPIT_SMTP_PORT") or "1026",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.fspath).replace(os.sep, "/"):
            item.add_marker(pytest.mark.integration)
