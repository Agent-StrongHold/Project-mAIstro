---
inventory-delta:
  packages/maistro-core/tests: +16
---
# 2993-strategy-preference-governed

Slice #2993 (epic #908 family E): persistent Graph/strategy preferences riding
governed promotion only. No product code — the strategy-preference prototype
(store, candidates, selectors, workload) lives entirely inside one new research
module under `packages/maistro-core/tests/graph/`, mirroring the M8-D2
harness pattern (AST-pinned import allowlist, ADVISORY_ONLY marker, no
executor/run-store/orchestrator reachable).

`packages/maistro-core/tests/graph/test_m8i_strategy_preference_governed.py`
(new module, +16 tests, 0 removed):

- Governance/mechanism tests (11): the prototype store's only write path
  (`promote_preference`) proven end to end — governed promotion persists a
  preference with producer-tagged evidence; the Run → NodeRun → Attempt triple
  must be complete (any blank member refuses); the shipped
  `OutcomeEvidenceGauntlet` refuses thin/failing evidence (min_uses,
  success_rate, confidence) and appends no record; self-approval is refused;
  no-op re-promotion is refused; re-promotion from a stale base is refused
  (`StaleCandidate`) and the rebased candidate promotes; a reversed promotion
  stops resolving while re-promoting its content stays a no-op; a candidate
  editing the routing evaluator's own constitution is refused
  (`ProtectedConstituentEdit`); a structural pin that the store's public
  surface has exactly one mutating method (no ungoverned write path); the AST
  import-allowlist and ADVISORY_ONLY boundary guards.
- Experiment tests (5): the stationary-phase measurement (governed arm beats
  the optimization-cycle baseline on realized success 93 vs 91 /144, selection
  accuracy 89 vs 62 /144, regret 29.75 vs 37.69 at matched budget — pinned
  exactly on the seeded workload); the drift/stale-preference measurement (the
  preference-only arm loses to the plain baseline 67 vs 73 /108 after the
  flip, the governed arm recovers to 74 via fresh-signal override + governed
  re-promotion, paying a rigidity cost it cannot erase); the promotion-attempt
  census (27 attempts, 4 promotions, 23 refusals — 13 no-op + 10 gauntlet —
  the path is a gate, not a rubber stamp); the variant layer
  (`VariantSelector`) processing every Run in every arm without bypass; and
  budget matching across all three arms.

Validation: `uv run pytest packages/maistro-core/tests/graph/ -q` (2790
passed, 155 skipped, 4 xfailed), `uv run ruff check .`,
`uv run ruff format --check .`, and
`uv run python scripts/check-suite-inventory.py --suite
packages/maistro-core/tests` green after this delta. Re-validated after the
develop sync to `a680c0422`: same counts, and
`tests/test_m8_emerging_direction_dispositions.py` (15 passed) against the
908 note reconciled with slice #2992's family-D record.
