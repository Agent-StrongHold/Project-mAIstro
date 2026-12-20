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
    judge_promotion,
    prune_conflicts,
    ridge_refit,
)
from maistro.decisions.types import (
    DecisionFamily,
    FeedbackEvent,
    FeedbackKind,
    PreferenceHeadState,
)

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
    assert judge_promotion(good, good, sentinel=sentinel).promoted
    assert not judge_promotion(bad, good, sentinel=sentinel).promoted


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
    assert judge_promotion(at_margin, baseline).promoted
    assert not judge_promotion(past_margin, baseline).promoted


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


async def _store_with_incumbent(
    theta: list[float], rewards: list[float], *, features: tuple[float, ...]
) -> InMemoryPreferenceStore:
    """A store whose user already serves ``theta``, with one event per reward."""
    store = InMemoryPreferenceStore(feature_dim=len(features))
    incumbent = replace(await store.load_head("u"), theta=theta, version=3, promoted_revision=3)
    assert await store.save_head("u", incumbent, expected_version=0)
    for i, reward in enumerate(rewards):
        await store.append_feedback(
            replace(_event(reward=reward), option_id=f"m{i}", features=features)
        )
    return store


@pytest.mark.asyncio
async def test_nightly_refit_refuses_a_head_worse_than_the_incumbent() -> None:
    # The incumbent predicts both events exactly (reward 0.25 at feature 1.0). The
    # refit takes one small step from zero: calibrated, but far off the incumbent.
    store = await _store_with_incumbent([0.25], [0.25, 0.25], features=(1.0,))
    events = await store.list_feedback_since("u")
    _candidate, metrics = ridge_refit(events, await store.load_head("u"), feature_dim=1)
    assert metrics.holdout_loss == pytest.approx(0.0564, abs=1e-3)
    assert metrics.ece == pytest.approx(0.0061, abs=1e-3)
    assert metrics.ece <= PromotionSentinel().max_ece

    state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=1)

    assert not promoted
    assert state.promoted_revision == 3  # the refused candidate carries no promotion
    saved = await store.load_head("u")
    assert (saved.theta, saved.version, saved.promoted_revision) == ([0.25], 3, 3)


@pytest.mark.asyncio
async def test_nightly_refit_promotes_a_head_that_beats_the_incumbent() -> None:
    # The incumbent is badly miscalibrated; a fresh refit fits the same feedback far better.
    store = await _store_with_incumbent([-1.0], [0.25] * 10, features=(1.0,))

    state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=1)

    assert promoted
    assert state.theta[0] > 0.0
    saved = await store.load_head("u")
    assert (saved.version, saved.promoted_revision) == (4, 4)
    assert saved.theta == state.theta


@pytest.mark.asyncio
async def test_nightly_refit_scores_a_first_head_against_the_neutral_prior() -> None:
    # No stored head: the store hands back the neutral head (zero theta), which is
    # what the router serves this user today, so it is the incumbent. Six events at
    # reward 0.6 then two at 0.0, all at feature 2.0: the refit leans toward the early
    # reward and the neutral prior predicts the late events exactly, so the candidate
    # regresses against it by far more than the margin while its ECE stays under the cap.
    store = InMemoryPreferenceStore(feature_dim=1)
    for i, reward in enumerate([0.6] * 6 + [0.0] * 2):
        await store.append_feedback(
            replace(_event(reward=reward), option_id=f"m{i}", features=(2.0,))
        )
    events = await store.list_feedback_since("u")
    _candidate, metrics = ridge_refit(events, await store.load_head("u"), feature_dim=1)
    assert metrics.ece <= PromotionSentinel().max_ece
    assert metrics.holdout_loss > PromotionSentinel().max_holdout_regression

    state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=1)

    assert not promoted
    assert (await store.load_head("u")).version == 0
    assert state.version == 1


@pytest.mark.asyncio
async def test_nightly_refit_promotes_a_first_head_that_beats_the_neutral_prior() -> None:
    store = InMemoryPreferenceStore(feature_dim=1)
    for i in range(10):
        await store.append_feedback(
            replace(_event(reward=0.25), option_id=f"m{i}", features=(1.0,))
        )

    _state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=1)

    assert promoted
    assert (await store.load_head("u")).promoted_revision == 1


@pytest.mark.asyncio
async def test_a_supplied_baseline_replaces_the_incumbent_comparison() -> None:
    # Against its own incumbent this candidate is refused (see above); a caller who
    # supplies a looser baseline is judged against that baseline instead.
    store = await _store_with_incumbent([0.25], [0.25, 0.25], features=(1.0,))
    loose = RefitMetrics(train_loss=1.0, holdout_loss=1.0, ece=0.0)

    _state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=1, baseline=loose)

    assert promoted
    assert (await store.load_head("u")).promoted_revision == 4


def test_evaluating_a_head_uses_the_holdout_the_refit_uses() -> None:
    from maistro.decisions.linear_ts import LinearThompsonSamplingHead
    from maistro.decisions.refit import evaluate_head

    state = LinearThompsonSamplingHead(feature_dim=1).cold_start()
    events = [
        replace(_event(reward=0.1 * i), option_id=f"m{i}", features=(1.0 + i,)) for i in range(12)
    ]
    fitted, metrics = ridge_refit(events, state, feature_dim=1)

    scored = evaluate_head(events, fitted, feature_dim=1)

    assert scored.holdout_loss == pytest.approx(metrics.holdout_loss)
    # A head that already predicts every event has nothing left to lose.
    perfect = replace(state, theta=[0.1])
    flat = [replace(e, features=(1.0,), reward=0.1) for e in events]
    assert evaluate_head(flat, perfect, feature_dim=1) == RefitMetrics(
        train_loss=0.0, holdout_loss=0.0, ece=0.0
    )


def test_the_promotion_reason_names_the_comparison_made() -> None:
    incumbent = RefitMetrics(train_loss=0.0, holdout_loss=0.0, ece=0.0)
    worse = RefitMetrics(train_loss=0.06, holdout_loss=0.0564, ece=0.0061)
    refused = judge_promotion(worse, incumbent, against="incumbent head")
    assert not refused.promoted
    assert refused.reason == (
        "refused: candidate holdout loss 0.0564 exceeds incumbent head holdout loss 0.0000 "
        "by more than the 0.0500 allowed regression"
    )

    close = RefitMetrics(train_loss=0.0, holdout_loss=0.04, ece=0.0)
    accepted = judge_promotion(close, incumbent, against="neutral prior head")
    assert accepted.promoted
    assert accepted.reason == (
        "promoted: candidate holdout loss 0.0400 is within the 0.0500 allowed regression "
        "of neutral prior head holdout loss 0.0000"
    )

    miscalibrated = RefitMetrics(train_loss=0.0, holdout_loss=0.0, ece=0.2)
    assert judge_promotion(miscalibrated, incumbent).reason == (
        "refused: candidate ECE 0.2000 exceeds the 0.0800 cap"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("theta", "rewards", "expected"),
    [
        ([0.25], [0.25, 0.25], "incumbent head holdout loss 0.0000"),
        ([0.0], [0.0] * 10, "neutral prior head holdout loss 0.0000"),
    ],
)
async def test_nightly_refit_logs_which_head_it_was_compared_with(
    caplog: pytest.LogCaptureFixture, theta: list[float], rewards: list[float], expected: str
) -> None:
    store = await _store_with_incumbent(theta, rewards, features=(1.0,))
    with caplog.at_level("INFO", logger="maistro.decisions.nightly"):
        await run_nightly_refit_for_user(store, "u", feature_dim=1)
    assert [r.getMessage() for r in caplog.records if expected in r.getMessage()]


@pytest.mark.asyncio
async def test_nightly_refit_logs_a_supplied_baseline_as_such(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = await _store_with_feedback(reward=0.0)
    better = RefitMetrics(train_loss=0.0, holdout_loss=-1.0, ece=0.0)
    with caplog.at_level("INFO", logger="maistro.decisions.nightly"):
        await run_nightly_refit_for_user(store, "u", feature_dim=2, baseline=better)
    messages = [r.getMessage() for r in caplog.records]
    assert any("supplied baseline holdout loss -1.0000" in m for m in messages)


@pytest.mark.asyncio
async def test_the_incumbent_is_scored_on_the_feedback_left_after_conflict_pruning() -> None:
    # Three labels the incumbent predicts exactly, then a NOT_THIS withdrawing m0's. The
    # refit never sees the withdrawn label or the NOT_THIS; scoring the incumbent on them
    # would charge it 0.5625 for an event the candidate was not scored on, and the
    # candidate (holdout loss 0.0564, past the 0.05 margin) would be promoted over it.
    from maistro.decisions.refit import evaluate_head

    store = await _store_with_incumbent([0.25], [0.25] * 3, features=(1.0,))
    await store.append_feedback(
        replace(_event(kind=FeedbackKind.NOT_THIS), option_id="m0", features=(1.0,))
    )
    events = await store.list_feedback_since("u")
    incumbent = await store.load_head("u")

    scored = evaluate_head(events, incumbent, feature_dim=1)

    assert scored == evaluate_head(prune_conflicts(events), incumbent, feature_dim=1)
    assert scored.holdout_loss == 0.0
    _candidate, metrics = ridge_refit(events, incumbent, feature_dim=1)
    assert metrics.holdout_loss > PromotionSentinel().max_holdout_regression
    assert metrics.ece <= PromotionSentinel().max_ece

    _state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=1)

    assert not promoted
    saved = await store.load_head("u")
    assert (saved.theta, saved.version, saved.promoted_revision) == ([0.25], 3, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "labels",
    [
        [],
        [("m0", FeedbackKind.PIN)],
        # Three events, but the NOT_THIS withdraws m1's label: one is left after pruning.
        [("m0", FeedbackKind.PIN), ("m1", FeedbackKind.PIN), ("m1", FeedbackKind.NOT_THIS)],
    ],
    ids=["no-feedback", "one-label", "pruned-to-one-label"],
)
async def test_nightly_refit_keeps_the_incumbent_when_pruned_feedback_leaves_no_holdout(
    caplog: pytest.LogCaptureFixture, labels: list[tuple[str, FeedbackKind]]
) -> None:
    # With fewer than two pruned events the holdout is empty and both heads score 0.0
    # on it: no evidence that the refit (one small step from zero) beats an incumbent
    # that predicts the feedback exactly.
    store = await _store_with_incumbent([0.25], [], features=(1.0,))
    for option_id, kind in labels:
        await store.append_feedback(
            replace(_event(kind=kind, reward=0.25), option_id=option_id, features=(1.0,))
        )

    with caplog.at_level("INFO", logger="maistro.decisions.nightly"):
        _state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=1)

    assert not promoted
    saved = await store.load_head("u")
    assert (saved.theta, saved.version, saved.promoted_revision) == ([0.25], 3, 3)
    assert any(
        "refused: the holdout holds 0 events, too few to compare the candidate with the "
        "incumbent head" in r.getMessage()
        for r in caplog.records
    )


class _RacedStore(InMemoryPreferenceStore):
    """A store where another writer saves the user's head just before the refit does."""

    def __init__(self, *, feature_dim: int) -> None:
        super().__init__(feature_dim=feature_dim)
        self.newer: PreferenceHeadState | None = None

    async def save_head(
        self, user_id: str, state: PreferenceHeadState, *, expected_version: int
    ) -> bool:
        if self.newer is None:
            current = await self.load_head(user_id)
            self.newer = replace(current, theta=[0.5], version=current.version + 1)
            assert await super().save_head(user_id, self.newer, expected_version=current.version)
        return await super().save_head(user_id, state, expected_version=expected_version)


@pytest.mark.asyncio
async def test_a_refit_that_loses_the_save_race_is_not_reported_as_promoted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Feedback the neutral prior already predicts: the gate promotes the candidate,
    # but a rank-1 update lands first, so the conditional save is refused.
    store = _RacedStore(feature_dim=2)
    for i in range(10):
        await store.append_feedback(replace(_event(reward=0.0), option_id=f"m{i}"))

    with caplog.at_level("INFO", logger="maistro.decisions.nightly"):
        state, promoted = await run_nightly_refit_for_user(store, "u", feature_dim=2)

    assert not promoted
    assert state.promoted_revision == 0  # the dropped candidate carries no promotion
    saved = await store.load_head("u")
    assert store.newer is not None
    assert (saved.theta, saved.version) == (store.newer.theta, 1)
    messages = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("nightly refit user=u: promoted:") for m in messages)
    assert any("not promoted: the head moved past version 0" in m for m in messages)
