---
id: ADR-120826-5aba
title: "Referral reward amount and unit economics — one full paid month, settled after qualification, reversed on chargeback"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-07
substrate:
  - maistro-engine#ADR-100826-c0e1
  - maistro-engine#ADR-085
  - maistro-engine#ADR-081226-a66b
implements: []
related:
  - maistro-engine#ADR-083026-1cb1
supersedes: []
blocks: []
blocked-by: []
# ADR-032's cross-check (`scripts/check-contract-markers.py`) requires every
# declared contract kind to be proven by a `pytest.mark.contract` test named in
# `tests:`. While this was an unratified owner decision with no settlement
# code, the front matter deliberately declared no kind: naming one would have
# been the claim without a measurement behind it that ADR-031 exists to remove.
# The accepting revision for #2723 (B7 settlement) now lands the implementation
# and declares `behavioral` in the same change as the tests that carry the
# marker — the core qualification evaluator suite and the engine-side
# settlement conformance suite. `cross-service` stays undeclared until the
# Stronghold billing path exists to carry a consumer-driven test; see
# "Contract evidence boundary" below.
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/referral/test_qualification.py
  - packages/hive-conductor/backend/tests/test_referral_settlement.py
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-07
    reason: owner-ratified policy recorded as durable decision; implementation blocked on ratification (#2704 body, 2026-12-06)
---

# ADR-120826-5aba: Referral reward amount and unit economics

<!--
The #2723 amendment to the front matter above (declaring `behavioral`
alongside its marker tests) is exactly the shaped amendment the
acceptance-state decision mandate governs: a normative rewrite of a standing
decision record. The behavioral contract itself is measured — the two suites
named in `tests:` carry the `pytest.mark.contract("behavioral")` marker
`check-contract-markers.py` enforces — but that is a contract-marker rung,
not an AC-criterion rung: this record still declares no criteria, and none
are proven at the `reachable` rung that mandate demands. The economics
decision it records is likewise still `Proposed` (ratification is an owner
act that has not happened for any of the D1–D4 records, per the #2704 gate
map). So the amendment is declared deliberately unproven rather than
claimed — and while the disposition stands, this record cannot claim
`status: Implemented` or tick a criterion it cannot prove:
-->

<!-- ac-state: decision-unproven ADR-120826-5aba - the behavioral contract amendment is marker-proven, but the record stays Proposed, declares no AC criteria, and none are proven at the reachable rung; while this disposition stands the record cannot claim Implemented or tick an unproven criterion (#2709, #2704) -->

Implements owner decision from #2704 (D2). Ratification prerequisite for
implementation issues #2717 (B5 attribution), #2718 (B6 qualification), and
#2723 (B7 settlement). Depends on the coin-ledger billing-identity contract
(ADR-100826-c0e1, #827).

## Context

The commercial-adoption epic (#2704) introduces a referral credit: when an
external interaction participant refers a new customer who completes one full
paid month, the referrer receives a reward. The owner has fixed the reward at
**one full paid month** and the qualification threshold at **one full paid
month of the referred customer's membership**; neither is open for
re-derivation. What *is* open and must be decided here:

1. **Unit economics across eligible plans** — how the reward amount maps to
   concrete plan tiers and what the margin ceiling is.
2. **Discount and cancellation handling** — how partial payments, prorated
   refunds, and mid-cycle downgrades affect both qualification and reward
   amount.
3. **Linkage to implementation** — which downstream issues consume this
   decision and what contract boundaries they present.

The engine itself does not set dollar prices or operate a billing system;
those are Stronghold scope per OUT-OF-SCOPE.md ("Billing / invoicing /
metering"). What the engine *does* own is the **behavioral contract** that
referral settlement conforms to: the conditions under which a reward accrues,
the identity and deduplication rules, and the reversal semantics. This ADR
records that contract so implementation issues can point at it.

## Decision

### Reward amount: one full paid month of the referrer's current plan

The reward equals **one billing period** (one calendar month) of the
referrer's active paid subscription at the time the reward vests, **priced from
the amount actually settled for that period** — see the paid-duration cap under
"Discount and cancellation handling". The unit is the same unit the referrer is
already paying in — if the referrer is on a
monthly plan, the reward is one month's credit on that plan; if on an annual
plan, the reward is one twelfth of the annual price (one month's pro-rata
share), credited as billing credit, not cash.

- **No cash payout.** The reward is always a credit against the referrer's
  next invoice. A referrer with no active paid membership at vesting time
  forfeits the reward (there is no invoice to credit).
- **One reward per qualifying new customer.** A referrer earns at most one
  reward for each distinct referred customer who meets the qualification
  threshold, regardless of how many interactions or signups preceded the
  qualifying month.
- **No self-referral.** A referrer cannot refer themselves. The attribution
  system (#2717) must reject cases where the attributed referrer identity
  matches the referred customer identity.

### Eligible recipient: active paid customer at vesting time

The referrer must hold an **active paid subscription** at the moment the
reward vests (i.e., when the referred customer's qualifying month completes).
Free-tier users, trial users, and lapsed customers are not eligible
recipients even if they originated the referral. This is the same policy
direction the parent epic chose for the referred side: real paid commitment
on both ends.

### Worked unit economics across eligible plans

For every paid plan tier the product offers, the reward cost and the
referrer's effective discount are. `P` is always the amount **actually settled**
for the period after every discount — never a list price:

| Referrer plan | Settled payment for the period (P) | Reward amount | Reward as % of next invoice | Margin impact |
|---|---|---|---|---|
| Tier 1 (entry paid) | P₁ | P₁ | 100% of one month | Full-month cost absorbed |
| Tier 2 (mid) | P₂ | P₂ | 100% of one month | Full-month cost absorbed |
| Tier 3 (top) | P₃ | P₃ | 100% of one month | Full-month cost absorbed |
| Annual (any tier) | P_annual/12 | P_annual/12 | 100% of one pro-rata month | Full-month cost absorbed |
| Tier changed mid-period | blended settled spend | pro-rated by paid duration per tier | ≤100% of one month | Bounded by what the referrer actually paid |

**Exposure accounting.** The gross reward cost is the referrer's
**effective** monthly price (see discount rules below) and is capped by the
highest-tier plan's monthly price. Because qualification is based on
**duration and settlement, not price**, the referred customer's qualifying
payment may be heavily discounted (down to any positive amount), so the
central claim in an earlier draft — that net exposure is bounded by the
plan-spread — does **not** hold. The correct accounting is per-event:
**net exposure = referrer's effective monthly price − referred customer's
actually settled qualifying revenue**. In the worst case (top-tier
referrer, referred customer qualifying on a near-zero discounted payment)
the operator absorbs up to one month of the referrer's plan; there is no
tighter structural bound. Implementations (#2723) must compute exposure
from actual settled revenue, not from list-price tier arithmetic.

**No compounding.** A referrer who refers N qualifying customers earns N
separate one-month credits, applied sequentially to future invoices. Credits
do not stack to produce a negative balance, a refund, or a cash-equivalent
withdrawal. If the referrer's subscription lapses before all credits are
consumed, remaining credits expire with the subscription.

### Discount and cancellation handling

**Discounts on the referred customer's qualifying payment:**

- A referred customer paying a discounted rate (promotional, annual-prepay,
  or bundle discount) still qualifies, provided the payment covers one full
  calendar month of paid membership at any positive price. The qualification
  criterion is **duration and settlement**, not price: one full month of
  paid, non-refunded membership.
- A referred customer on a 100% discount (free comp) does **not** qualify,
  because no paid membership occurred. Partial discounts qualify.

**Discounts on the referrer's reward:**

- The reward amount is the referrer's **effective** monthly price after any
  active discount, not the list price. A referrer paying 50% of list price
  receives a credit equal to 50% of list price (their actual next-month
  charge), not the full list price. This prevents the reward from exceeding
  the referrer's real spend and creating a net-negative invoice.
- The credit is priced from the **settled charge** for the billing period that
  closes at vesting, read from the canonical commercial ledger
  (ADR-100826-c0e1) — not from a plan-tier label resolved against a price list.
  A tier the referrer never paid for cannot be credited.

**Cancellation and refund of the referred customer's qualifying payment:**

- **Pre-settlement refund.** If the referred customer's payment is refunded
  or charged back *before* the reward vests (i.e., during or immediately
  after the qualifying month), the qualification is voided: no reward
  accrues. The settlement path (#2723) checks the canonical commercial
  ledger for a non-reversed paid-month record before issuing a credit.
- **Post-settlement reversal.** If the referred customer's payment is
  charged back *after* the reward has vested and been credited, the reward
  is **reversed**: the referrer's next invoice includes a debit for the
  previously credited amount. If the referrer has already lapsed, the debit
  is recorded on the ledger as an outstanding receivable but is not pursued
  as a cash debt (the operator absorbs the loss, bounded by one month of
  the referrer's plan).
- **Mid-cycle cancellation by the referred customer.** A referred customer
  who cancels mid-month but whose payment was not refunded still counts:
  the month was paid and not reversed. The qualification stands.

**Mid-cycle plan changes by the referrer:**

- If the referrer changes plan tier between the referral attribution and
  the reward vesting, the reward is priced on the referrer's plan **at vesting
  time**, not at attribution time — **and it is capped by what the referrer
  actually paid for that period.**
- **Paid-duration requirement.** A full-month credit at a tier requires a full
  month of paid membership *at that tier*. When the tier changed during the
  period, the credit is the pro-rated sum of the durations actually paid at each
  tier, computed from settled charges rather than from the tier held at the
  instant of vesting. A referrer who upgrades for the last three days of a
  period earns three days of the higher-tier price, not a month of it.
- Pricing at vesting alone does **not** prevent a temporary upgrade — an
  earlier draft of this section claimed it did, and that claim was wrong (PR
  #2731 review). The paid-duration cap is what closes the case: upgrading
  immediately before vesting and downgrading immediately after can no longer
  yield more credit than the upgrade cost the referrer. What remains available
  to a gaming referrer is the interest-free float on a partial month they paid
  for, which is bounded by their own spend and is not an operator loss.
- The cap is evaluated **once, at vesting**. A later downgrade does not
  retroactively shrink a credit already issued (see the reversal summary below);
  it changes the price of *future* rewards. Reversal of a referred customer's
  qualifying payment still debits the full credited amount, whatever tier the
  referrer now holds.
- This refines the **price** applied to the owner-fixed unit; it does not change
  the unit, which remains one full paid month and is not open for re-derivation
  (#2709 body).

### Refund and chargeback treatment summary

| Event | Before vesting | After vesting |
|---|---|---|
| Referred customer payment refunded | Qualification voided; no reward | Reward reversed; debit on referrer's next invoice |
| Referred customer chargeback | Qualification voided; no reward | Reward reversed; debit on referrer's next invoice |
| Referrer plan downgrade | Credit priced at vesting and capped by paid duration at each tier | Future rewards use the new lower tier; credits already issued are not clawed back |
| Referrer subscription lapses | N/A | Unused credits expire; reversed debits become operator loss |

### Linkage to implementation issues

This decision is consumed by three downstream implementation issues:

| Issue | Role | What it reads from this ADR |
|---|---|---|
| #2717 (B5 referral attribution) | Records durable referrer↔referred link | Self-referral prohibition; one-reward-per-customer dedup; server-controlled attribution key |
| #2718 (B6 full paid month qualification) | Determines when a referral qualifies | Qualification = one full paid month, not initial charge; discount/refund rules above; billing-period boundary = calendar month |
| #2723 (B7 ledger settlement) | Issues the reward credit and handles reversals | Reward amount = referrer's settled payment for the vesting period, pro-rated by paid duration per tier (paid-duration cap); credit-not-cash; post-vesting reversal debit; credit expiry on lapse; canonical ledger (ADR-100826-c0e1) as settlement authority |

**Canonical ledger integration.** The coin-ledger protocol (ADR-100826-c0e1)
provides the charge identity model: the referral reward settlement
transaction uses a server-generated `charge_key` derived from the
attribution record's identity (not the referred customer's Run id — this is
a settlement transaction, not an engine-work charge). The `request_id`
carries the audit correlation. A repeated settlement for the same
attribution is idempotent under the same key.

**Engine/Stronghold boundary.** The engine defines the behavioral contracts
(when a reward accrues, dedup rules, reversal semantics). Stronghold
implements the billing integration (invoice credit application, chargeback
detection, ledger persistence). No engine code computes a dollar amount;
the engine emits a "qualified referral event" with attribution and plan
tier references, and Stronghold's billing path resolves the credit amount
from the referrer's settled charges for the vesting period.

### Contract evidence boundary

ADR-032's cross-check — enforced by `scripts/check-contract-markers.py`, which
fails on any *new* unevidenced claim — reads a declared kind as "a test in
`tests:` carries `pytest.mark.contract(<kind>)`". While this record was an
unratified owner decision with no settlement code in the tree, no kind could be
marked and none was claimed; the front matter said so honestly. The accepting
revision for #2723 (B7 settlement) lands the implementation and declares
`behavioral` in the same change as the tests that carry the marker:

| Kind | Test evidence carried | Landed with |
|---|---|---|
| behavioral | reward accrues only on a settled, non-reversed full paid month, evaluated fold-style over the provider's billing events (`maistro/referral/qualification.py` evaluator suite) | #2717, #2718 |
| behavioral | one credit per distinct referred customer (idempotent server-generated `charge_key`, concurrent retries and restart replays included); self-referral refused before any store is touched; a post-vesting chargeback debits the credited amount, a replayed refund returns the original receipt, a different reversal event is refused; the amount resolves through the reward policy port and no engine code banks it (`test_referral_settlement.py`) | #2723 |
| cross-service | engine→Stronghold "qualified referral event" consumer-driven contract over the ledger identity fields (`charge_key`, `request_id`) | #2723 + Stronghold billing path |

`cross-service` stays undeclared rather than marked: ADR-032 S3 means a
consumer-driven inter-service test, and nothing in this repo exercises the
engine↔Stronghold edge — marking it to go green would be the inert decoration
ADR-031/032 exist to refuse. The in-policy clauses of the #2723 row —
pro-rating by paid duration at each tier inside the pricing path and credit
expiration on lapse at application time — live behind the reward policy port
in Stronghold's billing path and are proven there, not decorated here.

## Consequences

### Positive

- Owner decision is durable and linkable before implementation begins;
  fleet cannot guess the reward policy.
- Margin exposure is bounded: worst case is one month of the referrer's
  effective plan price per qualifying referral (gross reward cost, before
  netting the referred customer's settled revenue), and the credit can never
  exceed the referrer's own settled spend for the vesting period.
- Temporary tier-changes cannot manufacture credit: the paid-duration cap
  prices a month the referrer actually paid for, so the residual gaming margin
  is float on their own spend rather than operator loss.
- Reversal semantics are explicit, so #2723 can implement chargeback
  handling without re-deriving the policy.
- Credit-not-cash eliminates payout liability and regulatory complexity.

### Negative / Trade-offs

- Referrer on a higher plan than the referred customer creates a net
  negative reward cost. This is accepted as acquisition cost, bounded by
  one month of the referrer's effective plan price; because the referred
  customer may qualify via a discounted payment, net exposure can approach
  the full referrer monthly price and is computed from actual settled
  revenue, not the plan spread.
- The paid-duration cap makes settlement a **read** over the referrer's charge
  history rather than a lookup of their current tier, so #2723 must resolve
  settled charges and pro-rate per tier-change. That is real complexity, paid
  for with a bound the arithmetic can actually support.
- Credits expire on subscription lapse. A referrer who referred multiple
  customers and then cancels loses unused credits. This is intentional —
  the reward is a retention incentive, not a deferred payment — but it
  should be disclosed in the referral terms.
- Annual-plan referrers receive a pro-rata monthly credit, which may not
  match their billing cadence until the next annual renewal. The credit
  sits as a ledger balance and applies at renewal.

### Neutral

- The coin-ledger protocol (ADR-100826-c0e1) is reused unchanged; the
  referral settlement is a new consumer of the same `charge_key`/
  `request_id` contract, not a fork.
- The provider-quota ledger (#718) remains distinct — referral rewards
  are not engine-work charges and do not appear in the per-Invocation
  cost accounting.

## Out of scope

- **Specific dollar prices per plan tier** — Stronghold commercial scope.
- **Trial duration and credit amount** — decided separately in #2708 (D1).
- **Lifetime capability progression** — decided separately in #2710 (D3).
- **Cross-repository commercial ownership** — decided separately in #2711 (D4).
- **Branding and trial gating** — #2714 (B1), #2715 (B2), #2716 (B4).
- **Funnel analytics and reporting** — #2726 (B8).

## Links

- Issue: #2709
- Parent epic: #2704
- Depends on: #827 (coin-ledger protocol, ADR-100826-c0e1)
- Blocks: #2717, #2718, #2723
- Sibling decisions: #2708 (D1), #2710 (D3), #2711 (D4)
