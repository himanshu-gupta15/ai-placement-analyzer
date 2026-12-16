"""Application settings.

All configuration comes from environment variables (optionally a `.env` file in
development). Settings are validated once at startup; an invalid or incomplete
configuration stops the process with a message that names the offending
variables but never echoes their values.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Self

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# HNSW / IVFFlat indexes on the pgvector `vector` type support at most 2000 dimensions.
MAX_INDEXABLE_EMBEDDING_DIM = 2000


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class LLMProvider(StrEnum):
    OPENAI = "openai"
    GEMINI = "gemini"
    FAKE = "fake"  # deterministic provider for tests and offline development only


class EmbeddingProvider(StrEnum):
    OPENAI = "openai"
    GEMINI = "gemini"
    HUGGINGFACE = "huggingface"  # Hugging Face Inference API (feature extraction)
    FAKE = "fake"  # deterministic hashed features: tests and offline development only


class ChunkingStrategy(StrEnum):
    SECTION = "section"  # never cross section boundaries; keep entries together
    RECURSIVE = "recursive"  # plain recursive character splitting of the whole text


class RerankStrategy(StrEnum):
    NONE = "none"
    LEXICAL = "lexical"  # re-order candidates by query-term coverage (no extra API calls)


# Known embedding models and the dimension range each can produce.
# Models not listed are accepted with any dimension; the vector size is still
# validated before every insert (see app.db.vector).
KNOWN_EMBEDDING_MODELS: dict[tuple[EmbeddingProvider, str], tuple[int, int]] = {
    (EmbeddingProvider.OPENAI, "text-embedding-3-small"): (1, 1536),
    (EmbeddingProvider.OPENAI, "text-embedding-3-large"): (1, 3072),
    (EmbeddingProvider.OPENAI, "text-embedding-ada-002"): (1536, 1536),
    (EmbeddingProvider.GEMINI, "gemini-embedding-001"): (128, 3072),
    (EmbeddingProvider.GEMINI, "text-embedding-004"): (1, 768),
    # Hugging Face models have a fixed output size.
    (EmbeddingProvider.HUGGINGFACE, "sentence-transformers/all-MiniLM-L6-v2"): (384, 384),
    (EmbeddingProvider.HUGGINGFACE, "sentence-transformers/all-mpnet-base-v2"): (768, 768),
    (EmbeddingProvider.HUGGINGFACE, "BAAI/bge-small-en-v1.5"): (384, 384),
    (EmbeddingProvider.HUGGINGFACE, "BAAI/bge-base-en-v1.5"): (768, 768),
}


class RateLimitFailureMode(StrEnum):
    """What rate limiting does when Redis is unreachable."""

    OPEN = "open"  # allow everything (development only)
    LOCAL = "local"  # fall back to a per-process in-memory limiter
    CLOSED = "closed"  # refuse rate-limited requests with 503


class StorageBackend(StrEnum):
    LOCAL = "local"
    S3 = "s3"
    DATABASE = "database"  # PostgreSQL; small demo deployments only


class OcrProvider(StrEnum):
    NONE = "none"


class ConfigurationError(RuntimeError):
    """Raised when environment configuration is missing or invalid."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application ---
    env: Environment = Environment.DEVELOPMENT
    app_name: str = "AI Placement Analyzer"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    log_json: bool = False
    # Prometheus metrics at GET /metrics (outside /api, so the frontend never proxies it).
    # With a token, scrapers must send `Authorization: Bearer <token>`; production requires one.
    metrics_enabled: bool = True
    metrics_token: SecretStr | None = None
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    # --- PostgreSQL ---
    database_url: str
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_s: float = Field(default=30.0, gt=0)
    db_pool_recycle_s: int = Field(default=1800, ge=60)
    db_statement_timeout_ms: int = Field(default=30_000, ge=1000)
    db_echo: bool = False

    # --- Redis / task queue ---
    redis_url: str
    queue_name: str = "apa:queue"
    worker_max_jobs: int = Field(default=10, ge=1)
    worker_job_timeout_s: int = Field(default=600, ge=10)
    # How often the worker looks for new jobs. Each look is a Redis command, so raise it
    # where Redis is billed or limited per command; new jobs then start later.
    worker_poll_delay_s: float = Field(default=0.5, ge=0.1, le=30)
    # On SIGTERM the worker stops taking jobs and lets running ones finish for this long
    # before cancelling them (cancelled jobs are retried). Keep it below the platform's
    # stop timeout (docker compose: stop_grace_period).
    worker_shutdown_grace_s: int = Field(default=25, ge=0, le=3600)
    # Optional Prometheus endpoint served by the worker process (unset: disabled).
    # Protected by METRICS_TOKEN like the API's /metrics; expose it on a private network only.
    worker_metrics_port: int | None = Field(default=None, ge=1, le=65535)
    worker_metrics_host: str = "0.0.0.0"  # noqa: S104 - container-internal listener

    # --- LLM ---
    llm_provider: LLMProvider = LLMProvider.OPENAI
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_timeout_s: float = Field(default=60.0, gt=0)
    llm_max_retries: int = Field(default=3, ge=0, le=10)
    # Cost control: hard cap on generated tokens per LLM call. An answer that hits it is
    # cut off and unusable, and a dense one-page resume already needs about 4,000.
    llm_max_output_tokens: int = Field(default=16_384, ge=256, le=16_384)
    openai_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    huggingface_api_key: SecretStr | None = None

    # --- Embeddings ---
    embedding_provider: EmbeddingProvider = EmbeddingProvider.OPENAI
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = Field(default=1536, ge=1)
    embedding_batch_size: int = Field(default=64, ge=1, le=2048)
    embedding_timeout_s: float = Field(default=30.0, gt=0)
    embedding_max_retries: int = Field(default=3, ge=0, le=10)

    # --- RAG / analysis ---
    chunk_size: int = Field(default=800, ge=100, le=8000)
    chunk_overlap: int = Field(default=120, ge=0)
    retrieval_top_k: int = Field(default=5, ge=1, le=50)
    retrieval_min_similarity: float = Field(default=0.3, ge=0.0, le=1.0)
    chunking_strategy: ChunkingStrategy = ChunkingStrategy.SECTION
    # Combine vector search with Postgres full-text / exact-term search (rank fusion).
    retrieval_hybrid: bool = True
    # Candidates fetched per retriever before fusion and re-ranking.
    retrieval_candidate_k: int = Field(default=30, ge=1, le=200)
    retrieval_reranker: RerankStrategy = RerankStrategy.LEXICAL
    # Per-user cap on free-text searches (each one costs an embedding call).
    search_requests_per_hour: int = Field(default=300, ge=1)
    analysis_requests_per_hour: int = Field(default=30, ge=1)
    # Vector similarity a resume passage needs before it earns *partial* credit for a
    # skill it doesn't name. Stricter than the retrieval floor; model-specific.
    analysis_semantic_min_similarity: float = Field(default=0.5, ge=0.0, le=1.0)
    # Roadmaps, interview questions and mock interviews (per user per hour).
    roadmap_requests_per_hour: int = Field(default=30, ge=1)
    question_generations_per_hour: int = Field(default=30, ge=1)
    interview_sessions_per_hour: int = Field(default=20, ge=1)
    interview_answers_per_hour: int = Field(default=200, ge=1)
    report_generations_per_hour: int = Field(default=60, ge=1)
    interview_answer_max_chars: int = Field(default=8000, ge=200, le=50_000)

    # --- Authentication ---
    # HMAC key for access JWTs and CSRF tokens. Generate with:
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret_key: SecretStr
    jwt_issuer: str = "ai-placement-analyzer"
    jwt_audience: str = "ai-placement-analyzer-web"
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_ttl_days: int = Field(default=14, ge=1, le=90)
    # Hard cap on a login session, however often it is refreshed.
    session_max_age_days: int = Field(default=30, ge=1, le=365)
    # A just-rotated refresh token presented again within this window is treated
    # as a concurrent refresh (e.g. two tabs), not as theft.
    refresh_reuse_grace_seconds: int = Field(default=10, ge=0, le=60)
    password_reset_ttl_minutes: int = Field(default=30, ge=5, le=240)
    email_verification_ttl_hours: int = Field(default=24, ge=1, le=168)
    # Argon2id parameters (defaults follow RFC 9106's low-memory recommendation).
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_cost_kib: int = Field(default=65_536, ge=8)
    argon2_parallelism: int = Field(default=4, ge=1)

    # --- Cookies ---
    cookie_secure: bool = True
    cookie_domain: str | None = None

    # --- Rate limiting ---
    rate_limit_enabled: bool = True
    login_max_failures_per_email: int = Field(default=10, ge=1)
    login_failure_window_minutes: int = Field(default=15, ge=1)
    rate_limit_redis_failure_mode: RateLimitFailureMode = RateLimitFailureMode.LOCAL
    # Bound on in-memory fallback counters (oldest windows are evicted first).
    rate_limit_local_max_keys: int = Field(default=100_000, ge=100)

    # --- File storage ---
    storage_backend: StorageBackend = StorageBackend.LOCAL
    # Outside any web root; must be shared by the API and the worker.
    storage_local_root: str = "./var/storage"
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None  # set for MinIO / R2 / other S3-compatible stores
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_force_path_style: bool = False
    storage_timeout_s: float = Field(default=30.0, gt=0)

    # --- Document uploads and processing ---
    upload_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    document_max_pages: int = Field(default=30, ge=1, le=500)
    document_max_text_chars: int = Field(default=200_000, ge=1_000)
    job_paste_max_chars: int = Field(default=50_000, ge=1_000)
    # Zip-bomb guards for DOCX (a DOCX is a zip archive).
    docx_max_uncompressed_bytes: int = Field(default=50 * 1024 * 1024, ge=1024 * 1024)
    docx_max_entries: int = Field(default=2_000, ge=10)
    docx_max_compression_ratio: int = Field(default=100, ge=10)
    # Text sent to the LLM for structured extraction is capped at this length.
    llm_max_input_chars: int = Field(default=40_000, ge=2_000)
    ocr_provider: OcrProvider = OcrProvider.NONE
    # A worker that has not finished a document within this lease is presumed dead.
    processing_lease_seconds: int = Field(default=900, ge=60)
    processing_max_attempts: int = Field(default=4, ge=1, le=10)
    # Upload intents older than this whose document row never committed are orphans.
    upload_orphan_grace_minutes: int = Field(default=60, ge=5)

    # --- Email ---
    frontend_url: str = "http://localhost:3000"
    mail_from: str = "AI Placement Analyzer <no-reply@localhost>"
    smtp_host: str = "localhost"
    smtp_port: int = Field(default=1026, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_use_tls: bool = False  # implicit TLS (usually port 465)
    smtp_starttls: bool = False  # STARTTLS upgrade (usually port 587)
    smtp_timeout_s: float = Field(default=10.0, gt=0)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, value: str) -> str:
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value[len(prefix) :]
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("must be a PostgreSQL URL (postgresql+asyncpg://...)")
        return value

    @field_validator("redis_url")
    @classmethod
    def _redis_scheme(cls, value: str) -> str:
        if not value.startswith(("redis://", "rediss://")):
            raise ValueError("must start with redis:// or rediss://")
        return value

    @field_validator(
        "smtp_username",
        "smtp_password",
        "s3_bucket",
        "s3_endpoint_url",
        "s3_region",
        "s3_access_key_id",
        "s3_secret_access_key",
        "worker_metrics_port",
        mode="before",
    )
    @classmethod
    def _blank_means_none(cls, value: object) -> object:
        # `SMTP_USERNAME=` in an env file means "no auth"; an empty string would
        # make the SMTP client attempt AUTH, which servers like Mailpit refuse.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("frontend_url")
    @classmethod
    def _frontend_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return value.rstrip("/")

    @field_validator("log_level")
    @classmethod
    def _log_level(cls, value: str) -> str:
        upper = value.upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL")
        return upper

    @model_validator(mode="after")
    def _cross_field_checks(self) -> Self:
        problems = [
            *self._chunking_problems(),
            *self._provider_key_problems(),
            *self._embedding_dim_problems(),
            *self._auth_problems(),
            *self._storage_problems(),
            *self._production_problems(),
        ]
        if problems:
            # One error listing everything, so operators can fix all issues at once.
            raise ValueError("\n".join(problems))
        return self

    def _chunking_problems(self) -> list[str]:
        problems = []
        if self.chunk_overlap >= self.chunk_size:
            problems.append("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")
        if self.retrieval_candidate_k < self.retrieval_top_k:
            problems.append("RETRIEVAL_CANDIDATE_K must be at least RETRIEVAL_TOP_K")
        return problems

    def _provider_key_problems(self) -> list[str]:
        problems = []
        needs_openai = (
            self.llm_provider is LLMProvider.OPENAI
            or self.embedding_provider is EmbeddingProvider.OPENAI
        )
        needs_google = (
            self.llm_provider is LLMProvider.GEMINI
            or self.embedding_provider is EmbeddingProvider.GEMINI
        )
        if needs_openai and not _has_secret(self.openai_api_key):
            problems.append("OPENAI_API_KEY is required for the configured OpenAI provider")
        if needs_google and not _has_secret(self.google_api_key):
            problems.append("GOOGLE_API_KEY is required for the configured Gemini provider")
        if self.embedding_provider is EmbeddingProvider.HUGGINGFACE and not _has_secret(
            self.huggingface_api_key
        ):
            problems.append(
                "HUGGINGFACE_API_KEY is required for the configured Hugging Face provider"
            )
        return problems

    def _embedding_dim_problems(self) -> list[str]:
        if self.embedding_dim > MAX_INDEXABLE_EMBEDDING_DIM:
            return [
                f"EMBEDDING_DIM must be <= {MAX_INDEXABLE_EMBEDDING_DIM} "
                "(pgvector HNSW index limit); request reduced dimensions from the provider"
            ]
        bounds = KNOWN_EMBEDDING_MODELS.get((self.embedding_provider, self.embedding_model))
        if bounds and not bounds[0] <= self.embedding_dim <= bounds[1]:
            return [
                f"EMBEDDING_DIM={self.embedding_dim} is not supported by "
                f"{self.embedding_provider.value}/{self.embedding_model} "
                f"(supported: {bounds[0]}-{bounds[1]})"
            ]
        return []

    def _auth_problems(self) -> list[str]:
        problems = []
        if len(self.jwt_secret_key.get_secret_value()) < 32:
            problems.append("JWT_SECRET_KEY must be at least 32 characters")
        if self.smtp_use_tls and self.smtp_starttls:
            problems.append("SMTP_USE_TLS and SMTP_STARTTLS are mutually exclusive")
        return problems

    def _storage_problems(self) -> list[str]:
        if self.storage_backend is StorageBackend.S3 and not self.s3_bucket:
            return ["S3_BUCKET is required when STORAGE_BACKEND=s3"]
        if self.storage_backend is StorageBackend.S3 and (
            bool(self.s3_access_key_id) != _has_secret(self.s3_secret_access_key)
        ):
            return ["S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must be set together"]
        return []

    def _production_problems(self) -> list[str]:
        if self.env is not Environment.PRODUCTION:
            return []
        problems = []
        if (
            self.llm_provider is LLMProvider.FAKE
            or self.embedding_provider is EmbeddingProvider.FAKE
        ):
            problems.append("fake AI providers are not allowed when ENV=production")
        if "*" in self.cors_origins:
            problems.append("CORS_ORIGINS must not contain '*' when ENV=production")
        if self.db_echo:
            problems.append("DB_ECHO must be false when ENV=production")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true when ENV=production")
        if self.metrics_enabled and not _has_secret(self.metrics_token):
            problems.append(
                "METRICS_TOKEN is required when METRICS_ENABLED=true and ENV=production"
            )
        if "change-me" in self.jwt_secret_key.get_secret_value().lower():
            problems.append("JWT_SECRET_KEY still has the example value")
        if not self.rate_limit_enabled:
            problems.append("RATE_LIMIT_ENABLED must be true when ENV=production")
        if not self.frontend_url.startswith("https://"):
            problems.append("FRONTEND_URL must use https:// when ENV=production")
        if not (self.smtp_use_tls or self.smtp_starttls):
            problems.append("SMTP_USE_TLS or SMTP_STARTTLS must be enabled when ENV=production")
        if self.rate_limit_redis_failure_mode is RateLimitFailureMode.OPEN:
            problems.append(
                "RATE_LIMIT_REDIS_FAILURE_MODE must be 'local' or 'closed' when ENV=production"
            )
        if self.storage_backend is StorageBackend.LOCAL and not self.storage_local_root.startswith(
            "/"
        ):
            problems.append("STORAGE_LOCAL_ROOT must be an absolute path when ENV=production")
        return problems

    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    @property
    def docs_enabled(self) -> bool:
        return not self.is_production


def _has_secret(value: SecretStr | None) -> bool:
    return value is not None and bool(value.get_secret_value().strip())


def load_settings(**overrides: object) -> Settings:
    """Build settings, converting validation errors into a value-free message."""
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        problems = []
        for error in exc.errors(include_input=False, include_url=False):
            message = error["msg"].removeprefix("Value error, ")
            if error["loc"]:
                field = ".".join(str(part) for part in error["loc"]).upper()
                problems.append(f"  - {field}: {message}")
            else:  # cross-field checks: one per line, each names its variables
                problems.extend(f"  - {part}" for part in message.splitlines())
        raise ConfigurationError(
            "Invalid environment configuration:\n" + "\n".join(problems)
        ) from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()
