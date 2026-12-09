---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 19 — develop sync to 8f3cf4fde (A2 #2742) and gate re-pin

## Role and scope

Verifier/writer round at exact starting head
`0abd4cc62a0591d5cf6cc202a2f53683ef0c3a1d` (round-18 tip, worktree clean on
arrival). No driver `check-*.log` files were supplied in the job directory;
every result below was executed at the candidate by this round. The lane
assignment names develop base `8f3cf4fde351081a3ba339d8ab04e488f490274d`, and
`git fetch origin` confirmed `origin/develop` had advanced one commit past the
round-15 base (`1b989adf31`): the merge therefore required no conflict
resolution beyond the sync itself.

## Develop sync (the previous BLOCKED was a stale base, not a repair target)

- `git merge-base HEAD origin/develop` was `1b989adf31`; `git rev-list --count
  origin/develop ^HEAD` was 1 at arrival.
- The new develop commit is `8f3cf4fde` — "WIP: [M3][A2] Support non-member
  external principals through Entra and Google OIDC (#2742)". Its file set
  (`git diff --name-only 1b989adf31..origin/develop`, 17 files) touches only
  auth surfaces (`maistro/auth/google.py` new, `auth/oauth.py`,
  `hive-conductor` oauth services, SECURITY.md, ADR-059/SPEC-183 + three
  #2706 ADRs) and **no** adoption, referral, qualification, tenant-policy,
  ledger or decision-record file. Overlap with this branch's 24 changed paths:
  **empty** (`sort ours theirs | uniq -d`), so `git merge --no-ff` produced
  **zero conflicts** at `c7296b69e3`.
- Consequence: the A2 merge cannot change any measured surface of the #2726
  certification. It is recorded in the readiness gate's xfail reason and
  re-pinned by reference only.

## Readiness gate re-pin (evidence-based, not cosmetic)

Before editing, the gate was run at the merged tree with `--runxfail`:
`test_m7_certification_surface_exists` fails with exactly the same missing
list as round 18 — B7 settlement surface (#2723), B4 tenant promotion/opt-out
authority (#2716), the B2 trial/entitlement migration (#2715), and Accepted
ADR links for D1–D4 (#2708–#2711). Only the develop reference in the xfail
reason was stale, so `test_m7_certification_readiness.py` was re-pinned to
"INCOMPLETE at develop 8f3cf4fde", with the A2 landing recorded as auth-only
and the blocker set unchanged. No assertion, term list or detector logic was
touched.

## Validation executed at the merged + re-pinned head

- `uv run pytest packages/maistro-core/tests/fitness/
  packages/maistro-server/tests/api/test_adoption_b8_certification.py -q`
  -> **96 passed, 5 xfailed** (strict xfails intact).
- Both certification modules with `--runxfail -q` -> **5 failed, 32 passed**,
  the failure set identical to rounds 9–18: the three AC2 duplicate-
  provisioning reproductions (concurrent acceptances, shared durable record
  authority, lost-response replay), the AC3 mid-cycle cancellation divergence
  against Proposed ADR-120826-5aba, and the readiness gate. All 32 non-xfail
  tests pass with markers disabled, so nothing is hidden behind an xpass-able
  marker and nothing was weakened by the merge or the re-pin.
- Broader slice: `packages/maistro-core/tests/referral`,
  `packages/maistro-core/tests/adoption`,
  `packages/maistro-server/tests/api/test_adoption_api.py`,
  `test_adoption_b8_certification.py` -> **109 passed**.
- `uv run ruff check .` -> clean; `uv run ruff format --check .` -> clean
  (7844 files).
- `uv run mypy` over all seven package `src` trees -> **Success: no issues
  found in 1019 source files** (one more than round 17: the merged-in
  `auth/google.py`).
- CI gates, all exit 0: `check-contract-markers.py`, `check-doc-links.py`,
  `check-merge-markers.py`, `check-reachability.py` (1590 production
  modules), `check-suite-inventory.py` (21 suites match),
  `check-test-duplicates.py` (0 byte-identical groups),
  `check-backlog-consistency.py` (167 items).
- Ledger drift: `git diff --numstat origin/develop -- quality/` is empty;
  `quality/` untouched by this branch (merge included no ledger rows).

## AC evidence state at candidate (unchanged in substance from rounds 16–18)

- **AC1** (no reward before full paid month): component month-boundary
  positivity/negativity proven by
  `test_ac1_no_reward_is_eligible_before_the_full_paid_month` (4 params,
  including one-second-before-month-end) and
  `test_ac1_reward_is_eligible_exactly_at_the_exclusive_month_boundary` —
  passing. Production settlement E2E remains gated on B7 (#2723, open).
- **AC2** (no duplicates under concurrent/replayed events): the record-
  authority half and replayed/referral-interaction halves pass; the
  provision-side duplicates are strict-xfail reproductions owned by #2725
  (B3), #2723 (B7), #2714 (B1 idempotent provisioner contract) and #2715 (B2
  entitlement idempotency) — all open; the lost-response variant is provably
  unsatisfiable without a #2714 seam-contract change (round 17 evidence).
- **AC3** (self-referral, refunds, chargebacks, early cancellation):
  self-referral (evaluator + attribution authority, memory and sqlite) and
  pre/post-vesting reversal tests pass; the mid-cycle cancellation D2
  divergence remains a strict xfail by design — ADR-120826-5aba is Proposed,
  so B8 records the divergence rather than choosing a side.
- **AC4** (tenant opt-out): `test_ac4_resolved_off_promotion_is_respected_
  across_the_funnel` passes against the fail-closed seam; a production
  tenant-policy authority is B4 (#2716, open), so policy-sourced E2E remains
  UNVERIFIED.
- **AC5** (evidence, economics, graph purity): discount-economics and
  engine-prices-nothing tests pass;
  `test_graph_runtime_commercial_purity.py` and the runtime import-closure
  test pass. Realized referral cost remains gated on Stronghold-owned money
  movement per Proposed ADR-120826-2711.

## Verdict

**BLOCKED at candidate `c7296b69e3` (merge of origin/develop 8f3cf4fde +
re-pin)** — the block is resolved in its actionable part (develop base
synced conflict-free; readiness gate re-pinned to the new base with an
unchanged, re-measured blocker set) and the residual block is entirely
upstream: B4 (#2716), B7 (#2723), the B2 migration (#2715), D1 (#2708)
ratification, the D2/D3/D4 records still Proposed, and the AC2 claim owners
(#2715/#2725/#2723 plus the #2714 provisioner contract). The branch itself
is gate-green with honest strict xfails. Verdict is an evidence handoff for
the orchestrator, not integration approval; no issue closure actions were
taken.
