"""General decision records, user responses and training sets (ADR-122826-b70a)."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from functools import lru_cache

from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM
from maistro.decisions.refit import DEFAULT_LAMBDA, DEFAULT_W_MIN, SILENT_APPROVAL_WEIGHT
from maistro.decisions.ridge import Example
from maistro.decisions.routing import candidate_features

_FAMILY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


class ResponseKind(StrEnum):
    """Built-in ways a user responds to a decision."""

    ACCEPT = "accept"
    LOCK = "lock"
    REPLACE = "replace"
    DISMISS = "reject"
    REGENERATE = "regenerate"


#: Sign each built-in response gives the option the agent chose.
RESPONSE_SIGNS: Mapping[str, float] = {
    ResponseKind.ACCEPT: 1.0,
    ResponseKind.LOCK: 1.0,
    ResponseKind.REPLACE: -1.0,
    ResponseKind.DISMISS: -1.0,
    ResponseKind.REGENERATE: -1.0,
}
SILENCE = "silence"


class DecisionNotFound(LookupError):
    """No such decision belongs to this owner."""


class DecisionRejected(ValueError):
    """The request cannot be recorded as given."""


@dataclass(frozen=True)
class FamilyPolicy:
    """How one decision family scores and learns."""

    family: str
    settle_after: timedelta = timedelta(hours=24)
    silence_weight: float = SILENT_APPROVAL_WEIGHT
    decay_per_day: float = DEFAULT_LAMBDA
    weight_floor: float = DEFAULT_W_MIN
    timeout_s: float = 2.0
    history_limit: int | None = None
    custom_responses: Mapping[str, tuple[float, float]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _FAMILY.match(self.family):
            raise ValueError(f"decision family {self.family!r} must be a dotted namespace")
        if not 0.0 < self.silence_weight < 1.0:
            raise ValueError("silence_weight must be above 0 and below an explicit response")
        if set(self.custom_responses) & {*RESPONSE_SIGNS, SILENCE}:
            raise ValueError("custom responses cannot redefine built-in responses")
        if any(s not in (1.0, -1.0) or w <= 0.0 for s, w in self.custom_responses.values()):
            raise ValueError("custom responses need a sign of 1 or -1 and a positive weight")
        self._check_history()

    def _check_history(self) -> None:
        if self.decay_per_day < 0.0 or not 0.0 < self.weight_floor <= 1.0:
            raise ValueError("decay must be non-negative and the weight floor in (0, 1]")
        if self.history_limit is not None and self.history_limit < 2:
            raise ValueError("history_limit must allow at least two examples")

    def response(self, kind: str) -> tuple[float, float]:
        """Sign and weight of an explicit response kind."""
        if kind in RESPONSE_SIGNS:
            return RESPONSE_SIGNS[kind], 1.0
        if kind in self.custom_responses:
            return self.custom_responses[kind]
        raise DecisionRejected(f"{self.family} has no response kind {kind!r}")


@dataclass(frozen=True)
class DecisionOption:
    """One thing the agent may choose. ``tags`` let preferences generalize."""

    option_id: str
    description: str = ""
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class DecisionRequest:
    """What a base scorer is asked to rank."""

    family: str
    text: str
    options: tuple[DecisionOption, ...]


@dataclass(frozen=True)
class ScoredChoice:
    """An option considered, with its scores before and after preferences."""

    option_id: str
    tags: tuple[str, ...]
    base: float
    score: float


@dataclass(frozen=True)
class DecisionRecord:
    """A durable record of one choice made for an owner."""

    decision_id: str
    owner_id: str
    family: str
    options: tuple[ScoredChoice, ...]
    chosen_id: str
    propensity: float
    decided_at: datetime
    context_ref: str = ""
    workspace_id: str = ""
    project_id: str = ""
    reasons: tuple[str, ...] = ()
    shown_at: datetime | None = None
    #: False when the user was offered a menu, so silence approves nothing.
    decisive: bool = True


@dataclass(frozen=True)
class ResponseRecord:
    """One explicit user response to a decision."""

    decision_id: str
    family: str
    action_id: str
    kind: str
    responded_at: datetime
    reward: float
    weight: float
    replacement: tuple[str, tuple[str, ...]] | None = None


@dataclass(frozen=True)
class FamilyHead:
    """Learned preferences of one owner for one family."""

    theta: tuple[float, ...]
    fitted_at: datetime
    examples: int
    history_limit: int | None = None


@lru_cache(maxsize=4096)
def _code(key: str) -> tuple[float, ...]:
    return tuple(candidate_features(key, feature_dim=PREFERENCE_FEATURE_DIM))


def encode(option_id: str, tags: Sequence[str] = ()) -> tuple[float, ...]:
    """Unit-length features combining an option's identity and its tags."""
    codes = [_code(f"option:{option_id}"), *(_code(f"tag:{t}") for t in tags)]
    total = [math.fsum(column) for column in zip(*codes, strict=True)]
    norm = math.sqrt(sum(v * v for v in total)) or 1.0
    return tuple(v / norm for v in total)


def event_key(owner_id: str, *parts: str) -> str:
    """Deterministic storage key, so a retried write lands once."""
    joined = "".join(f"{len(p)}:{p}" for p in (owner_id, *parts))
    return "l" + hashlib.sha256(joined.encode()).hexdigest()[:48]


@dataclass(frozen=True)
class Signal:
    """One labelled example derived from the history."""

    option_id: str
    kind: str
    at: datetime
    example: Example


def _aged(policy: FamilyPolicy, at: datetime, now: datetime, weight: float) -> float:
    days = max((now - at).total_seconds(), 0.0) / 86_400.0
    return weight * max(policy.weight_floor, math.exp(-policy.decay_per_day * days))


def _silence(
    policy: FamilyPolicy, decision: DecisionRecord, answers: Sequence[ResponseRecord]
) -> datetime | None:
    if decision.shown_at is None or not decision.decisive:
        return None
    settled = decision.shown_at + policy.settle_after
    return None if any(a.responded_at <= settled for a in answers) else settled


type _Raw = tuple[str, tuple[str, ...], str, datetime, float, float]


def _raw_signals(
    policy: FamilyPolicy,
    decision: DecisionRecord,
    answers: Sequence[ResponseRecord],
    now: datetime,
) -> list[_Raw]:
    chosen = decision.chosen_id
    tags = next(o.tags for o in decision.options if o.option_id == chosen)
    raw: list[_Raw] = []
    settled = _silence(policy, decision, answers)
    if settled is not None and settled <= now:
        raw.append((chosen, tags, SILENCE, settled, 1.0, policy.silence_weight))
    for a in answers:
        raw.append((chosen, tags, a.kind, a.responded_at, a.reward, a.weight))
        if a.replacement is not None:
            raw.append((*a.replacement, a.kind, a.responded_at, 1.0, a.weight))
    return raw


def training_signals(
    policy: FamilyPolicy,
    decisions: Sequence[DecisionRecord],
    responses: Sequence[ResponseRecord],
    *,
    now: datetime,
) -> list[Signal]:
    """Every example in one owner's history for a family, oldest first.

    Silence is derived here: a shown decision with no explicit response inside
    the settling window contributes one weak positive example.
    """
    by_decision: dict[str, list[ResponseRecord]] = {}
    for response in responses:
        by_decision.setdefault(response.decision_id, []).append(response)
    raw = [
        item
        for d in decisions
        for item in _raw_signals(policy, d, by_decision.get(d.decision_id, []), now)
    ]
    raw.sort(key=lambda item: item[3])
    if policy.history_limit is not None:
        raw = raw[-policy.history_limit :]
    return [
        Signal(oid, kind, at, Example(encode(oid, tags), reward, _aged(policy, at, now, w)))
        for oid, tags, kind, at, reward, w in raw
    ]
