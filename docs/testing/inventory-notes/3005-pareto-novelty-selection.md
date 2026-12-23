---
inventory-delta:
  packages/maistro-evolve/tests: +60
---
# 3005-pareto-novelty-selection

Added `packages/maistro-evolve/tests/test_pareto_selection.py` and
`packages/maistro-evolve/tests/test_novelty_qd.py` for epic #911 slice E
(multi-objective, archive, and novelty search, issue #3005). 60 collected
node IDs added, 0 removed, no existing test edited. 1288 collected before,
1348 after.

- Pareto machinery: weak dominance semantics (no self-dominance, one-dim loss
  blocks), deterministic non-dominated sorting (identical vectors share a
  front; order-independent partitions), crowding distance (boundary = inf,
  normalized interior spread, degenerate fronts), exact 2D/3D hypervolume
  (staircase area, nested cubes, union-of-boxes with overlap, clipping below
  the reference, translation invariance, dimension rejection), and the
  additive ε-indicator sign semantics plus empty-side infinities.
- Pessimistic evidence (#853 carried into the new seam): missing cost/latency
  measurements map to `MISSING_EVIDENCE_CREDIT` (0.0) in the objective vector
  and never out-score a real measurement; gated-out quality is 0.0; an
  equal-quality candidate with unmeasured efficiency is DOMINATED, not
  co-front.
- Cycle integration: `selection_mode="pareto"`/`"quality_diversity"` stamp
  front ranks and build per-cycle `SelectionReport`s (front table, scatter,
  matched-budget hypervolume/ε comparison); scalarized default produces no
  reports, no stamps, unchanged breeding/culling (regression guard); front
  survivors are protected from the cull; determinism of reports across seeded
  runs; the #853 recomputability evidence guard still runs under pareto mode.
- Novelty/QD: kNN novelty (empty record = 0.0, not infinite novelty), archive
  self-exclusion with clone counting, MAP-Elites strict admission (ties never
  overturn; missing-evidence candidates claim empty cells only), QD-mode
  stamps, unevaluated-but-novel candidates excluded from fronts/protection/
  elites/parentage, gated-out candidates excluded by constraint, out-of-range
  behavior-dim rejection, grid rebuild on config change.
- Salvage review round (+4): robustness and correctness of the same seam,
  each shown to fail against the pre-fix code. (1) A generation in which no
  candidate passes the hard gate has an empty measured set; the cycle now
  completes with no report, no rankings, no stamps and an unprotected cull
  instead of aborting the campaign with `IndexError` on front 0
  (`test_no_measured_candidates_degrades_to_unprotected_cull`, both
  multi-objective modes). (2) A survivor recorded in the campaign archive and
  re-measured in the current population is one kNN neighbor, not two — the
  novelty mean no longer double-weights the behaviors that already won the
  previous cycle; distinct clones still count separately
  (`test_novelty_archive_counts_neighbor_in_archive_and_population_once`,
  hand-computed; `test_qd_novelty_counts_survivors_once_across_cycles`, two
  real `run_cycle` calls).
- Governance boundary: a front member without human approval is refused by
  `promote_audited`; a front member that regresses a proven scenario is
  blocked by the historical-retention gate with and without a
  `GovernanceDecision` override, under every selection mode — selection
  confers no promotion authority.
- Quantified slice experiment ("does Pareto dominate?"): two deterministic
  synthetic-landscape replays at exactly matched evaluation budget (56
  evaluations each policy): trade-off-free landscape → scalarized wins
  (decision rule "if Pareto does not dominate, scalarized weights remain
  justified"); conflicting quality/cost/latency landscape → Pareto wins;
  both reproducible byte-for-byte per seed. Numbers recorded in
  `docs/planning/epic-911-slice-e-disposition.md`.
