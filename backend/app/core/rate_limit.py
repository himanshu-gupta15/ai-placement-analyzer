"""Redis fixed-window rate limiting with an explicit Redis-failure policy.

Identifiers (IP addresses, emails, user ids) are hashed before they become
keys, so neither Redis nor process memory holds raw personal data.

When Redis is unreachable, `RATE_LIMIT_REDIS_FAILURE_MODE` decides:

* ``local`` (default): count in a bounded per-process in-memory store. Limits
  keep applying (per instance rather than cluster-wide) and logins keep working.
* ``closed``: refuse rate-limited requests with 503 until Redis is back.
* ``open``: allow everything. Development only; rejected when ENV=production.

Every fallback decision is logged as ``rate_limiter_unavailable``.
"""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import RateLimitFailureMode
from app.core.errors import ErrorCode, RateLimitedError, ServiceUnavailableError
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
# Documents (per user).
UPLOADS_PER_USER = RateLimitPolicy("uploads_user", limit=30, window_s=60 * 60)
JOB_CREATE_PER_USER = RateLimitPolicy("jobs_user", limit=60, window_s=60 * 60)
DOCUMENT_RETRY_PER_USER = RateLimitPolicy("doc_retry_user", limit=30, window_s=60 * 60)
DOWNLOADS_PER_USER = RateLimitPolicy("downloads_user", limit=300, window_s=60 * 60)


REINDEX_PER_USER = RateLimitPolicy("reindex_user", limit=30, window_s=60 * 60)


def search_policy(requests_per_hour: int) -> RateLimitPolicy:
    return RateLimitPolicy("search_user", limit=requests_per_hour, window_s=60 * 60)


def login_failures_policy(max_failures: int, window_minutes: int) -> RateLimitPolicy:
    return RateLimitPolicy("login_fail_email", limit=max_failures, window_s=window_minutes * 60)


def _key(policy: RateLimitPolicy, identifier: str) -> str:
    digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:32]
    return f"rl:{policy.name}:{digest}"


RATE_LIMITER_RETRY_AFTER_S = 30


class RateLimiterUnavailableError(ServiceUnavailableError):
    code = ErrorCode.SERVICE_UNAVAILABLE
    message = "This action is temporarily unavailable. Please try again shortly."


class LocalRateLimitStore:
    """Bounded in-memory fixed windows, used only while Redis is unreachable.

    Shared by all requests of one process. Entries expire with their window;
    when `max_keys` is reached, expired entries are dropped first, then the
    oldest windows.
    """

    def __init__(self, max_keys: int = 100_000) -> None:
        self._max_keys = max_keys
        self._windows: OrderedDict[str, tuple[int, float]] = OrderedDict()

    def _live(self, key: str, now: float) -> tuple[int, float] | None:
        entry = self._windows.get(key)
        if entry is not None and entry[1] <= now:
            del self._windows[key]
            return None
        return entry

    def incr(self, key: str, window_s: int) -> tuple[int, int]:
        now = time.monotonic()
        entry = self._live(key, now)
        if entry is None:
            self._make_room(now)
            entry = (0, now + window_s)
        count, expires_at = entry[0] + 1, entry[1]
        self._windows[key] = (count, expires_at)
        return count, max(int(expires_at - now), 1)

    def get(self, key: str) -> tuple[int, int]:
        now = time.monotonic()
        entry = self._live(key, now)
        if entry is None:
            return 0, 1
        return entry[0], max(int(entry[1] - now), 1)

    def delete(self, key: str) -> None:
        self._windows.pop(key, None)

    def _make_room(self, now: float) -> None:
        if len(self._windows) < self._max_keys:
            return
        for key in [k for k, (_, exp) in self._windows.items() if exp <= now]:
            del self._windows[key]
        while len(self._windows) >= self._max_keys:
            self._windows.popitem(last=False)

    def __len__(self) -> int:
        return len(self._windows)


class RateLimiter:
    def __init__(
        self,
        redis: Redis,
        *,
        enabled: bool = True,
        failure_mode: RateLimitFailureMode = RateLimitFailureMode.LOCAL,
        fallback: LocalRateLimitStore | None = None,
    ) -> None:
        self._redis = redis
        self._enabled = enabled
        self._failure_mode = failure_mode
        self._fallback = fallback if fallback is not None else LocalRateLimitStore()

    def _on_redis_failure(self, policy: RateLimitPolicy, exc: Exception) -> None:
        """Log, then raise 503 in closed mode; otherwise the caller falls back."""
        logger.error(
            "rate_limiter_unavailable",
            policy=policy.name,
            error=type(exc).__name__,
            failure_mode=self._failure_mode.value,
        )
        if self._failure_mode is RateLimitFailureMode.CLOSED:
            raise RateLimiterUnavailableError(
                headers={"Retry-After": str(RATE_LIMITER_RETRY_AFTER_S)}
            ) from exc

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
            self._on_redis_failure(policy, exc)
            if self._failure_mode is RateLimitFailureMode.OPEN:
                return RateLimitResult(allowed=True, count=0, retry_after_s=0)
            count, ttl = self._fallback.incr(key, policy.window_s)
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
            self._on_redis_failure(policy, exc)
            if self._failure_mode is RateLimitFailureMode.OPEN:
                return RateLimitResult(allowed=True, count=0, retry_after_s=0)
            raw, ttl = self._fallback.get(key)
        count = int(raw or 0)
        return RateLimitResult(
            allowed=count < policy.limit, count=count, retry_after_s=max(int(ttl), 1)
        )

    async def reset(self, policy: RateLimitPolicy, identifier: str) -> None:
        if not self._enabled:
            return
        key = _key(policy, identifier)
        self._fallback.delete(key)
        try:
            await self._redis.delete(key)
        except (RedisError, OSError) as exc:
            # A failed reset only leaves a counter to expire; never block on it.
            logger.error("rate_limiter_unavailable", policy=policy.name, error=type(exc).__name__)

    async def enforce(self, policy: RateLimitPolicy, identifier: str) -> None:
        """Count one event and raise 429 if the limit is exceeded."""
        result = await self.hit(policy, identifier)
        if not result.allowed:
            logger.warning("rate_limited", policy=policy.name)
            raise RateLimitedError(result.retry_after_s)
