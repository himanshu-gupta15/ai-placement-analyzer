"""Redis client factories.

Two connection pools share one Redis server:

* the general client (`decode_responses=True`) for rate limiting, caching and
  short-lived status keys;
* the ARQ client (bytes, as ARQ requires) for enqueuing background jobs.

Clients connect lazily, so the API starts even if Redis is briefly unavailable;
the readiness endpoint reports it and queue operations fail with a typed error.
"""

from __future__ import annotations

from arq.connections import ArqRedis, RedisSettings
from redis.asyncio import ConnectionPool, Redis

from app.core.config import Settings

SOCKET_TIMEOUT_S = 5.0


def create_redis(settings: Settings) -> Redis:
    client: Redis = Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_timeout=SOCKET_TIMEOUT_S,
        socket_connect_timeout=SOCKET_TIMEOUT_S,
        health_check_interval=30,
    )
    return client


def create_arq_redis(settings: Settings) -> ArqRedis:
    pool = ConnectionPool.from_url(
        settings.redis_url,
        socket_timeout=SOCKET_TIMEOUT_S,
        socket_connect_timeout=SOCKET_TIMEOUT_S,
        health_check_interval=30,
    )
    client = ArqRedis(connection_pool=pool, default_queue_name=settings.queue_name)
    # A pool passed in explicitly is not closed by aclose() unless we say so.
    client.auto_close_connection_pool = True
    return client


def arq_redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)
