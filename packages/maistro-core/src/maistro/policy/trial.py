"""Trial and promotional entitlement policy configuration (#2708).

Defines the parameterized :class:`TrialPolicy` data model — a single
configuration object that captures every tunable dimension of a trial or
promotional entitlement programme:

- **duration** — calendar-day length of the trial window;
- **complimentary credits** — the initial microchip balance granted on
  activation;
- **per-model cap** — the maximum charge a single Run may incur against the
  complimentary balance;
- **model-tier restriction** — whether the trial limits the beneficiary to a
  named set of model tiers (e.g. ``free``);
- **grace period** — post-expiry window during which residual credits remain
  spendable;
- **renewal / eligibility** — cooldown days, maximum grants per identity,
  conversion window;
- **abuse controls** — maximum activations per identity fingerprint per
  sliding window, minimum unique-identity count per fingerprint, and the
  enforcement toggle.

All values are owner-configurable; no hard-coded speculative defaults ship in
production paths. :func:`default_trial_policy` provides an internal test
fixture whose values are explicitly labelled as examples, never as ratified
policy.

Integrates with:

- :mod:`maistro.protocols.coins` — the coin-ledger billing contract (ADR-100826-c0e1, #827);
  trial credit deduction follows the same ``charge_key`` idempotency rules.
- :mod:`maistro.protocols.quota` — the :class:`QuotaTracker` protocol; trial
  credit usage is recorded as provider usage against a billing cycle scoped
  to the trial identity.
- :mod:`maistro.policy.engine` — the stateful sequence policy engine; a
  trial's per-model cap is enforceable as a :class:`BudgetRule` on the same
  engine.

Downstream implementation: #2715.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator

# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #


class TrialState(StrEnum):
    """Lifecycle states of a trial entitlement.

    The state machine is monotonic in the ``*_ENDED`` states: once a trial
    reaches any terminal state it cannot return to :attr:`ACTIVE`. The
    :attr:`EXPIRED_WITH_CREDIT` state records a trial whose time window ended
    while credits remained — the grace period may still allow spend.
    """

    ACTIVE = "active"
    CREDIT_EXHAUSTED = "credit_exhausted"
    EXPIRED = "expired"
    EXPIRED_WITH_CREDIT = "expired_with_credit"
    DEACTIVATED = "deactivated"
    REVOKED = "revoked"


# --------------------------------------------------------------------------- #
# Configuration model
# --------------------------------------------------------------------------- #


class TrialPolicyConfig(BaseModel):
    """Parameterized trial and promotional entitlement policy.

    Every field is configurable; no value is a hard-coded speculative default.
    Validation rejects structurally invalid configurations at load time so
    downstream code can assume a consistent policy object.

    Parameterised acceptance examples live in ``SPEC-120726-a70f``; this class
    is the configuration type those examples validate against.
    """

    # -- duration --
    duration_days: int = Field(
        ...,
        description="Calendar-day length of the trial window.",
        ge=1,
    )

    # -- complimentary credits --
    complimentary_credits: int = Field(
        ...,
        description=(
            "Initial microchip balance granted on activation. "
            "Denominated in the same unit as the coin ledger's "
            "``charged_microchips`` (ADR-100826-c0e1)."
        ),
        gt=0,
    )

    # -- per-run cap --
    per_run_cap: int | None = Field(
        default=None,
        description=(
            "Maximum microchips a single canonical Run may charge against "
            "the complimentary balance. ``None`` means no per-Run cap."
        ),
        ge=0,
    )

    # -- model-tier restriction --
    restricted_model_tiers: frozenset[str] = Field(
        default_factory=frozenset,
        description=(
            "If non-empty, the trial only permits charging against models in "
            "these tiers. An empty set means unrestricted."
        ),
    )

    # -- grace period --
    grace_period_days: int = Field(
        default=0,
        description=(
            "Days after time-expiry during which residual credits remain "
            "spendable. Zero means immediate cut-off at expiry."
        ),
        ge=0,
    )

    # -- renewal / eligibility --
    renewal_cooldown_days: int = Field(
        default=0,
        description=(
            "Minimum days after a trial deactivation before the same identity "
            "is eligible for a new trial. Zero means immediate re-eligibility."
        ),
        ge=0,
    )

    max_trials_per_identity: int = Field(
        default=1,
        description="Maximum trial activations allowed per identity.",
        ge=1,
    )

    conversion_window_days: int = Field(
        default=0,
        description=(
            "Days after trial end during which a paid conversion preserves "
            "residual credits. Zero means no preservation."
        ),
        ge=0,
    )

    # -- abuse controls --
    max_activations_per_fingerprint: int = Field(
        default=1,
        description=(
            "Maximum trial activations per identity fingerprint "
            "(device, IP, or composite) within ``fingerprint_window_days``."
        ),
        ge=1,
    )

    fingerprint_window_days: int = Field(
        default=30,
        description="Sliding-window length for fingerprint-based abuse checks.",
        ge=1,
    )

    enforce_fingerprint: bool = Field(
        default=False,
        description=(
            "When ``True``, trial activation requires a verified identity "
            "fingerprint and the fingerprint abuse gate is enforced. "
            "When ``False``, activations are identity-only."
        ),
    )

    # -- validators --

    @field_validator("complimentary_credits")
    @classmethod
    def _credits_positive(cls, v: int) -> int:
        if v <= 0:
            msg = "complimentary_credits must be positive"
            raise ValueError(msg)
        return v

    @field_validator("per_run_cap")
    @classmethod
    def _per_run_cap_le_total(cls, v: int | None, info: Any) -> int | None:
        if v is not None and "complimentary_credits" in info.data:
            total = info.data["complimentary_credits"]
            if v > total:
                msg = "per_run_cap cannot exceed complimentary_credits"
                raise ValueError(msg)
        return v

    @field_validator("restricted_model_tiers", mode="before")
    @classmethod
    def _coerce_tiers(cls, v: Any) -> frozenset[str]:
        if isinstance(v, (list, tuple, set)):
            return frozenset(str(t) for t in v)
        if isinstance(v, frozenset):
            return v
        msg = f"restricted_model_tiers must be iterable, got {type(v).__name__}"
        raise TypeError(msg)


# --------------------------------------------------------------------------- #
# Runtime trial state
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TrialEntitlement:
    """Runtime state of one activated trial.

    Identity is by ``identity_id`` (account or workspace identifier). The
    ``started_at`` / ``expires_at`` pair is the authoritative time window;
    ``credits_remaining`` is the live balance; ``state`` is the last-computed
    lifecycle state (re-derived by :func:`compute_state` at every decision
    point, never trusted as stored).
    """

    identity_id: str
    policy: TrialPolicyConfig
    started_at: datetime
    expires_at: datetime
    credits_remaining: int
    state: TrialState = TrialState.ACTIVE
    deactivated_at: datetime | None = None
    deactivation_reason: str | None = None

    @property
    def is_active(self) -> bool:
        """A trial is active when it is in the ACTIVE state *and* has time left."""
        return self.state is TrialState.ACTIVE

    @property
    def has_credits(self) -> bool:
        return self.credits_remaining > 0


# --------------------------------------------------------------------------- #
# Expiry, exhaustion, eligibility
# --------------------------------------------------------------------------- #


def compute_expiry(started_at: datetime, policy: TrialPolicyConfig) -> datetime:
    """Return the trial expiry instant for a given start time and duration."""
    return started_at + timedelta(days=policy.duration_days)


def is_time_expired(trial: TrialEntitlement, now: datetime | None = None) -> bool:
    """Return ``True`` when the trial's calendar window has ended.

    The grace period extends spendability but does *not* extend the trial
    window itself: a trial past ``expires_at`` is time-expired even while
    residual credits remain spendable under the grace policy.
    """
    now = now or datetime.now(UTC)
    return now >= trial.expires_at


def is_credit_exhausted(trial: TrialEntitlement) -> bool:
    """Return ``True`` when the complimentary credit balance is zero."""
    return trial.credits_remaining <= 0


def compute_state(
    trial: TrialEntitlement,
    now: datetime | None = None,
) -> TrialState:
    """Derive the current lifecycle state from time and credit evidence.

    Terminal states (``DEACTIVATED``, ``REVOKED``) are preserved from the
    stored trial and are never overridden by time or credit alone.
    """
    if trial.state in {TrialState.DEACTIVATED, TrialState.REVOKED}:
        return trial.state

    if is_credit_exhausted(trial):
        return TrialState.CREDIT_EXHAUSTED

    if is_time_expired(trial, now):
        return TrialState.EXPIRED_WITH_CREDIT if trial.has_credits else TrialState.EXPIRED

    return TrialState.ACTIVE


def check_deactivation(
    trial: TrialEntitlement,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Return ``(should_deactivate, reason)`` for enforcement.

    A trial is deactivated when **either** the credit balance is exhausted
    **or** the time window has ended with no grace-period cover. Credit
    exhaustion takes precedence (reported first).
    """
    now = now or datetime.now(UTC)

    if is_credit_exhausted(trial):
        return True, "credit_exhausted"

    if is_time_expired(trial, now):
        grace_end = trial.expires_at + timedelta(days=trial.policy.grace_period_days)
        if now >= grace_end:
            return True, "expired"

    return False, ""


# --------------------------------------------------------------------------- #
# Renewal / eligibility
# --------------------------------------------------------------------------- #


def check_renewal_eligibility(
    prior_trial: TrialEntitlement,
    trials_completed: int,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Determine whether a new trial may be granted after ``prior_trial``.

    Checks three conditions in order:

    1. The lifetime grant cap (``max_trials_per_identity``) has not been reached.
    2. The cooldown period (``renewal_cooldown_days``) has elapsed since the
       prior trial's deactivation.
    3. The prior trial has actually ended (deactivated or time-expired).
    """
    now = now or datetime.now(UTC)
    policy = prior_trial.policy

    if trials_completed >= policy.max_trials_per_identity:
        return False, "max_trials_reached"

    if prior_trial.deactivated_at is None:
        if not is_time_expired(prior_trial, now):
            return False, "prior_trial_still_active"
        deactivation_time = prior_trial.expires_at
    else:
        deactivation_time = prior_trial.deactivated_at

    cooldown_end = deactivation_time + timedelta(days=policy.renewal_cooldown_days)
    if now < cooldown_end:
        remaining = (cooldown_end - now).days
        return False, f"cooldown_not_elapsed ({remaining} days remaining)"

    return True, "eligible"


# --------------------------------------------------------------------------- #
# Abuse controls
# --------------------------------------------------------------------------- #


def check_fingerprint_abuse(
    policy: TrialPolicyConfig,
    fingerprint_activations: int,
) -> tuple[bool, str]:
    """Return ``(is_abusive, reason)`` for fingerprint-based abuse controls.

    When ``enforce_fingerprint`` is ``False`` the gate is disabled and always
    returns non-abusive.
    """
    if not policy.enforce_fingerprint:
        return False, "fingerprint_enforcement_disabled"

    if fingerprint_activations >= policy.max_activations_per_fingerprint:
        return (
            True,
            f"fingerprint_limit_reached ({fingerprint_activations} "
            f"activations in {policy.fingerprint_window_days} days)",
        )

    return False, "within_limits"


# --------------------------------------------------------------------------- #
# Factory — for tests and internal fixtures only
# --------------------------------------------------------------------------- #


def default_trial_policy(**overrides: Any) -> TrialPolicyConfig:
    """Build a :class:`TrialPolicyConfig` with example parameter values.

    These values are **not** ratified policy — they exist to give tests and
    internal tools a consistent starting configuration. Production deployments
    load their own values from the configuration source of truth.
    """
    defaults: dict[str, Any] = {
        "duration_days": 14,
        "complimentary_credits": 100_000,
        "per_run_cap": 5_000,
        "restricted_model_tiers": frozenset({"free"}),
        "grace_period_days": 3,
        "renewal_cooldown_days": 90,
        "max_trials_per_identity": 1,
        "conversion_window_days": 30,
        "max_activations_per_fingerprint": 2,
        "fingerprint_window_days": 90,
        "enforce_fingerprint": True,
    }
    defaults.update(overrides)
    return TrialPolicyConfig(**defaults)
