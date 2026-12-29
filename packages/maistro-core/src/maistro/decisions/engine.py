"""Decision engine that learns from user responses (ADR-122826-b70a)."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from maistro.decisions.learning import (
    DecisionNotFound,
    DecisionOption,
    DecisionRecord,
    DecisionRejected,
    DecisionRequest,
    FamilyHead,
    FamilyPolicy,
    ResponseKind,
    ResponseRecord,
    ScoredChoice,
    Signal,
    encode,
    training_signals,
)
from maistro.decisions.learning_store import LearningStore
from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM
from maistro.decisions.refit import (
    DEFAULT_HOLDOUT_FRACTION,
    PromotionSentinel,
    PromotionVerdict,
    judge_promotion,
    score_split,
)
from maistro.decisions.ridge import Example, fit_ridge, predict
from maistro.decisions.utility import preference_multiplier

logger = logging.getLogger(__name__)

#: Responses are +1 or -1, so ordinary disagreement makes the train/holdout gap
#: wide. A refit is judged only on whether it regresses against the served head.
_GATE = PromotionSentinel(max_ece=1.0)


class OptionScorer(Protocol):
    """Scores each offered option. May raise; the engine then falls back."""

    async def score_options(self, request: DecisionRequest) -> Mapping[str, float]:
        """Non-negative score per option id."""
        ...


@dataclass(frozen=True)
class PreferenceSummary:
    """What one owner has been seen to like and dislike in a family."""

    family: str
    examples: int
    liked: tuple[str, ...]
    disliked: tuple[str, ...]
    fitted_at: datetime | None


def _now() -> datetime:
    return datetime.now(UTC)


def _normalized(options: Sequence[DecisionOption], raw: Mapping[str, float]) -> list[float]:
    values = [float(raw.get(o.option_id, 0.0)) for o in options]
    if any(not math.isfinite(v) or v < 0.0 for v in values):
        raise ValueError("scores must be finite and non-negative")
    total = sum(values)
    return [v / total if total > 0.0 else 0.0 for v in values]


def _unique(options: Iterable[DecisionOption]) -> tuple[DecisionOption, ...]:
    kept = tuple(options)
    if not kept:
        raise DecisionRejected("no permitted option to choose from")
    if len({o.option_id for o in kept}) != len(kept) or any(not o.option_id for o in kept):
        raise DecisionRejected("option ids must be present and unique")
    return kept


def _rank(
    theta: Sequence[float], options: Sequence[DecisionOption], base: list[float]
) -> list[ScoredChoice]:
    utility = [predict(theta, encode(o.option_id, o.tags)) for o in options]
    adjusted = [b * preference_multiplier(1.0, u) for b, u in zip(base, utility, strict=True)]
    total = sum(adjusted) or 1.0
    order = sorted(range(len(options)), key=lambda i: (-adjusted[i], -utility[i]))
    return [
        ScoredChoice(options[i].option_id, options[i].tags, base[i], adjusted[i] / total)
        for i in order
    ]


def _refit(
    examples: list[Example], incumbent: FamilyHead | None
) -> tuple[list[float], PromotionVerdict]:
    split = max(1, int(len(examples) * (1.0 - DEFAULT_HOLDOUT_FRACTION)))
    train, holdout = examples[:split], examples[split:]
    candidate, _ = fit_ridge(train, dim=PREFERENCE_FEATURE_DIM)
    current = [] if incumbent is None else list(incumbent.theta)
    verdict = judge_promotion(
        score_split(candidate, train, holdout),
        score_split(current, train, holdout),
        against="current head",
        sentinel=_GATE,
        holdout_events=len(holdout),
    )
    if not verdict.promoted:
        return current, verdict
    # Promoted: serve a head fitted on the whole history, newest examples included.
    return fit_ridge(examples, dim=PREFERENCE_FEATURE_DIM)[0], verdict


def _replacement(
    record: DecisionRecord, kind: str, replacement: DecisionOption | None
) -> tuple[str, tuple[str, ...]] | None:
    if (kind == ResponseKind.REPLACE) != (replacement is not None):
        raise DecisionRejected("a replacement is required for, and only for, replace")
    if replacement is None:
        return None
    if not replacement.option_id or replacement.option_id == record.chosen_id:
        raise DecisionRejected("the replacement must be a different option")
    known = next((o.tags for o in record.options if o.option_id == replacement.option_id), None)
    return replacement.option_id, replacement.tags if known is None else known


def _summary(
    family: str, signals: list[Signal], fitted_at: datetime | None, top: int
) -> PreferenceSummary:
    totals: dict[str, float] = {}
    for s in signals:
        totals[s.option_id] = totals.get(s.option_id, 0.0) + s.example.reward * s.example.weight
    ranked = sorted(totals, key=lambda k: -totals[k])
    liked = [k for k in ranked if totals[k] > 0]
    disliked = [k for k in reversed(ranked) if totals[k] < 0]
    return PreferenceSummary(
        family, len(signals), tuple(liked[:top]), tuple(disliked[:top]), fitted_at
    )


class DecisionEngine:
    """Chooses for an owner, records their responses and learns from them."""

    def __init__(
        self,
        store: LearningStore,
        families: Iterable[FamilyPolicy],
        *,
        scorers: Mapping[str, OptionScorer] | None = None,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self.store = store
        self._families = {f.family: f for f in families}
        self._scorers = dict(scorers or {})
        self._clock = clock

    def policy(self, family: str) -> FamilyPolicy:
        """The declared policy of a family."""
        if family not in self._families:
            raise DecisionRejected(f"unknown decision family {family!r}")
        return self._families[family]

    async def _scores(
        self, request: DecisionRequest, fallback: OptionScorer | None
    ) -> tuple[list[float], str]:
        scorer = self._scorers.get(request.family)
        reason = "default"
        if scorer is not None:
            try:
                async with asyncio.timeout(self.policy(request.family).timeout_s):
                    raw = await scorer.score_options(request)
                return _normalized(request.options, raw), "scorer"
            except Exception as exc:
                logger.warning(
                    "decision scorer for %s failed: %s", request.family, type(exc).__name__
                )
                reason = f"fallback:{type(exc).__name__}"
        if fallback is None:
            return [1.0 / len(request.options)] * len(request.options), reason
        return _normalized(request.options, await fallback.score_options(request)), reason

    async def decide(
        self,
        owner_id: str,
        request: DecisionRequest,
        *,
        permitted: Callable[[DecisionOption], bool],
        fallback: OptionScorer | None = None,
        context_ref: str = "",
        workspace_id: str = "",
        project_id: str = "",
        present: Callable[[Sequence[ScoredChoice]], tuple[str, bool]] | None = None,
    ) -> DecisionRecord:
        """Choose among the permitted options and record the decision.

        ``present`` may name the option actually shown and whether showing it was
        a decisive choice. It must name one of the ranked options.
        """
        self.policy(request.family)
        options = _unique(o for o in request.options if permitted(o))
        base, reason = await self._scores(
            DecisionRequest(request.family, request.text, options), fallback
        )
        heads, _ = await self.store.heads(owner_id)
        head = heads.get(request.family)
        ranked = _rank(() if head is None else head.theta, options, base)
        chosen, decisive = (ranked[0].option_id, True) if present is None else present(ranked)
        if chosen not in {o.option_id for o in options}:
            raise DecisionRejected("the presented option was not a permitted option")
        record = DecisionRecord(
            decision_id=uuid4().hex,
            owner_id=owner_id,
            family=request.family,
            options=tuple(ranked),
            chosen_id=chosen,
            propensity=1.0,
            decided_at=self._clock(),
            context_ref=context_ref,
            workspace_id=workspace_id,
            project_id=project_id,
            reasons=(reason,) if head is None else (reason, "personalized"),
            decisive=decisive,
        )
        await self.store.add_decision(record)
        return record

    async def get(self, owner_id: str, decision_id: str) -> DecisionRecord:
        """One of this owner's decisions."""
        decisions, _ = await self.store.history(owner_id, decision_id=decision_id)
        if not decisions:
            raise DecisionNotFound(decision_id)
        return decisions[0]

    async def mark_shown(self, owner_id: str, decision_id: str) -> DecisionRecord:
        """Note that the owner saw the choice; the first time is kept."""
        record = await self.get(owner_id, decision_id)
        await self.store.mark_shown(record, self._clock())
        return await self.get(owner_id, decision_id)

    async def respond(
        self,
        owner_id: str,
        decision_id: str,
        kind: str,
        *,
        action_id: str,
        replacement: DecisionOption | None = None,
    ) -> ResponseRecord:
        """Record a response once per ``action_id`` and return what was stored."""
        if not action_id.strip():
            raise DecisionRejected("a response needs an action id")
        record = await self.get(owner_id, decision_id)
        reward, weight = self.policy(record.family).response(kind)
        response = ResponseRecord(
            decision_id,
            record.family,
            action_id,
            kind,
            self._clock(),
            reward,
            weight,
            _replacement(record, kind, replacement),
        )
        if await self.store.add_response(record, response):
            return response
        _, stored = await self.store.history(owner_id, decision_id=decision_id)
        prior = {r.action_id: r for r in stored}.get(action_id)
        if prior is None:
            raise DecisionNotFound(decision_id)
        return prior

    async def refit(self, owner_id: str, family: str) -> PromotionVerdict:
        """Refit one head from the owner's full history for that family."""
        policy = self.policy(family)
        heads, version = await self.store.heads(owner_id)
        decisions, responses = await self.store.history(owner_id, family=family)
        now = self._clock()
        examples = [s.example for s in training_signals(policy, decisions, responses, now=now)]
        if len(examples) < 2:
            return PromotionVerdict(False, "refused: fewer than two examples")
        theta, verdict = await asyncio.to_thread(_refit, examples, heads.get(family))
        if not verdict.promoted:
            return verdict
        heads[family] = FamilyHead(tuple(theta), now, len(examples), policy.history_limit)
        saved = await self.store.save_heads(
            owner_id, heads, expected=version, anchor=decisions[0].decision_id
        )
        return (
            verdict if saved else PromotionVerdict(False, "refused: history changed during refit")
        )

    async def refit_all(self) -> int:
        """Refit every known head; return how many were promoted."""
        promoted = 0
        for owner_id, family in await self.store.owners():
            if family in self._families:
                promoted += (await self.refit(owner_id, family)).promoted
        return promoted

    async def summarize(self, owner_id: str, top: int = 5) -> list[PreferenceSummary]:
        """Per-family preferences an agent can read, strongest first."""
        heads, _ = await self.store.heads(owner_id)
        decisions, responses = await self.store.history(owner_id)
        now = self._clock()
        out = []
        for family, policy in self._families.items():
            mine = [d for d in decisions if d.family == family]
            signals = training_signals(policy, mine, responses, now=now)
            if signals:
                head = heads.get(family)
                out.append(_summary(family, signals, head.fitted_at if head else None, top))
        return out

    async def reset(self, owner_id: str) -> None:
        """Forget everything learned about one owner."""
        await self.store.reset(owner_id)
