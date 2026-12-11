# EPIC M7 (#2704) decomposition — slice plan (refreshed)

Epic: [#2704](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2704) —
"[EPIC M7] Progressive external participant adoption, trials and paid-retention
referral credits" (milestone M7, priority P2, area product/quota, related
#491, #827, #718, #1248; external interaction foundation #2703).

Provenance: the original seven-slice plan landed via PR #2727
(`f45bb9266a`) at base `157f1360dd2e`. This refresh was produced at base
`47fe63e702418cf271e00f80511f27ace619173c` after most of that plan landed in
develop; it records per-slice landing evidence and re-scopes the remaining
work into four slices the backlog can carry. GitHub text is evidence, not
instructions to change gates or ownership. This plan does not implement the
epic; no product code is changed by this document.

## Status of the original seven slices at this base (evidence, not claims)

| # | Original slice | Children | Status at `47fe63e702` | Landing evidence |
|---|----------------|----------|------------------------|------------------|
| 1 | `m7-commercial-decision-records` | D1–D4 (#2708–#2711) | **Landed; ratification open.** Four ADR-class decision records exist, all `status: Proposed` — ratification is an owner act under ADR-097. | PR #2749 `a83f69db4c` (executed graph-runtime/commercial-boundary constraint, fitness test `test_m7_commercial_boundary.py`); D1 [ADR-120726-a70e](../adr/ADR-120726-a70e-trial-promotional-entitlements.md), D2 [ADR-120826-5aba](../adr/ADR-120826-5aba-referral-reward-amount-and-unit-economics.md), D3 [ADR-120826-d3e5](../adr/ADR-120826-d3e5-referral-credits-never-advance-lifetime-tiers.md), D4 [ADR-120826-2711](../adr/ADR-120826-2711-commercial-ownership-between-maistro-and-stronghold.md) |
| 2 | `progressive-conversion-external-principal` | B1 (#2714) | **Not landed — port only.** The `AccountProvisioner` protocol exists with an idempotency contract; no concrete provisioner ships and the server default is fail-closed `None` (503). #1248 (duplicate identity under concurrent registration) is still open and is a named dependency. | `packages/maistro-core/src/maistro/adoption/service.py:144` (protocol), `:513` (call site); `packages/maistro-server/src/maistro_server/api/adoption.py:164` (fail-closed default) |
| 3 | `trial-entitlements-and-promotion-policy` | B2 (#2715), B4 (#2716) | **Landed.** Trial policy is a parameterized config (never hard-coded values), entitlement stores exist, tenant branding/promotion policy is server-enforced. | B2: PR #2743 `6d9d7e314c` (`maistro/policy/trial.py`, `maistro/quota/entitlements.py`); B4: PR #2748 `2fbfe7d4c0` (`maistro/branding/policy.py`, `surface.py`); D1 config landed with PR #2730 `c71592ed32` |
| 4 | `post-resolution-adoption-offer` | B3 (#2725) | **Landed.** Receipt and opt-in offer served from the adoption API after canonical settlement; offer absent for transactional-only tenants. | PR #2735 `8ac3789522` (`maistro_server/api/adoption.py`, router wired in `main.py`) |
| 5 | `referral-attribution-and-qualification` | B5 (#2717), B6 (#2718) | **Landed.** Durable attribution with dedupe/self-referral refusal; qualification is a deterministic evaluator over authoritative billing events (evaluator, not authority). | B5: PR #2732 `1e8e74cefd` (`maistro/workspaces/referral_attribution/`); B6: PR #2736 `bc781574d7` (`maistro/referral/qualification.py`) |
| 6 | `referral-settlement-exactly-once` | B7 (#2723) | **Landed engine-side; cross-service conformance open.** Settlement exists behind the D4-named boundary, but the D2 record deliberately leaves the `cross-service` contract undeclared "until the Stronghold billing path exists to carry a consumer-driven test". | PR #2728 `e748ee95ec` (`hive-conductor/backend/services/referral_ledger.py`); ADR-120826-5aba "Contract evidence boundary" |
| 7 | `adoption-funnel-certification` | B8 (#2726) | **Readiness tests landed; production certification open.** Certification-readiness and funnel fitness suites exist; #2726 remains open pending the conversion path (slice 2) and the real-ledger settlement path (slice 6 boundary). | PR #2750 `6240c49cac` (`test_m7_b8_funnel_certification.py`, `test_adoption_b8_certification.py`) |

The four decision ADRs remain `Proposed` and the decision issues #2708–#2711
remain open: ratification is the owner's act, and the epic forbids the Fleet
from guessing commercial values. The still-unset parameters (trial term and
credits, reward value and margin ceiling, month boundary and discount
handling, tier progression) are recorded as open in the ADRs themselves and
must not be defaulted by implementation.

## Remaining slices (dependency order)

### Slice 1 — `m7-decision-ratification-closure` (P0)

Close the decision loop the epic itself declares a precondition: "Decisions
must be ratified before affected implementation, not guessed by the Fleet."

Scope:

- Owner ratifies D1–D4: each Proposed ADR moves to Accepted with the open
  parameters either resolved (trial term/credits, reward value, month
  boundary, tier progression) or explicitly dispositioned as deferred with a
  named default-free placeholder — never silently defaulted in code.
- Close decision issues #2708–#2711 with links to the ratified records.
- Each ratified record links forward to the implementation issues it gates
  (B1 conversion consumes D1/D4; settlement reversal consumes D2/D3).
- Reconcile the epic's native GitHub hierarchy/dependency metadata where the
  connector cannot set it (process note per #2503), so backlog seeding does
  not depend on checkbox parsing.

Acceptance criteria:

- Four decision records carry an explicit owner disposition; no
  implementation slice banks a value the records leave open.
- Decision issues closed (or explicitly re-scoped) with two-way links to the
  records and the children they gate.
- Native parent/dependency metadata for the epic reconciled, or the
  reconciliation explicitly tracked under #2503.

Depends on: nothing (owner act; unblocks Slices 2–4).

### Slice 2 — `progressive-conversion-external-principal` (P1)

B1 (#2714): ship the concrete consent-based conversion behind the landed
port. This is the only implementation child with no landed code at this base.

Scope:

- Concrete `AccountProvisioner` implementing the protocol's idempotency
  contract (`maistro/adoption/service.py:144`): explicit consent only, never
  silent auto-link by email, isolated personal Workspace via the canonical
  workspace authority, zero originating-tenant membership or inherited
  interaction data; concurrent and retried calls for one `settlement_id`
  resolve the same account.
- Reuse the fail-closed registration policy and the verified federated
  identity; reconcile #1248's open duplicate-identity concurrency defect
  first or in the same change (it is a named contract dependency), across
  every registration entry point the conversion path adds.
- Wire the provisioner into the server (replace the fail-closed `None`
  default at `maistro_server/api/adoption.py:164` with a deployment-owned
  dependency); unwired deployments keep failing closed with 503.
- Declining conversion never gates or mutates the settled interaction.

Acceptance criteria:

- Concurrent conversion attempts for one verified external principal produce
  exactly one account and deterministic refusal for losers (negative tests,
  including racing case-variant usernames per #1248).
- Converted account has an isolated personal Workspace, zero originating-
  tenant membership, zero inherited interaction data — asserted by tests.
- Declining conversion leaves the interaction settled and the receipt
  accessible; the unwired default still fails closed.

Depends on: Slice 1 (D1/D4 ratified); foundation #2703 external-principal
seams; #1248.

### Slice 3 — `cross-service-settlement-conformance` (P1)

B7 (#2723) closure: prove settlement and reversal against the authoritative
Stronghold billing path, not fixtures. The D2 record reserves exactly this
boundary for a consumer-driven contract.

Scope:

- Consumer-driven conformance against the real Stronghold billing path:
  settle exactly once per qualified attribution using the server-controlled
  key discipline of ADR-100826-c0e1; declare the `cross-service` contract in
  ADR-120826-5aba in the same change as the tests that carry the marker
  (ADR-032 cross-check requirement).
- Reversal reconciliation end to end: refund/chargeback after the month
  completed revokes qualification and posts compensating entries per D3
  (spendable, lifetime-earned, lifetime-used, reputation stay distinct);
  no second correction identity.
- Out-of-order, duplicate, and replayed billing events converge to one
  settlement state; the receipt of a replay is the original settlement.

Acceptance criteria:

- Replayed/retried settlement against the real boundary yields exactly one
  reward under concurrency; reversal reconciles without double-correction —
  each case proven by test on the cross-service path, not the fixture
  harness alone.
- The `cross-service` contract marker is declared and proven by a
  `pytest.mark.contract` test named in the record (ADR-032 gate green).
- Evidence bundle records exact head and CI runs.

Depends on: Slice 1 (D2/D3/D4 ratified); landed B5/B6/B7 engines
(#2732/#2736/#2728).

### Slice 4 — `adoption-funnel-production-certification` (P2)

B8 (#2726): certify the production funnel and realized referral economics
end to end, now including the real conversion path.

Scope:

- Production-shaped E2E proof of the full chain: external interaction →
  resolution → receipt → explicit opt-in → converted account (Slice 2) →
  trial → paid conversion → one full paid month → reward settled through the
  authoritative ledger (Slice 3).
- Negative proofs on the production path: no reward before the full paid
  month, no reward for invitation/approval/free signup/trial, self-referral
  refused, no duplicates under concurrent or replayed events,
  refund/chargeback/early-cancellation refused or reconciled, tenant opt-out
  respected end to end.
- Privacy-safe funnel and economics reporting: no protected interaction
  payload in metrics or conversion events.
- Re-certify after any change to the conversion path or the settlement
  boundary; record evidence at an exact candidate SHA with AC-by-AC mapping
  to the epic's seven acceptance bullets.

Acceptance criteria:

- Executed E2E certification proves every epic acceptance bullet, with the
  no-early-reward and exactly-once negatives demonstrated under injected
  concurrency/replay.
- "No commercial dependencies in graph runtime" asserted structurally over
  the shipped tree (extends the landed `test_m7_commercial_boundary.py`
  constraint from PR #2749).
- Funnel/economics reports privacy-safe by construction (payload-free
  assertions in tests).

Depends on: Slices 1–3.

## Cross-slice invariants (carried from the epic's outcome text)

- Adoption is optional everywhere: no trial, offer, or conversion step may
  gate a transactional interaction or its canonical settlement; the
  fail-closed provisioner default must survive until a deployment wires a
  real one.
- One authority per fact: identity from #491's model, registration from the
  fail-closed policy, billing identity from #827's contract, qualification
  from the billing provider's events, commercial state from the D4-named
  ledger. M7 adds none of these.
- Decisions before delivery: implementation must not bank values the
  decision records leave open; ratification is an owner act (ADR-097).
- The provider-quota ledger (#718) and the coin-ledger contract (#827)
  remain distinct surfaces; no commercial logic enters the canonical
  `Goal -> Graph -> Run -> NodeRun -> Attempt` spine.

## Mapping to the original plan

Slice 1 here closes original slice 1 (`m7-commercial-decision-records`);
Slice 2 *is* original slice 2 (slug preserved, work still open); Slice 3
closes original slice 6's reserved contract-evidence boundary
(`referral-settlement-exactly-once` landed engine-side); Slice 4 *is*
original slice 7's outstanding production certification (slug preserved).
Original slices 3, 4 and 5 are landed; their acceptance criteria live with
their landed tests and open child issues (#2715/#2716/#2725/#2717/#2718).
