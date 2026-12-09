---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 23 — develop sync to 6d9d7e314c (B2 #2743) and gate re-pin

## Role and scope

Verifier/writer round at exact starting head
`fa68535f85c36141f2b33c3a5184f769fc8df1ae` (round-22 tip, worktree clean on
arrival; `git status --porcelain` empty). The lane brief names driver
`check-*.log` files, but the job directory contains none (verified by listing:
only `dispatch-context-receipt.json`, `dispatch-context.json`, `events.jsonl`,
`manifest.json`, `prompt.txt`, `state.json`). The immediately prior job
`3f6936b03e5c478daf0f61325e98e98b` died on a provider 429 (quota exceeded)
before any check ran — its `result.json` records `failure_kind: rate_limited`,
`checks: []` — so every result below was executed at the candidate by this
round. The BLOCKED handoff being resolved was round 22's evidence handoff; per
the round brief its actionable part — a develop sync — is performed here.

## Develop sync

- `git fetch origin develop` confirmed `origin/develop` had advanced exactly
  one commit past the round-22 base (`1c4572cbae`): `6d9d7e314c` (M7 B2,
  trial and promotional entitlement policies, #2715 via PR #2743) — exactly
  the develop base named by this round's lane assignment.
- File set (`git diff --stat 1c4572cbae..6d9d7e314c`, 10 files, +1724/−0):
  `packages/maistro-core/src/maistro/quota/{__init__,entitlements,sqlite_entitlements}.py`
  (the mechanism half: durable idempotent trial/promotional entitlement
  allocation with independent authorization, commercial values left to D1
  #2708), `packages/maistro-core/tests/quota/` (3 files, +41 node IDs per
  develop's own note `2715-trial-entitlement-policies.md`),
  `packages/maistro-core/src/_vulture_whitelist.py` (+56),
  `quality/durable-table-retention.json` (+24 rows),
  `scripts/check-reachability.py` (+17), and develop's inventory note. The PR
  ships **no alembic migration**.
- `git merge origin/develop` produced **zero conflicts** at `b153158260`.
  Post-merge `git diff --numstat origin/develop -- quality/` is **empty**:
  this branch's `quality/` equals develop's, with develop's own durable-table
  rows carried verbatim (this branch never edits ledgers).
- Consequence for the blocker set: B2's *policies* landed, but the B2 gap the
  gate records is the **migration**, so **none of the blockers moved** — B4
  (#2716), B7 (#2723), the B2 migration (#2715), D1 (#2708) ratification and
  the still-Proposed D2/D3/D4 records are unchanged. Static proof, taken
  before editing: term scan over `packages/*/src` +
  `hive-conductor/backend` — settlement terms (`referral_ledger`,
  `settle_referral`, `credit_settlement`) 0 files, tenant terms
  (`tenant_promotion`, `trial_promotion_policy`, `tenant_opt_out`,
  `branding_policy`) 0 files, trial terms still only `free_trial` (4 files,
  the pre-existing B3 hit — the merged quota modules use none of the
  scanner's trial terms), `trial|entitlement` in `alembic/versions/` 0 files,
  `referral` in `alembic/versions/` 1 file (B5's `076_referral_attribution.py`).

## Readiness gate re-pin (evidence-based, not cosmetic)

Before editing, the gate was run at the merged tree with `--runxfail`: the
missing-surface list is exactly round 22's — B7 settlement (#2723), B4 tenant
policy (#2716), the B2 trial/entitlement migration (#2715), and Accepted ADR
links for D1–D4 (#2708–#2711). Only the develop reference ("INCOMPLETE at
develop 1c4572cbae") and the landed list were stale, so
`test_m7_certification_readiness.py` was re-pinned to "INCOMPLETE at develop
6d9d7e314c", adding B2's mechanism half (#2715, PR #2743 — durable
idempotent entitlement policies over the authoritative quota contracts,
registered via the durable-table retention ledger, no alembic migration) to
the landed list. Nothing else in the gate changed; strict xfail semantics are
intact — re-executed after the edit, the gate still fails with the identical
7-item list (no XPASS).

## Re-measurement at merged tree `b153158260`

- Lane fitness suites (`test_m7_certification_readiness.py`,
  `test_m7_b8_funnel_certification.py`,
  `test_graph_runtime_commercial_purity.py`, develop's
  `test_m7_commercial_boundary.py`, develop's
  `test_commercial_ownership_boundary.py`) plus A1's
  `tests/graph/durable_runs/test_interaction_contract.py`: **137 passed,
  5 xfailed** — identical to round 22's shape, so B2's merge breaks nothing
  in the commercial boundary.
- B2's quota suites (`packages/maistro-core/tests/quota`): **261 passed,
  31 skipped**; the skips are the pre-existing PG-gated
  `test_pg_invocation_quota_boundary.py` cases ("set MAISTRO_TEST_PG_DSN to a
  PostgreSQL DSN", DSN unset), inherited from develop verbatim (the merge
  adds no delta vs develop under `packages/maistro-core/tests/quota`).
- Combined run (the five fitness files + quota + interaction contract):
  **398 passed, 31 skipped, 5 xfailed**.
- `--runxfail` on readiness + funnel certification reproduces **exactly the
  5 designed failures** (same set as rounds 14–22): the readiness gate, three
  AC2 provision-side duplicate reproductions (owned by open
  #2725/#2723/#2714/#2715) and the AC3 mid-cycle-cancellation D2 divergence
  (ADR-120826-5aba Proposed — divergence recorded, not chosen): **5 failed,
  32 passed**.
- Server HTTP certification
  (`packages/maistro-server/tests/api/test_adoption_b8_certification.py`)
  default run **5 passed, 1 xfailed**; `--runxfail` reproduces **exactly 1
  designed failure**: `test_ac2_http_acceptance_replay_counts_one_conversion_across_workers[fresh-worker]`
  (the round-22 object-state replay duplication, owned by upstream
  #2725/#2723/#2714). Both server adoption suites together: **21 passed,
  1 xfailed**.
- Spot re-execution of named AC tests: AC1 month-boundary parametrization
  (`test_ac1_no_reward_is_eligible_before_the_full_paid_month`, 4 stages),
  the exact-exclusive-boundary test, and the AC4 opt-out seam test —
  **6 passed**.
- Broader slices (`packages/maistro-core/tests/referral`,
  `packages/maistro-core/tests/adoption`,
  `packages/maistro-server/tests/api/test_adoption_api.py`,
  `test_adoption_b8_certification.py`): **110 passed, 1 xfailed**.
- `uv sync --locked --extra dev` → resolved 465, checked 215.
- `uv run ruff check .`: clean. `uv run ruff format --check .`: 7879 files
  already formatted.
- CI gates, all exit 0: `check-contract-markers.py`,
  `check-doc-links.py`, `check-merge-markers.py`, `check-reachability.py`
  (1598 production modules), `check-suite-inventory.py` (21 suites match the
  recorded inventory; B2's quota suites carry develop's own note
  `2715-trial-entitlement-policies.md`), `check-test-duplicates.py`,
  `check-backlog-consistency.py`.
- Inventory delta: +0/+0 (this round authored no tests; the gate edit is a
  reason-string re-pin with no node-ID change; B2's new suites carry
  develop's own recorded note).

## AC evidence state at candidate (unchanged in substance from rounds 14–22)

- **AC1** (no reward before full paid month): evaluator month-boundary
  positivity/negativity, the exact-exclusive-boundary test and the production
  HTTP funnel test pass; production settlement E2E remains gated on B7
  (#2723, open).
- **AC2** (no duplicates under concurrent/replayed events): record-authority
  and replay halves pass (core and HTTP same-worker); provision-side
  duplicates remain strict-xfail reproductions owned by open
  #2725/#2723/#2714/#2715.
- **AC3** (self-referral, refunds, chargebacks, early cancellation):
  self-referral and pre/post-vesting reversal tests pass; mid-cycle
  cancellation divergence remains a strict xfail by design.
- **AC4** (tenant opt-out): fail-closed seam test and production HTTP opt-out
  test pass; production tenant-policy authority is B4 (#2716, open) —
  policy-sourced E2E UNVERIFIED.
- **AC5** (evidence, economics, graph purity): discount-economics,
  engine-prices-nothing, `test_graph_runtime_commercial_purity.py`, the
  runtime import closure and develop's commercial-boundary +
  ownership-boundary gates all pass at the merged tree. Realized referral
  cost remains gated on Stronghold-owned money movement per Proposed
  ADR-120826-2711.

## Verdict

**BLOCKED at candidate `b153158260` (merge of origin/develop 6d9d7e314c +
re-pin)** — the develop sync is resolved in its actionable part
(conflict-free; gate re-pinned to the new base with an unchanged,
re-measured blocker set), and the residual block is entirely upstream:
B4 (#2716), B7 (#2723), the B2 migration (#2715), D1 (#2708) ratification and
the still-Proposed D2/D3/D4 records. The branch itself is gate-green with
honest strict xfails. This verdict is an evidence handoff for the
orchestrator, not integration approval; no issue closure actions were taken.
