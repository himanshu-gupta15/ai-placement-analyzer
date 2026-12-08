"""Redis fixed-window rate limiting.

Identifiers (IP addresses, emails, user ids) are hashed before they become
Redis keys, so Redis never holds raw personal data.

Availability trade-off: if Redis is unreachable the limiter fails *open* and
logs an error. Failing closed would turn a Redis outage into a full login
outage; the Argon2 cost and the readiness check keep that window visible.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import RateLimitedError
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    name: str
    limit: int
    window_s: int


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    count: int
    retry_after_s: int


# Per-client-IP limits on unauthenticated endpoints.
LOGIN_PER_IP = RateLimitPolicy("login_ip", limit=30, window_s=15 * 60)
REGISTER_PER_IP = RateLimitPolicy("register_ip", limit=10, window_s=60 * 60)
FORGOT_PASSWORD_PER_IP = RateLimitPolicy("forgot_ip", limit=10, window_s=15 * 60)
TOKEN_SUBMIT_PER_IP = RateLimitPolicy("token_ip", limit=20, window_s=15 * 60)
REFRESH_PER_IP = RateLimitPolicy("refresh_ip", limit=120, window_s=60)
# Per-account limits.
FORGOT_PASSWORD_PER_EMAIL = RateLimitPolicy("forgot_email", limit=3, window_s=60 * 60)
RESEND_VERIFICATION_PER_USER = RateLimitPolicy("resend_verify", limit=3, window_s=60 * 60)
SENSITIVE_ACTION_PER_USER = RateLimitPolicy("sensitive_user", limit=5, window_s=15 * 60)


def login_failures_policy(max_failures: int, window_minutes: int) -> RateLimitPolicy:
    return RateLimitPolicy("login_fail_email", limit=max_failures, window_s=window_minutes * 60)


def _key(policy: RateLimitPolicy, identifier: str) -> str:
    digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:32]
    return f"rl:{policy.name}:{digest}"


class RateLimiter:
    def __init__(self, redis: Redis, *, enabled: bool = True) -> None:
        self._redis = redis
        self._enabled = enabled

    async def hit(self, policy: RateLimitPolicy, identifier: str) -> RateLimitResult:
        """Count one event; `allowed` is False once the window's limit is exceeded."""
        if not self._enabled:
            return RateLimitResult(allowed=True, count=0, retry_after_s=0)
        key = _key(policy, identifier)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, policy.window_s, nx=True)
                pipe.ttl(key)
                count, _, ttl = await pipe.execute()
        except (RedisError, OSError) as exc:
            logger.error("rate_limiter_unavailable", policy=policy.name, error=type(exc).__name__)
            return RateLimitResult(allowed=True, count=0, retry_after_s=0)
        retry_after = max(int(ttl), 1)
        return RateLimitResult(
            allowed=int(count) <= policy.limit, count=int(count), retry_after_s=retry_after
        )

    async def is_blocked(self, policy: RateLimitPolicy, identifier: str) -> RateLimitResult:
        """Check without counting (e.g. login failures are counted only on failure)."""
        if not self._enabled:
            return RateLimitResult(allowed=True, count=0, retry_after_s=0)
        key = _key(policy, identifier)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.get(key)
                pipe.ttl(key)
                raw, ttl = await pipe.execute()
        except (RedisError, OSError) as exc:
            logger.error("rate_limiter_unavailable", policy=policy.name, error=type(exc).__name__)
            return RateLimitResult(allowed=True, count=0, retry_after_s=0)
        count = int(raw or 0)
        return RateLimitResult(
            allowed=count < policy.limit, count=count, retry_after_s=max(int(ttl), 1)
        )

    async def reset(self, policy: RateLimitPolicy, identifier: str) -> None:
        if not self._enabled:
            return
        try:
            await self._redis.delete(_key(policy, identifier))
        except (RedisError, OSError) as exc:
            logger.error("rate_limiter_unavailable", policy=policy.name, error=type(exc).__name__)

    async def enforce(self, policy: RateLimitPolicy, identifier: str) -> None:
        """Count one event and raise 429 if the limit is exceeded."""
        result = await self.hit(policy, identifier)
        if not result.allowed:
            logger.warning("rate_limited", policy=policy.name)
            raise RateLimitedError(result.retry_after_s)
