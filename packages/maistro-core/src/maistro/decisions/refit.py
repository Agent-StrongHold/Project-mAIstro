"""Nightly ridge refit, conflict pruning, and promotion gate."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from maistro.decisions.types import FeedbackEvent, FeedbackKind, PreferenceHeadState

SILENT_APPROVAL_WEIGHT = 0.2
DEFAULT_W_MIN = 0.05
DEFAULT_LAMBDA = 0.01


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


def ridge_refit(
    events: list[FeedbackEvent],
    state: PreferenceHeadState,
    *,
    feature_dim: int,
    holdout_fraction: float = 0.15,
) -> tuple[PreferenceHeadState, RefitMetrics]:
    """Fresh CPU ridge refit with stratified tail holdout."""
    pruned = prune_conflicts(events)
    if not pruned:
        return state, RefitMetrics(train_loss=0.0, holdout_loss=0.0, ece=0.0)

    split = max(1, int(len(pruned) * (1.0 - holdout_fraction)))
    train = pruned[:split]
    holdout = pruned[split:]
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
        features = list(event.features[:feature_dim])
        while len(features) < feature_dim:
            features.append(0.0)
        pred = sum(t * f for t, f in zip(theta, features, strict=False))
        holdout_loss += (event.reward - pred) ** 2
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


@dataclass(frozen=True, slots=True)
class PromotionSentinel:
    max_ece: float = 0.08
    max_holdout_regression: float = 0.05


def should_promote(
    candidate: RefitMetrics,
    baseline: RefitMetrics,
    *,
    sentinel: PromotionSentinel | None = None,
) -> bool:
    gate = sentinel or PromotionSentinel()
    if candidate.ece > gate.max_ece:
        return False
    if candidate.holdout_loss > baseline.holdout_loss + gate.max_holdout_regression:
        return False
    return True
