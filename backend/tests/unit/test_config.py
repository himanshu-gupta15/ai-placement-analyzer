from __future__ import annotations

import pytest

from app.core.config import ConfigurationError, Environment
from tests.conftest import make_settings


def test_valid_settings_load(unit_settings) -> None:
    assert unit_settings.env is Environment.TEST
    assert unit_settings.database_url.startswith("postgresql+asyncpg://")


def test_missing_required_variables_are_reported_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import load_settings

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(ConfigurationError) as exc_info:
        load_settings(_env_file=None, llm_provider="fake", embedding_provider="fake")
    message = str(exc_info.value)
    assert "DATABASE_URL" in message
    assert "REDIS_URL" in message


def test_error_message_never_echoes_secret_values() -> None:
    secret = "postgres://admin:SuperSecret123@db/x"
    with pytest.raises(ConfigurationError) as exc_info:
        make_settings(redis_url=secret)  # invalid scheme for REDIS_URL
    assert "SuperSecret123" not in str(exc_info.value)
    assert "REDIS_URL" in str(exc_info.value)


def test_plain_postgres_url_is_upgraded_to_asyncpg() -> None:
    settings = make_settings(database_url="postgresql://u:p@localhost:5432/db")
    assert settings.database_url == "postgresql+asyncpg://u:p@localhost:5432/db"


def test_non_postgres_database_url_rejected() -> None:
    with pytest.raises(ConfigurationError, match="DATABASE_URL"):
        make_settings(database_url="mysql://u:p@localhost/db")


@pytest.mark.parametrize(
    ("provider_field", "provider", "key_name"),
    [
        ("llm_provider", "openai", "OPENAI_API_KEY"),
        ("embedding_provider", "openai", "OPENAI_API_KEY"),
        ("llm_provider", "gemini", "GOOGLE_API_KEY"),
    ],
)
def test_real_provider_requires_its_api_key(provider_field, provider, key_name) -> None:
    overrides = {provider_field: provider}
    if provider_field == "embedding_provider":
        overrides["embedding_model"] = "text-embedding-3-small"
    with pytest.raises(ConfigurationError, match=key_name):
        make_settings(openai_api_key=None, google_api_key=None, **overrides)


def test_blank_api_key_counts_as_missing() -> None:
    with pytest.raises(ConfigurationError, match="OPENAI_API_KEY"):
        make_settings(llm_provider="openai", openai_api_key="   ")


def test_real_provider_with_key_is_accepted() -> None:
    settings = make_settings(llm_provider="openai", openai_api_key="sk-test")
    assert settings.openai_api_key is not None
    # SecretStr keeps the key out of reprs and logs.
    assert "sk-test" not in repr(settings)


def test_embedding_dim_validated_against_known_model() -> None:
    with pytest.raises(ConfigurationError, match="not supported"):
        make_settings(
            embedding_provider="openai",
            embedding_model="text-embedding-ada-002",
            embedding_dim=768,
            openai_api_key="sk-test",
        )


def test_reduced_dimension_allowed_when_model_supports_it() -> None:
    settings = make_settings(
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
        google_api_key="g-test",
    )
    assert settings.embedding_dim == 768


def test_embedding_dim_above_index_limit_rejected() -> None:
    with pytest.raises(ConfigurationError, match="2000"):
        make_settings(embedding_dim=3072)


def test_chunk_overlap_must_be_smaller_than_chunk_size() -> None:
    with pytest.raises(ConfigurationError, match="CHUNK_OVERLAP"):
        make_settings(chunk_size=500, chunk_overlap=500)


def test_production_rejects_fake_providers() -> None:
    with pytest.raises(ConfigurationError, match="fake"):
        make_settings(env="production")


def test_production_rejects_wildcard_cors() -> None:
    with pytest.raises(ConfigurationError, match="CORS"):
        make_settings(
            env="production",
            llm_provider="openai",
            embedding_provider="openai",
            embedding_model="text-embedding-3-small",
            openai_api_key="sk-test",
            cors_origins="*",
        )


def test_production_disables_docs() -> None:
    settings = make_settings(
        env="production",
        llm_provider="openai",
        embedding_provider="openai",
        embedding_model="text-embedding-3-small",
        openai_api_key="sk-test",
        cors_origins="https://app.example.com",
    )
    assert settings.docs_enabled is False


def test_cors_origins_parsed_from_comma_separated_string() -> None:
    settings = make_settings(cors_origins="http://a.test, http://b.test,")
    assert settings.cors_origins == ["http://a.test", "http://b.test"]


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(ConfigurationError, match="LOG_LEVEL"):
        make_settings(log_level="verbose")


def test_all_cross_field_problems_are_reported_together() -> None:
    with pytest.raises(ConfigurationError) as exc_info:
        make_settings(
            llm_provider="openai",
            openai_api_key=None,
            embedding_dim=5000,
            chunk_size=200,
            chunk_overlap=300,
        )
    lines = str(exc_info.value).splitlines()[1:]
    assert len(lines) == 3
    assert any("OPENAI_API_KEY" in line for line in lines)
    assert any("EMBEDDING_DIM" in line for line in lines)
    assert any("CHUNK_OVERLAP" in line for line in lines)
    assert not any("Value error" in line for line in lines)
