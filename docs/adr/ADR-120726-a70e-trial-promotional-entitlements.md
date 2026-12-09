---
id: ADR-120726-a70e
title: "Trial and promotional entitlements are configuration-driven policy with no hard-coded values"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-07
# accepted: YYYY-MM-DD  # owner ratification pending
substrate:
  - maistro-engine#ADR-100826-c0e1
  - maistro-engine#ADR-083026-56ee
implements: []
related:
  - maistro-engine#SPEC-100826-c0e1
  - maistro-engine#SPEC-120726-a70f
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/policy/test_trial_policy.py
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-07
---

# ADR-120726-a70e: Trial and promotional entitlements are configuration-driven policy with no hard-coded values

## Context

Issue #2708 requires a durable owner decision on trial duration, complimentary
credits, and temporary entitlements. The existing codebase provides:

- A **coin ledger** (ADR-100826-c0e1, #827) that records spend in microchips
  with Run-scoped idempotency (`charge_key`) and audit correlation
  (`request_id`);
- A **quota tracker** (`QuotaTracker` protocol, `maistro.protocols.quota`)
  that records provider-level token usage per billing cycle;
- A **stateful policy engine** (`maistro.policy.engine`) that enforces
  cumulative budgets, velocity limits, and forbidden-order rules.

No trial policy exists today. The gap: there is no configuration type, no
ratified parameter set, and no defined relationship between trial credit
spend and the coin ledger's idempotency contract.

Issue #2715 ("Implement trial and promotional entitlement policies") is the
downstream implementation consumer.

## Decision

**Trial and promotional entitlements are a configuration-driven policy with
no hard-coded speculative values.** The policy is expressed as a single
`TrialPolicyConfig` (Pydantic model) capturing every tunable dimension:
duration, complimentary credits, per-Run cap, model-tier restriction, grace
period, renewal/eligibility, and abuse controls.

**All parameter values are owner-configurable; none are hard-coded defaults
in production paths.** `default_trial_policy()` exists as an internal test
fixture whose values are explicitly labelled as examples, never as ratified
policy. Production deployments load values from the configuration source of
truth (database, environment, or operator-supplied config).

**Trial credit spend follows the coin-ledger contract (ADR-100826-c0e1).**
A trial activation is a scoped balance within the same microchip denomination
the coin ledger uses. Deductions from the trial balance carry the same
`charge_key` (canonical Run id) and `request_id` (audit correlation) fields;
a retried charge against an exhausted trial balance follows the same
"record nothing, return the original receipt" rule.

**Trial state is derived, not stored.** The lifecycle state machine
(`TrialState` enum) is recomputed at every enforcement decision from two
pieces of evidence — current time versus expiry, and remaining credits versus
zero — plus any explicit terminal state (deactivated, revoked). No caller
trusts a stored status field.

**Expiry enforcement uses a grace period extension.** When `grace_period_days
> 0`, a time-expired trial retains residual credit spendability for the grace
window. The grace period extends the *spend window*, not the trial window —
renewal-eligibility checks use `expires_at`, not `expires_at + grace`.

**Renewal eligibility is identity-scoped.** A new trial is granted only when
all three conditions hold: the lifetime grant cap has not been reached, the
cooldown period has elapsed since the prior trial's deactivation (or natural
expiry), and the prior trial is no longer active.

**Abuse controls are a fingerprint gate with an explicit enable toggle.**
When `enforce_fingerprint` is `True`, trial activation requires a verified
identity fingerprint and the gate rejects activations that exceed
`max_activations_per_fingerprint` within the sliding
`fingerprint_window_days` window. When `False`, the gate is disabled and
activations are identity-only.

### Sub-decisions

**Per-Run cap is optional.** `per_run_cap=None` means no per-Run limit on
complimentary credit spend. When set, it caps the maximum microchips any
single canonical Run may charge against the trial balance.

**Model-tier restriction is additive.** An empty `restricted_model_tiers`
means unrestricted; a non-empty set limits the trial to the named tiers. The
restriction is enforced at charge time, not at activation.

**Configuration validation rejects structurally invalid policies at load
time.** A `duration_days` of zero, a `complimentary_credits` of zero, a
`per_run_cap` exceeding `complimentary_credits`, or a `max_trials_per_identity`
of zero all raise `ValidationError` before any trial can be activated.

## Interface

```python
# Configuration model
class TrialPolicyConfig(BaseModel):
    duration_days: int                    # ge=1
    complimentary_credits: int            # gt=0
    per_run_cap: int | None = None        # ge=0, le=complimentary_credits
    restricted_model_tiers: frozenset[str]
    grace_period_days: int = 0            # ge=0
    renewal_cooldown_days: int = 0        # ge=0
    max_trials_per_identity: int = 1      # ge=1
    conversion_window_days: int = 0       # ge=0
    max_activations_per_fingerprint: int = 1  # ge=1
    fingerprint_window_days: int = 30     # ge=1
    enforce_fingerprint: bool = False

# Lifecycle state
class TrialState(StrEnum):
    ACTIVE = "active"
    CREDIT_EXHAUSTED = "credit_exhausted"
    EXPIRED = "expired"
    EXPIRED_WITH_CREDIT = "expired_with_credit"
    DEACTIVATED = "deactivated"
    REVOKED = "revoked"

# Runtime trial
@dataclass(frozen=True)
class TrialEntitlement:
    identity_id: str
    policy: TrialPolicyConfig
    started_at: datetime
    expires_at: datetime
    credits_remaining: int
    state: TrialState
    deactivated_at: datetime | None
    deactivation_reason: str | None

# Enforcement functions
def compute_expiry(started_at, policy) -> datetime
def compute_state(trial, now=None) -> TrialState
def check_deactivation(trial, now=None) -> tuple[bool, str]
def check_renewal_eligibility(prior, trials_completed, now=None) -> tuple[bool, str]
def check_fingerprint_abuse(policy, fingerprint_activations) -> tuple[bool, str]
```

## Acceptance criteria

- **Behavioral contracts:** the parameterized acceptance examples in
  SPEC-120726-a70f assert correct behaviour for activation, credit exhaustion,
  time expiry, grace-period handling, renewal eligibility, and abuse controls
  against the `TrialPolicyConfig` type above.
- **Configuration validation:** a `TrialPolicyConfig` with structurally
  invalid values (zero duration, negative credits, per-run cap exceeding
  total) raises `ValidationError` at load time.

## Test plan

| Test | Type | Covers |
|---|---|---|
| `tests/policy/test_trial_policy.py::TestTrialPolicyConfigValidation` | boundary / unit | Configuration validation rejects invalid values |
| `tests/policy/test_trial_policy.py::TestTrialActivation` | behavioral / unit | Activation with parameterized policy values |
| `tests/policy/test_trial_policy.py::TestCreditExhaustion` | behavioral / unit | Credit exhaustion and enforcement |
| `tests/policy/test_trial_policy.py::TestTimeExpiry` | behavioral / unit | Time expiry and grace period |
| `tests/policy/test_trial_policy.py::TestStateComputation` | behavioral / unit | Lifecycle state derivation from evidence |
| `tests/policy/test_trial_policy.py::TestRenewalEligibility` | behavioral / unit | Renewal eligibility and cooldown |
| `tests/policy/test_trial_policy.py::TestAbuseControls` | behavioral / unit | Fingerprint-based abuse gate |

## Dependencies

- ADR-100826-c0e1 (coin-ledger billing identity) — trial credit deduction uses the same idempotency contract.
- #2715 (implement trial and promotional entitlement policies) — downstream consumer of this decision.

## Out of scope

- **Stronghold multi-tenant billing integration** — the coin ledger adapter owns schema and migrations; this ADR defines engine-side policy, not persistence.
- **Promotional campaigns beyond trial** — promotional credits share the `TrialPolicyConfig` type but campaign-specific rules (seasonal windows, cohort targeting) are separate decisions.
- **UI or operator-dashboard changes** — configuration UI is downstream.
- **Fingerprint implementation** — what constitutes a "fingerprint" (device hash, IP, composite) is owned by the identity subsystem; this ADR only consumes the count.

## Links

- Issue: #2708
- Implementation issue: #2715
- Parent epic: #2704
- Coin ledger: ADR-100826-c0e1, SPEC-100826-c0e1
