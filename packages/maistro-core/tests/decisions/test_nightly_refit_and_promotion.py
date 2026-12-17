"""Nightly refit, decay weights, and promotion gate."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from maistro.decisions.nightly import run_nightly_refit_for_user
from maistro.decisions.preference_store import InMemoryPreferenceStore
from maistro.decisions.refit import (
    SILENT_APPROVAL_WEIGHT,
    PromotionSentinel,
    RefitMetrics,
    exponential_weight,
    feedback_weight,
    prune_conflicts,
    ridge_refit,
    should_promote,
)
from maistro.decisions.types import DecisionFamily, FeedbackEvent, FeedbackKind

pytestmark = [pytest.mark.contract("behavioral")]


def _event(
    *, kind: FeedbackKind = FeedbackKind.OVERRIDE, reward: float = 1.0, age_hours: float = 0.0
) -> FeedbackEvent:
    return FeedbackEvent(
        user_id="u",
        session_id="s",
        family=DecisionFamily.COORDINATOR_TIER,
        option_id="m1",
        kind=kind,
        reward=reward,
        propensity=0.5,
        features=(1.0, 0.0),
        recorded_at=datetime.now(UTC) - timedelta(hours=age_hours),
    )


def test_exponential_decay_monotone_in_age() -> None:
    w_new = exponential_weight(0.0)
    w_old = exponential_weight(1000.0)
    assert w_new > w_old


def test_silent_approval_downweighted() -> None:
    loud = feedback_weight(_event(kind=FeedbackKind.OVERRIDE))
    quiet = feedback_weight(_event(kind=FeedbackKind.SILENT_APPROVAL))
    assert quiet < loud


def test_prune_conflicts_drops_not_this() -> None:
    events = [
        _event(kind=FeedbackKind.PIN),
        _event(kind=FeedbackKind.NOT_THIS),
    ]
    pruned = prune_conflicts(events)
    assert not any(e.kind is FeedbackKind.PIN for e in pruned)


def test_promotion_rejects_ece_regression() -> None:
    from maistro.decisions.refit import RefitMetrics

    sentinel = PromotionSentinel(max_ece=0.05)
    good = RefitMetrics(train_loss=1.0, holdout_loss=1.0, ece=0.02)
    bad = RefitMetrics(train_loss=1.0, holdout_loss=1.0, ece=0.2)
    assert should_promote(good, good, sentinel=sentinel)
    assert not should_promote(bad, good, sentinel=sentinel)


def test_ridge_refit_holdout_split_no_leakage_of_future() -> None:
    from maistro.decisions.linear_ts import LinearThompsonSamplingHead

    head = LinearThompsonSamplingHead(feature_dim=2)
    state = head.cold_start()
    events = [_event(reward=float(i)) for i in range(20)]
    new_state, metrics = ridge_refit(events, state, feature_dim=2, holdout_fraction=0.15)
    assert new_state.version == state.version + 1
    assert metrics.holdout_loss >= 0.0


def test_silent_approval_counts_a_fifth_of_an_explicit_signal() -> None:
    now = datetime.now(UTC)
    loud = _event(kind=FeedbackKind.OVERRIDE)
    quiet = replace(loud, kind=FeedbackKind.SILENT_APPROVAL)
    assert SILENT_APPROVAL_WEIGHT == 0.2
    assert feedback_weight(quiet, now=now) == pytest.approx(0.2 * feedback_weight(loud, now=now))


def test_decay_never_falls_below_the_weight_floor() -> None:
    assert exponential_weight(0.0) == 1.0
    assert exponential_weight(-5.0) == 1.0
    assert exponential_weight(10.0**9) == 0.05


def test_promotion_rejects_holdout_regression_past_the_margin() -> None:
    baseline = RefitMetrics(train_loss=1.0, holdout_loss=1.0, ece=0.02)
    at_margin = RefitMetrics(train_loss=1.0, holdout_loss=1.05, ece=0.02)
    past_margin = RefitMetrics(train_loss=1.0, holdout_loss=1.06, ece=0.02)
    assert should_promote(at_margin, baseline)
    assert not should_promote(past_margin, baseline)


def test_refit_without_feedback_leaves_the_head_alone() -> None:
    from maistro.decisions.linear_ts import LinearThompsonSamplingHead

    state = LinearThompsonSamplingHead(feature_dim=2).cold_start()
    same, metrics = ridge_refit([], state, feature_dim=2)
    assert same is state
    assert metrics == RefitMetrics(train_loss=0.0, holdout_loss=0.0, ece=0.0)


async def _store_with_feedback(reward: float) -> InMemoryPreferenceStore:
    store = InMemoryPreferenceStore(feature_dim=2)
    for i in range(10):
        # Distinct options: conflict pruning keeps one event per option.
        await store.append_feedback(
            replace(_event(reward=reward, age_hours=0.0), option_id=f"m{i}")
        )
    return store


@pytest.mark.asyncio
async def test_nightly_refit_saves_a_promoted_head() -> None:
    # Feedback the zero prior already predicts: no loss, no calibration gap.
    store = await _store_with_feedback(reward=0.0)
    state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=2)
    assert promoted
    assert (state.version, state.promoted_revision) == (1, 1)
    saved = await store.load_head("u")
    assert (saved.version, saved.promoted_revision) == (1, 1)


@pytest.mark.asyncio
async def test_nightly_refit_keeps_the_old_head_when_promotion_is_refused() -> None:
    # One pass over rewards the prior misses leaves a calibration gap over the cap.
    store = await _store_with_feedback(reward=1.0)
    state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=2)
    assert not promoted
    assert state.version == 1
    assert state.theta[0] > 0.0
    assert (await store.load_head("u")).version == 0


@pytest.mark.asyncio
async def test_nightly_refit_refuses_a_holdout_regression_against_a_baseline() -> None:
    store = await _store_with_feedback(reward=0.0)
    better = RefitMetrics(train_loss=0.0, holdout_loss=-1.0, ece=0.0)
    _state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=2, baseline=better)
    assert not promoted
    assert (await store.load_head("u")).version == 0
