"""Coverage for maistro.security.rate_limiter.InMemoryRateLimiter (was 0%)."""

from __future__ import annotations

import time
from collections import deque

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
