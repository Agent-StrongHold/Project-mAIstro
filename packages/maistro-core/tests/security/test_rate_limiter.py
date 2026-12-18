"""Coverage for maistro.security.rate_limiter.InMemoryRateLimiter (was 0%)."""

from __future__ import annotations

import time
from collections import deque
from typing import Any

import pytest

import maistro.security.rate_limiter as rate_limiter_mod
from maistro.security._types import RateLimitConfig
from maistro.security.rate_limiter import InMemoryRateLimiter


async def test_disabled_limiter_always_allows() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(enabled=False))
    for _ in range(100):
        allowed, headers = await limiter.check("user-a")
        assert allowed is True
        assert headers == {}


async def test_default_config_used_when_none_passed() -> None:
    limiter = InMemoryRateLimiter()
    allowed, headers = await limiter.check("user-a")
    assert allowed is True
    assert headers["X-RateLimit-Limit"] == "60"


async def test_allows_requests_under_rpm_limit() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=5, burst_limit=0))
    for _ in range(5):
        allowed, _ = await limiter.check("user-a")
        assert allowed is True
        await limiter.record("user-a")

    # 5 requests recorded against a limit of 5 -> window is full, remaining 0.
    allowed, headers = await limiter.check("user-a")
    assert allowed is False
    assert headers["X-RateLimit-Remaining"] == "0"


async def test_denies_request_once_rpm_exceeded() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=3, burst_limit=0))
    for _ in range(3):
        allowed, _ = await limiter.check("user-a")
        assert allowed is True
        await limiter.record("user-a")

    allowed, headers = await limiter.check("user-a")
    assert allowed is False
    assert headers["X-RateLimit-Remaining"] == "0"
    assert "X-RateLimit-Reset" in headers


async def test_burst_limit_denies_rapid_requests_within_burst_window() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=100, burst_limit=2))
    await limiter.record("user-a")
    await limiter.record("user-a")

    allowed, headers = await limiter.check("user-a")
    assert allowed is False
    assert headers["X-RateLimit-Remaining"] == "0"


async def test_burst_limit_zero_disables_burst_check() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=100, burst_limit=0))
    for _ in range(10):
        await limiter.record("user-a")
    allowed, _ = await limiter.check("user-a")
    assert allowed is True


async def test_keys_are_independent() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=1, burst_limit=0))
    await limiter.record("user-a")
    allowed_a, _ = await limiter.check("user-a")
    allowed_b, _ = await limiter.check("user-b")
    assert allowed_a is False
    assert allowed_b is True


async def test_record_is_noop_when_disabled() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(enabled=False, requests_per_minute=1))
    await limiter.record("user-a")
    assert "user-a" not in limiter._windows


async def test_sliding_window_expires_old_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=1, burst_limit=0))
    base = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: base)
    await limiter.record("user-a")

    allowed, _ = await limiter.check("user-a")
    assert allowed is False

    monkeypatch.setattr(time, "monotonic", lambda: base + 61)
    allowed, _ = await limiter.check("user-a")
    assert allowed is True


async def test_eviction_runs_after_interval_and_drops_stale_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=1000, burst_limit=0))
    base = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: base)
    await limiter.record("stale-key")

    # Move far enough that stale-key is older than the eviction age.
    later = base + 301
    monkeypatch.setattr(time, "monotonic", lambda: later)

    limiter._check_count = 999  # one more check triggers eviction
    await limiter.check("fresh-key")

    assert "stale-key" not in limiter._windows


async def test_rate_limiter_exact_constants_headers_boundaries_and_eviction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert rate_limiter_mod._KEY_EVICTION_AGE_S == 300
    assert rate_limiter_mod._EVICTION_INTERVAL == 1000

    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=5, burst_limit=0))
    assert limiter._window == 60.0
    assert limiter._burst_window == 1.0
    assert limiter._check_count == 0

    now = 1000.0
    monkeypatch.setattr(time, "monotonic", lambda: now)

    # Empty window reports full 60s reset and increments _check_count by exactly 1.
    allowed, headers = await limiter.check("k1")
    assert allowed is True
    assert headers == {
        "X-RateLimit-Limit": "5",
        "X-RateLimit-Remaining": "5",
        "X-RateLimit-Reset": "60",
    }
    assert limiter._check_count == 1

    # Record at t=10 and t=35, check at t=40 -> now-window[0]=30 (whereas 40%10=0), reset=30.
    now = 10.0
    await limiter.record("k1")
    now = 35.0
    await limiter.record("k1")
    now = 40.0
    allowed, headers = await limiter.check("k1")
    assert allowed is True
    assert headers["X-RateLimit-Remaining"] == "3"
    assert headers["X-RateLimit-Reset"] == "30"

    # At exact cutoff (now=70.0, cutoff=10.0 == window[0]), entry is NOT pruned.
    now = 70.0
    allowed, headers = await limiter.check("k1")
    assert allowed is True
    assert headers["X-RateLimit-Remaining"] == "3"

    # Just past cutoff (now=70.5), only window[0] (10.0) is pruned; window[-1] (35.0) remains.
    now = 70.5
    allowed, headers = await limiter.check("k1")
    assert allowed is True
    assert headers["X-RateLimit-Remaining"] == "4"
    assert headers["X-RateLimit-Reset"] == "24"

    # Exceeding rpm (len(window) > rpm) clamps remaining at 0 and denies.
    tight = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=2, burst_limit=0))
    for _ in range(3):
        await tight.record("over")
    allowed, headers = await tight.check("over")
    assert allowed is False
    assert headers["X-RateLimit-Remaining"] == "0"


async def test_rate_limiter_burst_boundaries_and_negative_burst(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1000.0
    monkeypatch.setattr(time, "monotonic", lambda: now)

    # Negative burst_limit disables burst checking (same as 0).
    neg_burst = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=100, burst_limit=-1))
    for _ in range(5):
        await neg_burst.record("u")
    allowed, _ = await neg_burst.check("u")
    assert allowed is True

    # burst_limit=1 must still enforce burst checking (kills > 0 -> > 1).
    one_burst = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=100, burst_limit=1))
    await one_burst.record("u")
    allowed, _ = await one_burst.check("u")
    assert allowed is False

    # Exact burst_cutoff (ts == now - 1.0) counts as recent; older entries do not.
    burst2 = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=100, burst_limit=2))
    await burst2.record("u")  # t=1000.0 (old)
    now = 1010.0
    await burst2.record("u")  # t=1010.0 (on exact boundary at now=1011.0)
    now = 1011.0
    allowed, _ = await burst2.check("u")
    assert allowed is True  # recent == 1 < 2

    now = 1010.0
    await burst2.record("u")  # second entry at t=1010.0
    now = 1011.0
    allowed, _ = await burst2.check("u")
    assert allowed is False  # recent == 2 >= 2

    now = 1010.5
    await burst2.record("u")  # third entry -> recent == 3 > 2
    now = 1011.0
    allowed, _ = await burst2.check("u")
    assert allowed is False


async def test_rate_limiter_eviction_boundaries_and_counter_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1000.0
    monkeypatch.setattr(time, "monotonic", lambda: now)

    limiter = InMemoryRateLimiter(RateLimitConfig(requests_per_minute=1000, burst_limit=0))
    limiter._windows["stale"] = deque([699.9])
    limiter._windows["exact"] = deque([500.0, 700.0])  # v[0] < 700, v[-1] == 700
    limiter._windows["fresh"] = deque([900.0])
    limiter._windows["empty"] = deque()

    # At check_count == 998, one check reaches 999 -> must NOT evict yet.
    limiter._check_count = 998
    await limiter.check("caller")
    assert limiter._check_count == 999
    assert "stale" in limiter._windows

    # Next check reaches 1000 -> evicts stale & empty, keeps exact & fresh, resets count to 0.
    await limiter.check("caller")
    assert limiter._check_count == 0
    assert "stale" not in limiter._windows
    assert "empty" not in limiter._windows
    assert "exact" in limiter._windows
    assert "fresh" in limiter._windows

    # check_count > _EVICTION_INTERVAL also triggers eviction (kills >= -> ==).
    limiter._windows["stale2"] = deque([699.9])
    limiter._check_count = 1005
    await limiter.check("caller")
    assert limiter._check_count == 0
    assert "stale2" not in limiter._windows


class _FakeAsyncpgConn:
    """In-memory PostgreSQL connection double executing conductor_rate_limit_windows SQL."""

    def __init__(self, rows: dict[tuple[str, float], list[Any]], sql_log: list[str]) -> None:
        self._rows = rows
        self._sql_log = sql_log

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self._sql_log.append(sql)
        if "INSERT INTO conductor_rate_limit_windows" in sql:
            bucket_key, window_start, expires_at = str(args[0]), float(args[1]), float(args[2])
            k = (bucket_key, window_start)
            if k in self._rows:
                self._rows[k][0] += 1
                self._rows[k][1] = max(self._rows[k][1], expires_at)
            else:
                self._rows[k] = [1, expires_at]
            return self._rows[k][0]
        raise AssertionError(f"Unexpected fetchval SQL: {sql}")

    async def execute(self, sql: str, *args: Any) -> str:
        self._sql_log.append(sql)
        if "WHERE expires_at <= $1" in sql:
            cutoff = float(args[0])
            expired = [k for k, v in self._rows.items() if v[1] <= cutoff]
            for k in expired:
                del self._rows[k]
            return f"DELETE {len(expired)}"
        if sql.lstrip().startswith("UPDATE conductor_rate_limit_windows"):
            # refund: count = GREATEST(count - $3, 0) for one (bucket_key, window_start) row
            row = self._rows.get((str(args[0]), float(args[1])))
            if row is None:
                return "UPDATE 0"
            row[0] = max(row[0] - int(args[2]), 0)
            return "UPDATE 1"
        if "WHERE bucket_key = $1" in sql:
            target = str(args[0])
            matched = [k for k in self._rows if k[0] == target]
            for k in matched:
                del self._rows[k]
            return f"DELETE {len(matched)}"
        if sql.strip() == "DELETE FROM conductor_rate_limit_windows":
            n = len(self._rows)
            self._rows.clear()
            return f"DELETE {n}"
        raise AssertionError(f"Unexpected execute SQL: {sql}")


class _FakeAcquireCtx:
    def __init__(self, conn: _FakeAsyncpgConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeAsyncpgConn:
        return self._conn

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeAsyncpgPool:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, float], list[Any]] = {}
        self.sql_log: list[str] = []

    def acquire(self) -> _FakeAcquireCtx:
        return _FakeAcquireCtx(_FakeAsyncpgConn(self.rows, self.sql_log))


class _FakeRedisClient:
    """In-memory async Redis double supporting Lua INCR+PEXPIRE+PTTL, scan_iter, and delete."""

    def __init__(self, clock: list[float]) -> None:
        self._clock = clock
        self._counts: dict[str, int] = {}
        self._expires_ms: dict[str, float] = {}
        self.eval_scripts: list[str] = []

    async def eval(self, script: str, numkeys: int, key: str, arg: int) -> Any:
        assert numkeys == 1
        self.eval_scripts.append(script)
        if script == rate_limiter_mod._REDIS_REFUND_LUA:
            current = self._counts.get(key, 0)
            if current <= 0:
                return 0
            self._counts[key] = current - min(arg, current)
            return self._counts[key]
        ttl_ms = arg
        now_ms = self._clock[0] * 1000.0
        exp = self._expires_ms.get(key)
        if exp is not None and now_ms >= exp:
            self._counts.pop(key, None)
            self._expires_ms.pop(key, None)
        current = self._counts.get(key, 0) + 1
        self._counts[key] = current
        if current == 1:
            self._expires_ms[key] = now_ms + float(ttl_ms)
        pttl = max(0, int(self._expires_ms[key] - now_ms))
        return [current, pttl]

    async def scan_iter(self, *, match: str) -> Any:
        prefix = match.rstrip("*")
        for key in list(self._counts):
            if key.startswith(prefix):
                yield key

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self._counts:
                self._counts.pop(key, None)
                self._expires_ms.pop(key, None)
                removed += 1
        return removed


async def test_in_memory_check_and_increment_protocol_bounds_and_reset() -> None:
    now = [1000.0]
    limiter = InMemoryRateLimiter(clock=lambda: now[0], max_keys=5)
    assert isinstance(limiter, rate_limiter_mod.RateLimiterBackend)

    d1 = await limiter.check_and_increment("alice", limit=2, window_seconds=60.0)
    assert d1.allowed is True
    assert d1.remaining == 1
    assert d1.retry_after_seconds == 0.0

    d2 = await limiter.check_and_increment("alice", limit=2, window_seconds=60.0)
    assert d2.allowed is True
    assert d2.remaining == 0

    d3 = await limiter.check_and_increment("alice", limit=2, window_seconds=60.0)
    assert d3.allowed is False
    assert d3.remaining == 0
    assert d3.retry_after_seconds == pytest.approx(60.0)

    # Window slides past first entry -> allowed again.
    now[0] += 60.0
    d4 = await limiter.check_and_increment("alice", limit=2, window_seconds=60.0)
    assert d4.allowed is True
    assert d4.remaining == 1

    # Reset clears specific key only.
    await limiter.check_and_increment("bob", limit=1, window_seconds=60.0)
    await limiter.reset("alice")
    assert (
        await limiter.check_and_increment("alice", limit=1, window_seconds=60.0)
    ).allowed is True
    assert (await limiter.check_and_increment("bob", limit=1, window_seconds=60.0)).allowed is False
    await limiter.reset()
    assert (await limiter.check_and_increment("bob", limit=1, window_seconds=60.0)).allowed is True

    # Bounded key eviction keeps memory capped.
    for i in range(10):
        now[0] += 1.0
        await limiter.check_and_increment(f"k-{i}", limit=5, window_seconds=60.0)
    assert len(limiter._buckets) <= 5

    # Invalid window / zero limit edge cases.
    with pytest.raises(ValueError, match="window_seconds"):
        await limiter.check_and_increment("alice", limit=1, window_seconds=0.0)
    zero_dec = await limiter.check_and_increment("alice", limit=0, window_seconds=60.0)
    assert zero_dec.allowed is False
    assert zero_dec.remaining == 0


async def test_postgres_rate_limiter_atomic_sql_cross_pod_and_pruning() -> None:
    pool = _FakeAsyncpgPool()
    now = [120.0]
    pod_a = rate_limiter_mod.PostgresRateLimiter(pool, clock=lambda: now[0], prune_interval=3)
    pod_b = rate_limiter_mod.PostgresRateLimiter(pool, clock=lambda: now[0], prune_interval=3)
    assert isinstance(pod_a, rate_limiter_mod.RateLimiterBackend)

    # Pod A + Pod B share one PostgreSQL window bucket.
    dec1 = await pod_a.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    dec2 = await pod_b.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    dec3 = await pod_a.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    assert dec1.allowed is True and dec1.remaining == 1
    assert dec2.allowed is True and dec2.remaining == 0
    assert dec3.allowed is False and dec3.remaining == 0
    assert dec3.retry_after_seconds == pytest.approx(60.0)

    # Exact atomic upsert SQL verified.
    assert any(
        "ON CONFLICT (bucket_key, window_start) DO UPDATE" in sql
        and "SET count = conductor_rate_limit_windows.count + 1" in sql
        and "RETURNING count" in sql
        for sql in pool.sql_log
    )

    # Advance past window expiry; next pod_a call triggers periodic pruning of expired row.
    now[0] = 200.0
    dec4 = await pod_a.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    assert dec4.allowed is True
    assert dec4.remaining == 1
    assert ("user:alice", 120.0) not in pool.rows
    assert any(
        "DELETE FROM conductor_rate_limit_windows WHERE expires_at <= $1" in s for s in pool.sql_log
    )

    # Reset single key vs all keys.
    await pod_a.check_and_increment("user:bob", limit=2, window_seconds=60.0)
    await pod_a.reset("user:alice")
    assert all(k[0] != "user:alice" for k in pool.rows)
    assert any(k[0] == "user:bob" for k in pool.rows)
    await pod_a.reset()
    assert pool.rows == {}


async def test_redis_rate_limiter_atomic_lua_cross_pod_and_missing_dep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    redis_client = _FakeRedisClient(now)
    pod_a = rate_limiter_mod.RedisRateLimiter(client=redis_client, clock=lambda: now[0])
    pod_b = rate_limiter_mod.RedisRateLimiter(client=redis_client, clock=lambda: now[0])
    assert isinstance(pod_a, rate_limiter_mod.RateLimiterBackend)

    assert (
        await pod_a.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    ).allowed is True
    assert (
        await pod_b.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    ).allowed is True
    denied = await pod_a.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    assert denied.allowed is False
    assert denied.remaining == 0
    assert denied.retry_after_seconds > 0.0
    assert any("INCR" in script and "PEXPIRE" in script for script in redis_client.eval_scripts)

    await pod_b.reset("ip:1.2.3.4")
    assert (
        await pod_a.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    ).allowed is True

    # Missing redis package produces a clean RuntimeError when constructing from URL.
    monkeypatch.setattr(rate_limiter_mod, "_redis_async", None)
    with pytest.raises(RuntimeError, match="optional 'redis' package"):
        rate_limiter_mod.RedisRateLimiter(redis_url="redis://localhost:6379/0")


def test_create_rate_limiter_backend_factory_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    # Default -> InMemoryRateLimiter
    mem = rate_limiter_mod.create_rate_limiter_backend()
    assert isinstance(mem, InMemoryRateLimiter)

    # Pool present, no Redis -> PostgresRateLimiter
    pool = _FakeAsyncpgPool()
    pg = rate_limiter_mod.create_rate_limiter_backend(pool=pool)
    assert isinstance(pg, rate_limiter_mod.PostgresRateLimiter)

    # Redis URL wins over pool when redis package is available
    fake_mod = type("FakeRedisMod", (), {"from_url": staticmethod(lambda url, **_kw: url)})
    monkeypatch.setattr(rate_limiter_mod, "_redis_async", fake_mod)
    rd = rate_limiter_mod.create_rate_limiter_backend(
        pool=pool, redis_url="redis://localhost:6379/0"
    )
    assert isinstance(rd, rate_limiter_mod.RedisRateLimiter)


# --- refund: give back an attempt that was charged up front -----------------


async def test_in_memory_refund_returns_the_newest_attempts_and_never_goes_below_zero() -> None:
    now = [1000.0]
    limiter = InMemoryRateLimiter(clock=lambda: now[0])

    for _ in range(3):
        now[0] += 1.0
        await limiter.check_and_increment("k", limit=3, window_seconds=60.0)
    assert (await limiter.check_and_increment("k", limit=3, window_seconds=60.0)).allowed is False

    await limiter.refund("k", window_seconds=60.0)
    decision = await limiter.check_and_increment("k", limit=3, window_seconds=60.0)
    assert decision.allowed is True
    assert decision.remaining == 0

    # More refunded than charged: the bucket empties, it does not go negative,
    # and the next attempt starts from a clean slate rather than a credit.
    await limiter.refund("k", window_seconds=60.0, count=50)
    assert "k" not in limiter._buckets
    decision = await limiter.check_and_increment("k", limit=3, window_seconds=60.0)
    assert decision.remaining == 2
    await limiter.refund("never-charged", window_seconds=60.0)
    assert "never-charged" not in limiter._buckets


async def test_in_memory_refund_takes_back_the_newest_attempt_not_the_oldest() -> None:
    now = [1000.0]
    limiter = InMemoryRateLimiter(clock=lambda: now[0])
    for _ in range(3):
        now[0] += 1.0
        await limiter.check_and_increment("k", limit=5, window_seconds=60.0)  # at 1001, 1002, 1003

    await limiter.refund("k", window_seconds=60.0)

    # Once the first attempt has aged out, what is left tells which one went:
    # the 1002 attempt alone if the newest was given back (room for one more
    # under a limit of two), the 1002 and 1003 attempts if the oldest was.
    now[0] = 1061.5
    decision = await limiter.check_and_increment("k", limit=2, window_seconds=60.0)
    assert decision.allowed is True
    assert decision.remaining == 0


async def test_in_memory_refund_leaves_other_keys_alone_and_ignores_expired_attempts() -> None:
    now = [1000.0]
    limiter = InMemoryRateLimiter(clock=lambda: now[0])
    await limiter.check_and_increment("a", limit=5, window_seconds=60.0)
    await limiter.check_and_increment("b", limit=5, window_seconds=60.0)

    await limiter.refund("a", window_seconds=60.0)
    assert "a" not in limiter._buckets
    assert len(limiter._buckets["b"]) == 1

    # An attempt that already aged out of the window is not refunded a second time.
    now[0] += 30.0
    await limiter.check_and_increment("b", limit=5, window_seconds=60.0)
    now[0] += 45.0  # the first "b" attempt is now outside the window, the second is not
    await limiter.refund("b", window_seconds=60.0)
    assert "b" not in limiter._buckets


async def test_refund_rejects_a_bad_window_or_count_on_every_backend() -> None:
    now = [1000.0]
    backends: list[Any] = [
        InMemoryRateLimiter(clock=lambda: now[0]),
        rate_limiter_mod.PostgresRateLimiter(_FakeAsyncpgPool(), clock=lambda: now[0]),
        rate_limiter_mod.RedisRateLimiter(client=_FakeRedisClient(now), clock=lambda: now[0]),
    ]
    for backend in backends:
        with pytest.raises(ValueError, match="window_seconds"):
            await backend.refund("k", window_seconds=0.0)
        with pytest.raises(ValueError, match="count"):
            await backend.refund("k", window_seconds=60.0, count=0)
        with pytest.raises(ValueError, match="count"):
            await backend.refund("k", window_seconds=60.0, count=-1)


async def test_in_memory_refund_is_a_no_op_when_the_limiter_is_disabled() -> None:
    limiter = InMemoryRateLimiter(RateLimitConfig(enabled=False))
    await limiter.refund("k", window_seconds=60.0)
    assert limiter._buckets == {}


async def test_postgres_refund_lowers_the_current_window_across_pods_and_floors_at_zero() -> None:
    pool = _FakeAsyncpgPool()
    now = [125.0]  # mid-window, so the window start (120) differs from the clock
    pod_a = rate_limiter_mod.PostgresRateLimiter(pool, clock=lambda: now[0])
    pod_b = rate_limiter_mod.PostgresRateLimiter(pool, clock=lambda: now[0])

    for _ in range(2):
        await pod_a.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    assert (
        await pod_a.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    ).allowed is False

    # The row count is now 3 (the refused attempt was charged too); one pod
    # refunds, another pod sees the room.
    await pod_b.refund("user:alice", window_seconds=60.0, count=2)
    assert pool.rows[("user:alice", 120.0)][0] == 1
    assert (
        await pod_a.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    ).allowed is True

    await pod_a.refund("user:alice", window_seconds=60.0, count=99)
    assert pool.rows[("user:alice", 120.0)][0] == 0

    # Nothing charged in this window: nothing to give back, and no row appears.
    await pod_a.refund("user:nobody", window_seconds=60.0)
    assert all(k[0] != "user:nobody" for k in pool.rows)

    # The refund names the row the same way the charge did: keyed on the window
    # start the clock gives now, so a window that has ended is not touched.
    await pod_a.check_and_increment("user:alice", limit=2, window_seconds=60.0)
    now[0] = 200.0
    await pod_a.refund("user:alice", window_seconds=60.0)
    assert pool.rows[("user:alice", 120.0)][0] == 1
    assert any(
        "GREATEST(count - $3, 0)" in sql and "window_start = $2" in sql for sql in pool.sql_log
    )


async def test_redis_refund_is_guarded_so_a_counter_never_goes_negative() -> None:
    now = [1000.0]
    client = _FakeRedisClient(now)
    pod_a = rate_limiter_mod.RedisRateLimiter(client=client, clock=lambda: now[0])
    pod_b = rate_limiter_mod.RedisRateLimiter(client=client, clock=lambda: now[0])

    await pod_a.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    await pod_b.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    assert (
        await pod_a.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    ).allowed is False

    await pod_b.refund("ip:1.2.3.4", window_seconds=30.0, count=2)
    assert (
        await pod_a.check_and_increment("ip:1.2.3.4", limit=2, window_seconds=30.0)
    ).allowed is True

    await pod_a.refund("ip:1.2.3.4", window_seconds=30.0, count=99)
    redis_key = "maistro:rl:ip:1.2.3.4:990"
    assert client._counts[redis_key] == 0
    await pod_a.refund("ip:never", window_seconds=30.0)
    assert not any("never" in k for k in client._counts)
    assert any("DECRBY" in script and "math.min" in script for script in client.eval_scripts)
