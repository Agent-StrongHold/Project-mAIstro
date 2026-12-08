"""Referral rewards: deterministic paid-membership qualification (#2718).

This package currently ships the M7-B6 contract — :mod:`maistro.referral.
qualification` — the deterministic evaluator that folds a referred customer's
authoritative billing events into one full-month-of-paid-membership
qualification decision with its audit evidence. It is an evaluator, not an
authority: no store, no scheduler, no second ledger, and no member of the
canonical ``Goal -> Graph -> Run -> NodeRun -> Attempt`` execution spine. The
reward amount and plan economics are the open D2 decision (#2709); commercial
ownership is the open D4 decision (#2711). The runtime consumers are the
attribution lane (#2717) and the settlement lane (#2723).
"""

from __future__ import annotations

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
