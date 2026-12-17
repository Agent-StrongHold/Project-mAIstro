"""Protocol-driven rate limiters: InMemory, PostgreSQL, and optional Redis.

Provides both:
- The ``RateLimiterBackend`` protocol (``check_and_increment`` + ``refund`` +
  ``reset``) for cluster-wide multi-pod rate limiting and auth throttling across
  PostgreSQL (``PostgresRateLimiter``), optional Redis (``RedisRateLimiter``),
  and single-node in-memory deployments (``InMemoryRateLimiter``).
- The legacy ``InMemoryRateLimiter.check`` / ``record`` sliding-window API
  used by ``RateLimitMiddleware`` for backwards compatibility.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from maistro.security._types import RateLimitConfig

try:
    import redis.asyncio as _redis_async  # type: ignore[import-not-found]
except ImportError:
    _redis_async = None

_KEY_EVICTION_AGE_S = 300
_EVICTION_INTERVAL = 1000
_MAX_BUCKET_KEYS = 10_000

_PG_INCREMENT_SQL = """
INSERT INTO conductor_rate_limit_windows
    (bucket_key, window_start, count, expires_at)
VALUES ($1, $2, 1, $3)
ON CONFLICT (bucket_key, window_start) DO UPDATE
    SET count = conductor_rate_limit_windows.count + 1,
        expires_at = GREATEST(conductor_rate_limit_windows.expires_at, EXCLUDED.expires_at)
RETURNING count
"""

_PG_REFUND_SQL = """
UPDATE conductor_rate_limit_windows
    SET count = GREATEST(count - $3, 0)
WHERE bucket_key = $1 AND window_start = $2
"""

_PG_PRUNE_SQL = "DELETE FROM conductor_rate_limit_windows WHERE expires_at <= $1"
_PG_RESET_KEY_SQL = "DELETE FROM conductor_rate_limit_windows WHERE bucket_key = $1"
_PG_RESET_ALL_SQL = "DELETE FROM conductor_rate_limit_windows"

# Atomic fixed-window increment + expiry in one Redis round-trip so a pod crash
# between INCR and PEXPIRE can never leak a permanent key.
_REDIS_INCR_EXPIRE_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('PEXPIRE', KEYS[1], ARGV[1])
end
local pttl = redis.call('PTTL', KEYS[1])
return {current, pttl}
"""


# Give back attempts that were charged up front, never taking a counter below
# zero. Guarded in Lua so a refund that races an expiry cannot leave a negative
# counter behind (which would grant extra attempts in the next window).
_REDIS_REFUND_LUA = """
local current = tonumber(redis.call('GET', KEYS[1]))
if current == nil or current <= 0 then
    return 0
end
local give_back = math.min(tonumber(ARGV[1]), current)
return redis.call('DECRBY', KEYS[1], give_back)
"""


@dataclass(frozen=True)
class RateLimitDecision:
    """Outcome of a single ``RateLimiterBackend.check_and_increment`` call."""

    allowed: bool
    remaining: int
    reset_after_seconds: float
    retry_after_seconds: float


def _validate_refund(window_seconds: float, count: int) -> None:
    if window_seconds <= 0:
        raise ValueError("window_seconds must be positive")
    if count < 1:
        raise ValueError("count must be at least 1")


@runtime_checkable
class RateLimiterBackend(Protocol):
    """Async rate-limiting backend shared across services and deployment tiers."""

    async def check_and_increment(
        self,
        key: str,
        limit: int,
        window_seconds: float,
    ) -> RateLimitDecision:
        """Atomically evaluate and increment the bucket for ``key``."""
        ...

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        """Give back ``count`` attempts charged to ``key`` in the current window.

        For a caller that charges an attempt up front and learns afterwards
        that it should not have counted (a login that turned out to be valid).
        ``window_seconds`` must be the value the attempt was charged with: the
        fixed-window backends use it to find the window. A counter never goes
        below zero. The fixed-window backends find the window from the clock at
        the moment of the refund, so one that straddles a window boundary
        lowers the new window's count (or nothing, if it is empty) and leaves
        the charge in the window that has ended; it is bounded by one attempt
        per refund and lasts no longer than that window.
        """
        ...

    async def reset(self, key: str | None = None) -> None:
        """Clear one bucket key or all tracked buckets when ``key`` is ``None``."""
        ...


class InMemoryRateLimiter:
    """Bounded in-memory sliding-window rate limiter (laptop / mini-PC default)."""

    def __init__(
        self,
        config: RateLimitConfig | None = None,
        *,
        clock: Callable[[], float] | None = None,
        max_keys: int = _MAX_BUCKET_KEYS,
    ) -> None:
        if config is None:
            config = RateLimitConfig()
        cfg = config
        self._rpm = cfg.requests_per_minute
        self._burst = cfg.burst_limit
        self._enabled = cfg.enabled
        self._window = 60.0
        self._burst_window = 1.0
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._buckets: dict[str, deque[float]] = {}
        self._bucket_touched: dict[str, float] = {}
        self._max_keys = max(1, max_keys)
        self._clock = clock
        self._check_count = 0

    def _now(self) -> float:
        return self._clock() if self._clock is not None else time.monotonic()

    async def check(self, key: str) -> tuple[bool, dict[str, str]]:
        if not self._enabled:
            return True, {}

        now = time.monotonic()
        window = self._windows[key]

        cutoff = now - self._window
        while window and window[0] < cutoff:
            window.popleft()

        remaining = max(self._rpm - len(window), 0)
        reset_seconds = int(self._window - (now - window[0])) if window else int(self._window)

        headers = {
            "X-RateLimit-Limit": str(self._rpm),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset_seconds),
        }

        if len(window) >= self._rpm:
            return False, headers

        if self._burst > 0:
            burst_cutoff = now - self._burst_window
            recent = sum(1 for ts in window if ts >= burst_cutoff)
            if recent >= self._burst:
                headers["X-RateLimit-Remaining"] = "0"
                return False, headers

        self._check_count += 1
        if self._check_count >= _EVICTION_INTERVAL:
            self._evict_stale_keys(now)

        return True, headers

    async def record(self, key: str) -> None:
        if not self._enabled:
            return
        self._windows[key].append(time.monotonic())

    def _live_bucket(self, key: str, now: float, window_seconds: float) -> deque[float] | None:
        """Drop expired timestamps from ``key``'s bucket; forget a bucket left empty."""
        bucket = self._buckets.get(key)
        if bucket is None:
            return None
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if bucket:
            return bucket
        self._buckets.pop(key, None)
        self._bucket_touched.pop(key, None)
        return None

    async def check_and_increment(
        self,
        key: str,
        limit: int,
        window_seconds: float,
    ) -> RateLimitDecision:
        """Sliding-window check-and-increment with bounded key storage."""
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if not self._enabled:
            return RateLimitDecision(
                allowed=True,
                remaining=max(limit, 0),
                reset_after_seconds=window_seconds,
                retry_after_seconds=0.0,
            )
        if limit <= 0:
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                reset_after_seconds=window_seconds,
                retry_after_seconds=window_seconds,
            )

        now = self._now()
        bucket = self._live_bucket(key, now, window_seconds)

        if bucket is not None and len(bucket) >= limit:
            reset_after = max(0.0, window_seconds - (now - bucket[0]))
            self._bucket_touched[key] = now
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                reset_after_seconds=reset_after,
                retry_after_seconds=reset_after,
            )

        if bucket is None:
            self._evict_buckets_if_full()
            bucket = deque()
            self._buckets[key] = bucket

        bucket.append(now)
        self._bucket_touched[key] = now
        remaining = max(limit - len(bucket), 0)
        reset_after = max(0.0, window_seconds - (now - bucket[0]))
        return RateLimitDecision(
            allowed=True,
            remaining=remaining,
            reset_after_seconds=reset_after,
            retry_after_seconds=0.0,
        )

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        """Drop the newest ``count`` attempts still inside the window for ``key``."""
        _validate_refund(window_seconds, count)
        if not self._enabled:
            return
        bucket = self._live_bucket(key, self._now(), window_seconds)
        if bucket is None:
            return
        for _ in range(min(count, len(bucket))):
            bucket.pop()
        if not bucket:
            self._buckets.pop(key, None)
            self._bucket_touched.pop(key, None)

    async def reset(self, key: str | None = None) -> None:
        if key is None:
            self._windows.clear()
            self._buckets.clear()
            self._bucket_touched.clear()
            return
        self._windows.pop(key, None)
        self._buckets.pop(key, None)
        self._bucket_touched.pop(key, None)

    def _evict_buckets_if_full(self) -> None:
        if len(self._buckets) < self._max_keys:
            return
        drop_count = max(1, self._max_keys // 10)
        oldest = sorted(self._bucket_touched.items(), key=lambda item: item[1])
        for old_key, _ in oldest[:drop_count]:
            self._buckets.pop(old_key, None)
            self._bucket_touched.pop(old_key, None)

    def _evict_stale_keys(self, now: float) -> None:
        self._check_count = 0
        eviction_cutoff = now - _KEY_EVICTION_AGE_S
        stale_keys = [k for k, v in self._windows.items() if not v or v[-1] < eviction_cutoff]
        for k in stale_keys:
            del self._windows[k]


class PostgresRateLimiter:
    """Multi-pod rate limiter backed by PostgreSQL ``conductor_rate_limit_windows``."""

    def __init__(
        self,
        pool: Any,
        *,
        clock: Callable[[], float] | None = None,
        prune_interval: int = 256,
    ) -> None:
        self._pool = pool
        self._clock = clock or time.time
        self._prune_interval = max(1, prune_interval)
        self._calls = 0

    async def check_and_increment(
        self,
        key: str,
        limit: int,
        window_seconds: float,
    ) -> RateLimitDecision:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if limit <= 0:
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                reset_after_seconds=window_seconds,
                retry_after_seconds=window_seconds,
            )

        now = float(self._clock())
        window_start = math.floor(now / window_seconds) * window_seconds
        expires_at = window_start + window_seconds
        reset_after = max(0.0, expires_at - now)

        self._calls += 1
        should_prune = self._calls >= self._prune_interval
        if should_prune:
            self._calls = 0

        async with self._pool.acquire() as conn:
            count_raw = await conn.fetchval(_PG_INCREMENT_SQL, key, window_start, expires_at)
            count = int(count_raw)
            if should_prune:
                await conn.execute(_PG_PRUNE_SQL, now)

        if count <= limit:
            return RateLimitDecision(
                allowed=True,
                remaining=max(limit - count, 0),
                reset_after_seconds=reset_after,
                retry_after_seconds=0.0,
            )
        return RateLimitDecision(
            allowed=False,
            remaining=0,
            reset_after_seconds=reset_after,
            retry_after_seconds=reset_after,
        )

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        """Lower the current window's counter for ``key`` by ``count`` (floor of zero)."""
        _validate_refund(window_seconds, count)
        now = float(self._clock())
        window_start = math.floor(now / window_seconds) * window_seconds
        async with self._pool.acquire() as conn:
            await conn.execute(_PG_REFUND_SQL, key, window_start, count)

    async def reset(self, key: str | None = None) -> None:
        async with self._pool.acquire() as conn:
            if key is None:
                await conn.execute(_PG_RESET_ALL_SQL)
            else:
                await conn.execute(_PG_RESET_KEY_SQL, key)


class RedisRateLimiter:
    """Optional high-scale rate limiter backed by Redis (``REDIS_URL``)."""

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        client: Any | None = None,
        key_prefix: str = "maistro:rl",
        clock: Callable[[], float] | None = None,
    ) -> None:
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            if not redis_url:
                raise ValueError("redis_url or client is required for RedisRateLimiter")
            if _redis_async is None:
                raise RuntimeError(
                    "RedisRateLimiter requires the optional 'redis' package "
                    "(install with `pip install redis`)."
                )
            self._client = _redis_async.from_url(redis_url, decode_responses=False)
            self._owns_client = True
        self._key_prefix = key_prefix.rstrip(":")
        self._clock = clock or time.time

    async def check_and_increment(
        self,
        key: str,
        limit: int,
        window_seconds: float,
    ) -> RateLimitDecision:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if limit <= 0:
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                reset_after_seconds=window_seconds,
                retry_after_seconds=window_seconds,
            )

        now = float(self._clock())
        window_start = int(math.floor(now / window_seconds) * window_seconds)
        redis_key = f"{self._key_prefix}:{key}:{window_start}"
        ttl_ms = max(1, math.ceil(window_seconds * 1000))

        raw_result = await self._client.eval(_REDIS_INCR_EXPIRE_LUA, 1, redis_key, ttl_ms)
        count = int(raw_result[0])
        pttl_ms = int(raw_result[1])
        reset_after = (
            max(0.0, pttl_ms / 1000.0)
            if pttl_ms > 0
            else max(0.0, (window_start + window_seconds) - now)
        )

        if count <= limit:
            return RateLimitDecision(
                allowed=True,
                remaining=max(limit - count, 0),
                reset_after_seconds=reset_after,
                retry_after_seconds=0.0,
            )
        return RateLimitDecision(
            allowed=False,
            remaining=0,
            reset_after_seconds=reset_after,
            retry_after_seconds=reset_after,
        )

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        """Lower the current window's counter for ``key`` by ``count`` (floor of zero)."""
        _validate_refund(window_seconds, count)
        now = float(self._clock())
        window_start = int(math.floor(now / window_seconds) * window_seconds)
        redis_key = f"{self._key_prefix}:{key}:{window_start}"
        await self._client.eval(_REDIS_REFUND_LUA, 1, redis_key, count)

    async def reset(self, key: str | None = None) -> None:
        pattern = f"{self._key_prefix}:*" if key is None else f"{self._key_prefix}:{key}:*"
        keys: list[Any] = []
        async for found in self._client.scan_iter(match=pattern):
            keys.append(found)
        if keys:
            await self._client.delete(*keys)

    async def aclose(self) -> None:
        if self._owns_client and hasattr(self._client, "aclose"):
            await self._client.aclose()


def create_rate_limiter_backend(
    *,
    pool: Any | None = None,
    redis_url: str | None = None,
    config: RateLimitConfig | None = None,
    key_prefix: str = "maistro:rl",
) -> RateLimiterBackend:
    """Select the rate-limiter backend for the active deployment tier.

    Priority:
    1. ``redis_url`` (optional high-scale multi-pod tier)
    2. ``pool`` (PostgreSQL multi-pod default)
    3. ``InMemoryRateLimiter`` (laptop / mini-PC default)
    """
    if redis_url and redis_url.strip():
        return RedisRateLimiter(redis_url=redis_url.strip(), key_prefix=key_prefix)
    if pool is not None:
        return PostgresRateLimiter(pool=pool)
    return InMemoryRateLimiter(config=config)


__all__ = [
    "InMemoryRateLimiter",
    "PostgresRateLimiter",
    "RateLimitDecision",
    "RateLimiterBackend",
    "RedisRateLimiter",
    "create_rate_limiter_backend",
]
