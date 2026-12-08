---
id: ADR-120826-9a73
title: "A referral reward is earned by a full paid month, and its amount stays an owner parameter"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-08
substrate:
  - maistro-engine#ADR-120826-9a71
  - maistro-engine#ADR-100826-c0e1
implements: []
related:
  - maistro-engine#ADR-120826-9a72
  - maistro-engine#ADR-120826-9a74
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
tests:
  - packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py::test_no_decision_gated_commercial_values_are_banked_in_production
  - packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py::test_graph_runtime_has_no_commercial_dependency
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-08
---

# ADR-120826-9a73: A referral reward is earned by a full paid month, and its amount stays an owner parameter

Resolves the *rule* half of decision #2709 (D2) for epic #2704 and leaves the *money* half open.
The distinction is the whole point of the record: the owner has already fixed when a reward is
earned ("credit the eligible referrer only after the referred customer completes one full month
of paid membership"), and has not fixed what it is worth. #2717 and #2718 may build on the first;
#2723 may not settle anything until the second is ratified.

Consumers gated: #2717 (B5 attribution), #2718 (B6 qualification), #2723 (B7 settlement), #2726
(B8 certification).

## Context

The epic's economics are unusually specific for a deferred milestone, and each negative is a
distinct failure mode that a convenient implementation would reintroduce:

- reward on **invitation** → farming by self-invitation at scale;
- reward on **approval or free signup** → the reward buys nothing;
- reward on **trial start** → the trial itself is free (`ADR-120826-9a72`), so the payout is
  charged to the business before any revenue exists;
- reward on **initial charge only** → one month minus one day of membership pays out, and a
  refund afterwards does not take it back;
- **no reversal handling** → the paid-retention promise in the title is unverifiable.

#827 already mapped the adjacent trap on the charge side: an idempotency key chosen from a
client-influenced value lets a replay suppress, or its absence let a retry duplicate. A reward is
the same mechanism pointing the other way, and "no duplicate/replayed payouts" is an explicit epic
acceptance criterion.

There is no qualification code to consult. The same AST pass over the 1 396 production files
shows **zero** `referral` identifiers, and the 10 `reward` identifiers that do exist are RL
reward signals in `packages/maistro-rsi/src/maistro_rsi/local_loop.py`, not payouts. The rule
therefore has to be written down before the first slice can encode it.

## Decision

**Qualification is a deterministic function of authoritative billing events, and only of those.**
Pending at paid activation; eligible only after the referred customer completes one full month of
paid membership; ineligible — or retroactively un-qualified — on refund, chargeback, or
cancellation before the month completes. An initial charge alone never qualifies. A trial alone
never qualifies. The evidence set is the Stronghold billing event stream named by
`ADR-120826-9a71`; a projection or a UI state is not evidence.

**The month boundary is a parameter, not an assumption.** Whether "one full month" means a
calendar month, thirty days, or one completed billing period is #2709's to decide. The invariant
this record fixes is that the rule is *stated once* and applied identically by qualification,
settlement and reversal reconciliation — an implementation may not pick a reading per call site.

**Convergence, not ordering.** Duplicate and out-of-order billing events must converge to the
same qualification state, and a later reversal must reopen a qualification that an earlier event
closed. A qualification that depends on arrival order is a race with billing in it.

**Exactly one reward per qualifying new customer.** The settlement key is the server-generated
`qualification_key` (`ADR-120826-9a71`), unique ledger-wide; a replayed settlement returns the
original receipt. Self-referral is refused, and one new customer may carry at most one eligible
attribution — a second claim on the same customer is refused deterministically, not
last-write-wins. Attribution itself is #2717's; this record only binds the reward to it.

**Worked economics are required evidence, not a number.** #2709's own acceptance criteria ask for
"worked economics across eligible plans": reward per qualified customer, expected lifetime value
of that customer, and margin ceiling per plan, evaluated for refund and chargeback rates. This
record deliberately contains no such table — producing one would mean inventing the plan list and
the margin.

## Parameterized acceptance examples

`R` = ratified reward value, `M` = ratified month boundary rule.

These are *declared* behavioral contracts, not measured ones: front matter claims
`boundary` only, because the sole evidence attached to this record is
structural (`test_m7_commercial_boundary.py`). The behavioral half is proven by
#2718's qualification suite and #2723's settlement conformance harness, patterned
on `packages/maistro-core/tests/agents/test_coin_ledger_conformance.py`, once there
is an implementation to exercise. Claiming the marker now would be exactly the
ADR-032 inversion `check-contract-markers.py` exists to catch.

1. Referred customer pays, then a full `M` completes with no refund → exactly one `R` credited to
   the eligible referrer.
2. Referred customer pays, refunds inside `M` → no reward; if a reward had been issued, the
   reversal reconciles it and no second "correction" identity is minted.
3. Referred customer converts to trial only → no reward at any elapsed time.
4. Chargeback arrives after settlement → the ledger shows one reward and one compensating
   reversal, and lifetime counters follow #2710 (`ADR-120826-9a74`).
5. Two referrers claim one new customer → one attribution eligible, the other refused
   deterministically; re-running the two claims in the opposite order yields the same outcome.
6. The same settlement request replayed concurrently (×N) → one reward, N receipts of it.
7. Referrer invites themselves → refused, and refused identically through every entry point.

## Consequences

- Qualification is auditable and reproducible from recorded events alone, which is what #2726's
  certification needs; the cost is that it can only be as good as the billing event feed.
- Deferring the boundary definition keeps #2718 blocked until ratification. That is intended —
  an implementation that guessed "30 days" would look finished while encoding a commercial term.
- Binding reversal to the same qualification identity avoids the double-correction defect, but
  means the reversal path must be exercised in the same conformance suite as the happy path.

## Open — owner ratification required

| Parameter | Meaning | Status |
|---|---|---|
| `reward_value` | credit amount per qualifying new customer (and unit) | **unset** |
| `eligible_recipient` | referrer only, or also the referee | **unset** |
| `margin_ceiling` | maximum reward as a share of expected margin, per plan | **unset** |
| `month_boundary` | calendar month / 30 days / one completed billing period | **unset** |
| `discount_treatment` | discounted or promotional months inside the qualifying month | **unset** |
| `cancellation_treatment` | cancel-then-resume within the window | **unset** |
| `plan_set` | the "eligible plans" the economics are worked across | **unset** |

Fixed by owner direction and therefore **not** open: reward only after one full paid month; no
reward for invitation, approval, free signup or trial; no reward for a refunded or charged-back
qualifying payment; later reversals are reconciled.

## Out of scope

- Attribution recording mechanics and PII shape (#2717).
- Whether credits advance lifetime capability tiers (#2710 / `ADR-120826-9a74`).
- Settlement transport, retries and conformance harness (#2723).

## Links

- Decision issue: #2709 (D2) · Epic: #2704
- Gates: #2718, #2723 (and transitively #2726)
- Ownership record: `ADR-120826-9a71` · Billing identity: #827 / `ADR-100826-c0e1`
