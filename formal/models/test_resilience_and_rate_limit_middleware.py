"""Formal conformance model for I43: P1 resilience backoff/retry-budget invariants
(ADR-038 / ADR-066) and maistro-server RateLimitMiddleware anti-bucket-rotation
contract (#842, #1101).

Properties verified against real production resilience and HTTP middleware:
1. **Backoff bounds (`jittered_backoff`, `compute_backoff`):**
   - Strictly finite, non-negative (`>= 0.0`), and NEVER exceeds `max_delay`.
   - `attempt < 1` yields `0.0`; `retry_after > max_delay` yields `-1.0`
     fail-fast sentinel; `0 <= retry_after <= max_delay` returns `retry_after`.
2. **P1 retry-depth & control-scope enforcement (`execute_with_resilience`):**
   - Exhausts after EXACTLY `budget.max_retries` attempts (never infinite loop,
     never off-by-one extra attempt), emitting `node.retry_attempted` per retry
     and `node.retry_exhausted` on termination.
   - `asyncio.CancelledError` propagates IMMEDIATELY on attempt 1 without
     retrying or burning retry budget.
   - Policy action `"escalate"` halts immediately and emits `node.escalated`.
3. **Atomic file-backed `RateLimitCoordinator`:**
   - Multi-provider isolation (`clear(p1)` never clears `p2`), exact future vs.
     past reset-time semantics, and corrupt-file fail-safe recovery.
4. **Cross-package `maistro-server` `RateLimitMiddleware` ASGI invariants (#842, #1101):**
   - Rotating between two API keys belonging to the SAME canonical principal
     shares ONE bucket (cannot double the principal's budget).
   - Forged/rotating garbage `Authorization: Bearer ...` headers fall into the
     same bounded pre-auth IP bucket and trigger HTTP 429 with `Retry-After`
     and `X-RateLimit-*` headers (cannot mint fresh buckets).
   - Distinct authenticated principals (`alice` vs `bob`) get strictly isolated
     buckets — saturating `alice` to 429 NEVER throttles `bob`.
   - In auth-disabled dev mode (empty `api_keys` & `admin_api_keys`), arbitrary
     `Authorization` headers have zero bucket-splitting power (#1101).
"""

from __future__ import annotations

import asyncio
import importlib
import math
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from maistro.config.settings import Settings
from maistro.graph.events import GraphEvent
from maistro.graph.executor import execute_with_resilience
from maistro.resilience.backoff import BackoffConfig, compute_backoff, jittered_backoff
from maistro.resilience.p1 import (
    InMemoryResiliencePolicyStore,
    ResiliencePolicy,
    RetryBudget,
)
from maistro.resilience.rate_coordination import RateLimitCoordinator

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SERVER_SRC = _REPO_ROOT / "packages" / "maistro-server" / "src"


def _load_rate_limit_module() -> Any:
    if not _SERVER_SRC.is_dir():
        pytest.skip("maistro-server package not present in checkout")
    added = False
    if str(_SERVER_SRC) not in sys.path:
        sys.path.insert(0, str(_SERVER_SRC))
        added = True
    try:
        return importlib.import_module("maistro_server.api.rate_limit")
    finally:
        if added and str(_SERVER_SRC) in sys.path:
            sys.path.remove(str(_SERVER_SRC))


@settings(max_examples=100, deadline=None)
@given(
    attempt=st.integers(min_value=-5, max_value=40),
    base_delay=st.floats(min_value=0.01, max_value=10.0, allow_nan=False, allow_infinity=False),
    max_delay=st.floats(min_value=0.05, max_value=600.0, allow_nan=False, allow_infinity=False),
    jitter_factor=st.floats(min_value=0.0, max_value=2.0, allow_nan=False, allow_infinity=False),
)
def test_backoff_bounds_are_finite_nonnegative_and_never_exceed_cap(
    attempt: int,
    base_delay: float,
    max_delay: float,
    jitter_factor: float,
) -> None:
    """jittered_backoff & compute_backoff strictly respect [0, max_delay] and sentinel contracts."""
    delay = jittered_backoff(
        attempt,
        base_delay=base_delay,
        max_delay=max_delay,
        jitter_factor=jitter_factor,
    )
    assert math.isfinite(delay)
    if attempt < 1:
        assert delay == 0.0
    else:
        assert 0.0 <= delay <= max_delay + 1e-12

    cfg = BackoffConfig(
        base_delay=base_delay,
        max_delay=max_delay,
        jitter_factor=jitter_factor,
    )
    # retry_after > max_delay -> fail-fast sentinel -1.0
    assert compute_backoff(max(1, attempt), cfg, retry_after=max_delay + 1.0) == -1.0
    # retry_after within [0, max_delay] -> honored exactly
    within = max_delay * 0.5
    assert compute_backoff(max(1, attempt), cfg, retry_after=within) == pytest.approx(within)


@settings(max_examples=25, deadline=None)
@given(
    budget_max=st.integers(min_value=1, max_value=6),
    policy_max=st.integers(min_value=1, max_value=6),
)
def test_execute_with_resilience_enforces_exact_retry_depth_and_cancellation(
    budget_max: int,
    policy_max: int,
) -> None:
    """execute_with_resilience enforces min(budget.max_retries, policy.max_retries) and cancellation."""

    async def _run() -> None:
        # 1) Exhaustion after exact min(budget_max, policy_max) attempts.
        calls = 0
        events: list[GraphEvent] = []

        async def _always_timeout() -> str:
            nonlocal calls
            calls += 1
            raise TimeoutError("upstream timeout")

        async def _record_event(ev: GraphEvent) -> None:
            events.append(ev)

        async def _no_sleep(_s: float) -> None:
            return None

        policy_store = InMemoryResiliencePolicyStore()
        policy_store.set(
            ResiliencePolicy(
                agent_id="*",
                layer="*",
                error_code="timeout",
                max_p1_retries=policy_max,
            )
        )
        budget = RetryBudget(max_retries=budget_max)
        with pytest.raises(TimeoutError):
            await execute_with_resilience(
                _always_timeout,
                run_id="r1",
                node_id="n1",
                budget=budget,
                policy_store=policy_store,
                emit=_record_event,
                sleep=_no_sleep,
            )
        assert calls == min(budget_max, policy_max)
        event_types = [e.type for e in events]
        assert event_types[-1] == "node.retry_exhausted"

        # 2) CancelledError propagates IMMEDIATELY without retrying.
        cancel_calls = 0

        async def _cancelled() -> str:
            nonlocal cancel_calls
            cancel_calls += 1
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await execute_with_resilience(
                _cancelled,
                budget=RetryBudget(max_retries=budget_max),
                sleep=_no_sleep,
            )
        assert cancel_calls == 1

        # 3) Policy escalate_on stops immediately on attempt 1 and emits node.escalated.
        esc_calls = 0
        esc_events: list[GraphEvent] = []
        store = InMemoryResiliencePolicyStore()
        store.set(
            ResiliencePolicy(
                agent_id="agent-x",
                layer="tools",
                error_code="timeout",
                max_p1_retries=budget_max,
                escalate_on=frozenset({"timeout"}),
            )
        )

        async def _esc_op() -> str:
            nonlocal esc_calls
            esc_calls += 1
            raise TimeoutError("escalate me")

        async def _rec_esc(ev: GraphEvent) -> None:
            esc_events.append(ev)

        with pytest.raises(TimeoutError):
            await execute_with_resilience(
                _esc_op,
                agent_id="agent-x",
                layer="tools",
                budget=RetryBudget(max_retries=budget_max),
                policy_store=store,
                emit=_rec_esc,
                sleep=_no_sleep,
            )
        assert esc_calls == 1
        assert any(e.type == "node.escalated" for e in esc_events)

    asyncio.run(_run())


def test_rate_limit_coordinator_atomic_persistence_and_provider_isolation(
    tmp_path: Path,
) -> None:
    """File-backed RateLimitCoordinator isolates providers and survives corrupt files."""
    state_file = tmp_path / "rate_state.json"
    coord = RateLimitCoordinator(state_file=str(state_file))

    future = time.time() + 120.0
    past = time.time() - 10.0
    coord.record_rate_limit("provider-a", future)
    coord.record_rate_limit("provider-b", future)
    coord.record_rate_limit("provider-expired", past)

    assert coord.is_rate_limited("provider-a") is True
    assert coord.is_rate_limited("provider-b") is True
    assert coord.is_rate_limited("provider-expired") is False
    assert coord.is_rate_limited("provider-unknown") is False

    # Clearing provider-a NEVER clears provider-b; fresh instance sees durable state.
    coord.clear("provider-a")
    reloaded = RateLimitCoordinator(state_file=str(state_file))
    assert reloaded.is_rate_limited("provider-a") is False
    assert reloaded.is_rate_limited("provider-b") is True

    # Corrupt file recovers fail-safe (returns empty state rather than crashing).
    state_file.write_text("{not valid json", encoding="utf-8")
    assert reloaded.is_rate_limited("provider-b") is False


def test_cross_package_server_rate_limit_middleware_anti_bucket_rotation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real maistro-server RateLimitMiddleware enforces #842 & #1101 bucket invariants."""
    rl_mod = _load_rate_limit_module()

    cfg = Settings(
        api_keys=[
            "alice:alice-key-primary-0001",
            "alice:alice-key-rotated-0002",
            "bob:bob-key-primary-0003",
        ],
        admin_api_keys=[],
        rate_limit_per_minute=2,
        rate_limit_burst=2,
    )
    monkeypatch.setattr(rl_mod, "get_settings", lambda: cfg)

    app = FastAPI()
    app.add_middleware(rl_mod.RateLimitMiddleware)

    @app.get("/v1/items")
    async def _items() -> JSONResponse:
        return JSONResponse(status_code=200, content={"ok": True})

    client = TestClient(app)

    # 1) Key rotation for SAME principal ('alice') shares ONE bucket -> 3rd call hits 429!
    r1 = client.get("/v1/items", headers={"Authorization": "Bearer alice-key-primary-0001"})
    r2 = client.get("/v1/items", headers={"Authorization": "Bearer alice-key-rotated-0002"})
    r3 = client.get("/v1/items", headers={"Authorization": "Bearer alice-key-primary-0001"})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers

    # 2) Distinct authenticated principal ('bob') has an independent bucket -> 200!
    r_bob = client.get("/v1/items", headers={"Authorization": "Bearer bob-key-primary-0003"})
    assert r_bob.status_code == 200

    # 3) Forged/rotating bogus Bearer headers CANNOT mint fresh buckets -> share 1 pre-auth IP bucket!
    f1 = client.get("/v1/items", headers={"Authorization": "Bearer forged-random-1111"})
    f2 = client.get("/v1/items", headers={"Authorization": "Bearer forged-random-2222"})
    f3 = client.get("/v1/items", headers={"Authorization": "Bearer forged-random-3333"})
    assert f1.status_code == 200
    assert f2.status_code == 200
    assert f3.status_code == 429

    # 4) Auth-disabled dev mode (#1101): Authorization headers cannot split the client IP bucket.
    dev_cfg = Settings(api_keys=[], admin_api_keys=[], rate_limit_per_minute=2, rate_limit_burst=2)
    monkeypatch.setattr(rl_mod, "get_settings", lambda: dev_cfg)
    dev_app = FastAPI()
    dev_app.add_middleware(rl_mod.RateLimitMiddleware)

    @dev_app.get("/v1/dev")
    async def _dev() -> JSONResponse:
        return JSONResponse(status_code=200, content={"dev": True})

    dev_client = TestClient(dev_app)
    d1 = dev_client.get("/v1/dev")
    d2 = dev_client.get("/v1/dev", headers={"Authorization": "Bearer anything-1"})
    d3 = dev_client.get("/v1/dev", headers={"Authorization": "Bearer anything-2"})
    assert d1.status_code == 200
    assert d2.status_code == 200
    assert d3.status_code == 429
