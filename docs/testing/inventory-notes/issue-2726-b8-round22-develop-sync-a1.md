---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 22 — develop sync to 1c4572cbae (A1 #2739) and gate re-pin

## Role and scope

Verifier/writer round at exact starting head
`99d80be820d7ce54bfc5d41149874c4791c717c9` (round-21-plus-replay tip, worktree
clean on arrival). The lane brief names driver `check-*.log` files, but the job
directory contains none (manifest `checks: []`; the immediately prior job
`23afd438…` died on a provider 404 before any check ran), so every result below
was executed at the candidate by this round. The BLOCKED handoff being resolved
was round 21's evidence handoff; per the round brief its actionable part — a
develop sync — is performed here.

## Develop sync

- `git fetch origin` confirmed `origin/develop` had advanced exactly one commit
  past the round-21 base (`264f637d84`): `1c4572cbae` (M3 A1, canonical
  asynchronous interaction contract, #2739) — exactly the develop base named by
  this round's lane assignment.
- File set (`git diff --stat 264f637d84..1c4572cbae`, 10 files,
  +3316/−18): `docs/adr/ADR-120826-b7f4-canonical-asynchronous-interaction-contract.md`
  (status **Proposed**), `ADR-INDEX.md` entry,
  `docs/testing/inventory-notes/2705-interaction-contract.md` (+69→+86 with its
  own `inventory-delta` block),
  `graph/durable_runs/{__init__,interaction}.py`,
  `graph/nodes/{__init__,base,capability_effect}.py` (pause-classification
  mechanics: metadata stamping order and live `_ClassifiedPauseReasons` views
  over the pause tables — no commercial surface),
  `tests/graph/durable_runs/test_interaction_contract.py` (86 tests), and 4
  `quality/vulture-baseline.json` row deletions.
- Overlap with this branch's changed paths: none — `git merge origin/develop`
  produced **zero conflicts** at `9e6c1df3f0`. Post-merge
  `git diff --numstat origin/develop -- quality/` is **empty**: this branch's
  `quality/` equals develop's, with develop's own 4-row deletion carried
  verbatim (this branch never edits ledgers).
- A1's `Proposed` ADR is an interaction-contract decision, not one of the
  D1–D4 commercial records; the readiness gate's Accepted-only scan for
  #2708–#2711 is untouched by it. Consequence for the block: **none of the
  blockers moved** — B4 (#2716), B7 (#2723), the B2 migration (#2715), D1
  (#2708) ratification and the still-Proposed D2/D3/D4 records are unchanged.

## Readiness gate re-pin (evidence-based, not cosmetic)

Before editing, the gate was run at the merged tree with `--runxfail`: the
missing-surface list is exactly round 21's — B7 settlement (#2723), B4 tenant
policy (#2716), the B2 trial/entitlement migration (#2715), and Accepted ADR
links for D1–D4 (#2708–#2711). Only the develop reference ("INCOMPLETE at
develop 264f637d84") and the landed list were stale, so
`test_m7_certification_readiness.py` was re-pinned to "INCOMPLETE at develop
1c4572cbae", adding A1 (#2739, canonical asynchronous interaction contract —
one durable pause classification authority, no commercial surface) to the
landed list. Nothing else in the gate changed; strict xfail semantics are
intact (the gate still xfails, not XPASSes, and `--runxfail` still fails with
the identical list).

## Re-measurement at merged tree `9e6c1df3f0`

- Lane fitness suites (`test_m7_certification_readiness.py`,
  `test_m7_b8_funnel_certification.py`,
  `test_graph_runtime_commercial_purity.py`, develop's
  `test_m7_commercial_boundary.py`, develop's
  `test_commercial_ownership_boundary.py`) plus A1's
  `tests/graph/durable_runs/test_interaction_contract.py`: **137 passed,
  5 xfailed** — round 21's 51+5 shape plus A1's 86 contract tests, all green on
  the merged tree, so A1's pause-classification changes to `nodes/base.py`
  carry no commercial imports and break no commercial boundary.
- `--runxfail` on readiness + funnel certification + graph purity reproduces
  **exactly the 5 designed failures** (same set as rounds 14–21): the
  readiness gate, three AC2 provision-side duplicate reproductions (owned by
  open #2725/#2723/#2714/#2715) and the AC3 mid-cycle-cancellation D2
  divergence (ADR-120826-5aba Proposed — divergence recorded, not chosen).
- Spot re-execution of named AC tests: AC1 month-boundary parametrization
  (`test_ac1_no_reward_is_eligible_before_the_full_paid_month`) **4 passed**
  (offer, trial-started, paid-activation, one-second-before-month-end); AC4
  opt-out seam test **1 passed**.
- HTTP funnel certification at HEAD's surface
  (`packages/maestro-server/tests/api/test_adoption_b8_certification.py`):
  **5 passed, 1 xfailed** — AC1 production HTTP funnel, AC2 same-worker replay
  control, AC4 production HTTP opt-out, and both privacy-safe conversion-fact
  parametrizations pass; the AC2 fresh-worker object-state replay duplication
  remains a strict xfail reproduction owned by upstream #2725/#2723/#2714.
- Broader slices (`packages/maistro-core/tests/referral`,
  `packages/maistro-core/tests/adoption`,
  `packages/maistro-server/tests/api/test_adoption_api.py`,
  `test_adoption_b8_certification.py`): **110 passed, 1 xfailed**.
- `uv run ruff check .`: clean. `uv run ruff format --check .`: 7873 files
  already formatted.
- CI gates, all exit 0: `check-contract-markers.py`, `check-doc-links.py`,
  `check-merge-markers.py`, `check-reachability.py` (1598 production modules —
  +1 from A1's `durable_runs/interaction.py`), `check-suite-inventory.py`
  (21 suites match the recorded inventory; A1's suite carries its own note
  `2705-interaction-contract.md` from develop), `check-test-duplicates.py`,
  `check-backlog-consistency.py`.
- Inventory delta: +0/+0 (this round authored no tests; A1's new suite carries
  develop's own recorded note).

## AC evidence state at candidate (unchanged in substance from rounds 14–21)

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
  ownership-boundary gates all pass at the merged tree. Realized referral cost
  remains gated on Stronghold-owned money movement per Proposed
  ADR-120826-2711.

## Verdict

**BLOCKED at candidate `9e6c1df3f0` (merge of origin/develop 1c4572cbae +
re-pin)** — the develop sync is resolved in its actionable part
(conflict-free; gate re-pinned to the new base with an unchanged,
re-measured blocker set), and the residual block is entirely upstream:
B4 (#2716), B7 (#2723), the B2 migration (#2715), D1 (#2708) ratification and
the still-Proposed D2/D3/D4 records. The branch itself is gate-green with
honest strict xfails. This verdict is an evidence handoff for the
orchestrator, not integration approval; no issue closure actions were taken.
