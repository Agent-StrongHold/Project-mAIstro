---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 20 — develop sync to a83f69db4c (#2749 decision-record map) and gate re-pin

## Role and scope

Verifier/writer round at exact starting head
`34e97c7c0c0a6f7fd8dd9b8c134e9e8186f5b684` (round-19 tip, worktree clean on
arrival). No driver `check-*.log` files were supplied in the job directory
(manifest `checks: []`); every result below was executed at the candidate by
this round. The lane assignment names develop base
`a83f69db4c5d97515f49801f10fe554bd5b0c176`; `git fetch origin` confirmed
`origin/develop` had advanced exactly one commit past the round-19 base
(`8f3cf4fde`).

## Develop sync

- The new develop commit is `a83f69db4c` — "Ratify D1-D4 owner decisions as
  durable decision records gating all M7 implementation (#2749)". Its file set
  (`git diff --name-only 8f3cf4fde..origin/develop`, 5 files) is:
  `docs/planning/epic-2704-decision-gates.md` (new decision-gate map),
  `docs/testing/inventory-notes/auto-2704-...-1-c1e5.md`,
  `packages/maistro-core/src/maistro/workspaces/referral_attribution/model.py`
  (`DEFAULT_REFERRAL_EXPIRY_DAYS` moved behind `MAISTRO_REFERRAL_EXPIRY_DAYS`
  env config with the shipped `30` fallback — the D2-class expiry term is no
  longer banked as a literal), the new
  `packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py`
  (+500 lines) and `test_referral_attribution.py` env-config tests.
- Overlap with this branch's changed paths: none of them conflicts —
  `git merge origin/develop` produced **zero conflicts** at `6e8ce6fdde`.
- Consequence for the block: **none of the four blockers moved.** Despite its
  title, #2749 authors the durable decision-record *map* and an executed
  boundary; `status:` of all three landed records (ADR-120826-5aba #2709,
  ADR-120826-d3e5 #2710, ADR-120826-2711 #2711) is still `Proposed` at
  `a83f69db4c`, and D1 (#2708) still has no record at all. B4 (#2716), B7
  (#2723) and the B2 migration (#2715) are likewise untouched.

## Readiness gate re-pin (evidence-based, not cosmetic)

Before editing, the gate was run at the merged tree with `--runxfail`:
`test_m7_certification_surface_exists` fails with exactly the same missing
list as round 19 — B7 settlement surface (#2723), B4 tenant promotion/opt-out
authority (#2716), the B2 trial/entitlement migration (#2715), and Accepted
ADR links for D1–D4 (#2708–#2711). Only the develop reference in the xfail
reason was stale, so `test_m7_certification_readiness.py` was re-pinned to
"INCOMPLETE at develop a83f69db4c", with the #2749 map/boundary landing
recorded and the still-Proposed ratification state named. Nothing else in the
gate changed and no marker was weakened.

## Re-measurement at merged tree `6e8ce6fdde`

- Lane fitness suites
  (`test_m7_certification_readiness.py`,
  `test_m7_b8_funnel_certification.py`,
  `test_graph_runtime_commercial_purity.py`, and develop's new
  `test_m7_commercial_boundary.py`): **46 passed, 5 xfailed** — the same
  shape as round 19, plus the 28-test develop boundary gate now passing
  against this branch's production tree (including the adoption funnel-facts
  surface added by this lane).
- `--runxfail` on readiness + funnel certification reproduces **exactly the 5
  designed failures**: the readiness gate plus 3 AC2 provision-side duplicate
  reproductions (owned by open #2725/#2723/#2714/#2715) and the AC3
  mid-cycle-cancellation D2 divergence (ADR-120826-5aba Proposed — divergence
  recorded, not chosen).
- Broader slices (`packages/maistro-core/tests/referral`,
  `packages/maistro-core/tests/adoption`,
  `packages/maistro-server/tests/api/test_adoption_api.py`,
  `test_adoption_b8_certification.py`, plus develop's new
  `test_referral_attribution.py` env-config cases): **109 passed**.
- `uv run ruff check .` and `uv run ruff format --check .`: clean.
- CI gates, all exit 0: `check-contract-markers.py`, `check-doc-links.py`,
  `check-merge-markers.py`, `check-reachability.py`,
  `check-suite-inventory.py`, `check-test-duplicates.py`,
  `check-backlog-consistency.py`.
- Ledger drift: `git diff --numstat origin/develop -- quality/` is empty;
  `quality/` untouched by this branch.

## AC evidence state at candidate (unchanged in substance from rounds 16–19)

- **AC1** (no reward before full paid month): component month-boundary
  positivity/negativity proven by
  `test_ac1_no_reward_is_eligible_before_the_full_paid_month` (4 params,
  including one-second-before-month-end) and the exact-exclusive-boundary
  test — passing. Production settlement E2E remains gated on B7 (#2723,
  open).
- **AC2** (no duplicates under concurrent/replayed events): record-authority
  and replay halves pass; provision-side duplicates remain strict-xfail
  reproductions owned by open #2725/#2723/#2714/#2715.
- **AC3** (self-referral, refunds, chargebacks, early cancellation):
  self-referral and pre/post-vesting reversal tests pass; mid-cycle
  cancellation divergence remains a strict xfail by design.
- **AC4** (tenant opt-out): fail-closed seam test passes; production
  tenant-policy authority is B4 (#2716, open) — policy-sourced E2E UNVERIFIED.
- **AC5** (evidence, economics, graph purity): discount-economics,
  engine-prices-nothing, `test_graph_runtime_commercial_purity.py`, runtime
  import-closure and the develop commercial-boundary gate all pass. Realized
  referral cost remains gated on Stronghold-owned money movement per Proposed
  ADR-120826-2711. New this round: the D2-class referral-expiry term is now
  configuration-resolved at the D4 boundary (`MAISTRO_REFERRAL_EXPIRY_DAYS`,
  fallback 30) per #2749, so the branch no longer carries that owner parameter
  as a literal — a parameters-shape step toward D2, not a ratification.

## Verdict

**BLOCKED at candidate `6e8ce6fdde` (merge of origin/develop a83f69db4c +
re-pin)** — the develop sync is resolved in its actionable part
(conflict-free; gate re-pinned to the new base with an unchanged,
re-measured blocker set) and the residual block is entirely upstream: B4
(#2716), B7 (#2723), the B2 migration (#2715), D1 (#2708) ratification, the
D2/D3/D4 records still Proposed after #2749, and the AC2 claim owners. The
branch itself is gate-green with honest strict xfails. Verdict is an
evidence handoff for the orchestrator, not integration approval; no issue
closure actions were taken.
