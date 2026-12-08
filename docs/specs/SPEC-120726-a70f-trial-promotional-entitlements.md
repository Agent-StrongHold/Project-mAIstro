---
id: SPEC-120726-a70f
title: "Trial and promotional entitlement policy — parameterized configuration and acceptance examples"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-07
# accepted: YYYY-MM-DD  # owner ratification pending
history:
  - status: Proposed
    date: 2026-12-07
substrate:
  - maistro-engine#ADR-100826-c0e1
  - maistro-engine#ADR-083026-56ee
implements:
  - maistro-engine#ADR-120726-a70e
related:
  - maistro-engine#SPEC-100826-c0e1
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/policy/test_trial_policy.py
ac-modules:
  AC-1: maistro.policy.trial
  AC-2: maistro.policy.trial
  AC-3: maistro.policy.trial
  AC-4: maistro.policy.trial
  AC-5: maistro.policy.trial
  AC-6: maistro.policy.trial
  AC-7: maistro.policy.trial
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-120726-a70f: Trial and promotional entitlement policy — parameterized configuration and acceptance examples

## Context

ADR-120726-a70e records the decision: trial and promotional entitlements are
a configuration-driven policy with no hard-coded values. This spec states
what has to be true for that decision to count as done, and what the
parameterized acceptance examples look like.

The starting state, verified against `develop` at `157f1360`:

- No trial policy type exists in the engine;
- The coin ledger (ADR-100826-c0e1, SPEC-100826-c0e1) records spend in
  microchips with Run-scoped idempotency but has no concept of a trial
  balance;
- The stateful policy engine (`maistro.policy.engine`) enforces cumulative
  budgets and velocity limits but has no trial-specific rules.

Issue #2715 ("Implement trial and promotional entitlement policies") is the
downstream implementation consumer. Issue #827 is the coin-ledger billing
contract.

## Goals

- `maistro.policy.trial` defines `TrialPolicyConfig`, a Pydantic-validated
  configuration model whose fields capture every tunable dimension of a trial
  programme: duration, complimentary credits, per-Run cap, model-tier
  restriction, grace period, renewal/eligibility, and abuse controls.
- The lifecycle state machine (`TrialState`) is derived from time and credit
  evidence at every decision point; no stored status field is trusted.
- Expiry enforcement correctly handles the grace-period extension: a
  time-expired trial retains residual credit spendability for
  `grace_period_days`, but renewal eligibility uses `expires_at`, not
  `expires_at + grace`.
- Renewal eligibility is identity-scoped: lifetime grant cap, cooldown
  period, and prior-trial state are all checked.
- Abuse controls provide a fingerprint gate with an explicit enable toggle.
- Configuration validation rejects structurally invalid policies at load time
  before any trial can be activated.
- All parameter values are owner-configurable; no hard-coded speculative
  defaults ship in production paths. `default_trial_policy()` exists as an
  internal test fixture with explicitly-labelled example values.

## Non-goals

- Implementing the database schema, migration, or persistence for trial
  configuration or entitlement state — that is #2715's concern.
- Defining what constitutes an "identity fingerprint" — the identity
  subsystem owns that; this spec only consumes the activation count.
- Promotional campaign rules beyond trial (seasonal windows, cohort
  targeting) — those share the `TrialPolicyConfig` type but are separate
  decisions.
- UI or operator-dashboard changes for trial configuration.

## Acceptance Criteria

```gherkin
Feature: A trial activates, spends, expires, and renews under parameterized policy

  @AC-1
  Scenario: Trial activation with parameterized policy values
    Given a TrialPolicyConfig with duration_days=D and complimentary_credits=C
    When a trial is activated for an identity at time T
    Then the trial expires at T + D days
    And the initial credit balance equals C
    And the trial state is ACTIVE

  @AC-2
  Scenario: Credit exhaustion triggers deactivation
    Given an active trial with zero credits remaining
    When enforcement evaluates the trial state
    Then the state is CREDIT_EXHAUSTED
    And check_deactivation returns (True, "credit_exhausted")
    And credit exhaustion takes precedence over time expiry

  @AC-3
  Scenario: Time expiry and grace-period handling
    Given a trial whose time window has ended (now >= expires_at)
    When the trial has remaining credits and grace_period_days > 0
    Then the state is EXPIRED_WITH_CREDIT
    And deactivation is deferred until now >= expires_at + grace_period_days
    When the trial has no remaining credits
    Then the state is CREDIT_EXHAUSTED

  @AC-4
  Scenario: Grace-period boundary
    Given a trial with grace_period_days=3 and duration_days=14
    When now = started_at + 16 days (within grace)
    Then check_deactivation returns (False, "")
    When now = started_at + 18 days (past grace)
    Then check_deactivation returns (True, "expired")

  @AC-5
  Scenario: Renewal eligibility checks three conditions
    Given a prior trial that has ended (deactivated or expired)
    When trials_completed < max_trials_per_identity
    And now >= deactivation_time + renewal_cooldown_days
    Then the identity is eligible for a new trial
    When trials_completed >= max_trials_per_identity
    Then the identity is ineligible with reason "max_trials_reached"
    When now < deactivation_time + renewal_cooldown_days
    Then the identity is ineligible with reason containing "cooldown"

  @AC-6
  Scenario: Fingerprint-based abuse gate
    Given a TrialPolicyConfig with enforce_fingerprint=True
    And max_activations_per_fingerprint=2
    When fingerprint_activations < 2
    Then the gate returns (False, "within_limits")
    When fingerprint_activations >= 2
    Then the gate returns (True, reason containing "fingerprint_limit_reached")
    Given enforce_fingerprint=False
    Then the gate always returns (False, "fingerprint_enforcement_disabled")

  @AC-7
  Scenario: Configuration validation rejects invalid values
    When duration_days=0 or complimentary_credits=0
    Then TrialPolicyConfig raises ValidationError
    When per_run_cap > complimentary_credits
    Then TrialPolicyConfig raises ValidationError
    When max_trials_per_identity=0
    Then TrialPolicyConfig raises ValidationError
    When restricted_model_tiers receives a non-iterable type
    Then TrialPolicyConfig raises TypeError
```

## Migration and expiry handling

**Expiry model:** a trial's calendar window is `[started_at, expires_at)`
where `expires_at = started_at + timedelta(days=duration_days)`. The grace
period extends spendability but not the trial window: renewal-eligibility
checks use `expires_at`, not `expires_at + grace`.

**Credit exhaustion:** a trial with `credits_remaining <= 0` is in
`CREDIT_EXHAUSTED` state regardless of time. Deactivation check reports
credit exhaustion before time expiry.

**Grace period:** when `grace_period_days > 0`, a time-expired trial with
residual credits is in `EXPIRED_WITH_CREDIT` state and the spend window
remains open until `expires_at + grace_period_days`. After the grace period
elapses, `check_deactivation` returns `(True, "expired")`.

**Conversion window:** `conversion_window_days` defines how long after
trial end a paid conversion preserves residual credits. Zero means no
preservation. Implementation is #2715's concern; this spec only declares
the parameter.

**Configuration source:** production deployments load `TrialPolicyConfig`
from the configuration source of truth (database, environment, or
operator-supplied config). The `default_trial_policy()` factory is for
tests and internal tools only.

**Migration for existing users:** when trial policies are first deployed,
existing users who pre-date the trial system are not automatically enrolled.
Activation is explicit per identity. If a migration grants trials to
existing users, the migration specifies:
- the identity set (all existing users, or a named cohort);
- the policy values to apply (same `TrialPolicyConfig` structure);
- the `started_at` timestamp (migration execution time, not retroactive).

## Downstream adapter and schema requirements

Requirements for the trial entitlement adapter (Stronghold's PostgreSQL
implementation is the reference deployment). The engine never inspects the
schema.

1. **Trial activation creates one `TrialEntitlement` row** with the identity,
   the serialized policy, `started_at`, `expires_at`, and the initial credit
   balance. The row is keyed by `(identity_id, started_at)` to support the
   `max_trials_per_identity` check.

2. **Credit deduction follows the coin-ledger contract.** Each charge against
   the trial balance carries the same `charge_key` (canonical Run id) and
   `request_id` (audit correlation) fields as ADR-100826-c0e1. A retried
   charge against an exhausted trial balance follows the "record nothing,
   return the original receipt" rule.

3. **Per-Run cap enforcement** (when `per_run_cap` is set) is applied at
   charge time: if the charge would push the cumulative trial spend for one
   Run above `per_run_cap`, the charge is rejected.

4. **Model-tier restriction** (when `restricted_model_tiers` is non-empty)
   is applied at charge time: a charge against a model not in the permitted
   tiers is rejected.

5. **State derivation is never stored as authoritative.** The adapter may
   cache `TrialState` for read performance but must re-derive from
   `credits_remaining` and `now vs expires_at` at every enforcement decision.

## Links

- ADR: ADR-120726-a70e
- Implementation issue: #2715
- Parent epic: #2704
- Coin ledger: ADR-100826-c0e1, SPEC-100826-c0e1
- Issue: #2708
