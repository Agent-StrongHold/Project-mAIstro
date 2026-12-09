---
inventory-delta:
  packages/maistro-core/tests: +0
---
# issue-2726-b8-round13-b1-develop-merge

Issue #2726 (M7-B8), round 13. The assigned develop base moved from
`eba7d05afdc5572684f22e8c0644359661a337fa` to
`8bd310b5b6cce07f909f6e87e5ab1857847dbf39` (B1 #2714, external-principal
conversion, via PR #2741). The certification branch merged it (merge commit
`977a8d5a30d`). No test node was added, removed or renamed; the suite counts
are unchanged (the delta block records `+0`).

## What moved

- `packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`
  (still 2 node IDs): the docstring state block and the `xfail(strict=True)`
  reason were re-pinned to develop `8bd310b5b6` and the landed list now
  includes B1 (#2714, PR #2741). Gate logic untouched; the gate still fails
  strict on the same five gaps (B4 #2716, B7 #2723, the B2 #2715 migration,
  D1 #2708, D4 #2711).
- Merge health: `git diff --numstat origin/develop -- quality/` is empty —
  the per-identity ledgers (including the `shipped-surface-truth.json` rows
  PR #2741 appended on develop) match origin/develop exactly; this branch
  never touches `quality/`.
- File-overlap check before merging: `git show 8bd310b5b6 --name-only`
  versus the branch's changed files — zero overlap (develop touched
  `packages/hive-conductor/**`, `docs/adr/`, `docs/specs/`,
  `quality/shipped-surface-truth.json`; the branch touches
  `packages/maistro-*/**` and `docs/testing/**`), so the merge was
  conflict-free.

## Gap reconciliation after B1 landed

The previous round attributed the AC2 settlement xfails to owners
"#2723 (PR #2728 open) / #2714 (PR #2741 open) / #2725". With PR #2741 now
merged, the `--runxfail` failure set is byte-identical to round 12
(5 failed / 25 passed): the three AC2 settlement reproductions, the AC3
cancellation-policy divergence, and the readiness gate. B1 was therefore
never a true owner of a failing assertion — the exactly-once pre-provision
claim AC2 needs is B7's (#2723) contract, and B1's conversion flow is
upstream of the funnel. Remaining blockers, all still open as WIP PRs on
origin/develop: B4 #2716 → PR #2748, B7 #2723 → PR #2728, B2 #2715 →
PR #2743, D1 #2708 → PR #2730, D4 #2711 → PR #2745.

## Evidence (all re-executed locally at merge `977a8d5a30d`)

- `uv run ruff check .` — all checks passed; `uv run ruff format --check .`
  — 7816 files already formatted.
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py
  packages/maistro-core/tests/fitness/test_m7_certification_readiness.py
  packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py -q`
  — **33 passed, 5 xfailed**.
- `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py -q`
  — **4 passed**.
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py
  packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail -q`
  — **5 failed, 25 passed**, failures exactly:
  `test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted`,
  `test_ac2_two_workers_sharing_the_durable_record_authority_provision_once`,
  `test_ac2_retry_after_a_lost_provision_response_creates_no_second_account`
  (owner B7 #2723), `test_ac3_mid_cycle_cancellation_without_refund_keeps_qualification_per_adr_d2`
  (owner D2 ADR-120826-5aba ratification), and
  `test_m7_certification_surface_exists` (the five gaps above).
- `uv run pytest packages/hive-conductor/backend/tests/test_external_principal_conversion.py
  packages/hive-conductor/backend/tests/test_oauth_product_wiring.py -q`
  — **100 passed**: the merged B1 production path is healthy in this tree.
