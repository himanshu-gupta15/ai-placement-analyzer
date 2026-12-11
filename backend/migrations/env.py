"""Alembic environment (async, asyncpg).

The database URL comes from application settings (DATABASE_URL), never from
alembic.ini. A caller may pass an explicit connection via
`config.attributes["connection"]` (used by the test-suite).
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig
from typing import Any

import asyncpg
from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401  (registers all tables on Base.metadata)
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import asyncpg_dsn
from app.db.vector import HNSW_INDEX_PREFIX

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    # Per-dimension HNSW indexes are created by migrations/CLI, not by the ORM
    # metadata; stop autogenerate from proposing to drop them.
    return not (type_ == "index" and name and name.startswith(HNSW_INDEX_PREFIX))


def _configure(connection: Connection | None = None, **kwargs: Any) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
        compare_type=True,
        compare_server_default=True,
        transaction_per_migration=True,
        **kwargs,
    )


def run_migrations_offline() -> None:
    _configure(
        url=config.get_main_option("sqlalchemy.url") or get_settings().database_url,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    url = config.get_main_option("sqlalchemy.url") or get_settings().database_url
    dsn = asyncpg_dsn(url)

    async def connect() -> Any:
        # Same connection path as the app, so ?sslmode=... in DATABASE_URL works here too.
        return await asyncpg.connect(dsn, timeout=30)

    engine = create_async_engine(url, poolclass=pool.NullPool, async_creator=connect)
    async with engine.connect() as connection:
        await connection.run_sync(_run_sync)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
elif (connection := config.attributes.get("connection")) is not None:
    _run_sync(connection)
else:
    asyncio.run(run_migrations_online())
