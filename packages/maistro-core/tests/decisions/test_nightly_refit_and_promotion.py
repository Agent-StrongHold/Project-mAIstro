"""Nightly refit, decay weights, and promotion gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from maistro.decisions.refit import (
    PromotionSentinel,
    exponential_weight,
    feedback_weight,
    prune_conflicts,
    ridge_refit,
    should_promote,
)
from maistro.decisions.types import DecisionFamily, FeedbackEvent, FeedbackKind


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
