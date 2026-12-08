---
id: ADR-120826-9a74
title: "Spendable balance, lifetime earned, lifetime used and reputation are four quantities, and only the owner may link them"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-08
substrate:
  - maistro-engine#ADR-120826-9a71
  - maistro-engine#ADR-100826-c0e1
implements: []
related:
  - maistro-engine#ADR-120826-9a73
  - maistro-engine#ADR-100126-5445
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
tests:
  - packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py::test_no_decision_gated_commercial_values_are_banked_in_production
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-08
---

# ADR-120826-9a74: Spendable balance, lifetime earned, lifetime used and reputation are four quantities, and only the owner may link them

Resolves decision #2710 (D3) for epic #2704 to the limit of what may be decided without the
owner: the four quantities are separated and their separation is enforced, and the one open
question — whether referral credits advance lifetime capability tiers — is recorded as open with
both answers and their consequences, because choosing one is a commercial decision, not an
engineering inference.

Consumers gated: #2723 (B7 settlement, which must know which counter a reversal touches) and
#2726 (B8 certification).

## Context

The question arrives the moment a credit exists. A referral reward is a balance; balances get
spent. Whether the same number also *earns* standing forever is what "lifetime progression"
means, and it has an irreversible direction: granting lifetime credit is trivially visible and
cannot be quietly taken back from people who planned around it, while refusing it later is a
retroactive demotion.

What exists in the engine today is a false friend, and it is worth stating before any slice
touches it. `tier` is one of the most crowded names in the tree — 1 127 identifier occurrences
across 139 distinct names in the production files — and not one is a customer standing:
`CoreMemoryTier`/`MemoryTier` are the seven memory-weight tiers of
[`ADR-013`](ADR-013-memory-types.md), `TrustTier`/`ADAPTER_TRUST_TIER` are trust, `execution_tier`/`IsolationTier` are sandbox isolation, `ModelTier`/`TIER_MODELS` are provider
routing, `ExtensionRiskTier` is skill vetting, and `is_free_tier`
(`packages/maistro-core/src/maistro/quota/verify.py:53`) is **our own OpenRouter provider
account's** purchase history, not a customer's plan.

That last one deserves the emphasis, because it is a live precedent for the very shape #2710 is
asked to decide: `verify.py:55` already selects a request-per-day cap from lifetime payment
history (`FREE_MODEL_RPD_NO_CREDITS` vs `FREE_MODEL_RPD_WITH_CREDITS`). A commercial-tier
decision that does not name its difference from that provider-facing rule will be read as
confirming it. A slice reaching for `TIER_THRESHOLD` or `FREE_TIER_*` here is not implementing a
product concept; it is colliding with six existing ones. This is also why the commercial token
list in `test_m7_commercial_boundary.py` deliberately excludes `tier`.

The adjacent risk #2710's scope names explicitly is conflation with contributor reputation —
the place where a payment would buy standing in the engineering loop. `ADR-100126-5445` decided
that a learning promotes on evidence, not on hits; the same posture applies to authority derived
from contribution.

## Decision

**Four quantities, four fields, never a single number with overloaded meaning.**

| Quantity | Question it answers | Mutated by |
|---|---|---|
| spendable balance | what can be consumed now | grants, spends, settlement, reversal |
| lifetime earned | what was ever credited | settlement only if the owner links them (**open**) |
| lifetime used | what was ever consumed | spends only |
| reputation / standing | whose judgement is trusted | evidence, never payment (`ADR-100126-5445` posture) |

**Reputation is never advanced by money.** A referral reward moves balances. It may not raise a
trust tier, an approval weight, a contributor standing, or any authorization input. This half of
the decision is derivable from accepted repo posture rather than from commercial preference, and
so it is fixed here.

**A reversal posts a compensating entry; it never rewrites history.** A refund or chargeback
adjusts the spendable balance and the counter(s) the ratified progression rule names, under the
same qualification identity, and leaves both the original settlement and the reversal visible.
No second "correction" identity is minted — this is the property #2723's exactly-once claim rests
on.

**The open choice, with its stakes recorded rather than taken.**

- *Option A — spendable only.* Referral credits buy capacity, never standing. Tier progression
  stays a pure function of what the customer actually did. Cost: a long-tenured customer referred
  many times looks no different from one referred once, which may or may not be what the brand
  wants.
- *Option B — credits also advance lifetime earned.* Referral is a growth lever with permanent
  effect. Cost: tier thresholds become inflationary as the referral program scales, so thresholds
  must be defined against the *earned* counter only, and reversal semantics must be pinned
  (does an un-qualified referral demote a tier the customer already climbed?). This option cannot
  be adopted without also ratifying a reversal rule; adopting it silently is how a program ends up
  unable to honour its own refunds.

Either way, three invariants hold and are testable: tier evaluation reads exactly one named
counter; reversal semantics are defined for that counter before the first settlement lands; and
reputation is not among the quantities any commercial event can move.

## Parameterized acceptance examples

`R` = ratified reward value; `E` = the ratified lifetime-earned rule (Option A or B).

As in `ADR-120826-9a73`, these behavioral contracts are declared rather than
measured: front matter claims `boundary` only, and the counters, the compensating
entry and the tier rule get their evidence from #2723's settlement conformance
suite once a settlement exists to conform.

1. Settle one reward → spendable balance +R; lifetime used unchanged; reputation unchanged.
2. Spend down to zero → lifetime used reflects the spend; spendable is zero; lifetime earned is
   unchanged by spending.
3. Reconcile a chargeback of a settled reward → one compensating entry, balances adjusted, and
   lifetime counters move exactly as `E` requires — never more than once for the same event.
4. Under Option A, `E` is a no-op: a reward, and its reversal, leave tier progression untouched.
5. Under Option B, a reversal of a qualifying referral must produce the same counter state whether
   it arrives before or after the customer's next unrelated settlement.
6. A customer with the largest possible referral credit total holds no capability that a
   zero-credit customer of the same subscription lacks, unless the entitlement was paid for —
   standing is not for sale.

## Consequences

- Counters are distinct columns, not derived views of one balance, so reporting is unambiguous and
  #2726's economics can distinguish "spent" from "earned".
- Reversal semantics under Option B are genuinely hard, and this record's job is to say so before
  a refund is discovered in production rather than after.
- Keeping `tier` out of commercial vocabulary avoids a collision with `execution_tier` /
  `TrustTier`; if a product tier concept is later wanted, it needs its own ratified name.

## Open — owner ratification required

| Item | Status |
|---|---|
| Does a referral reward advance lifetime earned (Option A vs B)? | **unset — #2710** |
| Lifetime capability tier thresholds, and which counter they read | **unset — #2710** |
| Reversal rule under Option B (demotion, floor, or grandfathering) | **unset — #2710** |
| Whether free/trial credits and referral credits share one counter | **unset — #2710** |

Fixed here rather than left open: the four-quantity separation, compensating-entry reversal, and
"payment never moves reputation".

## Out of scope

- Reward value and qualification timing (`ADR-120826-9a73`).
- The settlement adapter and its conformance suite (#2723).
- Contributor reputation design, which lives in the improvement loop (`ADR-100126-5445`).

## Links

- Decision issue: #2710 (D3) · Epic: #2704
- Gates: #2723, #2726
- Ownership record: `ADR-120826-9a71` · Qualification: `ADR-120826-9a73`
