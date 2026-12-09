---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 21 — develop sync to 264f637d84 (A5 #2747, A8 #2744) and gate re-pin

## Role and scope

Verifier/writer round at exact starting head
`0f631fb8a94bfca706a2b6fa06b691d516939a17` (round-20 tip, worktree clean on
arrival). The lane brief names no driver `check-*.log` files (manifest
`checks: []`); every result below was executed at the candidate by this
round. The prior job (`9ea94290df49473495d458dcbbf93ed8`) died purely on
output-contract format (`agent_exit: 0`, error "expected one MAISTRO_RESULT
JSON line") — no tree defect was involved; the round-20 branch state was
reused, not rebuilt.

## Develop sync

- The lane assignment names develop base
  `264f637d84ac4a387a864a3836bf8eba1b32a104`. `git fetch origin` confirmed
  `origin/develop` had advanced exactly two commits past the round-20 base
  (`a83f69db4c`): `41bf01a904` (M3 A5, governed communication adapters,
  #2747) and `264f637d84` (M3 A8, settle external interactions through
  durable canonical graph continuation, #2744).
- File set (`git diff --stat a83f69db4c..origin/develop`, 30 files,
  +6648/−36): `capabilities/email*`, `delivery/{dispatch,email,governed,
  invitation,receipts,wiring}`, `graph/durable_runs/{authoritative_fold,
  executor,stores}`, plus their test suites (email adapter/durability/
  loopback, governed wiring, invitation replies, HITL settlement guard,
  mixed-frontier independence, PG external-settlement replicas) and one
  vulture-baseline row deletion.
- Overlap with this branch's changed paths: none — `git merge origin/develop`
  produced **zero conflicts** at `25d7eeb833`. No `uv.lock`/`pyproject.toml`
  change entered via the merge; `git diff --numstat origin/develop --
  quality/` is empty (this branch's `quality/` equals develop's; the one
  vulture-baseline row deletion is develop's own, carried verbatim).
- A8's "settlement" is **external-interaction HITL settlement** (graph
  pause/answer continuation semantics, duplicate-answer refusal in the
  crash window), not commercial referral settlement. Consequence for the
  block: **none of the four blockers moved.** B4 (#2716), B7 (#2723), the
  B2 migration (#2715), D1 (#2708) and the D2/D3/D4 ratifications are
  untouched by A5/A8 — both are M3 interaction slices.

## Readiness gate re-pin (evidence-based, not cosmetic)

Before editing, the gate was run at the merged tree with `--runxfail`:
`test_m7_certification_surface_exists` fails with exactly the round-20
missing list — the B7 settlement surface (#2723), the B4 tenant
promotion/opt-out authority (#2716), the B2 trial/entitlement migration
(#2715), and Accepted ADR links for D1–D4 (#2708–#2711). Only the develop
reference in the xfail reason was stale, so
`test_m7_certification_readiness.py` was re-pinned to "INCOMPLETE at
develop 264f637d84", adding A5 (#2747) and A8 (#2744) to the landed list
with A8's settlement term explicitly scoped as HITL/interaction, not
commercial. Nothing else in the gate changed and no marker was weakened;
strict xfail semantics are intact (the gate still xfails, not XPASSes).

## Re-measurement at merged tree `25d7eeb833`

- Lane fitness suites (`test_m7_certification_readiness.py`,
  `test_m7_b8_funnel_certification.py`,
  `test_graph_runtime_commercial_purity.py`, develop's
  `test_m7_commercial_boundary.py`, develop's
  `test_commercial_ownership_boundary.py`): **51 passed, 5 xfailed** —
  the same shape as round 20 (46+5) plus the 5-test D4 ownership boundary
  suite now included in the lane invocation; all pass against the merged
  A5/A8 production tree, so the new `delivery/`/`capabilities/` modules
  and the `graph/durable_runs` continuation changes carry no commercial
  imports and break no commercial boundary.
- `--runxfail` on readiness + funnel certification + graph purity
  reproduces **exactly the 5 designed failures** (same set as rounds
  14–20): the readiness gate, three AC2 provision-side duplicate
  reproductions (owned by open #2725/#2723/#2714/#2715) and the AC3
  mid-cycle-cancellation D2 divergence (ADR-120826-5aba Proposed —
  divergence recorded, not chosen).
- Spot re-execution of named AC tests: AC1 month-boundary parametrization
  (`test_ac1_no_reward_is_eligible_before_the_full_paid_month`) **4
  passed**; AC4 opt-out seam test **1 passed**.
- Broader slices (`packages/maistro-core/tests/referral`,
  `packages/maistro-core/tests/adoption`,
  `packages/maistro-server/tests/api/test_adoption_api.py`,
  `test_adoption_b8_certification.py`): **109 passed**. Develop's new
  A5 delivery suites (`packages/maistro-core/tests/delivery`): **125
  passed** on the merged tree.
- `uv run ruff check .` and `uv run ruff format --check .`: clean.
- CI gates, all exit 0: `check-contract-markers.py`,
  `check-doc-links.py`, `check-merge-markers.py`, `check-reachability.py`
  (1597 production modules), `check-suite-inventory.py` (21 suites match
  the recorded inventory — the merge added no unrecorded suites),
  `check-test-duplicates.py`, `check-backlog-consistency.py`.
- Inventory delta: +0/+0 (this round authored no tests; develop's new
  suites carry develop's own recorded inventory).

## AC evidence state at candidate (unchanged in substance from rounds 14–20)

- **AC1** (no reward before full paid month): evaluator month-boundary
  positivity/negativity and the exact-exclusive-boundary test pass;
  production settlement E2E remains gated on B7 (#2723, open).
- **AC2** (no duplicates under concurrent/replayed events): record-authority
  and replay halves pass; provision-side duplicates remain strict-xfail
  reproductions owned by open #2725/#2723/#2714/#2715.
- **AC3** (self-referral, refunds, chargebacks, early cancellation):
  self-referral and pre/post-vesting reversal tests pass; mid-cycle
  cancellation divergence remains a strict xfail by design.
- **AC4** (tenant opt-out): fail-closed seam test passes; production
  tenant-policy authority is B4 (#2716, open) — policy-sourced E2E
  UNVERIFIED.
- **AC5** (evidence, economics, graph purity): discount-economics,
  engine-prices-nothing, `test_graph_runtime_commercial_purity.py`, the
  runtime import closure and develop's commercial-boundary +
  ownership-boundary gates all pass at the merged tree. Realized referral
  cost remains gated on Stronghold-owned money movement per Proposed
  ADR-120826-2711.

## Verdict

**BLOCKED at candidate `25d7eeb833` (merge of origin/develop 264f637d84 +
re-pin)** — the develop sync is resolved in its actionable part
(conflict-free; gate re-pinned to the new base with an unchanged,
re-measured blocker set), and the residual block is entirely upstream:
B4 (#2716), B7 (#2723), the B2 migration (#2715), D1 (#2708) ratification
and the still-Proposed D2/D3/D4 records. The branch itself is gate-green
with honest strict xfails. This verdict is an evidence handoff for the
orchestrator, not integration approval; no issue closure actions were
taken.
