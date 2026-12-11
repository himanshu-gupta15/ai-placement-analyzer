"""FastAPI application factory.

Run with:  uvicorn app.main:create_app --factory
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.ai.embeddings import create_embedding_provider
from app.ai.rag.retrieval import Retriever
from app.api.cookies import register_cookie_handlers
from app.api.deps import build_security_helpers
from app.api.v1.router import api_router
from app.core import metrics
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from app.core.redis import create_arq_redis, create_redis
from app.db.session import create_engine, create_sessionmaker
from app.services.health import HealthService
from app.storage import create_storage

logger = get_logger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent


def alembic_head_revision() -> str | None:
    """The newest migration revision shipped with this build."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return ScriptDirectory.from_config(config).get_current_head()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.settings = settings
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.redis = create_redis(settings)
        app.state.arq_redis = create_arq_redis(settings)
        app.state.expected_db_revision = alembic_head_revision()

        logger.info(
            "app_starting",
            env=settings.env.value,
            llm=f"{settings.llm_provider.value}/{settings.llm_model}",
            embeddings=(
                f"{settings.embedding_provider.value}/{settings.embedding_model}"
                f"@{settings.embedding_dim}"
            ),
        )
        # Non-fatal: the process starts and /health/ready reports what is wrong,
        # so orchestrators can restart dependencies without a crash loop here.
        report = await HealthService(
            engine=engine,
            redis=app.state.redis,
            settings=settings,
            expected_db_revision=app.state.expected_db_revision,
            storage=app.state.storage,
        ).readiness()
        logger.info(
            "startup_readiness",
            status=report.status.value,
            **{name: c.status.value for name, c in report.components.items()},
        )
        try:
            yield
        finally:
            await app.state.arq_redis.aclose()
            await app.state.redis.aclose()
            await engine.dispose()
            logger.info("app_stopped")

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.docs_enabled else None,
    )
    # Settings and stateless helpers are needed by dependencies; set them here
    # (not in lifespan) so they exist even when an app is used without lifespan.
    app.state.settings = settings
    for name, helper in build_security_helpers(settings).items():
        setattr(app.state, name, helper)
    app.state.storage = create_storage(settings)
    # Query embeddings for retrieval (same provider/model/dim as the indexer).
    app.state.retriever = Retriever(
        embeddings=create_embedding_provider(settings), settings=settings
    )

    register_exception_handlers(app)
    register_cookie_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
        max_age=600,
    )
    # Multipart framing and form fields need a little room above the file limit.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.upload_max_bytes + 256 * 1024)
    # Added last so it is the outermost middleware and sees every request.
    app.add_middleware(RequestContextMiddleware, hsts=settings.is_production)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    if settings.metrics_enabled:
        _add_metrics_route(app, settings)
    return app


def _add_metrics_route(app: FastAPI, settings: Settings) -> None:
    """Prometheus scrape endpoint at /metrics, outside /api so the frontend never proxies it."""
    token = settings.metrics_token.get_secret_value() if settings.metrics_token else None

    @app.get("/metrics", include_in_schema=False)
    async def metrics_endpoint(request: Request) -> Response:
        if not metrics.bearer_authorized(request.headers.get("authorization"), token):
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        redis = getattr(request.app.state, "redis", None)
        if redis is not None:
            await metrics.refresh_queue_metrics(redis, settings.queue_name)
        body, content_type = metrics.render()
        return Response(content=body, media_type=content_type)
