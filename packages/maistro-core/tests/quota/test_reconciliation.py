"""Tests for adaptive reconciliation: policy interval shaping + delta comparison."""

from __future__ import annotations

import inspect
import logging
import time
from dataclasses import FrozenInstanceError

import pytest

from maistro.observability.metrics import registry as metrics_registry
from maistro.quota.rate_profile import LimitUnit
from maistro.quota.reconciliation import (
    AdaptiveReconciliationPolicy,
    ProviderQuotaSnapshot,
    QuotaVerifier,
    ReconciliationOutcome,
    ReconciliationState,
    _compare_and_update,
    maybe_reconcile,
    reconcile_ambient,
)
from maistro.quota.usage_log import InMemoryUsageLog


class _UnavailableVerifier:
    async def verify(self, scope_key: str) -> ProviderQuotaSnapshot:
        raise OSError(f"{scope_key} verifier is down")


class _FakeVerifier:
    def __init__(self, remaining_sequence: list[float]) -> None:
        self._sequence = remaining_sequence
        self._calls = 0

    async def verify(self, scope_key: str) -> ProviderQuotaSnapshot:
        remaining = self._sequence[self._calls]
        self._calls += 1
        return ProviderQuotaSnapshot(
            scope_key=scope_key, unit=LimitUnit.CREDITS_USD, remaining=remaining, checked_at=0.0
        )

    @property
    def calls(self) -> int:
        return self._calls


# --- AdaptiveReconciliationPolicy ------------------------------------------


def test_policy_rejects_decrease_not_steeper_than_increase() -> None:
    with pytest.raises(ValueError, match="decrease_factor must shrink"):
        AdaptiveReconciliationPolicy(increase_factor=1.25, decrease_factor=0.9)


def test_policy_rejects_increase_factor_at_or_below_one() -> None:
    with pytest.raises(ValueError, match="increase_factor"):
        AdaptiveReconciliationPolicy(increase_factor=1.0)


def test_policy_rejects_decrease_factor_out_of_range() -> None:
    with pytest.raises(ValueError, match="decrease_factor"):
        AdaptiveReconciliationPolicy(decrease_factor=1.0)


def test_policy_rejects_bad_interval_bounds() -> None:
    with pytest.raises(ValueError, match="max_interval_s"):
        AdaptiveReconciliationPolicy(min_interval_s=100.0, max_interval_s=50.0)


def test_policy_starts_at_minimum() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0)
    assert policy.current_interval_s == 30.0


def test_match_grows_interval_multiplicatively() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0, increase_factor=1.25)
    policy.record_match()
    assert policy.current_interval_s == pytest.approx(37.5)


def test_match_never_exceeds_max() -> None:
    policy = AdaptiveReconciliationPolicy(
        min_interval_s=100.0, max_interval_s=120.0, increase_factor=2.0
    )
    policy.record_match()
    assert policy.current_interval_s == 120.0


def test_mismatch_shrinks_by_more_than_match_grew_it() -> None:
    # A low floor and several matches first, so the eventual shrink lands well
    # above min_interval_s -- otherwise the floor clamp masks the multiplicative
    # relationship this test exists to check.
    policy = AdaptiveReconciliationPolicy(
        min_interval_s=1.0, increase_factor=1.25, decrease_factor=0.4
    )
    for _ in range(6):
        policy.record_match()
    before_last_match = policy.current_interval_s / policy.increase_factor
    policy.record_mismatch()
    # The mismatch drops it below where it was even *before* the last match --
    # a match-then-mismatch pair nets a loss of trust, not a wash.
    assert policy.current_interval_s < before_last_match


def test_mismatch_never_drops_below_min() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0, decrease_factor=0.1)
    policy.record_mismatch()
    assert policy.current_interval_s == 30.0


def test_due_respects_current_interval() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=60.0)
    assert policy.due(59.9) is False
    assert policy.due(60.0) is True


# --- maybe_reconcile ---------------------------------------------------------


def _counter_total(name: str) -> float:
    """Sum one registry counter's samples (all label sets)."""

    return sum(sample["value"] for sample in metrics_registry.counter(name, "").collect())


async def test_verifier_outage_is_unavailable_evidence_not_an_exception() -> None:
    state = ReconciliationState(policy=AdaptiveReconciliationPolicy(min_interval_s=1.0))

    outcome = await maybe_reconcile(
        state, "s-outage", InMemoryUsageLog(), _UnavailableVerifier(), now=10.0
    )

    assert outcome is not None
    assert outcome.matched is None
    assert outcome.available is False
    assert outcome.snapshot is None
    assert outcome.error is not None
    assert state.last_explicit_check_at == 10.0


async def test_verifier_outage_surfaces_error_evidence_metric(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An outage must be observable evidence, not a swallowed exception.

    #718: the error counter and the warning log are what make the outage
    reachable by an operator even when the background caller discards the
    returned outcome.
    """

    state = ReconciliationState(policy=AdaptiveReconciliationPolicy(min_interval_s=1.0))
    before = _counter_total("quota_reconciliation_errors_total")

    with caplog.at_level(logging.WARNING, logger="maistro.quota.reconciliation"):
        outcome = await maybe_reconcile(
            state, "s-outage", InMemoryUsageLog(), _UnavailableVerifier(), now=10.0
        )

    assert outcome is not None and outcome.error is not None
    assert _counter_total("quota_reconciliation_errors_total") == before + 1
    assert any("quota verification unavailable" in record.getMessage() for record in caplog.records)


async def test_not_due_yet_returns_none_without_calling_verifier() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=60.0)
    state = ReconciliationState(policy=policy, last_explicit_check_at=1000.0)
    verifier = _FakeVerifier([100.0])
    log = InMemoryUsageLog()

    outcome = await maybe_reconcile(state, "s1", log, verifier, now=1010.0)

    assert outcome is None
    assert verifier.calls == 0


async def test_first_check_establishes_baseline_without_touching_policy() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0)
    state = ReconciliationState(policy=policy)  # last_checked_at=0.0, last_remaining=None
    verifier = _FakeVerifier([100.0])
    log = InMemoryUsageLog()

    outcome = await maybe_reconcile(state, "s1", log, verifier, now=1000.0)

    assert outcome is not None
    assert outcome.matched is None
    assert state.last_remaining == 100.0
    assert policy.current_interval_s == 30.0  # untouched


async def test_matching_delta_records_match_and_grows_interval() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0, increase_factor=1.25)
    state = ReconciliationState(policy=policy, last_checked_at=0.0, last_remaining=100.0)
    log = InMemoryUsageLog()
    # Local log observed $2 of usage between t=0 and t=30 -> matches provider's $2 drop.
    log.record("s1", cost_usd=2.0, now=15.0)
    verifier = _FakeVerifier([98.0])

    outcome = await maybe_reconcile(state, "s1", log, verifier, now=30.0)

    assert outcome is not None
    assert outcome.matched is True
    assert outcome.provider_delta == pytest.approx(2.0)
    assert outcome.local_delta == pytest.approx(2.0)
    assert policy.current_interval_s == pytest.approx(37.5)
    assert state.last_remaining == 98.0


async def test_mismatching_delta_records_mismatch_and_shrinks_interval(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Low floor + several matches first so the shrink is observable rather
    # than masked by the min_interval_s clamp.
    policy = AdaptiveReconciliationPolicy(min_interval_s=1.0, decrease_factor=0.4)
    for _ in range(6):
        policy.record_match()
    grown = policy.current_interval_s
    state = ReconciliationState(policy=policy, last_checked_at=0.0, last_remaining=100.0)
    log = InMemoryUsageLog()
    # Local log only saw $0.50 of usage, but the provider's balance dropped $10 —
    # something (another key, a manual playground call) spent outside our tracking.
    log.record("s1", cost_usd=0.5, now=15.0)
    verifier = _FakeVerifier([90.0])

    mismatch_metric_before = _counter_total("quota_reconciliation_mismatches_total")
    with caplog.at_level(logging.WARNING, logger="maistro.quota.reconciliation"):
        outcome = await maybe_reconcile(state, "s1", log, verifier, now=grown)

    assert outcome is not None
    assert outcome.matched is False
    assert policy.current_interval_s == pytest.approx(grown * 0.4)
    # The drift itself must reach an operator: the mismatch is metriced and
    # logged where it is computed, so discarding the returned outcome cannot
    # silence it (#718).
    assert _counter_total("quota_reconciliation_mismatches_total") == mismatch_metric_before + 1
    assert any("quota reconciliation mismatch" in record.getMessage() for record in caplog.records)


async def test_credit_top_up_does_not_crash_zero_provider_delta() -> None:
    """A negative provider_delta (balance went UP between checks, e.g. a top-up)
    must not divide-by-zero or blow up the tolerance comparison."""
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0)
    state = ReconciliationState(policy=policy, last_checked_at=0.0, last_remaining=10.0)
    log = InMemoryUsageLog()
    verifier = _FakeVerifier([50.0])  # remaining went UP (topped off)

    outcome = await maybe_reconcile(state, "s1", log, verifier, now=30.0)

    assert outcome is not None
    assert outcome.provider_delta == pytest.approx(-40.0)
    assert outcome.matched is False  # local_delta=0 vs provider_delta=-40, well outside tolerance


# --- reconcile_ambient -------------------------------------------------------


def _snapshot(remaining: float, unit: LimitUnit = LimitUnit.REQUESTS) -> ProviderQuotaSnapshot:
    return ProviderQuotaSnapshot(scope_key="s1", unit=unit, remaining=remaining, checked_at=0.0)


def test_ambient_first_check_establishes_baseline_without_touching_policy() -> None:
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0)
    state = ReconciliationState(policy=policy)

    outcome = reconcile_ambient(state, "s1", InMemoryUsageLog(), _snapshot(100.0), now=1000.0)

    assert outcome.matched is None
    assert state.last_remaining == 100.0
    assert policy.current_interval_s == 30.0  # untouched, same as maybe_reconcile's first check


def test_ambient_never_touches_policy_interval_even_on_mismatch() -> None:
    """Unlike maybe_reconcile, ambient reconciliation doesn't pace anything --
    there's no explicit network call to throttle, so a mismatch shouldn't
    shrink an interval nobody is using for this signal."""
    policy = AdaptiveReconciliationPolicy(min_interval_s=30.0)
    state = ReconciliationState(policy=policy, last_checked_at=0.0, last_remaining=100.0)
    log = InMemoryUsageLog()
    # Local log saw nothing, but the ambient signal says usage dropped a lot --
    # a real mismatch, yet the policy interval must stay exactly where it was.
    before = policy.current_interval_s

    outcome = reconcile_ambient(state, "s1", log, _snapshot(10.0), now=30.0)

    assert outcome.matched is False
    assert policy.current_interval_s == before


def test_ambient_runs_unconditionally_regardless_of_elapsed_time() -> None:
    """No `due()` gate at all -- called back-to-back, both calls reconcile."""
    # would block maybe_reconcile since seconds_since_last_check (1s) < min_interval_s
    policy = AdaptiveReconciliationPolicy(min_interval_s=3600.0, max_interval_s=7200.0)
    state = ReconciliationState(policy=policy, last_checked_at=0.0, last_remaining=100.0)
    log = InMemoryUsageLog()

    first = reconcile_ambient(state, "s1", log, _snapshot(99.0), now=1.0)
    second = reconcile_ambient(state, "s1", log, _snapshot(98.0), now=2.0)

    assert first.matched is not None
    assert second.matched is not None
    assert state.last_remaining == 98.0


def test_ambient_matching_delta_reports_matched_true() -> None:
    state = ReconciliationState(
        policy=AdaptiveReconciliationPolicy(), last_checked_at=0.0, last_remaining=1000.0
    )
    log = InMemoryUsageLog()
    log.record("s1", now=15.0)  # 1 request recorded locally
    # Provider's remaining requests dropped by 1 too -- matches.
    outcome = reconcile_ambient(state, "s1", log, _snapshot(999.0), now=30.0)
    assert outcome.matched is True


async def test_steady_ambient_traffic_does_not_indefinitely_suppress_explicit_checks() -> None:
    """Regression: on a shared ReconciliationState, reconcile_ambient used to
    bump the same `last_checked_at` field maybe_reconcile's due() gate read,
    so frequent ambient calls (real LLM traffic) kept resetting that clock
    and could suppress explicit verification indefinitely even though the
    adaptive interval itself never grew."""
    policy = AdaptiveReconciliationPolicy(min_interval_s=60.0)
    state = ReconciliationState(policy=policy, last_remaining=1000.0)
    verifier = _FakeVerifier([900.0])
    log = InMemoryUsageLog()

    # Steady ambient traffic every 10s, well inside the 60s explicit interval,
    # for longer than that interval in total elapsed time.
    for t in (10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0):
        reconcile_ambient(state, "s1", log, _snapshot(950.0), now=t)

    # 70s have elapsed since the state was created (last_explicit_check_at
    # starts at 0.0) -- comfortably past the 60s interval, so the explicit
    # check must fire despite the constant ambient traffic in between.
    outcome = await maybe_reconcile(state, "s1", log, verifier, now=70.0)
    assert outcome is not None
    assert verifier.calls == 1


def test_policy_defaults_validation_bounds_frozen_and_protocol() -> None:
    # QuotaVerifier is @runtime_checkable
    assert isinstance(_FakeVerifier([]), QuotaVerifier)

    # Exact defaults & hidden _current_interval_s repr
    default_policy = AdaptiveReconciliationPolicy()
    assert default_policy.min_interval_s == 30.0
    assert default_policy.max_interval_s == 3600.0
    assert default_policy.increase_factor == 1.25
    assert default_policy.decrease_factor == 0.4
    assert "_current_interval_s" not in repr(default_policy)

    # ReconciliationState defaults
    st = ReconciliationState(policy=default_policy)
    assert st.last_checked_at == 0.0
    assert st.last_explicit_check_at == 0.0

    # Frozen dataclasses & ReconciliationOutcome.available truth table
    snap = _snapshot(10.0)
    with pytest.raises(FrozenInstanceError):
        snap.remaining = 20.0  # type: ignore[misc]
    out_ok = ReconciliationOutcome(matched=True, local_delta=0.0, provider_delta=0.0, snapshot=snap)
    with pytest.raises(FrozenInstanceError):
        out_ok.matched = False  # type: ignore[misc]
    assert out_ok.available is True
    assert (
        ReconciliationOutcome(
            matched=None, local_delta=0.0, provider_delta=0.0, snapshot=snap, error="boom"
        ).available
        is False
    )
    assert (
        ReconciliationOutcome(
            matched=None, local_delta=0.0, provider_delta=0.0, snapshot=None, error=None
        ).available
        is False
    )
    assert (
        ReconciliationOutcome(
            matched=None, local_delta=0.0, provider_delta=0.0, snapshot=None, error="boom"
        ).available
        is False
    )

    # Exact validation boundaries
    for bad_min in (0.0, -0.5):
        with pytest.raises(ValueError, match="min_interval_s"):
            AdaptiveReconciliationPolicy(min_interval_s=bad_min)
    with pytest.raises(ValueError, match="max_interval_s"):
        AdaptiveReconciliationPolicy(min_interval_s=30.0, max_interval_s=30.0)
    with pytest.raises(ValueError, match="increase_factor"):
        AdaptiveReconciliationPolicy(increase_factor=0.5)
    for bad_dec in (0.0, -0.5, 1.0, 1.5):
        with pytest.raises(ValueError, match=r"in \(0, 1\)"):
            AdaptiveReconciliationPolicy(decrease_factor=bad_dec)
    # Exact boundary decrease_factor == 1 / increase_factor + formatted inverse in message
    with pytest.raises(ValueError, match=r"\(0\.5000\)"):
        AdaptiveReconciliationPolicy(increase_factor=2.0, decrease_factor=0.5)

    # Keyword-only signatures
    assert (
        inspect.signature(maybe_reconcile).parameters["tolerance"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(reconcile_ambient).parameters["tolerance"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(_compare_and_update).parameters["tolerance"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )


async def test_exact_tolerance_abs_floor_logging_and_ambient_default_clock(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Outage outcome exact zero deltas and exc_info=True
    outage_state = ReconciliationState(policy=AdaptiveReconciliationPolicy(min_interval_s=1.0))
    with caplog.at_level(logging.WARNING, logger="maistro.quota.reconciliation"):
        outage = await maybe_reconcile(
            outage_state, "s-out", InMemoryUsageLog(), _UnavailableVerifier(), now=10.0
        )
    assert outage is not None
    assert outage.local_delta == 0.0
    assert outage.provider_delta == 0.0
    assert any(
        isinstance(r.exc_info, tuple) and r.exc_info[0] is OSError
        for r in caplog.records
        if "unavailable" in r.getMessage()
    )

    # Baseline outcome exact zero deltas
    base_state = ReconciliationState(policy=AdaptiveReconciliationPolicy(min_interval_s=1.0))
    base_out = reconcile_ambient(base_state, "s-base", InMemoryUsageLog(), _snapshot(50.0), now=5.0)
    assert base_out.local_delta == 0.0
    assert base_out.provider_delta == 0.0

    # Ambient default now=None uses time.time()
    monkeypatch.setattr(time, "time", lambda: 777.0)
    clock_state = ReconciliationState(policy=AdaptiveReconciliationPolicy())
    reconcile_ambient(clock_state, "s-clk", InMemoryUsageLog(), _snapshot(10.0))
    assert clock_state.last_checked_at == 777.0

    # Default abs_floor=1.0 exact boundary on maybe_reconcile: tolerance=0.05 * 1.0 = 0.05
    log_a = InMemoryUsageLog()
    log_a.record("s-af", cost_usd=0.05, now=15.0)
    st_a = ReconciliationState(
        policy=AdaptiveReconciliationPolicy(min_interval_s=1.0),
        last_checked_at=0.0,
        last_remaining=100.0,
    )
    out_exact = await maybe_reconcile(st_a, "s-af", log_a, _FakeVerifier([100.0]), now=30.0)
    assert out_exact is not None and out_exact.matched is True

    log_b = InMemoryUsageLog()
    log_b.record("s-af2", cost_usd=0.06, now=15.0)
    st_b = ReconciliationState(
        policy=AdaptiveReconciliationPolicy(min_interval_s=1.0),
        last_checked_at=0.0,
        last_remaining=100.0,
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="maistro.quota.reconciliation"):
        out_over = await maybe_reconcile(st_b, "s-af2", log_b, _FakeVerifier([100.0]), now=30.0)
    assert out_over is not None and out_over.matched is False
    assert any("invocation_usage_is_authoritative=True" in r.getMessage() for r in caplog.records)

    # Default abs_floor=1.0 exact boundary on reconcile_ambient + scale > 1 multiplication check
    log_c = InMemoryUsageLog()
    log_c.record("s-amb", cost_usd=0.05, now=10.0)
    st_c = ReconciliationState(
        policy=AdaptiveReconciliationPolicy(), last_checked_at=0.0, last_remaining=100.0
    )
    assert (
        reconcile_ambient(
            st_c, "s-amb", log_c, _snapshot(100.0, unit=LimitUnit.CREDITS_USD), now=20.0
        ).matched
        is True
    )
    log_d = InMemoryUsageLog()
    log_d.record("s-amb2", cost_usd=0.06, now=10.0)
    st_d = ReconciliationState(
        policy=AdaptiveReconciliationPolicy(), last_checked_at=0.0, last_remaining=100.0
    )
    assert (
        reconcile_ambient(
            st_d, "s-amb2", log_d, _snapshot(100.0, unit=LimitUnit.CREDITS_USD), now=20.0
        ).matched
        is False
    )

    # Scale = 10.0: tolerance * scale = 0.5 (kills * -> /, //, %, **)
    log_e = InMemoryUsageLog()
    log_e.record("s-sc", cost_usd=10.5, now=10.0)
    st_e = ReconciliationState(
        policy=AdaptiveReconciliationPolicy(), last_checked_at=0.0, last_remaining=100.0
    )
    assert (
        reconcile_ambient(
            st_e, "s-sc", log_e, _snapshot(90.0, unit=LimitUnit.CREDITS_USD), now=20.0
        ).matched
        is True
    )
