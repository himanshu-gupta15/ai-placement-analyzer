from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import Settings, get_settings, load_settings
from app.db.base import Base
from app.db.session import create_engine, create_sessionmaker
from app.main import BACKEND_DIR, create_app
from tests.conftest import TEST_ENV, integration_urls, mailpit_settings


def in_thread(fn: Any, *args: Any) -> Any:
    """Run blocking/`asyncio.run`-based setup off the test event loop's thread."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args).result()


def _unavailable(reason: str) -> None:
    if os.environ.get("REQUIRE_INTEGRATION") == "1":
        pytest.fail(f"integration services required but unavailable: {reason}")
    pytest.skip(f"integration services unavailable ({reason}); run `docker compose up -d db redis`")


async def _ensure_database(url: str) -> None:
    parsed = make_url(url)
    admin_dsn = parsed.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    conn = await asyncpg.connect(admin_dsn, timeout=5)
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", parsed.database
        )
        if not exists:
            await conn.execute(f'CREATE DATABASE "{parsed.database}"')
    finally:
        await conn.close()


async def _reset_schema(url: str) -> None:
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    conn = await asyncpg.connect(dsn, timeout=5)
    try:
        await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    finally:
        await conn.close()


async def _redis_ok(url: str) -> bool:
    client = Redis.from_url(url, socket_connect_timeout=2)
    try:
        return bool(await client.ping())
    except Exception:
        return False
    finally:
        await client.aclose()


def alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session")
def storage_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("storage")


@pytest.fixture(scope="session")
def integration_env(storage_root: Path) -> Iterator[dict[str, str]]:
    """Point the whole process at the test database/redis and a fake AI setup."""
    db_url, redis_url = integration_urls()
    if not db_url or not redis_url:
        _unavailable("TEST_DATABASE_URL / TEST_REDIS_URL not set")
    assert db_url and redis_url
    if "test" not in (make_url(db_url).database or ""):
        pytest.fail("TEST_DATABASE_URL must name a database containing 'test' (it is wiped)")

    try:
        in_thread(asyncio.run, _ensure_database(db_url))
    except Exception as exc:
        _unavailable(f"postgres: {type(exc).__name__}")
    if not in_thread(asyncio.run, _redis_ok(redis_url)):
        _unavailable("redis")

    env = {
        **TEST_ENV,
        "DATABASE_URL": db_url,
        "REDIS_URL": redis_url,
        "SMTP_PORT": mailpit_settings()[1],
        "STORAGE_BACKEND": "local",
        "STORAGE_LOCAL_ROOT": str(storage_root),
    }
    previous = {key: os.environ.get(key) for key in env}
    os.environ.update(env)
    get_settings.cache_clear()
    try:
        yield env
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()


@pytest.fixture(scope="session")
def migrated_db(integration_env: dict[str, str]) -> str:
    """A freshly migrated test database (schema dropped and rebuilt once per session)."""
    url = integration_env["DATABASE_URL"]
    in_thread(asyncio.run, _reset_schema(url))
    in_thread(command.upgrade, alembic_config(url), "head")
    return url


@pytest.fixture(scope="session")
def settings(integration_env: dict[str, str], migrated_db: str) -> Settings:
    return load_settings(_env_file=None)


@pytest.fixture(scope="session")
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(settings)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
def sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_sessionmaker(engine)


@pytest.fixture(autouse=True)
async def _clean_state(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """Truncate every table and flush the test Redis DB after each test."""
    if "settings" not in request.fixturenames:
        yield
        return
    # Only the synchronous `settings` fixture is requested here: requesting an
    # async fixture from inside this one would nest event loops.
    settings: Settings = request.getfixturevalue("settings")
    yield
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    cleanup_engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with cleanup_engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    finally:
        await cleanup_engine.dispose()
    redis = Redis.from_url(settings.redis_url)
    try:
        await redis.flushdb()
    finally:
        await redis.aclose()
    await asyncio.to_thread(_empty_directory, Path(settings.storage_local_root))


def _empty_directory(root: Path) -> None:
    for child in root.iterdir() if root.exists() else []:
        shutil.rmtree(child) if child.is_dir() else child.unlink()


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with LifespanManager(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(app) as http:
        yield http


def make_client(app: FastAPI) -> httpx.AsyncClient:
    """HTTPS base URL: Secure cookies are only sent back over HTTPS."""
    transport = httpx.ASGITransport(
        app=app, raise_app_exceptions=False, client=("203.0.113.7", 5000)
    )
    return httpx.AsyncClient(transport=transport, base_url="https://test")


@pytest.fixture
async def session(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """A session for arranging/asserting data; commit explicitly when needed."""
    async with sessionmaker() as db_session:
        yield db_session


def unique_email(prefix: str = "user") -> str:
    import uuid

    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


async def make_user(db: AsyncSession, **overrides: Any) -> Any:
    from app.models import User

    user = User(
        email=overrides.pop("email", unique_email()),
        password_hash="argon2-placeholder-not-a-real-hash",
        full_name=overrides.pop("full_name", "Test User"),
        **overrides,
    )
    db.add(user)
    await db.flush()
    return user
