"""Issue #2718 behavioral tests: one full month of paid membership qualifies.

Every refusal the issue names — free trial, initial payment alone, early
termination, refunded/charged-back qualifying payments — plus the evidence
mechanics (discounts, duplicate/out-of-order events, as-of determinism,
calendar boundary) has at least one positive and one negative path here.

The duplicate-replay paths matter more than they look: a billing provider
resends, and the fold must neither crash on a resend of a reversal nor treat a
resend of a differently-kinded event as the same event.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from itertools import permutations

import pytest

from maistro.referral.qualification import (
    CHARGEBACK,
    MEMBERSHIP_TERMINATED,
    PAYMENT_REFUNDED,
    PAYMENT_SETTLED,
    QUALIFICATION_EVENT_KINDS,
    REASON_FREE_TRIAL_ONLY,
    REASON_MONTH_NOT_COMPLETE,
    REASON_NO_QUALIFYING_PAYMENT,
    REASON_QUALIFYING_PAYMENT_REVERSED,
    REASON_REVERSED_AFTER_COMPLETION,
    REASON_TERMINATED_EARLY,
    TRIAL_STARTED,
    BillingEvent,
    ReferralQualification,
    ReferralQualificationInvariantError,
    evaluate_referral_qualification,
)

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.scope("unit"),
]

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def settled(
    *,
    at: datetime = T0,
    payment_id: str = "pay-1",
    event_id: str = "evt-settle-1",
    period: tuple[datetime, datetime] | None = None,
    amount_paid_minor: int | None = 4900,
) -> BillingEvent:
    return BillingEvent(
        event_id=event_id,
        kind=PAYMENT_SETTLED,
        occurred_at=at,
        payment_id=payment_id,
        period_start=period[0] if period else None,
        period_end=period[1] if period else None,
        amount_paid_minor=amount_paid_minor,
        currency="usd" if amount_paid_minor is not None else None,
    )


def reversal(
    *,
    kind: str = PAYMENT_REFUNDED,
    at: datetime,
    reverses: str = "pay-1",
    event_id: str = "evt-reverse-1",
) -> BillingEvent:
    return BillingEvent(
        event_id=event_id,
        kind=kind,
        occurred_at=at,
        reverses_payment_id=reverses,
    )


def evaluate(events: list[BillingEvent], *, evaluated_at: datetime) -> ReferralQualification:
    return evaluate_referral_qualification(events, evaluated_at=evaluated_at)


def test_full_explicit_billing_period_qualifies() -> None:
    """The positive path: a settled period, evaluated after its exclusive end."""
    events = [
        settled(period=(T0, T0 + timedelta(days=31))),
        BillingEvent(
            event_id="evt-trial",
            kind=TRIAL_STARTED,
            occurred_at=T0 - timedelta(days=14),
        ),
    ]

    decision = evaluate(events, evaluated_at=T0 + timedelta(days=31))

    assert decision.qualifies_now is True
    assert decision.month_completed is True
    assert decision.reasons == ()
    assert decision.paid_activation_at == T0
    assert decision.month_ends_at == T0 + timedelta(days=31)
    assert decision.qualifying_event_id == "evt-settle-1"
    assert decision.revoked_at is None


def test_derived_calendar_month_qualifies_and_clamps_month_end() -> None:
    """No explicit period: the calendar month derives the boundary; Jan 31 -> Feb 28."""
    jan31 = datetime(2026, 1, 31, 23, 30, tzinfo=UTC)
    events = [settled(at=jan31)]

    just_before = evaluate(events, evaluated_at=datetime(2026, 2, 28, 23, 29, tzinfo=UTC))
    at_boundary = evaluate(events, evaluated_at=datetime(2026, 2, 28, 23, 30, tzinfo=UTC))

    assert just_before.qualifies_now is False
    assert REASON_MONTH_NOT_COMPLETE in just_before.reasons
    assert at_boundary.qualifies_now is True
    assert at_boundary.month_ends_at == datetime(2026, 2, 28, 23, 30, tzinfo=UTC)


def test_leap_year_february_boundary_clamps_to_twenty_nine() -> None:
    events = [settled(at=datetime(2028, 1, 31, 9, 0, tzinfo=UTC))]

    decision = evaluate(events, evaluated_at=datetime(2028, 2, 29, 9, 0, tzinfo=UTC))

    assert decision.qualifies_now is True
    assert decision.month_ends_at == datetime(2028, 2, 29, 9, 0, tzinfo=UTC)


def test_boundary_is_exclusive_at_the_second() -> None:
    period = (T0, T0 + timedelta(days=30, hours=1))
    events = [settled(period=period)]

    one_second_early = evaluate(events, evaluated_at=period[1] - timedelta(seconds=1))
    at_boundary = evaluate(events, evaluated_at=period[1])

    assert one_second_early.qualifies_now is False
    assert at_boundary.qualifies_now is True


def test_free_trial_alone_never_qualifies() -> None:
    events = [
        BillingEvent(event_id="evt-trial", kind=TRIAL_STARTED, occurred_at=T0),
    ]

    decision = evaluate(events, evaluated_at=T0 + timedelta(days=90))

    assert decision.qualifies_now is False
    assert decision.paid_activation_at is None
    assert decision.month_completed is False
    assert decision.reasons == (REASON_NO_QUALIFYING_PAYMENT, REASON_FREE_TRIAL_ONLY)


def test_initial_payment_alone_does_not_pay_out() -> None:
    """Paid activation is pending, not payable: the month must elapse."""
    events = [settled(period=(T0, T0 + timedelta(days=30)))]

    decision = evaluate(events, evaluated_at=T0 + timedelta(days=29))

    assert decision.qualifies_now is False
    assert decision.month_completed is False
    assert decision.reasons == (REASON_MONTH_NOT_COMPLETE,)
    assert decision.paid_activation_at == T0
    assert decision.month_ends_at == T0 + timedelta(days=30)


def test_early_termination_inside_the_window_never_qualifies() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        BillingEvent(
            event_id="evt-term",
            kind=MEMBERSHIP_TERMINATED,
            occurred_at=T0 + timedelta(days=10),
        ),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=5))

    assert decision.qualifies_now is False
    assert decision.month_completed is False
    assert REASON_TERMINATED_EARLY in decision.reasons


def test_termination_exactly_at_the_boundary_is_outside_the_window() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        BillingEvent(
            event_id="evt-term",
            kind=MEMBERSHIP_TERMINATED,
            occurred_at=period_end,
        ),
    ]

    decision = evaluate(events, evaluated_at=period_end)

    assert decision.qualifies_now is True


def test_termination_before_activation_or_after_completion_is_not_early() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        BillingEvent(
            event_id="evt-term-before",
            kind=MEMBERSHIP_TERMINATED,
            occurred_at=T0 - timedelta(days=1),
        ),
        settled(period=(T0, period_end)),
    ]

    decision = evaluate(events, evaluated_at=period_end)

    assert decision.qualifies_now is True


def test_refund_of_qualifying_payment_before_completion_never_qualifies() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=T0 + timedelta(days=10)),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=1))

    assert decision.qualifies_now is False
    assert decision.month_completed is False
    assert REASON_QUALIFYING_PAYMENT_REVERSED in decision.reasons
    assert decision.revoked_at is None
    assert decision.reversal_event_ids == ("evt-reverse-1",)


def test_chargeback_of_qualifying_payment_before_completion_never_qualifies() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(kind=CHARGEBACK, at=T0 + timedelta(days=10)),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=1))

    assert decision.qualifies_now is False
    assert REASON_QUALIFYING_PAYMENT_REVERSED in decision.reasons


def test_reversal_exactly_at_the_boundary_revokes_a_completed_month() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=period_end),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=1))

    assert decision.month_completed is True
    assert decision.qualifies_now is False
    assert decision.revoked_at == period_end
    assert decision.reasons == (REASON_REVERSED_AFTER_COMPLETION,)


def test_later_reversal_revokes_and_keeps_the_completed_month_evidence() -> None:
    """Later reversals reconcile: the month was earned, the reward is not payable."""
    period_end = T0 + timedelta(days=30)
    revocation_at = period_end + timedelta(days=3)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=revocation_at),
    ]

    before_revocation = evaluate(events, evaluated_at=period_end + timedelta(days=1))
    after_revocation = evaluate(events, evaluated_at=revocation_at + timedelta(days=1))

    assert before_revocation.qualifies_now is True
    assert before_revocation.revoked_at is None
    assert after_revocation.qualifies_now is False
    assert after_revocation.month_completed is True
    assert after_revocation.revoked_at == revocation_at
    assert after_revocation.reasons == (REASON_REVERSED_AFTER_COMPLETION,)


def test_reversal_of_a_renewal_payment_does_not_revoke_the_qualifying_month() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end), payment_id="pay-1", event_id="evt-s1"),
        settled(
            at=period_end,
            payment_id="pay-2",
            event_id="evt-s2",
            period=(period_end, period_end + timedelta(days=30)),
        ),
        reversal(at=period_end + timedelta(days=2), reverses="pay-2", event_id="evt-r2"),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=3))

    assert decision.qualifies_now is True
    assert decision.reversal_event_ids == ()


def test_unmatched_reversals_are_audited_but_never_flip_the_verdict() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=T0 + timedelta(days=10), reverses="pay-unknown", event_id="evt-r-x"),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=1))

    assert decision.qualifies_now is True
    assert decision.unmatched_reversal_ids == ("evt-r-x",)


def test_fully_discounted_settlement_is_not_a_paid_month() -> None:
    events = [settled(amount_paid_minor=0)]

    decision = evaluate(events, evaluated_at=T0 + timedelta(days=45))

    assert decision.qualifies_now is False
    assert decision.reasons == (REASON_NO_QUALIFYING_PAYMENT,)


def test_partially_discounted_settlement_still_qualifies() -> None:
    period_end = T0 + timedelta(days=30)
    events = [settled(period=(T0, period_end), amount_paid_minor=1)]

    decision = evaluate(events, evaluated_at=period_end)

    assert decision.qualifies_now is True
    assert decision.paid_activation_at == T0


def test_unreported_amount_still_counts_as_a_settled_paid_month() -> None:
    period_end = T0 + timedelta(days=30)
    events = [settled(period=(T0, period_end), amount_paid_minor=None)]

    decision = evaluate(events, evaluated_at=period_end)

    assert decision.qualifies_now is True


def test_first_positive_settlement_activates_despite_an_earlier_free_month() -> None:
    """A 100%-discounted month cannot activate; the first paid one does."""
    free_end = T0 + timedelta(days=30)
    paid_start = free_end
    events = [
        settled(
            at=T0,
            payment_id="pay-free",
            event_id="evt-free",
            period=(T0, free_end),
            amount_paid_minor=0,
        ),
        settled(
            at=paid_start,
            payment_id="pay-paid",
            event_id="evt-paid",
            period=(paid_start, paid_start + timedelta(days=30)),
            amount_paid_minor=2500,
        ),
    ]

    decision = evaluate(events, evaluated_at=paid_start + timedelta(days=30))

    assert decision.qualifying_event_id == "evt-paid"
    assert decision.paid_activation_at == paid_start
    assert decision.qualifies_now is True


def test_duplicate_events_are_folded_once_and_audited() -> None:
    period_end = T0 + timedelta(days=30)
    original = settled(period=(T0, period_end))
    replay = settled(period=(T0, period_end))

    decision = evaluate([original, replay], evaluated_at=period_end)

    assert decision.qualifies_now is True
    assert decision.ignored_event_ids == ("evt-settle-1",)


def test_out_of_order_and_replayed_input_yields_the_identical_decision() -> None:
    period_end = T0 + timedelta(days=30)
    settled_event = settled(period=(T0, period_end))
    revocation = reversal(at=period_end + timedelta(days=2))
    plain = [settled_event, revocation]
    shuffled = [revocation, settled_event]

    ordered_decision = evaluate(plain, evaluated_at=period_end + timedelta(days=3))
    shuffled_decision = evaluate(shuffled, evaluated_at=period_end + timedelta(days=3))

    assert ordered_decision == shuffled_decision


def test_events_after_the_evaluation_instant_are_excluded_and_audited() -> None:
    """As-of semantics: a revocation in the future cannot revoke today."""
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=period_end + timedelta(days=2)),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=1))

    assert decision.qualifies_now is True
    assert decision.revoked_at is None
    assert decision.excluded_future_event_ids == ("evt-reverse-1",)


def test_identical_inputs_are_deterministic_across_repeated_calls() -> None:
    period_end = T0 + timedelta(days=30)
    events = [settled(period=(T0, period_end))]

    first = evaluate(events, evaluated_at=period_end)
    second = evaluate(list(reversed(events)), evaluated_at=period_end)

    assert first == second
    assert first.qualifies_now is True


def test_naive_evaluated_at_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        evaluate([], evaluated_at=T0.replace(tzinfo=None))


def test_naive_event_instants_are_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        settled(at=T0.replace(tzinfo=None))
    with pytest.raises(ValueError, match="timezone-aware"):
        settled(period=(T0.replace(tzinfo=None), T0 + timedelta(days=30)))


def test_unknown_event_kind_is_rejected_not_ignored() -> None:
    with pytest.raises(ValueError, match="unknown billing event kind"):
        BillingEvent(
            event_id="evt-x",
            kind="reward_granted",
            occurred_at=T0,
        )


def test_settlement_requires_payment_id_and_consistent_period() -> None:
    with pytest.raises(ValueError, match="payment_id"):
        BillingEvent(
            event_id="evt-s",
            kind=PAYMENT_SETTLED,
            occurred_at=T0,
        )
    with pytest.raises(ValueError, match="together or not at all"):
        BillingEvent(
            event_id="evt-s",
            kind=PAYMENT_SETTLED,
            occurred_at=T0,
            payment_id="pay-1",
            period_start=T0,
        )
    with pytest.raises(ValueError, match="after period_start"):
        settled(period=(T0 + timedelta(days=1), T0))
    with pytest.raises(ValueError, match="currency"):
        BillingEvent(
            event_id="evt-s",
            kind=PAYMENT_SETTLED,
            occurred_at=T0,
            payment_id="pay-1",
            amount_paid_minor=100,
        )


def test_reversal_requires_its_target_payment() -> None:
    for kind in (PAYMENT_REFUNDED, CHARGEBACK):
        with pytest.raises(ValueError, match="reverses_payment_id"):
            BillingEvent(event_id="evt-r", kind=kind, occurred_at=T0)


def test_negative_and_malformed_amounts_are_rejected() -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        settled(amount_paid_minor=-1)
    with pytest.raises(ValueError, match="event_id is required"):
        settled(event_id="  ")


def test_event_vocabulary_is_closed_and_exported() -> None:
    assert {
        TRIAL_STARTED,
        PAYMENT_SETTLED,
        PAYMENT_REFUNDED,
        CHARGEBACK,
        MEMBERSHIP_TERMINATED,
    } == QUALIFICATION_EVENT_KINDS


def test_self_contradictory_evidence_cannot_be_returned() -> None:
    """The invariant checker fails loudly instead of emitting lying evidence."""
    from maistro.referral.qualification import _checked

    period_end = T0 + timedelta(days=30)
    good = evaluate([settled(period=(T0, period_end))], evaluated_at=period_end)
    broken = ReferralQualification(
        evaluated_at=good.evaluated_at,
        qualifies_now=True,  # lies: no activation is recorded
        month_completed=True,
        paid_activation_at=None,
        month_ends_at=period_end,
    )

    assert good.qualifies_now is True
    with pytest.raises(ReferralQualificationInvariantError, match="self-contradictory"):
        _checked(broken, good.evaluated_at)


def test_no_events_at_all_yields_an_empty_refusal_with_evidence() -> None:
    decision = evaluate([], evaluated_at=T0)

    assert decision.qualifies_now is False
    assert decision.reasons == (REASON_NO_QUALIFYING_PAYMENT,)
    assert decision.ignored_event_ids == ()
    assert decision.excluded_future_event_ids == ()


def test_evaluator_is_callable_through_the_package_surface() -> None:
    """Import shape used by downstream lanes: the package re-export resolves."""
    from maistro.referral import evaluate_referral_qualification as via_package

    period_end = T0 + timedelta(days=30)
    decision = via_package([settled(period=(T0, period_end))], evaluated_at=period_end)
    assert decision.qualifies_now is True


def test_replayed_reversal_of_the_qualifying_payment_is_folded_once() -> None:
    """AC3: a refund delivered twice is one replay, not a broken audit trail.

    Regression: the fold used to raise its own invariant error here — the
    replayed id landed in two evidence lists at once — so a provider resend of
    the exact event this contract exists to read produced no decision at all.
    """
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=T0 + timedelta(days=10)),
        reversal(at=T0 + timedelta(days=10)),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=1))

    assert decision.qualifies_now is False
    assert decision.month_completed is False
    assert decision.reasons == (REASON_QUALIFYING_PAYMENT_REVERSED,)
    assert decision.reversal_event_ids == ("evt-reverse-1",)
    assert decision.ignored_event_ids == ("evt-reverse-1",)


def test_replayed_reversal_after_completion_revokes_once() -> None:
    """A resent revocation strips the reward once, and says so once."""
    period_end = T0 + timedelta(days=30)
    revocation = period_end + timedelta(days=2)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=revocation),
        reversal(at=revocation),
    ]

    decision = evaluate(events, evaluated_at=revocation + timedelta(days=1))

    assert decision.month_completed is True
    assert decision.qualifies_now is False
    assert decision.revoked_at == revocation
    assert decision.reasons == (REASON_REVERSED_AFTER_COMPLETION,)
    assert decision.reversal_event_ids == ("evt-reverse-1",)
    assert decision.ignored_event_ids == ("evt-reverse-1",)


def test_replayed_unmatched_reversal_is_audited_once_and_holds_the_verdict() -> None:
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=T0 + timedelta(days=10), reverses="pay-unknown", event_id="evt-r-x"),
        reversal(at=T0 + timedelta(days=10), reverses="pay-unknown", event_id="evt-r-x"),
    ]

    decision = evaluate(events, evaluated_at=period_end + timedelta(days=1))

    assert decision.qualifies_now is True
    assert decision.unmatched_reversal_ids == ("evt-r-x",)
    assert decision.ignored_event_ids == ("evt-r-x",)


def test_every_future_delivery_of_an_id_is_named_once_in_the_as_of_trail() -> None:
    """As-of evidence is a set: three resends beyond the horizon are one entry."""
    period_end = T0 + timedelta(days=30)
    late = period_end + timedelta(days=2)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=late),
        reversal(at=late),
        reversal(at=late + timedelta(hours=6)),
    ]

    decision = evaluate(events, evaluated_at=period_end)

    assert decision.qualifies_now is True
    assert decision.excluded_future_event_ids == ("evt-reverse-1",)
    assert decision.ignored_event_ids == ()


def test_a_late_replay_of_a_folded_event_is_not_future_information() -> None:
    """One id, two timings: the readable delivery decides; the rest is a replay.

    Classifying the id as "set aside because it was future" would describe an
    event the fold did read, and the reversal it carried would look optional.
    """
    period_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=period_end + timedelta(days=5)),
        reversal(at=T0 + timedelta(days=10)),
    ]

    decision = evaluate(events, evaluated_at=period_end)

    assert decision.qualifies_now is False
    assert decision.reasons == (REASON_QUALIFYING_PAYMENT_REVERSED,)
    assert decision.excluded_future_event_ids == ()
    assert decision.reversal_event_ids == ("evt-reverse-1",)
    assert decision.ignored_event_ids == ("evt-reverse-1",)


def test_delivery_order_never_changes_any_field_of_the_decision() -> None:
    """AC3/AC4 together, over replays and future deliveries.

    Every permutation of the same event set must produce the same record — not
    just the same verdict, but the same evidence lists in the same order. The
    replayed revocation belongs to both the verdict trail and the replay trail;
    the two future ids are ordered by their own instants.
    """
    period_end = T0 + timedelta(days=30)
    revocation = period_end + timedelta(days=2)
    events = [
        settled(period=(T0, period_end)),
        reversal(at=revocation),
        reversal(at=revocation),
        reversal(at=period_end + timedelta(days=20), event_id="evt-rev-later"),
        BillingEvent(
            event_id="evt-term-later",
            kind=MEMBERSHIP_TERMINATED,
            occurred_at=period_end + timedelta(days=15),
        ),
    ]

    decisions = {
        evaluate(list(order), evaluated_at=T0 + timedelta(days=40))
        for order in permutations(events, len(events))
    }

    assert len(decisions) == 1, "delivery order changed the decision"
    decision = decisions.pop()
    assert decision.qualifies_now is False
    assert decision.month_completed is True
    assert decision.revoked_at == revocation
    assert decision.reversal_event_ids == ("evt-reverse-1",)
    assert decision.ignored_event_ids == ("evt-reverse-1",)
    assert decision.excluded_future_event_ids == ("evt-term-later", "evt-rev-later")


def test_replays_rendered_in_different_timezones_yield_one_identical_decision() -> None:
    """AC3/AC4: the same instant delivered in two timezones is one settlement.

    Regression (Codex P2 on #2736): the derived month used to be counted on
    each delivery's own calendar, so ``2026-02-28T23:00Z`` derived March 28
    while the equivalent ``2026-03-01T00:00+01:00`` derived April 1. The
    value-based tie-break could not separate the two deliveries — same
    instant, same payload — so whichever arrived first decided the payout.
    """
    as_utc = datetime(2026, 2, 28, 23, 0, tzinfo=UTC)
    as_cet = datetime(2026, 3, 1, 0, 0, tzinfo=timezone(timedelta(hours=1)))
    assert as_utc == as_cet  # one instant, rendered twice by the provider
    march_30 = datetime(2026, 3, 30, 12, 0, tzinfo=UTC)

    decisions = {
        evaluate(list(order), evaluated_at=march_30)
        for order in permutations([settled(at=as_utc), settled(at=as_cet)], 2)
    }

    assert len(decisions) == 1, "the timezone a replay was rendered in changed the decision"
    decision = decisions.pop()
    assert decision.qualifies_now is True
    assert decision.month_ends_at == datetime(2026, 3, 28, 23, 0, tzinfo=UTC)
    assert decision.ignored_event_ids == ("evt-settle-1",)


def test_derived_month_is_counted_on_the_utc_calendar_of_the_settlement_instant() -> None:
    """The boundary rule the module docstring states, pinned where it matters.

    ``2026-03-01T00:30+01:00`` is ``2026-02-28T23:30Z``. The UTC calendar
    counts the month from February 28, so it completes on March 28 at 23:30Z —
    not on April 1, which the provider's local calendar would have named.
    Both sides of that exclusive boundary are asserted.
    """
    settlement = settled(at=datetime(2026, 3, 1, 0, 30, tzinfo=timezone(timedelta(hours=1))))
    boundary = datetime(2026, 3, 28, 23, 30, tzinfo=UTC)

    just_before = evaluate([settlement], evaluated_at=boundary - timedelta(seconds=1))
    at_boundary = evaluate([settlement], evaluated_at=boundary)

    assert just_before.qualifies_now is False
    assert just_before.reasons == (REASON_MONTH_NOT_COMPLETE,)
    assert at_boundary.qualifies_now is True
    assert at_boundary.month_ends_at == boundary


def test_a_period_that_closed_before_settlement_cannot_pay_out_at_activation() -> None:
    """Scope line "pending at paid activation": a billed past month is not earned.

    A late-posted settlement naming a period that already ended would, if that
    boundary were honored, qualify the reward on the settlement event itself —
    paid activation with no uninterrupted month measured at all. The window then
    derives from the settlement instant, so the month still has to be lived.
    """
    late_settlement = BillingEvent(
        event_id="evt-late-settle",
        kind=PAYMENT_SETTLED,
        occurred_at=T0 + timedelta(days=40),
        payment_id="pay-1",
        period_start=T0,
        period_end=T0 + timedelta(days=30),
        amount_paid_minor=4900,
        currency="usd",
    )
    boundary = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)

    at_activation = evaluate([late_settlement], evaluated_at=late_settlement.occurred_at)
    after_window = evaluate([late_settlement], evaluated_at=boundary)

    assert at_activation.qualifies_now is False
    assert at_activation.reasons == (REASON_MONTH_NOT_COMPLETE,)
    assert at_activation.month_ends_at == boundary
    assert at_activation.paid_activation_at == late_settlement.occurred_at
    assert after_window.qualifies_now is True


def test_a_termination_before_a_derived_replacement_window_does_not_disqualify_it() -> None:
    """When an expired stated period is discarded, the start must be reset too.

    A February 10 settlement naming January 1-31 derives a February 10 - March
    10 replacement window. A February 1 termination precedes that replacement
    window entirely, so it must not flip the March 10 verdict from qualified to
    refused.
    """
    settlement = BillingEvent(
        event_id="evt-late-settle",
        kind=PAYMENT_SETTLED,
        occurred_at=datetime(2026, 2, 10, 12, 0, tzinfo=UTC),
        payment_id="pay-1",
        period_start=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        period_end=datetime(2026, 1, 31, 12, 0, tzinfo=UTC),
        amount_paid_minor=4900,
        currency="usd",
    )
    termination = BillingEvent(
        event_id="evt-term",
        kind=MEMBERSHIP_TERMINATED,
        occurred_at=datetime(2026, 2, 1, 12, 0, tzinfo=UTC),
    )
    boundary = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)

    decision = evaluate([settlement, termination], evaluated_at=boundary)

    assert decision.qualifies_now is True
    assert decision.month_completed is True


def test_a_period_ending_exactly_at_settlement_is_not_a_qualifying_month() -> None:
    """The degenerate boundary: a period that ends the moment it is paid for."""
    settlement = BillingEvent(
        event_id="evt-zero",
        kind=PAYMENT_SETTLED,
        occurred_at=T0,
        payment_id="pay-1",
        period_start=T0 - timedelta(days=30),
        period_end=T0,
        amount_paid_minor=4900,
        currency="usd",
    )

    at_activation = evaluate([settlement], evaluated_at=T0)
    later = evaluate([settlement], evaluated_at=T0 + timedelta(days=31))

    assert at_activation.qualifies_now is False
    assert at_activation.month_ends_at == datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
    assert later.qualifies_now is True


def test_a_running_stated_period_still_bounds_the_qualifying_month() -> None:
    """The provider stays authoritative whenever its period lies ahead of the pay."""
    mid_period = BillingEvent(
        event_id="evt-mid",
        kind=PAYMENT_SETTLED,
        occurred_at=T0 + timedelta(days=10),
        payment_id="pay-1",
        period_start=T0,
        period_end=T0 + timedelta(days=40),
        amount_paid_minor=4900,
        currency="usd",
    )

    early = evaluate([mid_period], evaluated_at=T0 + timedelta(days=39))
    at_period_end = evaluate([mid_period], evaluated_at=T0 + timedelta(days=40))

    assert early.qualifies_now is False
    assert at_period_end.qualifies_now is True
    assert at_period_end.month_ends_at == T0 + timedelta(days=40)
    assert at_period_end.paid_activation_at == T0 + timedelta(days=10)


def test_a_termination_inside_the_bought_period_before_settlement_interrupts_it() -> None:
    """The window opens when the paid period opens, not when the invoice posts."""
    mid_period = BillingEvent(
        event_id="evt-mid",
        kind=PAYMENT_SETTLED,
        occurred_at=T0 + timedelta(days=10),
        payment_id="pay-1",
        period_start=T0,
        period_end=T0 + timedelta(days=40),
        amount_paid_minor=4900,
        currency="usd",
    )
    events = [
        mid_period,
        BillingEvent(
            event_id="evt-term",
            kind=MEMBERSHIP_TERMINATED,
            occurred_at=T0 + timedelta(days=2),
        ),
    ]

    decision = evaluate(events, evaluated_at=T0 + timedelta(days=45))

    assert decision.qualifies_now is False
    assert decision.month_completed is False
    assert decision.reasons == (REASON_TERMINATED_EARLY,)


def test_one_event_id_cannot_name_two_billing_kinds() -> None:
    """A refund reusing a settlement's id fails loudly instead of paying out.

    Folding it as a replay would drop whichever delivery arrived second, and a
    dropped refund reads as an uninterrupted paid month: exactly the payout this
    contract must refuse.
    """
    events = [
        settled(period=(T0, T0 + timedelta(days=30))),
        BillingEvent(
            event_id="evt-settle-1",
            kind=PAYMENT_REFUNDED,
            occurred_at=T0 + timedelta(days=5),
            reverses_payment_id="pay-1",
        ),
    ]

    with pytest.raises(ValueError, match="one event_id must name one logical billing event kind"):
        evaluate(events, evaluated_at=T0 + timedelta(days=45))


def test_a_month_paid_after_an_early_termination_does_not_substitute() -> None:
    """Pinned scope: the qualifying window is anchored to the first paid month.

    The customer below did go on to spend an uninterrupted paid month, and the
    verdict still refuses. That is the stricter reading of the owner requirement
    and it never over-pays; whether re-subscribed months can earn the reward is
    D2's undecided economics question (#2709), so this test exists to make the
    boundary a deliberate change rather than an invisible one.
    """
    first_end = T0 + timedelta(days=30)
    second_start = T0 + timedelta(days=40)
    events = [
        settled(period=(T0, first_end), payment_id="pay-1", event_id="evt-s1"),
        BillingEvent(
            event_id="evt-term",
            kind=MEMBERSHIP_TERMINATED,
            occurred_at=T0 + timedelta(days=10),
        ),
        settled(
            at=second_start,
            payment_id="pay-2",
            event_id="evt-s2",
            period=(second_start, second_start + timedelta(days=30)),
        ),
    ]

    decision = evaluate(events, evaluated_at=second_start + timedelta(days=31))

    assert decision.qualifies_now is False
    assert decision.month_completed is False
    assert decision.reasons == (REASON_TERMINATED_EARLY,)
    assert decision.qualifying_event_id == "evt-s1"


def test_a_month_paid_after_a_refunded_first_month_does_not_substitute() -> None:
    """Same anchor on the refund side: a replaced first month never qualifies."""
    first_end = T0 + timedelta(days=30)
    events = [
        settled(period=(T0, first_end), payment_id="pay-1", event_id="evt-s1"),
        reversal(at=T0 + timedelta(days=5), reverses="pay-1", event_id="evt-r1"),
        settled(
            at=first_end,
            payment_id="pay-2",
            event_id="evt-s2",
            period=(first_end, first_end + timedelta(days=30)),
        ),
    ]

    decision = evaluate(events, evaluated_at=first_end + timedelta(days=31))

    assert decision.qualifies_now is False
    assert decision.month_completed is False
    assert decision.reasons == (REASON_QUALIFYING_PAYMENT_REVERSED,)
    assert decision.qualifying_event_id == "evt-s1"


def _refusal_record(
    *,
    reversal_event_ids: tuple[str, ...] = (),
    ignored_event_ids: tuple[str, ...] = (),
    excluded_future_event_ids: tuple[str, ...] = (),
    unmatched_reversal_ids: tuple[str, ...] = (),
) -> ReferralQualification:
    """A structurally valid refusal with only the evidence lists under test set."""
    return ReferralQualification(
        evaluated_at=T0 + timedelta(days=31),
        qualifies_now=False,
        month_completed=False,
        paid_activation_at=T0,
        month_ends_at=T0 + timedelta(days=30),
        qualifying_event_id="evt-settle-1",
        reasons=(REASON_MONTH_NOT_COMPLETE,),
        reversal_event_ids=reversal_event_ids,
        ignored_event_ids=ignored_event_ids,
        excluded_future_event_ids=excluded_future_event_ids,
        unmatched_reversal_ids=unmatched_reversal_ids,
    )


def test_evidence_that_double_counts_an_event_is_refused() -> None:
    """The evidence invariant still refuses contradictory bookkeeping."""
    from maistro.referral.qualification import _checked

    evaluated_at = T0 + timedelta(days=31)
    contradictory = [
        # the same reversal both moved the verdict and was set aside as future
        _refusal_record(
            reversal_event_ids=("evt-reverse-1",),
            excluded_future_event_ids=("evt-reverse-1",),
        ),
        # one id counted twice inside a single evidence list
        _refusal_record(reversal_event_ids=("evt-reverse-1", "evt-reverse-1")),
        # one reversal audited as both matched and unmatched
        _refusal_record(
            reversal_event_ids=("evt-reverse-1",),
            unmatched_reversal_ids=("evt-reverse-1",),
        ),
    ]

    for record in contradictory:
        with pytest.raises(ReferralQualificationInvariantError, match="self-contradictory"):
            _checked(record, evaluated_at)

    # The legitimate overlap survives: one event, two questions about it.
    replayed_revocation = _refusal_record(
        reversal_event_ids=("evt-reverse-1",),
        ignored_event_ids=("evt-reverse-1",),
    )
    assert _checked(replayed_revocation, evaluated_at) is replayed_revocation
