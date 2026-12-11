"""Escalation contract: which lane states page the owner vs self-heal.

This is the escalation half of the fleet communication layer defined in
[SPEC-286](docs/specs/SPEC-286-fleet-communication-layer.md). Before this
module, escalation was ad-hoc: workers requested attention
(``NEEDS-DEEP-REVIEW`` / ``BLOCKED`` / no-artifact cycles) and the request
reached the owner only if the owner happened to read the hub. The contract
here makes the routing decision explicit and gives pages one delivery path
(:class:`OwnerRelay`) with a one-poll-cycle guarantee.

Rules, first match wins:

1. A working lane (``HEALTHY`` / ``IN_PROGRESS``) escalates nothing.
2. ``NEEDS_DEEP_REVIEW`` always pages the owner: a deep-review request is a
   ruling request, never something the lane may resolve about itself.
3. ``ATTENTION_THRESHOLD`` pages the owner: the lane's recent attention
   events crossed the policy threshold (the bounded end of the noise policy).
4. ``BLOCKED`` (no recovery path armed) pages the owner immediately.
5. ``BLOCKED_RECOVERY`` and ``NO_ARTIFACT`` self-heal for at most
   ``max_self_heal_attempts`` attempts, then page. These are the only
   conditions a lane is allowed to resolve about itself, and only while the
   self-heal budget lasts.

Prose is never a machine contract (Factory scar #2): callers pass a typed
:class:`LaneCondition`, not a string to be guessed out of log text.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class LaneCondition(StrEnum):
    """Typed lane state feeding the escalation contract."""

    HEALTHY = "healthy"
    IN_PROGRESS = "in-progress"
    BLOCKED_RECOVERY = "blocked-recovery"
    BLOCKED = "blocked"
    NEEDS_DEEP_REVIEW = "needs-deep-review"
    NO_ARTIFACT = "no-artifact"
    ATTENTION_THRESHOLD = "attention-threshold"


class EscalationAction(StrEnum):
    """What the contract does with a lane signal."""

    NONE = "none"
    SELF_HEAL = "self-heal"
    PAGE_OWNER = "page-owner"


@dataclass(frozen=True, slots=True)
class LaneSignal:
    """One observation of a lane's state.

    ``recovery_attempts`` counts self-heal attempts already spent on this
    condition and ``attention_events`` counts recent attention events for the
    threshold rule; both only matter for the conditions that consult them.
    """

    lane: str
    condition: LaneCondition
    detail: str = ""
    recovery_attempts: int = 0
    attention_events: int = 0


@dataclass(frozen=True, slots=True)
class EscalationDecision:
    """The contract's routing decision for one signal."""

    lane: str
    condition: LaneCondition
    action: EscalationAction
    rule: str
    reason: str


@dataclass(frozen=True, slots=True)
class OwnerPage:
    """A page delivered to the owner through the relay."""

    lane: str
    condition: LaneCondition
    rule: str
    reason: str
    paged_at: str


@dataclass(frozen=True, slots=True)
class LoggedDecision:
    """A decision together with the stamp it was observed at."""

    stamp: str
    decision: EscalationDecision


#: Conditions a lane may work through itself, each under a bounded budget.
SELF_HEAL_CONDITIONS: Final[frozenset[LaneCondition]] = frozenset(
    {LaneCondition.BLOCKED_RECOVERY, LaneCondition.NO_ARTIFACT}
)

#: Conditions that always page the owner, no matter what.
PAGE_CONDITIONS: Final[frozenset[LaneCondition]] = frozenset(
    {
        LaneCondition.BLOCKED,
        LaneCondition.NEEDS_DEEP_REVIEW,
        LaneCondition.ATTENTION_THRESHOLD,
    }
)


@dataclass(frozen=True, slots=True)
class EscalationPolicy:
    """Thresholds of the escalation contract.

    ``max_self_heal_attempts`` bounds how many recovery attempts
    ``BLOCKED_RECOVERY`` / ``NO_ARTIFACT`` lanes get before they page the
    owner; ``attention_page_threshold`` is the number of recent attention
    events at which a lane crosses into paging.
    """

    max_self_heal_attempts: int = 3
    attention_page_threshold: int = 3

    def classify(self, signal: LaneSignal) -> EscalationDecision:
        """Route one lane signal to an action, first matching rule wins."""
        if signal.condition in (LaneCondition.HEALTHY, LaneCondition.IN_PROGRESS):
            return EscalationDecision(
                lane=signal.lane,
                condition=signal.condition,
                action=EscalationAction.NONE,
                rule="working-lane",
                reason=signal.detail or "lane is working; no escalation",
            )
        if signal.condition is LaneCondition.NEEDS_DEEP_REVIEW:
            return EscalationDecision(
                lane=signal.lane,
                condition=signal.condition,
                action=EscalationAction.PAGE_OWNER,
                rule="needs-deep-review-pages-owner",
                reason=signal.detail or "deep-review request is a ruling request",
            )
        if signal.condition is LaneCondition.ATTENTION_THRESHOLD:
            return EscalationDecision(
                lane=signal.lane,
                condition=signal.condition,
                action=EscalationAction.PAGE_OWNER,
                rule="attention-threshold-pages-owner",
                reason=(
                    f"{signal.attention_events} recent attention events crossed the "
                    f"threshold of {self.attention_page_threshold}"
                ),
            )
        if signal.condition is LaneCondition.BLOCKED:
            return EscalationDecision(
                lane=signal.lane,
                condition=signal.condition,
                action=EscalationAction.PAGE_OWNER,
                rule="blocked-without-recovery-pages-owner",
                reason=signal.detail or "blocked with no recovery path armed",
            )
        # Remaining conditions are exactly the bounded self-heal set.
        if signal.recovery_attempts < self.max_self_heal_attempts:
            return EscalationDecision(
                lane=signal.lane,
                condition=signal.condition,
                action=EscalationAction.SELF_HEAL,
                rule="bounded-self-heal",
                reason=(
                    f"self-heal attempt {signal.recovery_attempts + 1} of "
                    f"{self.max_self_heal_attempts} for {signal.condition.value}"
                ),
            )
        return EscalationDecision(
            lane=signal.lane,
            condition=signal.condition,
            action=EscalationAction.PAGE_OWNER,
            rule="self-heal-budget-exhausted-pages-owner",
            reason=(
                f"{signal.condition.value} did not recover within "
                f"{self.max_self_heal_attempts} attempts"
            ),
        )


def _assert_condition_sets_match_enum() -> None:  # pragma: no cover - guard
    """Fail fast if a LaneCondition is missing from both rule tables."""
    known = set(LaneCondition)
    covered = (
        {LaneCondition.HEALTHY, LaneCondition.IN_PROGRESS} | SELF_HEAL_CONDITIONS | PAGE_CONDITIONS
    )
    if known != covered:
        raise ValueError(f"LaneCondition members missing from rule tables: {known - covered}")


@dataclass(slots=True)
class OwnerRelay:
    """The single owner-facing delivery path for escalation pages.

    Every :class:`EscalationDecision` flows through :meth:`route`; decisions
    that page the owner become :class:`OwnerPage` entries the next
    :meth:`poll` drains. The delivery guarantee of SPEC-286: a page recorded
    at poll N is in the owner's hands at poll N+1 at the latest — ``poll``
    drains everything pending, so no page survives two polls and no page
    needs a second delivery path.
    """

    policy: EscalationPolicy
    _pending: list[OwnerPage]
    _log: list[LoggedDecision]

    def __init__(self, policy: EscalationPolicy | None = None) -> None:
        self.policy = policy if policy is not None else EscalationPolicy()
        self._pending = []
        self._log = []
        _assert_condition_sets_match_enum()

    def route(
        self,
        signal: LaneSignal,
        *,
        now: str,
    ) -> tuple[EscalationDecision, OwnerPage | None]:
        """Classify a signal, log the decision, and page the owner if told to.

        Returns the decision and the page (``None`` when the decision does
        not page). ``now`` is the ISO-8601 instant the caller observed; the
        relay never reads a clock itself.
        """
        decision = self.policy.classify(signal)
        logged = LoggedDecision(stamp=now, decision=decision)
        self._log.append(logged)
        if decision.action is not EscalationAction.PAGE_OWNER:
            return decision, None
        page = OwnerPage(
            lane=decision.lane,
            condition=decision.condition,
            rule=decision.rule,
            reason=decision.reason,
            paged_at=now,
        )
        self._pending.append(page)
        return decision, page

    def poll(self) -> tuple[OwnerPage, ...]:
        """Drain every pending page. One poll cycle delivers all of them."""
        drained = tuple(self._pending)
        self._pending.clear()
        return drained

    def pending_count(self) -> int:
        """Pages awaiting the next poll."""
        return len(self._pending)

    def decisions_since(self, after: str | None) -> tuple[LoggedDecision, ...]:
        """Decisions logged strictly after ``after`` (all of it when ``None``),
        each with its observation stamp.

        ``after`` compares lexicographically against the caller-supplied
        ``now`` stamps, which are ISO-8601 and therefore order-preserving.
        """
        if after is None:
            return tuple(self._log)
        return tuple(logged for logged in self._log if logged.stamp > after)
