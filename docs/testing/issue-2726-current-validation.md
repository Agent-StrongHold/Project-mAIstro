# Issue #2726 round 26 — AC2 duplicate-provisioning repair and focused validation

## Frozen assignment

- Issue: #2726 only; implement lane, repair round (previous block: worker
  requested attention: BLOCKED after rounds 9–25 could only reproduce AC2).
- Worktree: `/home/dev/Git/wt/auto-2726-2726-certify-adoption-funnel-and-paid-retention`.
- Starting HEAD: `0c9097f04770ad219de21ef788862e0a002bc49c` (clean; prior
  round's evidence commit). Frozen develop base:
  `deb46ae3833402400d3e99ac5d1ffe19e41738ce` — already merged, no sync needed.
- Prior result: `f93ddd9706cb446ca9f85109de035bfa/result.json` (BLOCKED with
  three concrete AC2 findings + one unresolved AC3 policy divergence). No
  `check-*.log` files in this round's job directory; all results below were
  re-executed locally.

## What was repaired (and why this lane)

The prior block named three executable AC2 failures: concurrent acceptance
provisioned 8 times, two workers sharing the durable record authority
provisioned twice, and a provision-then-crash retry duplicated the account;
plus the HTTP fresh-worker replay double-counted. AC2 — "no duplicates under
concurrent or replayed events" — is this issue's own acceptance criterion,
and the prior round's own xfail reasons named the fix shape ("the claim
before the provision call (or an idempotent-per-settlement provisioner
contract)"). The repair stays inside the adoption domain's existing record
seam and adds no authority, store, scheduler or authorization path:

1. `TrialDecisionStore` gains two primitives:
   - `claim_decision(settlement_id) -> bool` — exactly one concurrent caller
     for a settlement owns the provision intent.
   - `record_decision(decision) -> DecisionRecordResult` — atomic
     insert-or-return with an `inserted` disposition (mirrors
     `EventAppendResult`).
2. `CanonicalEventDecisionStore` implements the claim as one deterministic
   canonical event (`adoption.trial_claim`, id
   `stable_id("adoption:trial_claim:{settlement_id}")`) appended via
   `append_with_disposition` — the canonical event authority itself
   serializes concurrent claims across workers. Stores without a disposition
   surface degrade to single-owner behavior, the same fallback
   `save_decision`-era code had.
3. `TrialOfferService.decide` flow: replay-existing → fail-closed validation
   (unchanged, before any claim) → claim → owner provisions →
   `record_decision`; a loser waits cooperatively for the owner's record and
   replays it; if the owner died between claim and record, the caller
   completes the flow itself. The conversion fact is emitted only when
   `record_decision` reports `inserted`, so no interleaving can double-count
   the funnel.
4. The `AccountProvisioner` port (#2714 seam) now documents the matching
   contract: idempotent per `settlement_id` — a retry after a lost provision
   response resolves the already-created account. (Named as a valid fix
   shape by the removed xfail reasons themselves.)
5. Declines claim too, so an accept-vs-decline race converges on one
   decision and the loser's `_replay_existing` raises the existing
   `DecisionConflictError`.

## Test changes (assertions unchanged where they certify)

- The three strict-xfail AC2 core tests now run as certification tests with
  their assertions untouched (`packages/maistro-core/tests/fitness/
  test_m7_b8_funnel_certification.py`); module docstring updated to certify
  instead of document the gap.
- The provisioner doubles now model the idempotency contract faithfully via
  a shared `_ProvisioningBackend` (an account created for a settlement
  exists; contract-honoring provisioners resolve the same account). Without
  this the doubles would model a contract-violating provisioner and assert
  the impossible.
- The server fresh-worker param lost its strict-xfail marker
  (`packages/maistro-server/tests/api/test_adoption_b8_certification.py`);
  worker isolation is modeled at the settlement index (cold index +
  re-registration), which is the seam workers actually differ on — the
  decision record authority is deployment-shared by design.
- Net collected node IDs: **zero delta** (see
  `docs/testing/inventory-notes/2726-trial-decision-claim.md`).

## Negative controls (both mechanisms are load-bearing)

Executed against a scratch copy of the package under `/tmp` (tree untouched):

- Claim disabled (`claim_decision` forced to report ownership for every
  caller): `test_ac2_concurrent_acceptances...` and
  `test_ac2_two_workers_sharing...` FAIL again (duplicate provisioning
  reproduced) — the claim is what closes concurrency and cross-worker
  duplication.
- Provisioner idempotency contract violated (fresh account per call):
  `test_ac2_retry_after_a_lost_provision_response...` FAILS again (two
  accounts) — the contract is what closes crash/retry duplication.

## Fresh validation results (repair tree)

- Core adoption + B8 fitness: `uv run pytest packages/maistro-core/tests/
  adoption packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py
  -q` → **62 passed, 1 xfailed**.
- Combined core+server adoption/B8: **84 passed, 1 xfailed**.
- Adjacent suites (referral, attribution, commercial fitness, readiness):
  **115 passed, 8 skipped, 1 xfailed**.
- Server B8 unmasked: `--runxfail` → **6 passed, 0 failed** (was 1 failed).
- Core B8+readiness unmasked: **2 failed, 35 passed** — exactly the two
  documented non-repairable items: `test_ac3_mid_cycle_cancellation...`
  (ADR-120826-5aba is `Proposed`; owner decision, F2 in the evidence doc)
  and `test_m7_certification_surface_exists` (heuristic readiness scanner
  listing unmerged owner prerequisites). No AC2 failure remains anywhere.
- Gates (all exit 0): `ruff check .`-scope on touched packages, repo-wide
  `ruff format --check .`, mypy strict over the canonical seven-package src
  set (1030 files, 0 issues), `check-vulture-baseline.py` with CI's exact
  args (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`;
  1196 = 1196 identities), `check-radon-baseline.py` (124 = 124 blocks),
  `check-suite-inventory.py`, `check-test-duplicates.py`,
  `check-doc-links.py`, `check-contract-markers.py`,
  `check-merge-markers.py`, `check-backlog-consistency.py`,
  `check-reachability.py`, `check-promotion-surface.py`,
  `check-durable-table-inventory.py`, `check-ratchet-provenance.py`.
- Quality ledgers (`quality/*.json`) **untouched** — no new debt identities
  were introduced (the briefly orphaned `save_decision` method was removed
  from the protocol and its callers migrated to `record_decision` rather
  than whitelisted).

## AC-by-AC disposition after this round

| AC | Disposition |
| --- | --- |
| AC1 no reward before full paid month | evaluator + HTTP component tests pass; production reward settlement remains #2723 — UNVERIFIED at that boundary |
| AC2 no duplicates under concurrent/replayed events | **CERTIFIED for the adoption funnel** (concurrency, cross-worker, crash/retry, HTTP replay); reward-settlement exactly-once remains #2723 |
| AC3 self-referral/refunds/chargebacks/cancellation | self-referral + evaluator reversals pass; early cancellation still `xfail(strict=True)` — Proposed-ADR divergence, owner decision; ledger reversal UNVERIFIED |
| AC4 tenant opt-out | enforcement seam passes (supplied mode); tenant-policy authority remains #2716 — UNVERIFIED E2E |
| AC5 exact evidence/economics; graph purity | structural + import-purity checks pass; realized referral cost UNVERIFIED (Stronghold-owned per ADR-120826-2711) |

## Residual risks and next owner action

- The claim is proven on the canonical adapter over in-memory and (by the
  shared code path) disposition-capable stores; a persistent PG end-to-end
  adoption deployment remains #2725's composition work.
- The HTTP surface still wires the process-local `InMemoryTrialDecisionStore`
  by default; cross-PROCESS convergence requires #2725's durable wiring. The
  fresh-worker test models the worker boundary at the settlement index for
  exactly this reason, and says so.
- AC3 cancellation and the readiness heuristic remain open on purpose; both
  are owner decisions (#2718/#2708 reconciliation, #2723/#2716 prerequisites)
  that this certification lane must not pick.
- Eight PostgreSQL-gated tests skipped locally (no DSN), unchanged from
  prior rounds.

## Completion checkpoint

One frozen item (the prior BLOCKED round) resolved by repair; validation
executed fresh; work committed locally, no push/PR/issue mutation. This is
an evidence handoff, not integration approval.
