"""Full-history ridge refit and promotion gate (ADR-121626-ebe5, ADR-122826-b70a)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from maistro.decisions.ridge import Example, fit_ridge, weighted_loss
from maistro.decisions.types import FeedbackEvent, FeedbackKind, PreferenceHeadState

SILENT_APPROVAL_WEIGHT = 0.2
DEFAULT_W_MIN = 0.05
#: Decay rate per day.
DEFAULT_LAMBDA = 0.01
DEFAULT_HOLDOUT_FRACTION = 0.15
#: A holdout with fewer events than this is no evidence for or against a head.
#: The split keeps at least one event for training, so fewer than two
#: events leave the holdout empty, and an empty holdout scores every head 0.0:
#: the gate would compare 0.0 with 0.0 and promote whatever the refit produced.
MIN_HOLDOUT_EVENTS = 1


def exponential_weight(
    age_seconds: float, *, w_min: float = DEFAULT_W_MIN, lam: float = DEFAULT_LAMBDA
) -> float:
    """Age weight for an event; ``lam`` is the decay rate per day."""
    return max(w_min, math.exp(-lam * max(age_seconds, 0.0) / 86_400.0))


def feedback_weight(event: FeedbackEvent, *, now: datetime | None = None) -> float:
    ref = now or datetime.now(UTC)
    age = (ref - event.recorded_at).total_seconds()
    base = exponential_weight(age)
    if event.kind is FeedbackKind.SILENT_APPROVAL:
        return base * SILENT_APPROVAL_WEIGHT
    return base


def training_history(events: list[FeedbackEvent]) -> list[FeedbackEvent]:
    """Every event in time order. Repeated and negative events all count."""
    return sorted(events, key=lambda e: e.recorded_at)


@dataclass(frozen=True, slots=True)
class RefitMetrics:
    train_loss: float
    holdout_loss: float
    ece: float


def _split_events(
    history: list[FeedbackEvent], holdout_fraction: float
) -> tuple[list[FeedbackEvent], list[FeedbackEvent]]:
    """Chronological train/holdout split; the refit and a head's score share it."""
    split = max(1, int(len(history) * (1.0 - holdout_fraction)))
    return history[:split], history[split:]


def holdout_size(
    events: list[FeedbackEvent], *, holdout_fraction: float = DEFAULT_HOLDOUT_FRACTION
) -> int:
    """How many events the holdout ``ridge_refit`` and ``evaluate_head`` score holds."""
    _train, holdout = _split_events(events, holdout_fraction)
    return len(holdout)


def _reward(event: FeedbackEvent) -> float:
    # A rejection is never evidence in favour, whatever reward an old row holds.
    return -abs(event.reward) if event.kind is FeedbackKind.NOT_THIS else event.reward


def _examples(events: list[FeedbackEvent], feature_dim: int, now: datetime) -> list[Example]:
    return [
        Example(tuple(e.features[:feature_dim]), _reward(e), feedback_weight(e, now=now))
        for e in events
    ]


def score_split(theta: list[float], train: list[Example], holdout: list[Example]) -> RefitMetrics:
    """Losses on both halves and the gap between them."""
    train_loss = weighted_loss(theta, train)
    holdout_loss = weighted_loss(theta, holdout)
    return RefitMetrics(
        train_loss=train_loss,
        holdout_loss=holdout_loss,
        ece=min(0.5, abs(holdout_loss - train_loss)),
    )


def ridge_refit(
    events: list[FeedbackEvent],
    state: PreferenceHeadState,
    *,
    feature_dim: int,
    holdout_fraction: float = DEFAULT_HOLDOUT_FRACTION,
) -> tuple[PreferenceHeadState, RefitMetrics]:
    """Fresh weighted ridge solve over the full history with a tail holdout."""
    if not events:
        return state, RefitMetrics(train_loss=0.0, holdout_loss=0.0, ece=0.0)
    now = datetime.now(UTC)
    train, holdout = (
        _examples(part, feature_dim, now)
        for part in _split_events(training_history(events), holdout_fraction)
    )
    theta, _precision = fit_ridge(train, dim=feature_dim)
    new_state = PreferenceHeadState(
        theta=theta,
        precision=list(state.precision),
        version=state.version + 1,
        global_prior=list(state.global_prior),
        updated_at=now,
        promoted_revision=state.promoted_revision,
    )
    return new_state, score_split(theta, train, holdout)


def evaluate_head(
    events: list[FeedbackEvent],
    state: PreferenceHeadState,
    *,
    feature_dim: int,
    holdout_fraction: float = DEFAULT_HOLDOUT_FRACTION,
) -> RefitMetrics:
    """Score ``state`` as it stands, on the split and loss ``ridge_refit`` uses."""
    now = datetime.now(UTC)
    train, holdout = (
        _examples(part, feature_dim, now)
        for part in _split_events(training_history(events), holdout_fraction)
    )
    return score_split(list(state.theta[:feature_dim]), train, holdout)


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
