"""Referral qualification: a reward waits for one full month of paid membership.

Issue #2718 (parent epic #2704, M7-B6). The owner-fixed requirement is that a
referred customer's referral reward qualifies only after **one full month of
paid membership**: nothing pays out at paid activation, for a free trial, or
for an initial payment alone; refunded and charged-back qualifying payments
never qualify, and a reversal that lands after the month completed revokes the
qualification so settlement (#2723) can reconcile it later.

**This module is an evaluator, not an authority.** The billing provider is the
sole authority on money: authoritative billing events arrive as `BillingEvent`
records and this module folds them into a deterministic `ReferralQualification`
decision. It owns no store, schedules no work, mints no identity, and stays
out of the canonical ``Goal -> Graph -> Run -> NodeRun -> Attempt`` spine and
out of the provider-quota ledger (#718), which measures tokens, not
membership. The reward amount and plan economics are the open D2 decision
(#2709); commercial ownership is the open D4 decision (#2711) — neither is
guessed here. The runtime caller is the settlement lane (#2723) and the
attribution lane (#2717); until either lands, this is a contract-ships-first
leaf classified per the #1893/#2625 inactive-contract-leaf precedent.

The qualifying month, defined exactly
------------------------------------

The qualifying month is **the billing period the qualifying settled payment
bought**: ``[period_start, period_end)`` as stated by the provider on the
settlement event. When the provider omits explicit period fields, the period
is derived as the **calendar month starting at the settlement instant**,
counted on the UTC calendar of that instant so the boundary is a function of
the instant alone and never of the timezone a delivery was rendered in (the
day is clamped to the target month's length, so January 31 completes
February 28 — or 29 in a leap year). A stated period that
ended at or before the settlement instant is unusable as a qualifying month —
it names elapsed time rather than membership yet to be served — so the window
derives from the settlement instant instead, and no reward can be payable at
the moment of paid activation. The boundary instant is **exclusive**: the month
is complete when ``evaluated_at >= period_end``. Requiring the elapsed,
uninterrupted period — not merely the initial charge — is exactly the "no payout
for the initial payment alone" rule.

Uninterrupted means, inside the qualifying window — from the earlier of paid
activation and the stated period start, to the exclusive period end:

- no membership-termination event, and
- no reversal (refund or chargeback) of the qualifying payment.

A reversal after the month completed leaves ``month_completed`` true, sets
``revoked_at``, and clears ``qualifies_now``: the month was earned, the reward
is no longer payable, and the evidence shows both facts for reconciliation.

The qualifying window is anchored to the **first** settled payment that bought
paid membership. A month paid for after an interruption of that first window (a
cancellation followed by a re-subscription, or a refund followed by a fresh
charge) does not substitute for it, so ``qualifies_now`` stays false in those
cases. That is deliberately the stricter reading of the owner requirement: it
never pays out on an interrupted first month. Whether accumulated or
re-subscribed paid months can earn the reward is a reward-economics question
that belongs to the open D2 decision (#2709), not to this evaluator; the
behavior is pinned by tests so any future change is a decision, not an accident.

Determinism contract
--------------------

- Pure fold: no wall clock anywhere. The evaluation instant is an explicit
  ``evaluated_at`` parameter; identical inputs always produce an equal
  decision, and the decision is a frozen record fit for audit storage.
- As-of semantics: an id whose deliveries are all after ``evaluated_at`` is
  future information and never influences the decision; its id is recorded once
  in ``excluded_future_event_ids`` so the audit can see what was set aside.
- Duplicates: an ``event_id`` names one logical billing event, and its
  authoritative delivery is the earliest one at or before ``evaluated_at``.
  Every further delivery of that id — however it was timed, including one that
  renders the same instant in a different timezone — is a replay, and
  the id is named once in ``ignored_event_ids``. A repeated id reported under
  two different kinds is not a replay: it is a provider contract violation and
  raises, because folding away a refund that reused a settlement's id would hide
  the one signal this contract exists to read.
- Out-of-order arrival cannot change the outcome: the fold sorts events by
  ``(occurred_at, event_id)`` before reading them, and the evidence id lists are
  sorted by that same key, so no field of the decision — not the verdict, not
  the id lists — depends on delivery order.
- Discounts surface through ``amount_paid_minor``. A partially discounted
  settlement still qualifies; a fully discounted (zero-amount) settlement
  bought no paid month and cannot activate qualification — a free month is
  not a paid month. Reward economics across discounted plans remain D2 (#2709).
- Every input and output datetime must be timezone-aware; naive datetimes
  fail loudly instead of silently comparing against the wrong clock.

The event vocabulary is closed. An unknown ``kind`` raises ``ValueError``:
silently ignoring an unknown billing kind could hide exactly the signal this
contract exists to read.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

TRIAL_STARTED = "trial_started"
PAYMENT_SETTLED = "payment_settled"
PAYMENT_REFUNDED = "payment_refunded"
CHARGEBACK = "chargeback"
MEMBERSHIP_TERMINATED = "membership_terminated"

#: The closed event vocabulary. Authoritative billing events are one of these;
#: anything else fails validation rather than being folded silently.
QUALIFICATION_EVENT_KINDS = frozenset(
    {TRIAL_STARTED, PAYMENT_SETTLED, PAYMENT_REFUNDED, CHARGEBACK, MEMBERSHIP_TERMINATED}
)
_REVERSAL_KINDS = frozenset({PAYMENT_REFUNDED, CHARGEBACK})

REASON_NO_QUALIFYING_PAYMENT = "no_qualifying_payment"
REASON_FREE_TRIAL_ONLY = "free_trial_only"
REASON_QUALIFYING_PAYMENT_REVERSED = "qualifying_payment_reversed"
REASON_TERMINATED_EARLY = "terminated_before_month_completed"
REASON_MONTH_NOT_COMPLETE = "qualifying_month_not_complete"
REASON_REVERSED_AFTER_COMPLETION = "qualifying_payment_reversed_after_completion"


class ReferralQualificationInvariantError(RuntimeError):
    """The fold produced evidence that violates its own deterministic contract.

    Raised instead of returning a self-contradictory decision record: audit
    consumers must never have to second-guess a qualification verdict.
    """


def _require_aware(moment: datetime, field_name: str) -> None:
    """Reject naive datetimes: they cannot be compared deterministically."""
    if moment.tzinfo is None:
        raise ValueError(f"{field_name} must be timezone-aware, got naive datetime")


def _require_blank(value: str | None, field_name: str) -> None:
    if value is None or not value.strip():
        raise ValueError(f"{field_name} is required for this event kind")


@dataclass(frozen=True, slots=True)
class BillingEvent:
    """One authoritative billing event for one referred customer.

    The caller groups events per referred customer and evaluates each group;
    the evaluator itself is single-customer by construction, so no event
    carries customer identity and none can leak across customers.

    ``event_id`` is the provider-authoritative event identity and the replay
    key. ``payment_id`` names the payment an event concerns: required on a
    settlement, and the reversal target on a refund or chargeback via
    ``reverses_payment_id``. ``period_start``/``period_end`` state the billing
    period a settlement bought (both or neither; the derived-period fallback
    lives in :func:`evaluate_referral_qualification`). ``amount_paid_minor``
    is the settled amount in minor units after discounts; ``None`` means the
    provider did not report an amount, which still counts as paid — only an
    explicit zero means a fully discounted, unpaid month.
    """

    event_id: str
    kind: str
    occurred_at: datetime
    payment_id: str | None = None
    reverses_payment_id: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    amount_paid_minor: int | None = None
    currency: str | None = None

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            raise ValueError("event_id is required")
        if self.kind not in QUALIFICATION_EVENT_KINDS:
            raise ValueError(
                f"unknown billing event kind {self.kind!r}; "
                f"expected one of {sorted(QUALIFICATION_EVENT_KINDS)}"
            )
        _require_aware(self.occurred_at, "occurred_at")
        for optional in (self.period_start, self.period_end):
            if optional is not None:
                _require_aware(optional, "period instant")
        if self.kind == PAYMENT_SETTLED:
            self._validate_settled()
        elif self.kind in _REVERSAL_KINDS:
            self._validate_reversal()

    def _validate_settled(self) -> None:
        _require_blank(self.payment_id, "payment_id on a payment_settled event")
        if (self.period_start is None) != (self.period_end is None):
            raise ValueError("period_start and period_end must be stated together or not at all")
        if (
            self.period_start is not None
            and self.period_end is not None
            and self.period_end <= self.period_start
        ):
            raise ValueError("period_end must be after period_start")
        if self.amount_paid_minor is not None:
            if self.amount_paid_minor < 0:
                raise ValueError("amount_paid_minor cannot be negative")
            if not (self.currency or "").strip():
                raise ValueError("currency is required when amount_paid_minor is reported")

    def _validate_reversal(self) -> None:
        _require_blank(self.reverses_payment_id, f"reverses_payment_id on a {self.kind} event")


@dataclass(frozen=True, slots=True)
class ReferralQualification:
    """The deterministic qualification decision — itself the audit evidence.

    ``qualifies_now`` is the verdict as of ``evaluated_at``: the full unpaid-
    reversal, un-terminated qualifying month has elapsed and no later reversal
    has landed. ``month_completed`` records that the month itself elapsed; a
    post-completion reversal leaves it true while clearing ``qualifies_now``
    and setting ``revoked_at``, so reconciliation (#2723) can see both facts.
    ``reasons`` is empty exactly when ``qualifies_now`` is true, with the
    stable reason vocabulary of this module in a fixed order. The id lists —
    ``reversal_event_ids``, ``ignored_event_ids``, ``excluded_future_event_ids``,
    ``unmatched_reversal_ids`` — are the evidence trail: what reversed, what
    was a replay, what was set aside as future information, and what named an
    unknown payment (audited, never silently dropped, never allowed to flip a
    verdict). Each list names an id at most once, nothing set aside as future
    also appears in the folded evidence, and a reversal is either matched or
    unmatched, never both. An id may legitimately appear in ``ignored_event_ids``
    *and* in a verdict list: that reads as "this reversal reached us more than
    once" — evidence about one event, not two.
    """

    evaluated_at: datetime
    qualifies_now: bool
    month_completed: bool
    paid_activation_at: datetime | None = None
    month_ends_at: datetime | None = None
    revoked_at: datetime | None = None
    reasons: tuple[str, ...] = ()
    qualifying_event_id: str | None = None
    reversal_event_ids: tuple[str, ...] = ()
    ignored_event_ids: tuple[str, ...] = ()
    excluded_future_event_ids: tuple[str, ...] = ()
    unmatched_reversal_ids: tuple[str, ...] = ()


def _evidence_ids_are_attributable(decision: ReferralQualification) -> bool:
    """Every evidence list is a set, and no id is both folded and set aside.

    An id may be reported as a replay *and* as the reversal that shaped the
    verdict: that is one event answering two different questions, and a fold
    cannot un-read a reversal it had to see. What must never happen is an id
    counted twice within one list, an id excluded as future information also
    sitting in the evidence that moved the verdict, or one reversal counted as
    both matched and unmatched.
    """
    groups = (
        decision.reversal_event_ids,
        decision.ignored_event_ids,
        decision.excluded_future_event_ids,
        decision.unmatched_reversal_ids,
    )
    for group in groups:
        if len(group) != len(set(group)):
            return False
    future = set(decision.excluded_future_event_ids)
    folded = set(decision.reversal_event_ids) | set(decision.unmatched_reversal_ids)
    if future & (folded | set(decision.ignored_event_ids)):
        return False
    return not set(decision.reversal_event_ids) & set(decision.unmatched_reversal_ids)


def _eligible_fields_are_consistent(decision: ReferralQualification) -> bool:
    """A qualifying record must name its earned window and carry no refusal."""
    return (
        decision.month_completed
        and decision.revoked_at is None
        and decision.paid_activation_at is not None
        and decision.month_ends_at is not None
        and decision.qualifying_event_id is not None
        and decision.reasons == ()
    )


def _revoked_fields_are_consistent(decision: ReferralQualification) -> bool:
    """A revocation presumes a completed month, revoked by reversal alone."""
    return decision.month_completed and decision.reasons == (REASON_REVERSED_AFTER_COMPLETION,)


def _refused_fields_are_consistent(decision: ReferralQualification) -> bool:
    """A plain refusal states why and, with an activation, names its window."""
    if decision.paid_activation_at is None:
        return (
            not decision.month_completed
            and decision.month_ends_at is None
            and decision.qualifying_event_id is None
        )
    # An activation exists, the record refuses, and no post-completion reversal
    # fired: the month itself must not have completed, and the evidence must
    # name both ends of the qualifying window.
    return (
        not decision.month_completed
        and decision.month_ends_at is not None
        and decision.qualifying_event_id is not None
    )


def _evidence_is_wellformed(decision: ReferralQualification, evaluated_at: datetime) -> bool:
    """The decision record's self-consistency contract, checked before return.

    Reads every field so a half-assembled record cannot escape the fold, and
    keeps ``ReferralQualification`` an auditable artifact: a consumer may rely
    on these cross-field truths without re-deriving them.
    """
    if not _evidence_ids_are_attributable(decision):
        return False
    if decision.evaluated_at != evaluated_at:
        return False
    if decision.qualifies_now:
        return _eligible_fields_are_consistent(decision)
    if decision.reasons == ():
        return False  # every refusal must say why
    if decision.revoked_at is not None:
        return _revoked_fields_are_consistent(decision)
    return _refused_fields_are_consistent(decision)


def _add_one_calendar_month(moment: datetime) -> datetime:
    """The instant one calendar month later, counted on the UTC calendar, day-clamped.

    January 31 completes February 28 (29 in a leap year). The month is counted
    on the UTC calendar of the settlement instant, so the derived boundary is
    a function of the instant alone: equivalent instants have different local
    calendar dates in different timezones, and counting on a delivery's own
    calendar would let a replay rendered in another timezone derive a
    different month — and a different payout verdict.
    """
    moment = moment.astimezone(UTC)
    target_month = moment.month % 12 + 1
    target_year = moment.year + (1 if moment.month == 12 else 0)
    target_day = min(moment.day, calendar.monthrange(target_year, target_month)[1])
    return moment.replace(year=target_year, month=target_month, day=target_day)


def _fold_order(event: BillingEvent) -> tuple[datetime, str]:
    return (event.occurred_at, event.event_id)


def _occurrence_key(event: BillingEvent) -> tuple[str | datetime, ...]:
    """A total order over the deliveries of one event id.

    Two deliveries of the same id can disagree — a provider resending a
    corrected payload, or two feed partitions racing. Picking the authoritative
    delivery by value rather than by arrival order is what makes the whole
    decision a function of the event set, as the determinism contract promises.
    """
    # The instant is normalized to UTC so the key reads as the same instant
    # whichever timezone the delivery was rendered in; the remaining fields
    # break ties between deliveries that disagree on payload.
    return (
        event.occurred_at.astimezone(UTC),
        event.kind,
        event.payment_id or "",
        event.reverses_payment_id or "",
        "" if event.amount_paid_minor is None else str(event.amount_paid_minor),
        event.currency or "",
        "" if event.period_start is None else event.period_start.isoformat(),
        "" if event.period_end is None else event.period_end.isoformat(),
    )


def _reject_conflicting_event_ids(kinds: dict[str, set[str]]) -> None:
    """One event id names one logical billing event; refuse to guess which.

    Folding two differently-kinded deliveries of one id as a replay would drop
    whichever arrived second — a refund reusing a settlement's id would vanish
    and the reward would pay out on reversed money. The provider is the author
    on its own events, so a collision is surfaced, not silently resolved.
    """
    for event_id, reported in sorted(kinds.items()):
        if len(reported) > 1:
            raise ValueError(
                f"billing event_id {event_id!r} was reported as {sorted(reported)}; "
                "one event_id must name one logical billing event kind"
            )


def _index_deliveries(
    events: Iterable[BillingEvent], evaluated_at: datetime
) -> tuple[dict[str, set[str]], dict[str, list[BillingEvent]], dict[str, tuple[datetime, str]]]:
    """Group the deliveries by id and note each id's earliest beyond-horizon instant.

    Returns ``(kinds, arrivals, future)``: the kinds each id was reported
    under, every delivery grouped under its id in arrival order, and — for
    every id with at least one delivery after ``evaluated_at`` — the
    ``(occurred_at, event_id)`` of its earliest such delivery.
    """
    kinds: dict[str, set[str]] = {}
    arrivals: dict[str, list[BillingEvent]] = {}
    future: dict[str, tuple[datetime, str]] = {}
    for event in events:
        kinds.setdefault(event.event_id, set()).add(event.kind)
        arrivals.setdefault(event.event_id, []).append(event)
        if event.occurred_at > evaluated_at:
            held = future.get(event.event_id)
            if held is None or event.occurred_at < held[0]:
                future[event.event_id] = (event.occurred_at, event.event_id)
    return kinds, arrivals, future


def _select_authoritative_deliveries(
    arrivals: dict[str, list[BillingEvent]], evaluated_at: datetime
) -> tuple[list[BillingEvent], list[tuple[datetime, str]]]:
    """Pick each id's authoritative delivery and name the ids that were replayed.

    The authoritative delivery is the earliest readable one *by value* (see
    :func:`_occurrence_key`), never the one that happened to arrive first. An
    id delivered more than once is a replay whether or not its extra
    deliveries were readable. Returns ``(ordered, replayed)`` unsorted; the
    caller imposes the fold order.
    """
    ordered: list[BillingEvent] = []
    replayed: list[tuple[datetime, str]] = []
    for deliveries in arrivals.values():
        readable = [event for event in deliveries if event.occurred_at <= evaluated_at]
        if not readable:
            continue
        logical = min(readable, key=_occurrence_key)
        ordered.append(logical)
        if len(deliveries) > 1:
            replayed.append(_fold_order(logical))
    return ordered, replayed


def _dedupe(
    events: Iterable[BillingEvent], evaluated_at: datetime
) -> tuple[list[BillingEvent], list[str], list[str]]:
    """Split the input into the fold stream, replayed ids, and future ids.

    The authoritative delivery of an ``event_id`` is its earliest occurrence at
    or before ``evaluated_at``; every other delivery of that id — including one
    timed after the evaluation instant — is a replay of the same logical billing
    event. An id whose deliveries are *all* after ``evaluated_at`` is future
    information an as-of evaluation must not read. Both id lists are ordered by
    the fold's own ``(occurred_at, event_id)`` key, so neither the verdict nor
    the evidence trail depends on the order events were delivered in.
    """
    kinds, arrivals, future = _index_deliveries(events, evaluated_at)
    _reject_conflicting_event_ids(kinds)
    ordered, replayed = _select_authoritative_deliveries(arrivals, evaluated_at)

    ordered.sort(key=_fold_order)
    replay_ids = [event_id for _, event_id in sorted(replayed)]
    folded_ids = {event.event_id for event in ordered}
    future_ids = [event_id for _, event_id in sorted(future.values()) if event_id not in folded_ids]
    return ordered, replay_ids, future_ids


def _is_paid_settlement(event: BillingEvent) -> bool:
    """A settled payment that bought paid membership.

    ``amount_paid_minor is None`` means the provider reported no amount —
    trust the settlement kind. An explicit zero is a fully discounted month:
    no money moved, no paid membership.
    """
    return event.amount_paid_minor is None or event.amount_paid_minor > 0


def _qualifying_activation(ordered: list[BillingEvent]) -> BillingEvent | None:
    """The first settled payment that bought paid membership, in fold order."""
    return next(
        (
            event
            for event in ordered
            if event.kind == PAYMENT_SETTLED and _is_paid_settlement(event)
        ),
        None,
    )


def _settled_payment_ids(ordered: list[BillingEvent]) -> set[str | None]:
    """Every payment id a settlement event named in the folded set."""
    return {event.payment_id for event in ordered if event.kind == PAYMENT_SETTLED}


def _decision_without_activation(
    ordered: list[BillingEvent],
    ignored: list[str],
    future: list[str],
    evaluated_at: datetime,
) -> ReferralQualification:
    """No qualifying paid settlement: the trial-only (or empty) refusal."""
    trial_seen = any(event.kind == TRIAL_STARTED for event in ordered)
    reasons = [REASON_NO_QUALIFYING_PAYMENT]
    if trial_seen:
        reasons.append(REASON_FREE_TRIAL_ONLY)
    return ReferralQualification(
        evaluated_at=evaluated_at,
        qualifies_now=False,
        month_completed=False,
        reasons=tuple(reasons),
        ignored_event_ids=tuple(ignored),
        excluded_future_event_ids=tuple(future),
        unmatched_reversal_ids=_unmatched_reversal_ids(ordered, _settled_payment_ids(ordered)),
    )


def _qualifying_month_start(activation: BillingEvent) -> datetime:
    """The instant the qualifying month's membership is being served from.

    A stated period begins the membership it bought, so a settlement posted
    mid-period does not push the clock back; a prepayment for a period that has
    not begun cannot be interrupted before it begins. The window therefore opens
    at the earlier of the stated period start and the settlement instant, and it
    never opens after paid activation.

    A period that already ended at settlement is discarded by
    _qualifying_month_end, which derives the replacement month from the
    settlement instant. The start must fall back the same way: keeping the
    expired period's start would let a termination that precedes the
    replacement window disqualify a month it never interrupted.
    """
    if (
        activation.period_start is None
        or activation.period_end is None
        or activation.period_end <= activation.occurred_at
    ):
        return activation.occurred_at
    return min(activation.period_start, activation.occurred_at)


def _qualifying_month_end(activation: BillingEvent) -> datetime:
    """The exclusive boundary the qualifying payment bought, derived when unusable.

    A provider-stated period is authoritative while it is still ahead of the
    payment that bought it. A period that ended at or before the settlement
    instant names no month that has yet to elapse, so honoring it would pay the
    reward at paid activation — the one thing "pending at paid activation"
    forbids, and it would do so with no uninterrupted month measured at all.
    The window then derives from the settlement instant, exactly as it does when
    the provider states no period: the month has to be lived, not merely billed.
    """
    if activation.period_end is None or activation.period_end <= activation.occurred_at:
        return _add_one_calendar_month(activation.occurred_at)
    return activation.period_end


def _reversals_of(activation: BillingEvent, ordered: list[BillingEvent]) -> list[BillingEvent]:
    """Every reversal in the folded set targeting the qualifying payment."""
    return [
        event
        for event in ordered
        if event.kind in _REVERSAL_KINDS and event.reverses_payment_id == activation.payment_id
    ]


def _terminated_within(
    ordered: list[BillingEvent], window_start: datetime, window_end: datetime
) -> bool:
    """Whether membership ended inside the qualifying window."""
    return any(
        event.kind == MEMBERSHIP_TERMINATED and window_start <= event.occurred_at < window_end
        for event in ordered
    )


def _decide_with_activation(
    activation: BillingEvent,
    ordered: list[BillingEvent],
    ignored: list[str],
    future: list[str],
    evaluated_at: datetime,
) -> ReferralQualification:
    """The decision once a qualifying settled payment exists."""
    window_start = _qualifying_month_start(activation)
    period_end = _qualifying_month_end(activation)
    reversals = _reversals_of(activation, ordered)
    reversed_before_completion = any(event.occurred_at < period_end for event in reversals)
    post_completion_reversal = min(
        (event for event in reversals if event.occurred_at >= period_end),
        key=_fold_order,
        default=None,
    )
    terminated_early = _terminated_within(ordered, window_start, period_end)
    month_completed = (
        evaluated_at >= period_end and not reversed_before_completion and (not terminated_early)
    )
    # Only a completed month can be revoked: an early reversal means the month
    # never completed (REASON_QUALIFYING_PAYMENT_REVERSED), and an early
    # termination means the reversal has nothing earned to revoke.
    revoked_at: datetime | None = None
    if month_completed and post_completion_reversal is not None:
        revoked_at = post_completion_reversal.occurred_at
    qualifies_now = month_completed and revoked_at is None

    return ReferralQualification(
        evaluated_at=evaluated_at,
        qualifies_now=qualifies_now,
        month_completed=month_completed,
        paid_activation_at=activation.occurred_at,
        month_ends_at=period_end,
        revoked_at=revoked_at,
        reasons=_assemble_reasons(
            qualifies_now=qualifies_now,
            reversed_before_completion=reversed_before_completion,
            terminated_early=terminated_early,
            month_elapsed=evaluated_at >= period_end,
            revoked=revoked_at is not None,
        ),
        qualifying_event_id=activation.event_id,
        reversal_event_ids=tuple(event.event_id for event in reversals),
        ignored_event_ids=tuple(ignored),
        excluded_future_event_ids=tuple(future),
        unmatched_reversal_ids=_unmatched_reversal_ids(ordered, _settled_payment_ids(ordered)),
    )


def evaluate_referral_qualification(
    events: Iterable[BillingEvent], *, evaluated_at: datetime
) -> ReferralQualification:
    """Fold one referred customer's authoritative billing events into a decision.

    The verdict is deterministic: the same event set and evaluation instant
    always produce an equal record, whatever order the events arrived in and
    however often the provider replayed them. See the module docstring for the
    qualifying-month boundary, the as-of and replay rules, and the discount
    treatment.
    """
    _require_aware(evaluated_at, "evaluated_at")
    ordered, ignored, future = _dedupe(events, evaluated_at)
    activation = _qualifying_activation(ordered)
    if activation is None:
        return _checked(
            _decision_without_activation(ordered, ignored, future, evaluated_at), evaluated_at
        )
    return _checked(
        _decide_with_activation(activation, ordered, ignored, future, evaluated_at), evaluated_at
    )


def _assemble_reasons(
    *,
    qualifies_now: bool,
    reversed_before_completion: bool,
    terminated_early: bool,
    month_elapsed: bool,
    revoked: bool,
) -> tuple[str, ...]:
    """The applicable refusal reasons, in the module's stable order."""
    if qualifies_now:
        return ()
    reasons: list[str] = []
    if reversed_before_completion:
        reasons.append(REASON_QUALIFYING_PAYMENT_REVERSED)
    if terminated_early:
        reasons.append(REASON_TERMINATED_EARLY)
    if not month_elapsed:
        reasons.append(REASON_MONTH_NOT_COMPLETE)
    if revoked:
        reasons.append(REASON_REVERSED_AFTER_COMPLETION)
    return tuple(reasons)


def _unmatched_reversal_ids(
    ordered: list[BillingEvent], settled_payment_ids: set[str | None]
) -> tuple[str, ...]:
    """Reversal ids whose target payment never settled in this event set.

    A reversal naming an unknown payment is audited, never silently dropped,
    and never allowed to flip a verdict — the settlement lane (#2723)
    reconciles it against the authoritative ledger.
    """
    return tuple(
        event.event_id
        for event in sorted(
            (event for event in ordered if event.kind in _REVERSAL_KINDS),
            key=_fold_order,
        )
        if event.reverses_payment_id not in settled_payment_ids
    )


def _checked(decision: ReferralQualification, evaluated_at: datetime) -> ReferralQualification:
    if not _evidence_is_wellformed(decision, evaluated_at):
        raise ReferralQualificationInvariantError(
            "qualification fold produced self-contradictory audit evidence"
        )
    return decision


__all__ = [
    "CHARGEBACK",
    "MEMBERSHIP_TERMINATED",
    "PAYMENT_REFUNDED",
    "PAYMENT_SETTLED",
    "QUALIFICATION_EVENT_KINDS",
    "REASON_FREE_TRIAL_ONLY",
    "REASON_MONTH_NOT_COMPLETE",
    "REASON_NO_QUALIFYING_PAYMENT",
    "REASON_QUALIFYING_PAYMENT_REVERSED",
    "REASON_REVERSED_AFTER_COMPLETION",
    "REASON_TERMINATED_EARLY",
    "TRIAL_STARTED",
    "BillingEvent",
    "ReferralQualification",
    "ReferralQualificationInvariantError",
    "evaluate_referral_qualification",
]
