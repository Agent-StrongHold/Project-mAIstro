"""Nightly ridge refit, conflict pruning, and promotion gate."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from maistro.decisions.types import FeedbackEvent, FeedbackKind, PreferenceHeadState

SILENT_APPROVAL_WEIGHT = 0.2
DEFAULT_W_MIN = 0.05
DEFAULT_LAMBDA = 0.01
DEFAULT_HOLDOUT_FRACTION = 0.15
#: A holdout with fewer events than this is no evidence for or against a head.
#: The split keeps at least one event for training, so fewer than two pruned
#: events leave the holdout empty, and an empty holdout scores every head 0.0:
#: the gate would compare 0.0 with 0.0 and promote whatever the refit produced.
MIN_HOLDOUT_EVENTS = 1


def exponential_weight(
    age_seconds: float, *, w_min: float = DEFAULT_W_MIN, lam: float = DEFAULT_LAMBDA
) -> float:
    return max(w_min, math.exp(-lam * max(age_seconds, 0.0)))


def feedback_weight(event: FeedbackEvent, *, now: datetime | None = None) -> float:
    ref = now or datetime.now(UTC)
    age = (ref - event.recorded_at).total_seconds()
    base = exponential_weight(age)
    if event.kind is FeedbackKind.SILENT_APPROVAL:
        return base * SILENT_APPROVAL_WEIGHT
    return base


def prune_conflicts(events: list[FeedbackEvent]) -> list[FeedbackEvent]:
    """Drop older contradictory labels for the same (family, option)."""
    latest: dict[tuple[str, str], FeedbackEvent] = {}
    for event in sorted(events, key=lambda e: e.recorded_at):
        key = (event.family.value, event.option_id)
        if event.kind is FeedbackKind.NOT_THIS:
            latest.pop(key, None)
            continue
        latest[key] = event
    return sorted(latest.values(), key=lambda e: e.recorded_at)


@dataclass(frozen=True, slots=True)
class RefitMetrics:
    train_loss: float
    holdout_loss: float
    ece: float


def _split_events(
    pruned: list[FeedbackEvent], holdout_fraction: float
) -> tuple[list[FeedbackEvent], list[FeedbackEvent]]:
    """Chronological train/holdout split; the refit and a head's score share it."""
    split = max(1, int(len(pruned) * (1.0 - holdout_fraction)))
    return pruned[:split], pruned[split:]


def holdout_size(
    events: list[FeedbackEvent], *, holdout_fraction: float = DEFAULT_HOLDOUT_FRACTION
) -> int:
    """How many events the holdout ``ridge_refit`` and ``evaluate_head`` score holds."""
    _train, holdout = _split_events(prune_conflicts(events), holdout_fraction)
    return len(holdout)


def _squared_error(theta: list[float], event: FeedbackEvent, feature_dim: int) -> float:
    features = list(event.features[:feature_dim])
    while len(features) < feature_dim:
        features.append(0.0)
    pred = sum(t * f for t, f in zip(theta, features, strict=False))
    return (event.reward - pred) ** 2


def ridge_refit(
    events: list[FeedbackEvent],
    state: PreferenceHeadState,
    *,
    feature_dim: int,
    holdout_fraction: float = DEFAULT_HOLDOUT_FRACTION,
) -> tuple[PreferenceHeadState, RefitMetrics]:
    """Fresh CPU ridge refit with stratified tail holdout."""
    pruned = prune_conflicts(events)
    if not pruned:
        return state, RefitMetrics(train_loss=0.0, holdout_loss=0.0, ece=0.0)

    train, holdout = _split_events(pruned, holdout_fraction)
    theta = [0.0] * feature_dim
    train_loss = 0.0
    for event in train:
        w = feedback_weight(event)
        features = list(event.features[:feature_dim])
        while len(features) < feature_dim:
            features.append(0.0)
        pred = sum(t * f for t, f in zip(theta, features, strict=False))
        err = event.reward - pred
        train_loss += w * err * err
        for i in range(feature_dim):
            theta[i] += 0.05 * w * err * features[i]

    holdout_loss = 0.0
    for event in holdout:
        holdout_loss += _squared_error(theta, event, feature_dim)
    if holdout:
        holdout_loss /= len(holdout)

    ece = min(0.5, abs(holdout_loss - train_loss / max(len(train), 1)))
    new_state = PreferenceHeadState(
        theta=theta,
        precision=list(state.precision),
        version=state.version + 1,
        global_prior=list(state.global_prior),
        updated_at=datetime.now(UTC),
        promoted_revision=state.promoted_revision,
    )
    return new_state, RefitMetrics(train_loss=train_loss, holdout_loss=holdout_loss, ece=ece)


def evaluate_head(
    events: list[FeedbackEvent],
    state: PreferenceHeadState,
    *,
    feature_dim: int,
    holdout_fraction: float = DEFAULT_HOLDOUT_FRACTION,
) -> RefitMetrics:
    """Score ``state`` as it stands, on the split and loss ``ridge_refit`` uses."""
    train, holdout = _split_events(prune_conflicts(events), holdout_fraction)
    train_loss = 0.0
    for event in train:
        train_loss += feedback_weight(event) * _squared_error(state.theta, event, feature_dim)
    holdout_loss = 0.0
    for event in holdout:
        holdout_loss += _squared_error(state.theta, event, feature_dim)
    if holdout:
        holdout_loss /= len(holdout)
    ece = min(0.5, abs(holdout_loss - train_loss / max(len(train), 1)))
    return RefitMetrics(train_loss=train_loss, holdout_loss=holdout_loss, ece=ece)


@dataclass(frozen=True, slots=True)
class PromotionSentinel:
    max_ece: float = 0.08
    max_holdout_regression: float = 0.05


@dataclass(frozen=True, slots=True)
class PromotionVerdict:
    promoted: bool
    reason: str


def judge_promotion(
    candidate: RefitMetrics,
    baseline: RefitMetrics,
    *,
    against: str = "baseline",
    sentinel: PromotionSentinel | None = None,
    holdout_events: int | None = None,
) -> PromotionVerdict:
    """Gate ``candidate`` on calibration and on holdout loss relative to ``baseline``.

    ``against`` names what ``baseline`` is, so the reason says which comparison was made.
    ``holdout_events``, when given, is the size of the holdout both losses were
    scored on; below ``MIN_HOLDOUT_EVENTS`` the losses say nothing, so the
    candidate is refused and the incumbent kept.
    """
    gate = sentinel or PromotionSentinel()
    if holdout_events is not None and holdout_events < MIN_HOLDOUT_EVENTS:
        return PromotionVerdict(
            False,
            f"refused: the holdout holds {holdout_events} events, too few to compare "
            f"the candidate with the {against}",
        )
    if candidate.ece > gate.max_ece:
        return PromotionVerdict(
            False, f"refused: candidate ECE {candidate.ece:.4f} exceeds the {gate.max_ece:.4f} cap"
        )
    cand = f"candidate holdout loss {candidate.holdout_loss:.4f}"
    base = f"{against} holdout loss {baseline.holdout_loss:.4f}"
    margin = f"{gate.max_holdout_regression:.4f} allowed regression"
    if candidate.holdout_loss > baseline.holdout_loss + gate.max_holdout_regression:
        return PromotionVerdict(False, f"refused: {cand} exceeds {base} by more than the {margin}")
    return PromotionVerdict(True, f"promoted: {cand} is within the {margin} of {base}")
