"""Rate limiting and the explicit policy for when Redis is unreachable."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from app.core.config import ConfigurationError, RateLimitFailureMode
from app.core.errors import RateLimitedError
from app.core.rate_limit import (
    LOGIN_PER_IP,
    LocalRateLimitStore,
    RateLimiter,
    RateLimiterUnavailableError,
    RateLimitPolicy,
)
from app.core.redis import create_redis
from tests.conftest import PRODUCTION_OVERRIDES, make_settings

TIGHT = RateLimitPolicy("tight", limit=3, window_s=60)


@pytest.fixture
async def dead_redis() -> AsyncIterator[Redis]:
    redis = create_redis(make_settings(redis_url="redis://127.0.0.1:1/0"))
    try:
        yield redis
    finally:
        await redis.aclose()


async def test_local_mode_keeps_enforcing_limits_without_redis(dead_redis: Redis) -> None:
    limiter = RateLimiter(dead_redis, failure_mode=RateLimitFailureMode.LOCAL)
    for _ in range(TIGHT.limit):
        await limiter.enforce(TIGHT, "203.0.113.1")
    with pytest.raises(RateLimitedError) as exc_info:
        await limiter.enforce(TIGHT, "203.0.113.1")
    assert 1 <= int(exc_info.value.headers["Retry-After"]) <= TIGHT.window_s
    # Other identifiers have their own counters.
    await limiter.enforce(TIGHT, "203.0.113.2")


async def test_local_mode_is_shared_between_limiter_instances(dead_redis: Redis) -> None:
    store = LocalRateLimitStore()
    for _ in range(TIGHT.limit):
        await RateLimiter(dead_redis, fallback=store).enforce(TIGHT, "ip")
    with pytest.raises(RateLimitedError):
        await RateLimiter(dead_redis, fallback=store).enforce(TIGHT, "ip")


async def test_local_mode_check_and_reset(dead_redis: Redis) -> None:
    limiter = RateLimiter(dead_redis)
    for _ in range(TIGHT.limit):
        await limiter.hit(TIGHT, "user@example.com")
    assert not (await limiter.is_blocked(TIGHT, "user@example.com")).allowed
    await limiter.reset(TIGHT, "user@example.com")
    assert (await limiter.is_blocked(TIGHT, "user@example.com")).allowed


async def test_closed_mode_refuses_with_503_and_retry_after(dead_redis: Redis) -> None:
    limiter = RateLimiter(dead_redis, failure_mode=RateLimitFailureMode.CLOSED)
    with pytest.raises(RateLimiterUnavailableError) as exc_info:
        await limiter.enforce(LOGIN_PER_IP, "203.0.113.1")
    assert exc_info.value.status_code == 503
    assert exc_info.value.headers["Retry-After"] == "30"
    with pytest.raises(RateLimiterUnavailableError):
        await limiter.is_blocked(LOGIN_PER_IP, "203.0.113.1")


async def test_open_mode_allows_everything(dead_redis: Redis) -> None:
    limiter = RateLimiter(dead_redis, failure_mode=RateLimitFailureMode.OPEN)
    for _ in range(TIGHT.limit * 3):
        await limiter.enforce(TIGHT, "203.0.113.1")


async def test_disabled_limiter_never_touches_redis(dead_redis: Redis) -> None:
    limiter = RateLimiter(dead_redis, enabled=False, failure_mode=RateLimitFailureMode.CLOSED)
    for _ in range(10):
        await limiter.enforce(TIGHT, "x")


def test_local_store_is_bounded_and_evicts_oldest() -> None:
    store = LocalRateLimitStore(max_keys=3)
    for key in ("a", "b", "c", "d"):
        store.incr(key, 60)
    assert len(store) == 3
    assert store.get("a") == (0, 1)  # evicted
    assert store.get("d")[0] == 1


def test_local_store_window_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.core.rate_limit as module

    now = [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    store = LocalRateLimitStore()
    assert store.incr("k", 10) == (1, 10)
    assert store.incr("k", 10)[0] == 2
    now[0] += 11
    assert store.incr("k", 10) == (1, 10)


def test_default_failure_mode_is_local() -> None:
    assert make_settings().rate_limit_redis_failure_mode is RateLimitFailureMode.LOCAL


def test_production_rejects_fail_open() -> None:
    with pytest.raises(ConfigurationError, match="RATE_LIMIT_REDIS_FAILURE_MODE"):
        make_settings(**PRODUCTION_OVERRIDES, rate_limit_redis_failure_mode="open")
    for mode in ("local", "closed"):
        settings = make_settings(**PRODUCTION_OVERRIDES, rate_limit_redis_failure_mode=mode)
        assert settings.rate_limit_redis_failure_mode.value == mode


def test_development_may_fail_open() -> None:
    settings = make_settings(env="development", rate_limit_redis_failure_mode="open")
    assert settings.rate_limit_redis_failure_mode is RateLimitFailureMode.OPEN
