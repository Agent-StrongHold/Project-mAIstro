"""Tests for the trial and promotional entitlement policy configuration (#2708).

Covers the parameterized acceptance examples in SPEC-120726-a70f:

- AC-1: trial activation with parameterized policy values
- AC-2: credit exhaustion and enforcement (precedence over time expiry)
- AC-3: time expiry and grace-period handling (state derivation)
- AC-4: grace-period boundary (deactivation deferral)
- AC-5: renewal eligibility and cooldown
- AC-6: abuse controls (fingerprint gate)
- AC-7: configuration validation (rejects invalid values)
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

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

# ADR-032 contract axis: this suite is the behavioral evidence the ADR's and
# SPEC's `contracts: [behavioral]` declarations cite (check-contract-markers).
pytestmark = pytest.mark.contract("behavioral")

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


# Fixed reference time for all deterministic tests
_REF_NOW = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)


def _make_trial(
    *,
    policy: TrialPolicyConfig | None = None,
    credits_remaining: int | None = None,
    started_days_ago: int = 0,
    state: TrialState = TrialState.ACTIVE,
    deactivated_at: datetime | None = None,
    now: datetime = _REF_NOW,
) -> TrialEntitlement:
    """Build a :class:`TrialEntitlement` with deterministic timestamps."""
    policy = policy or default_trial_policy()
    started_at = now - timedelta(days=started_days_ago)
    expires_at = compute_expiry(started_at, policy)
    return TrialEntitlement(
        identity_id="test-user-001",
        policy=policy,
        started_at=started_at,
        expires_at=expires_at,
        credits_remaining=(
            credits_remaining if credits_remaining is not None else policy.complimentary_credits
        ),
        state=state,
        deactivated_at=deactivated_at,
    )


# --------------------------------------------------------------------------- #
# AC-7: configuration validation (SPEC-120726-a70f @AC-7)
# --------------------------------------------------------------------------- #


class TestTrialPolicyConfigValidation:
    """Rejects structurally invalid configurations at load time."""

    @pytest.mark.ac("SPEC-120726-a70f/AC-7")
    def test_rejects_zero_duration(self) -> None:
        with pytest.raises(ValidationError, match="duration_days"):
            TrialPolicyConfig(
                duration_days=0,
                complimentary_credits=100_000,
            )

    def test_rejects_negative_duration(self) -> None:
        with pytest.raises(ValidationError, match="duration_days"):
            TrialPolicyConfig(
                duration_days=-1,
                complimentary_credits=100_000,
            )

    @pytest.mark.ac("SPEC-120726-a70f/AC-7")
    def test_rejects_zero_credits(self) -> None:
        with pytest.raises(ValidationError, match="complimentary_credits"):
            TrialPolicyConfig(
                duration_days=14,
                complimentary_credits=0,
            )

    def test_rejects_negative_credits(self) -> None:
        with pytest.raises(ValidationError, match="complimentary_credits"):
            TrialPolicyConfig(
                duration_days=14,
                complimentary_credits=-100,
            )

    @pytest.mark.ac("SPEC-120726-a70f/AC-7")
    def test_rejects_per_run_cap_exceeding_total(self) -> None:
        with pytest.raises(ValidationError, match="per_run_cap"):
            TrialPolicyConfig(
                duration_days=14,
                complimentary_credits=100_000,
                per_run_cap=200_000,
            )

    def test_accepts_per_run_cap_equal_to_total(self) -> None:
        policy = TrialPolicyConfig(
            duration_days=14,
            complimentary_credits=100_000,
            per_run_cap=100_000,
        )
        assert policy.per_run_cap == 100_000

    def test_accepts_none_per_run_cap(self) -> None:
        policy = TrialPolicyConfig(
            duration_days=14,
            complimentary_credits=100_000,
            per_run_cap=None,
        )
        assert policy.per_run_cap is None

    @pytest.mark.ac("SPEC-120726-a70f/AC-7")
    def test_rejects_zero_max_trials(self) -> None:
        with pytest.raises(ValidationError, match="max_trials_per_identity"):
            TrialPolicyConfig(
                duration_days=14,
                complimentary_credits=100_000,
                max_trials_per_identity=0,
            )

    def test_coerces_model_tiers_from_list(self) -> None:
        policy = TrialPolicyConfig(
            duration_days=14,
            complimentary_credits=100_000,
            restricted_model_tiers=["free", "basic"],
        )
        assert policy.restricted_model_tiers == frozenset({"free", "basic"})

    @pytest.mark.ac("SPEC-120726-a70f/AC-7")
    def test_rejects_invalid_model_tiers_type(self) -> None:
        with pytest.raises(TypeError, match="restricted_model_tiers"):
            TrialPolicyConfig(
                duration_days=14,
                complimentary_credits=100_000,
                restricted_model_tiers="free",  # type: ignore[arg-type]
            )


# --------------------------------------------------------------------------- #
# AC-1: trial activation (SPEC-120726-a70f @AC-1)
# --------------------------------------------------------------------------- #


class TestTrialActivation:
    """A trial activates with parameterized values from the policy."""

    @pytest.mark.ac("SPEC-120726-a70f/AC-1")
    def test_activation_sets_correct_expiry(self) -> None:
        policy = default_trial_policy(duration_days=30)
        started_at = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
        expires_at = compute_expiry(started_at, policy)
        assert expires_at == datetime(2027, 1, 31, 0, 0, tzinfo=UTC)

    @pytest.mark.ac("SPEC-120726-a70f/AC-1")
    def test_activation_with_one_day_duration(self) -> None:
        policy = TrialPolicyConfig(
            duration_days=1,
            complimentary_credits=50_000,
        )
        started_at = datetime(2027, 3, 1, 10, 0, tzinfo=UTC)
        expires_at = compute_expiry(started_at, policy)
        assert expires_at == datetime(2027, 3, 2, 10, 0, tzinfo=UTC)

    @pytest.mark.ac("SPEC-120726-a70f/AC-1")
    def test_fresh_trial_is_active_with_full_credits(self) -> None:
        trial = _make_trial(started_days_ago=0)
        assert trial.is_active
        assert trial.has_credits
        assert trial.credits_remaining == trial.policy.complimentary_credits


# --------------------------------------------------------------------------- #
# AC-2: credit exhaustion (SPEC-120726-a70f @AC-2)
# --------------------------------------------------------------------------- #


class TestCreditExhaustion:
    """A trial whose credit balance reaches zero is exhausted."""

    @pytest.mark.ac("SPEC-120726-a70f/AC-2")
    def test_zero_credits_is_exhausted(self) -> None:
        trial = _make_trial(credits_remaining=0)
        assert is_credit_exhausted(trial)

    def test_one_credit_remaining_is_not_exhausted(self) -> None:
        trial = _make_trial(credits_remaining=1)
        assert not is_credit_exhausted(trial)

    @pytest.mark.ac("SPEC-120726-a70f/AC-2")
    def test_exhausted_trial_deactivation(self) -> None:
        trial = _make_trial(credits_remaining=0)
        should_deactivate, reason = check_deactivation(trial)
        assert should_deactivate
        assert reason == "credit_exhausted"

    @pytest.mark.ac("SPEC-120726-a70f/AC-2")
    def test_exhaustion_takes_precedence_over_expiry(self) -> None:
        """Even if time has expired, credit exhaustion is reported first."""
        policy = default_trial_policy(duration_days=7, grace_period_days=0)
        trial = _make_trial(
            policy=policy,
            credits_remaining=0,
            started_days_ago=10,
        )
        should_deactivate, reason = check_deactivation(trial, now=_REF_NOW)
        assert should_deactivate
        assert reason == "credit_exhausted"


# --------------------------------------------------------------------------- #
# AC-3: time expiry and grace-period handling (SPEC-120726-a70f @AC-3)
# --------------------------------------------------------------------------- #


class TestTimeExpiry:
    """A trial whose calendar window has ended is time-expired."""

    @pytest.mark.ac("SPEC-120726-a70f/AC-3")
    def test_trial_expired_after_duration(self) -> None:
        policy = default_trial_policy(duration_days=14)
        trial = _make_trial(policy=policy, started_days_ago=15)
        assert is_time_expired(trial, now=_REF_NOW)

    def test_trial_not_expired_within_duration(self) -> None:
        policy = default_trial_policy(duration_days=14)
        trial = _make_trial(policy=policy, started_days_ago=7)
        assert not is_time_expired(trial, now=_REF_NOW)

    def test_trial_expired_at_exact_boundary(self) -> None:
        policy = default_trial_policy(duration_days=14)
        trial = _make_trial(policy=policy, started_days_ago=14)
        assert is_time_expired(trial, now=_REF_NOW)

    @pytest.mark.ac("SPEC-120726-a70f/AC-3")
    def test_expired_trial_with_credits_state(self) -> None:
        """A time-expired trial with remaining credits enters EXPIRED_WITH_CREDIT."""
        policy = default_trial_policy(duration_days=14, grace_period_days=0)
        trial = _make_trial(
            policy=policy,
            credits_remaining=50_000,
            started_days_ago=15,
        )
        assert compute_state(trial, now=_REF_NOW) is TrialState.EXPIRED_WITH_CREDIT

    @pytest.mark.ac("SPEC-120726-a70f/AC-3")
    def test_expired_trial_without_credits_state(self) -> None:
        policy = default_trial_policy(duration_days=14, grace_period_days=0)
        trial = _make_trial(
            policy=policy,
            credits_remaining=0,
            started_days_ago=15,
        )
        assert compute_state(trial, now=_REF_NOW) is TrialState.CREDIT_EXHAUSTED

    @pytest.mark.ac("SPEC-120726-a70f/AC-4")
    def test_expired_past_grace_period_deactivates(self) -> None:
        policy = default_trial_policy(duration_days=14, grace_period_days=3)
        trial = _make_trial(
            policy=policy,
            credits_remaining=50_000,
            started_days_ago=18,  # 14 + 3 + 1 = past grace
        )
        should_deactivate, reason = check_deactivation(trial, now=_REF_NOW)
        assert should_deactivate
        assert reason == "expired"

    @pytest.mark.ac("SPEC-120726-a70f/AC-3")
    @pytest.mark.ac("SPEC-120726-a70f/AC-4")
    def test_expired_within_grace_period_does_not_deactivate(self) -> None:
        policy = default_trial_policy(duration_days=14, grace_period_days=3)
        trial = _make_trial(
            policy=policy,
            credits_remaining=50_000,
            started_days_ago=16,  # 14 + 2 = within grace
        )
        should_deactivate, _reason = check_deactivation(trial, now=_REF_NOW)
        assert not should_deactivate


# --------------------------------------------------------------------------- #
# Lifecycle state computation (terminal states are preserved, not AC-bound)
# --------------------------------------------------------------------------- #


class TestStateComputation:
    """The state machine is derived from time and credit evidence."""

    def test_active_trial(self) -> None:
        trial = _make_trial(started_days_ago=1, credits_remaining=50_000)
        assert compute_state(trial, now=_REF_NOW) is TrialState.ACTIVE

    def test_deactivated_state_is_preserved(self) -> None:
        trial = _make_trial(
            state=TrialState.DEACTIVATED,
            credits_remaining=50_000,
            started_days_ago=1,
        )
        assert compute_state(trial, now=_REF_NOW) is TrialState.DEACTIVATED

    def test_revoked_state_is_preserved(self) -> None:
        trial = _make_trial(
            state=TrialState.REVOKED,
            credits_remaining=50_000,
            started_days_ago=1,
        )
        assert compute_state(trial, now=_REF_NOW) is TrialState.REVOKED


# --------------------------------------------------------------------------- #
# AC-5: renewal eligibility (SPEC-120726-a70f @AC-5)
# --------------------------------------------------------------------------- #


class TestRenewalEligibility:
    """Renewal checks max_trials, cooldown, and prior trial state."""

    @pytest.mark.ac("SPEC-120726-a70f/AC-5")
    def test_eligible_after_cooldown(self) -> None:
        policy = default_trial_policy(
            duration_days=14,
            renewal_cooldown_days=90,
            max_trials_per_identity=2,
        )
        now = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
        # Trial deactivated 100 days ago, well past 90-day cooldown
        deactivated_at = now - timedelta(days=100)
        started_at = deactivated_at - timedelta(days=14)
        prior = TrialEntitlement(
            identity_id="user-1",
            policy=policy,
            started_at=started_at,
            expires_at=compute_expiry(started_at, policy),
            credits_remaining=0,
            state=TrialState.DEACTIVATED,
            deactivated_at=deactivated_at,
        )
        eligible, reason = check_renewal_eligibility(prior, trials_completed=1, now=now)
        assert eligible
        assert reason == "eligible"

    @pytest.mark.ac("SPEC-120726-a70f/AC-5")
    def test_ineligible_during_cooldown(self) -> None:
        policy = default_trial_policy(
            duration_days=14,
            renewal_cooldown_days=90,
            max_trials_per_identity=2,
        )
        now = datetime(2027, 4, 1, 12, 0, tzinfo=UTC)
        # Trial deactivated only 30 days ago — still within 90-day cooldown
        deactivated_at = now - timedelta(days=30)
        started_at = deactivated_at - timedelta(days=14)
        prior = TrialEntitlement(
            identity_id="user-1",
            policy=policy,
            started_at=started_at,
            expires_at=compute_expiry(started_at, policy),
            credits_remaining=0,
            state=TrialState.DEACTIVATED,
            deactivated_at=deactivated_at,
        )
        eligible, reason = check_renewal_eligibility(prior, trials_completed=1, now=now)
        assert not eligible
        assert "cooldown" in reason

    @pytest.mark.ac("SPEC-120726-a70f/AC-5")
    def test_ineligible_when_max_trials_reached(self) -> None:
        policy = default_trial_policy(max_trials_per_identity=1)
        trial = _make_trial(
            policy=policy,
            started_days_ago=200,
            credits_remaining=0,
            deactivated_at=datetime(2027, 1, 1, tzinfo=UTC),
        )
        eligible, reason = check_renewal_eligibility(trial, trials_completed=1)
        assert not eligible
        assert reason == "max_trials_reached"

    @pytest.mark.ac("SPEC-120726-a70f/AC-5")
    def test_ineligible_when_prior_still_active(self) -> None:
        policy = default_trial_policy(
            duration_days=30,
            renewal_cooldown_days=0,
            max_trials_per_identity=2,
        )
        # Trial started 5 days ago — still active
        trial = _make_trial(policy=policy, started_days_ago=5, credits_remaining=50_000)
        eligible, reason = check_renewal_eligibility(trial, trials_completed=0, now=_REF_NOW)
        assert not eligible
        assert reason == "prior_trial_still_active"

    @pytest.mark.ac("SPEC-120726-a70f/AC-5")
    def test_eligible_after_expired_trial_no_deactivation(self) -> None:
        """A trial that expired naturally (no explicit deactivation) uses expires_at."""
        policy = default_trial_policy(
            duration_days=14,
            renewal_cooldown_days=0,
            max_trials_per_identity=2,
        )
        # Trial expired 10 days ago (started 24 days ago, duration 14)
        trial = _make_trial(
            policy=policy,
            started_days_ago=24,
            credits_remaining=0,
        )
        eligible, reason = check_renewal_eligibility(trial, trials_completed=1, now=_REF_NOW)
        assert eligible
        assert reason == "eligible"


# --------------------------------------------------------------------------- #
# AC-6: abuse controls (SPEC-120726-a70f @AC-6)
# --------------------------------------------------------------------------- #


class TestAbuseControls:
    """Fingerprint-based abuse gate enforcement."""

    @pytest.mark.ac("SPEC-120726-a70f/AC-6")
    def test_gate_disabled_returns_non_abusive(self) -> None:
        policy = default_trial_policy(enforce_fingerprint=False)
        is_abusive, reason = check_fingerprint_abuse(policy, fingerprint_activations=100)
        assert not is_abusive
        assert reason == "fingerprint_enforcement_disabled"

    @pytest.mark.ac("SPEC-120726-a70f/AC-6")
    def test_within_limits_is_not_abusive(self) -> None:
        policy = default_trial_policy(
            enforce_fingerprint=True,
            max_activations_per_fingerprint=3,
        )
        is_abusive, reason = check_fingerprint_abuse(policy, fingerprint_activations=2)
        assert not is_abusive
        assert reason == "within_limits"

    @pytest.mark.ac("SPEC-120726-a70f/AC-6")
    def test_at_limit_is_abusive(self) -> None:
        policy = default_trial_policy(
            enforce_fingerprint=True,
            max_activations_per_fingerprint=2,
            fingerprint_window_days=30,
        )
        is_abusive, reason = check_fingerprint_abuse(policy, fingerprint_activations=2)
        assert is_abusive
        assert "fingerprint_limit_reached" in reason

    @pytest.mark.ac("SPEC-120726-a70f/AC-6")
    def test_above_limit_is_abusive(self) -> None:
        policy = default_trial_policy(
            enforce_fingerprint=True,
            max_activations_per_fingerprint=2,
        )
        is_abusive, _reason = check_fingerprint_abuse(policy, fingerprint_activations=5)
        assert is_abusive


# --------------------------------------------------------------------------- #
# Default factory
# --------------------------------------------------------------------------- #


class TestDefaultFactory:
    """``default_trial_policy`` builds a consistent example configuration."""

    def test_default_is_valid(self) -> None:
        policy = default_trial_policy()
        assert policy.duration_days == 14
        assert policy.complimentary_credits == 100_000
        assert policy.per_run_cap == 5_000
        assert policy.restricted_model_tiers == frozenset({"free"})

    def test_overrides_work(self) -> None:
        policy = default_trial_policy(duration_days=7, complimentary_credits=50_000)
        assert policy.duration_days == 7
        assert policy.complimentary_credits == 50_000
        # Non-overridden values stay at defaults
        assert policy.per_run_cap == 5_000
