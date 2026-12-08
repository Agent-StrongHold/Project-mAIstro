---
inventory-delta:
  packages/maistro-core/tests: +38
---
# Trial policy configuration and acceptance examples (+38)

Issue #2708 requires a durable owner decision on trial duration, complimentary
credits, and temporary entitlements. The decision is recorded in
`ADR-120726-a70e` and `SPEC-120726-a70f`; this test suite proves the
parameterized acceptance examples against the `TrialPolicyConfig` type.

## What moved and why

The delta lands on `packages/maistro-core/tests` — that is the gated suite
(the only entry in `check-suite-inventory.py`'s `RECIPES` covering this
tree), and pytest collects `tests/policy/` recursively beneath it. A
`packages/maistro-core/tests/policy` key names no collection recipe, so a
delta recorded against it is ungated (the gate rejects it outright).

The 38 tests in `packages/maistro-core/tests/policy/test_trial_policy.py`
cover seven acceptance criteria from `SPEC-120726-a70f`:

- **AC-7 (configuration validation):** 10 tests assert that structurally
  invalid configurations (zero duration, zero/negative credits, per-run cap
  exceeding total, zero max-trials, non-iterable model tiers) raise
  `ValidationError` or `TypeError` at load time.
- **AC-1 (activation):** 3 tests assert that activation with parameterized
  `duration_days` and `complimentary_credits` produces the correct expiry,
  initial balance, and active state.
- **AC-2 (credit exhaustion):** 4 tests assert that zero credits triggers
  `CREDIT_EXHAUSTED` state and that exhaustion takes precedence over time
  expiry.
- **AC-3/AC-4 (time expiry and grace period):** 7 tests assert the expiry
  boundary, `EXPIRED_WITH_CREDIT` state for time-expired trials with residual
  credits, grace-period deferral of deactivation, and grace-period expiry.
- **AC-5 (state computation):** 3 tests assert that the lifecycle state is
  derived from time and credit evidence, and that terminal states
  (`DEACTIVATED`, `REVOKED`) are preserved.
- **AC-5 (renewal eligibility):** 5 tests assert the three-condition renewal
  check: lifetime grant cap, cooldown period, and prior-trial state.
- **AC-6 (abuse controls):** 4 tests assert the fingerprint gate with and
  without enforcement enabled, at/within/above the activation limit.
- **Default factory:** 2 tests assert that `default_trial_policy()` produces
  a valid example configuration and that overrides work correctly.

All timestamps use a fixed `_REF_NOW` reference to ensure deterministic
behaviour without wall-clock dependencies.
