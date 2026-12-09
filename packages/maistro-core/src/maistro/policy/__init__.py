"""Stateful, sequence-aware policy engine (generalizes ADR-085 quota + ADR-086 events).

Decisions that depend on the sequence of actions under a scope — cumulative
budgets, after-N-of-a-kind approvals, forbidden orderings, velocity limits —
rather than one call in isolation. Ties into the harness ``ActionGate`` via
``PolicyActionGate`` (SPEC-208).

Trial and promotional entitlement policy configuration (#2708) is exposed via
:class:`TrialPolicyConfig` and the companion helpers in :mod:`maistro.policy.trial`.
"""

from __future__ import annotations

from maistro.policy.engine import SequencePolicyEngine
from maistro.policy.gate import PolicyActionGate
from maistro.policy.rules import (
    AfterCountRule,
    BudgetRule,
    ForbiddenPairRule,
    PolicyRule,
    VelocityRule,
)
from maistro.policy.trial import (
    TrialEntitlement,
    TrialPolicyConfig,
    TrialState,
    check_deactivation,
    check_fingerprint_abuse,
    check_renewal_eligibility,
    compute_expiry,
    compute_state,
    default_trial_policy,
    is_credit_exhausted,
    is_time_expired,
)
from maistro.policy.types import Action, Decision, PolicyVerdict, SequenceState

__all__ = [
    "Action",
    "AfterCountRule",
    "BudgetRule",
    "Decision",
    "ForbiddenPairRule",
    "PolicyActionGate",
    "PolicyRule",
    "PolicyVerdict",
    "SequencePolicyEngine",
    "SequenceState",
    "TrialEntitlement",
    "TrialPolicyConfig",
    "TrialState",
    "VelocityRule",
    "check_deactivation",
    "check_fingerprint_abuse",
    "check_renewal_eligibility",
    "compute_expiry",
    "compute_state",
    "default_trial_policy",
    "is_credit_exhausted",
    "is_time_expired",
]
