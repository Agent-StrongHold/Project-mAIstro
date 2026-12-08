---
id: ADR-120826-d3e5
title: "Referral credits spend but never tier — lifetime capability tiers advance on net settled paid spend only"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-08
substrate:
  - maistro-engine#ADR-100826-c0e1
  - maistro-engine#ADR-083026-56ee
implements: []
related:
  - maistro-engine#SPEC-100826-c0e1
  - maistro-engine#SPEC-081226-a66b
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-08
    reason: durable decision record drafted for owner ratification; progress direction fixed by epic #2704 owner statement (2026-12-06) and issue #2710
---

# ADR-120826-d3e5: Referral credits spend but never tier — lifetime capability tiers advance on net settled paid spend only

Implements #2710 (D3, owner-decision issue under epic #2704). Ratification
prerequisite for #2723 (B7 settlement, whose acceptance criteria require
"balances and lifetime progression follow ratified policy"). Sibling
decisions: trial and promotional entitlements (#2708, D1), referral reward
amount and unit economics (#2709, D2), cross-repository commercial ownership
(#2711, D4).

## Context

Epic #2704 fixes the owner direction this decision builds on (2026-12-06): a
referrer is credited only after the referred customer completes one full paid
month; there is no reward for invitation, approval, free signup or trial; and
there is no reward for a refunded or charged-back qualifying payment —
reversals are reconciled later. What the epic deliberately leaves to this
record is **lifetime progression**: whether the credits a referrer earns
advance durable capability tiers, and what reversals do to progression.

Issue #2710 frames the decision as four quantities that must stay separate:

1. **Spendable credits** — what an account can spend;
2. **Lifetime earned/used counters** — cumulative amounts credited and spent;
3. **Contributor reputation** — standing in trust/reputation systems;
4. **Subscription entitlement** — the paid plan an account holds.

Surfaces that already exist and must not be conflated with commercial tier
progression:

- The **coin ledger** billing-identity contract (ADR-100826-c0e1, #827):
  engine-work spend in microchips, `charge_key`/`request_id` separation,
  server-controlled keys;
- The **provider-quota ledger** (#718, `QuotaTracker`) and **extension
  metering** (#977): provider/extension quota enforcement, distinct from any
  commercial credit;
- **Provider-definition trust tiers** (`maistro.security.trust`, t0–t4):
  trust in imported definitions, a security surface with no commercial input;
- Sibling policy decisions: trial/promotional credits are scoped microchip
  entitlements under configuration-driven policy (D1), and referral rewards
  are invoice credits equal to one full paid month of the referrer's plan,
  reversed on post-vesting chargeback (D2).

Referral reward *qualification* now exists in the tree
(`maistro.referral.qualification`, B6 #2718): it folds billing events into a
qualification decision and holds no balance, no earned counter and no tier.
No tier, lifetime-progression, or earned-counter logic exists anywhere in the
tree today. This record decides the policy before that implementation exists,
so B7 (#2723) never has to guess.

## Decision

**Referral credits never advance lifetime capability tiers. A capability
tier advances on exactly one quantity: the account's net lifetime settled
paid spend — subscription value actually paid through the canonical
commercial ledger and not reversed.** Earned credits of any source,
referral rewards included, are spendable value and nothing more.

The principle behind the clause: a referral reward is a **reversible,
fraud-exposed marketing event**, and a capability tier is a **durable
entitlement ladder**. Letting the first mint the second creates an
irreversible capability gain from a reversible economic event — the exact
conflation issue #2710 forbids. Reversal could then only be answered by
retroactively revoking capability (denying work already executed) or by
letting charged-back payments buy permanent capability. Both are worse than
never coupling them. Settled paid spend is the opposite kind of quantity:
irreversible by construction once not reversed, settlement-proven, and
already the epic's qualification unit.

### Earned-credit treatment: referrals vs other earned credits

Referral rewards are **spendable credits in the same commercial ledger as
every other earned credit, source-qualified so policy can treat each source
by its own rules** — one currency, one balance projection, per-source
eligibility and reversal semantics. They are not a parallel currency, and
they are not privileged or penalized relative to other earned credits in the
tier rule: **no earned credit of any source advances a tier.**

| Credit source | Ledger entry | Spendable value | Advances tier | Reversible |
|---|---|---|---|---|
| Referral reward (D2, #2709) | commercial-ledger credit entry, `source=referral`; invoice credit, expires on subscription lapse | yes — offsets future invoices | **no** | yes — post-vesting debit per D2 |
| Trial / promotional credits (D1, #2708) | scoped microchip entitlement within the coin-ledger contract | yes — within scope, per-Run cap and expiry | **no** | n/a — expires by design; revocation per D1 |
| Paid subscription settlement | commercial-ledger paid entry | it *is* the spend, not a credit | **yes — the only tier-advancing entry** | yes — decrement, see below |

### Tier thresholds

The tier numerator is **settled, non-reversed paid month-equivalents on the
account's own subscription**. A month-equivalent reuses D2's qualification
semantics: a payment covering one full calendar month of paid membership at
any positive price. Counting month-equivalents rather than monetary value
keeps the ladder fair across plan prices; counting *the account's own*
payments keeps referral activity out of the numerator by construction.

Proposed default ladder (structure decided here; **values are
owner-ratification parameters**, tuned in configuration, never hard-coded in
production paths — same configuration-driven rule as D1):

| Tier | Name | Net settled paid month-equivalents |
|---|---|---|
| T0 | Open | 0 (every account starts here) |
| T1 | Committed | ≥ 1 |
| T2 | Established | ≥ 6 |
| T3 | Proven | ≥ 12 |
| T4 | Anchored | ≥ 24 |

Tiers are per-account. Trial-only and free accounts remain at T0. What each
tier *grants* (quota ceilings, feature flags) is the tier→capability binding
and is owner configuration; this record fixes only the progression source,
the ladder structure, and the recomputation rule. The numerator does not
expire: spendable credits may expire (D2 rewards lapse with the
subscription; D1 trials expire by construction), but a payment once settled
and not reversed stays counted.

### Reversal implications

| Event | Spendable balance | Lifetime earned counter | Capability tier |
|---|---|---|---|
| Referred payment refunded/charged back **pre-vesting** | no reward ever credited (qualification voided per D2) | unchanged | no tier entry ever created |
| Referred payment reversed **post-vesting** | referrer's reward debited per D2 (invoice debit; receivable if lapsed, operator absorbs) | referrer's earned total decremented | **referrer tier unchanged** — rewards were never counted |
| Account's own subscription payment reversed | n/a (was never a credit) | paid entry removed from numerator | **tier recomputes and may regress** to the ladder position the reduced numerator implies |
| Referral reward expiring on lapse (D2) | unused credits expire | earned total keeps history; balance loses the credits | tier unchanged — expiry touches spendable value only |

Regression from reversal is **prospective only**: it changes what the
account qualifies for from the recompute onward; work already executed is
never re-billed, re-gated, or revoked. Immediate recomputation with no grace
window is the decided default — a monotonic tier would let a charged-back
payment buy permanent capability, which the epic's reversal clause forbids.
A dampening window (tier held briefly across a single reversal) is left as
an owner option, recorded open below.

### Reputation separation

A referral credit event writes exactly one surface: the canonical commercial
ledger. It never writes provider-definition trust tiers
(`maistro.security.trust`), Sentinel policy state, strike records, or any
contributor-reputation ranking, and no reputation surface reads the tier
numerator. Referral fraud is settled **economically** — payouts rejected or
reversed at the ledger — never reputationally. Whether a specific fraud
pattern should additionally trigger a security-owned trust action is
deliberately not decided here (open question below). Conversely, tiers
derive from settled money and nothing else: reputation can never substitute
for spend in the numerator, and spend can never move reputation.

### Ledger linkage

**Every quantity this policy names is a projection of canonical ledger
entries; none is an independent authority.**

- Spendable balance = credits − debits (per source scope);
- Lifetime earned = credit entries net of reversals; lifetime used = debit
  entries. Both are audit/reporting projections;
- Tier numerator = settled paid month-equivalents − reversed paid
  month-equivalents;
- Any stored tier value is a cache of that projection, corrected on
  recompute; there is no second store and no manual tier write.

Settlement mechanics: reward awards, reversals, and qualification checks use
**server-generated attribution/qualification keys** (epic AC; #2723), under
the identity discipline of ADR-100826-c0e1 — a settlement key names the
commercial event idempotently, correlation travels separately, and a
replayed billing event settles once. Canonical retry identity
(SPEC-081226-a66b) is untouched: engine work retries Attempts without
re-charging, and none of that path computes tier state.

Surfaces that stay distinct, restated as commitments: the provider-quota
ledger (#718) and extension metering (#977) never see referral entries; the
coin-ledger charge path (ADR-100826-c0e1) consumes balances for engine work
and never writes tier state; and the engine owns the behavioral contract
only — persistence, invoicing, and chargeback detection are Stronghold scope
per `docs/adr/OUT-OF-SCOPE.md` ("Billing / invoicing / metering"), with no
commercial dependencies in the graph runtime (epic AC).

## Acceptance criteria

Per [`engine#ADR-032`](ADR-032-contracts-as-acceptance-criteria.md), the
policy above is a set of behavioral contracts whose enforcement evidence
lands with #2723. Until that evidence exists this record declares
`contracts: []`: ADR-032's cross-check counts a declared kind with no listed
test as vacuous rather than proven, and its registry refuses a new unevidenced
claim instead of banking it. #2723 sets `contracts: [behavioral]` and the
proving `tests:` entries in the same change that lands the marked tests:

- **AC-1 (treatment)** — referral vs other earned credits have explicit,
  distinct rows in the treatment table; no earned credit of any source
  advances a tier.
- **AC-2 (thresholds and reversal)** — the tier numerator, default ladder,
  recomputation rule, and the reversal matrix above are specified; reputation
  and trust surfaces are named as never-written and never-read.
- **AC-3 (ledger linkage)** — every policy quantity is defined as a
  projection of canonical ledger entries with server-generated keys and
  ADR-100826-c0e1 identity discipline; no parallel store, no graph-runtime
  commercial code.

## Consequences

### Positive

- The question "do referral credits advance tiers" has one durable answer,
  so #2723 implements balances and progression from a ratified policy rather
  than re-deriving it.
- Reversal and tier logic decouple cleanly: referral reversals touch balance
  and earned counters only; tier recomputation triggers only on the
  account's own settlement events. Fewer coupled invariants for the exactly
  once settlement path to uphold.
- No fraud path converts marketing spend (or reversed money) into durable
  capability.

### Negative / Trade-offs

- Referral rewards buy less loyalty than tier-accelerating rewards would:
  a referrer cannot progress toward capability by referring, only by
  paying. Accepted as the price of keeping entitlements irreversible;
  if the owner wants a recognition surface for referrers, it must be a
  non-capability one (open question below).
- A legitimate customer whose payment is later refunded loses tier-derived
  headroom going forward. Prospective-only softens this (nothing already
  used is taken away) but the forward regression is real.
- Lifetime counters and the tier numerator are now four distinct projections
  (balance, earned, used, numerator) over the same entries — more projection
  definitions for #2723 to conformance-test than a single balance would be.

### Neutral

- D1 and D2 are unchanged: their credits keep their own expiry, scope, and
  reversal semantics; this record only adds the rule none of them may cross.
- The tier ladder is invisible to the engine's runtime surfaces — quota
  enforcement (#977, #718) reads its own policies; a tier reaches product
  behavior only through owner-configured bindings.

## Out of scope

- **Dollar/plan prices and tier→capability binding values** — Stronghold
  commercial scope and owner configuration respectively.
- **Reward amount and unit economics** — D2 (#2709).
- **Trial duration and complimentary credits** — D1 (#2708).
- **Cross-repository service ownership** — D4 (#2711).
- **Fraud→trust escalation policy** — security-owned, separate decision.
- **Funnel analytics, reporting, UI** — #2726 (B8) and downstream surfaces.

## Open questions

Unresolved by design; the owner ratifies the decided clauses without these:

1. **Threshold values and tier→capability bindings** — the T1–T4 defaults
   above are proposals; ratification may retune values without reopening the
   structure.
2. **Reversal grace window** — decided default is immediate recomputation;
   a bounded hold across a single reversal is an owner option, not assumed.
3. **Non-capability recognition for referrers** — whether referrers get any
   recognition beyond spendable credits (never reputation, per this record).
4. **Cross-repo ownership of the tier projection service** — owned by D4
   (#2711); this record assumes only that it follows the ledger discipline.

## Ratification

This record is `Proposed`. Owner acceptance ratifies the decided clauses —
referrals never advance tiers; tiers advance on net settled paid
month-equivalents; projections over canonical ledger entries only; the
reputation separation — with the open questions above excluded from
ratification scope. Per ADR-097, acceptance records its provenance
(owner statement or review) in `history`.

## Links

- Issue: #2710 (D3)
- Parent epic: #2704
- Existing contracts: #827 / ADR-100826-c0e1 (coin-ledger billing identity)
- Sibling decisions: #2708 (D1), #2709 (D2), #2711 (D4)
- Consumed by: #2723 (B7 settlement); fed by #2717 (B5 attribution) and
  #2718 (B6 qualification)
