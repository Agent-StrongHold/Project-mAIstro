---
id: ADR-120826-9a71
title: "Commercial truth lives in Stronghold; the engine names the seam and holds none of it"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-08
substrate:
  - maistro-engine#ADR-019
  - maistro-engine#ADR-100826-c0e1
  - maistro-engine#ADR-068
implements: []
related:
  - maistro-engine#ADR-055
  - maistro-engine#ADR-100526-9c55
  - maistro-engine#ADR-120826-9a72
  - maistro-engine#ADR-120826-9a73
  - maistro-engine#ADR-120826-9a74
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
tests:
  - packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py::test_graph_runtime_has_no_commercial_dependency
  - packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py::test_execution_vocabulary_is_not_commercial
  - packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py::test_fitness_detector_catches_a_planted_commercial_dependency
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-08
---

# ADR-120826-9a71: Commercial truth lives in Stronghold; the engine names the seam and holds none of it

Resolves decision issue #2711 (D4) for epic #2704, and is the ownership gate every
other M7 record depends on: #2714, #2715, #2716, #2717, #2718, #2723, #2725 and #2726
each consume exactly one ratified parameter or boundary set, and none of them may
invent it. Related contracts already landed: the coin-ledger billing identity of
[`ADR-100826-c0e1`](ADR-100826-c0e1-coin-ledger-billing-identity.md) (#827) and the
provider-quota ledger (#718) — two distinct surfaces, both cited, neither absorbed.

## Context

Epic #2704 asks for trials, conversion and paid-retention referral credits. No commercial
surface exists on the engine side today, and the measurement is worth stating exactly because
the vocabulary is already crowded. An AST pass over the 1 396 production files under
`packages/*/src` and `packages/hive-conductor/backend` (tests, `third_party`, `migrations` and
`node_modules` excluded) finds **zero** identifiers carrying `referral`, `invoice`, `payout`,
`chargeback`, `coupon`, `currency` or `promo`. The words a commercial implementation would
otherwise reach for are occupied by other meanings: `billing` ×86 (provider cost accounting in
`credentials/router.py`, `persistence/pg_quota.py`), `trial`/`trials` ×55 (learning-gauntlet
trials in `memory/learnings/gauntlet.py`), `credit`/`credits` ×46 (model-usage credits in
`providers/config.py`, `quota/rate_profile.py`), `entitlement(s)` ×13 (Entra group policy, #492),
`reward` ×10 (RL reward signals in `maistro-rsi`), `subscription` ×6 (SSE in
`routes/dag_runs.py`), `coin` ×17 (the #827 protocol), `refund` ×2 (`extensions/metering.py`).
That is a snapshot of this head, recorded as context — not a permanent ratchet, because M7
implementation slices will legitimately introduce `referral` once their decisions are ratified.
What *is* ratcheted, in both directions and on every PR, is the graph-runtime boundary
(`test_graph_runtime_has_no_commercial_dependency`) and the ban on banking owner-only values
(`test_no_decision_gated_commercial_values_are_banked_in_production`).

The absence is not an accident awaiting a fill. [`ADR-019`](ADR-019-canonical-source-split.md)
already decided that `maistro-engine` is canonical for shared Python subsystems and that
`Agent Stronghold` keeps the multi-tenant/commercial layer; the four-repo extension of that
rule (`ADR-030`) was superseded by the same document. So when #2704 asks "who owns the
commercial ledger", the repo has an accepted answer for the *general* shape and no answer for
the *specific* facts. Two failure modes follow from leaving that unsaid, and #827 has already
demonstrated the second one:

- **A second ledger.** If trial balances and referral attributions land here because it is
  convenient to write them, this repo owns a copy of commercial truth that Stronghold also
  owns. Two owners means a reconciliation problem forever, and the reconciliation is exactly
  the part nobody tests until a refund disagrees with a grant.
- **A guessed identity.** #827 found the engine handing a client-influenced value to the one
  parameter a ledger might dedupe on. A referral reward has the same shape — one reward per
  qualifying new customer — and minting its key without a stated idempotency contract repeats
  the defect on a surface that pays people.

## Decision

**One authoritative owner per commercial fact, and it is not this repo.** The engine may hold
identities it already canonically owns and the *references* it must pass; it may not hold the
commercial state itself.

| Fact | Authoritative owner | Engine-side handle (and nothing more) |
|---|---|---|
| Subscription / paid-plan state | Stronghold commercial ledger | none — the engine asks the seam when it needs an answer |
| Trial entitlement, term, expiry | Stronghold (policy values: #2708 / `ADR-120826-9a72`) | none |
| Referral attribution | Stronghold | opaque attribution id issued at the #2705/#2706 external-interaction seam |
| Reward settlement | Stronghold commercial/coin ledger | a typed adapter protocol, container-injected in the `CoinLedger` style |
| Refund / chargeback reversal | Stronghold billing events | adapter receipt + reconciliation request; nothing cached as truth |
| Run / NodeRun / Attempt identity | **this repo** (canonical execution model) | the Run is the billable unit per `ADR-100826-c0e1` |
| Provider usage quota (#718) | **this repo** | unchanged, and never reused as a commercial balance |

**The seam is a typed protocol, not a call site.** A referral settlement is expressed as a
protocol with a server-generated `qualification_key` in the idempotency position and a
correlation id in the audit position — the same separation `ADR-100826-c0e1` fixed for coins:
the key always dedupes, the correlation id never does, and a replayed settlement returns the
original receipt rather than minting a second one. An absent key never suppresses a settlement,
and no client-influenced value may reach the dedupe decision.

**Commercial logic stays out of graph runtime — as an executed constraint.** `maistro.graph`
must not import or name a commercial surface. This is enforced by
`packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py`, which scans the AST of
the shipped tree and fails on a planted regression; the ratchet is deliberately token-precise
because `settle_hitl_record`, `WorkspaceMembershipCheck`, `to_promotion_candidate` and
`PlanOutput` already occupy the words *settle*, *membership*, *promotion* and *plan* with
execution meanings. `test_execution_vocabulary_is_not_commercial` pins that separation so the
gate stays enforceable instead of being switched off.

Charging a Run is not the same act: `Agent._record_outcome` hands the ledger the Run id at the
agent/ledger seam, so a graph node that invokes an agent may *indirectly* cause a coin charge.
That is intended and unchanged by this record — what is forbidden is the graph layer owning
commercial identity, policy, or a settlement call of its own.

**Privacy at the seam.** Attribution travels as an opaque id; no protected interaction payload
crosses it (see `ADR-055` for the PII tiers, cited as related because that record is still
Proposed). Reporting is therefore privacy-safe by construction rather than by redaction.

**Nothing in this repo may become a second store.** No new table, cache or grant ledger may
hold authoritative trial, referral or reward state; the durable-table inventory and
`check-owned-store-access.py` are the existing teeth for that rule and M7 must not widen them.

## Consequences

### Positive

- M7 implementation slices have one place to ask each commercial question, and #2723's
  exactly-once claim becomes judgeable instead of aspirational.
- The provider-quota ledger (#718) and the coin ledger (#827) stay distinct surfaces with a
  named third party for commercial state, so no slice can quietly unify them.
- The graph runtime's commercial emptiness is measured, so "no commercial dependencies" is a
  failing test rather than a sentence.

### Negative / trade-offs

- Every trial/referral read costs a cross-service call at runtime; a fully local cache would be
  faster. Caching commercial state as truth is what this record forbids, so the cost is bought
  knowingly. If a read cache is later wanted, it must be invalidated-against-the-owner, not
  authoritative.
- The engine cannot ship a working referral flow alone; delivery is coupled to a Stronghold
  landing. That is the point of ADR-019 and it is accepted again here.
- A boundary that lives in an external repo needs cross-repo conformance evidence (#2726), which
  is heavier than a fixture-only test.

### Open — owner ratification required

These are recorded as unresolved rather than defaulted; each has a named consumer.

1. **Transport and auth of the seam** (HTTP request/response vs. durable event; which credential
   the engine holds) — gates #2718/#2723.
2. **Physical home of attribution rows** if Stronghold declines to store them — gates #2717.
3. **Cross-repo issue placement** for the Stronghold-side work. Filing it is outside this lane's
   authority (no repository or GitHub mutation was performed here); the item is tracked under
   #2503's metadata-reconciliation scope and must be placed before #2723 starts.
4. **Adapter contract versioning** — proposal is to follow `ADR-100526-9c55`; needs owner
   confirmation rather than assumption.

## Acceptance criteria

Per [`ADR-032`](ADR-032-contracts-as-acceptance-criteria.md):

- **Boundary:** the ownership table above is the only mapping any M7 slice may cite; a slice
  that reads or writes commercial state outside the named seam fails review.
- **Behavioral:** settlement idempotency — a replayed settlement for one qualified attribution
  yields one reward; a client-influenced correlation value cannot suppress or duplicate one.
  Proven by the #2723 conformance suite, patterned on
  `packages/maistro-core/tests/agents/test_coin_ledger_conformance.py`.
- **Structural (executed today):** graph runtime carries no commercial import or identifier
  (`test_graph_runtime_has_no_commercial_dependency`), the detector fails on each planted
  spelling (`test_fitness_detector_catches_a_planted_commercial_dependency`), and execution
  vocabulary is not misread as commercial (`test_execution_vocabulary_is_not_commercial`).

## Test plan

| Test | Type | Covers |
|---|---|---|
| `test_m7_commercial_boundary.py::test_graph_runtime_has_no_commercial_dependency` | boundary / structural | 89 graph modules import and name nothing commercial |
| `test_m7_commercial_boundary.py::test_fitness_detector_catches_a_planted_commercial_dependency` | boundary | detector fails on module import, package-qualified import and minted commercial state |
| `test_m7_commercial_boundary.py::test_execution_vocabulary_is_not_commercial` | boundary | settle/plan/promotion/membership execution vocabulary stays out of the ratchet |
| `test_m7_commercial_boundary.py::test_no_decision_gated_commercial_values_are_banked_in_production` | boundary | no owner-only value is banked anywhere in shipped code |
| `test_m7_commercial_boundary.py::test_gated_value_detector_separates_literals_from_configuration` | boundary | a banked literal fails; the same name read from configuration is the required shape |

## Dependencies

- `ADR-019` and `ADR-100826-c0e1` are accepted and are the authority this record extends.
- `ADR-120826-9a72`, `-9a73` and `-9a74` consume this seam and cannot be ratified before it.
- Foundation epic #2703 (external interactions) has landed no children yet; the attribution-id
  issue point in the table depends on its #2705/#2706 slices.

## Out of scope

- The numeric trial/reward/tier parameters — #2708, #2709, #2710 and their records.
- Any UI, receipt or promotion surface (#2725, #2716).
- Certification evidence and funnel reporting (#2726).

## Links

- Decision issue: #2711 (D4)
- Epic: #2704 — gates #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726
- Contracts consumed: #827 (`ADR-100826-c0e1`), #718, #491, #313
- Follow-up records: `ADR-120826-9a72`, `ADR-120826-9a73`, `ADR-120826-9a74`
