# Epic #911 Slice E disposition — Multi-Objective, Archive, and Novelty Search

Issue: #3005 (slice `multi-objective-archive-novelty-search`, priority P1).
Parent epic: #911. Initiative: #879. Research plan:
[docs/research/911-optimization-search-synthesis-learned-improvement.md](../research/911-optimization-search-synthesis-learned-improvement.md)
(families E "multi-objective optimization" and G "archive/novelty methods",
merged into this slice). Ledger: `docs/planning/epic-911-slices.json` (retired
from the tree with the #3092 doc cleanup; slice scope recovered from git
history at `72cb96dd2^`).

## Disposition: INCUBATE

The Pareto-front and novelty/quality-diversity machinery is implemented,
tested, and integrated into `maistro-evolve`'s selection seam as an **opt-in**
campaign mode (`EvolutionConfig.selection_mode = "pareto" |
"quality_diversity"`), inside the package's existing experimental posture
(ADR-088). The default scalarized path is unchanged bit-for-bit and remains
the shipped recommendation. Promotion to "graduate" requires the one
experiment this bounded slice could not run: a live-benchmark campaign
comparison at matched *frontier* budget (below).

The quantified answer to the slice's deciding question ("does Pareto
dominate?") is **conditional, and both sides are measured**:

| Landscape | Selection policy | Final front hypervolume (origin ref) | ε-indicator |
|---|---|---|---|
| Trade-off-free (cost/latency independent of quality) | scalarized | **0.9418** | ε(S,P) = 0.0000 |
| Trade-off-free | Pareto | 0.7635 | ε(P,S) = 0.2753 |
| Conflicting (quality erodes cost/latency) | Pareto | **0.3829** | ε(P,S) = 0.1525 |
| Conflicting | scalarized | 0.3082 | ε(S,P) = 0.4317 |

Both policies consumed exactly 56 evaluations (8 seed + 8 generations × 6
offspring, one measurement per candidate) and shared the same noise stream —
matched evaluation budget, exactly; the only difference is the selection rule.
Reproduced deterministically by
`test_tradeoff_free_landscape_scalarized_dominates`,
`test_conflict_landscape_pareto_dominates`, and
`test_campaign_experiment_is_reproducible` in
`packages/maistro-evolve/tests/test_pareto_selection.py`.

Reading: when quality structurally conflicts with cost/latency (the slice's
premise — capable candidates cost more to run), Pareto selection covers
strictly more of the front at equal budget (hypervolume +24% relative,
0.3829 vs 0.3082) while the scalarized ruler collapses onto one interior
point. When no conflict exists, scalarized convergence is strictly better —
the slice's own decision rule ("if Pareto does not dominate at equal budget,
scalarized weights remain justified") holds on that side too. The weights
therefore stay justified as the default until a live campaign shows its
landscape sits on the conflicting side.

## What shipped

- `packages/maistro-evolve/src/maistro_evolve/pareto.py` — measured objective
  vector (quality = gated capability; cost/latency efficiency; missing
  evidence scored pessimistically at `MISSING_EVIDENCE_CREDIT`), weak
  dominance, deterministic non-dominated sorting, crowding distance, exact 2D
  and 3D hypervolume (z-sweep), additive ε-indicator, and deterministic front
  table/scatter rendering.
- `packages/maistro-evolve/src/maistro_evolve/novelty.py` — behavior
  characterization over `diversity.trait_vector`, kNN novelty with a
  pessimistic floor (no recorded behavior ⇒ 0.0, never "infinitely novel"),
  append-only `NoveltyArchive` (self-excluded by id; clones count as
  distance-0 neighbors; a candidate present in both the archive and the
  current population is one neighbor, merged by id), and `MAPElitesGrid` with strict admission (ties never
  overturn; missing-evidence candidates claim empty cells only).
- `EvolutionCycle` integration: per-cycle front computation over the measured,
  gate-passing candidates; pareto/novelty stamps on genomes; per-cycle
  `SelectionReport` (front, comparison numbers, table, scatter) kept on
  `cycle.selection_reports` and logged; survivor protection along the front
  (via `PopulationStore.cull_bottom(..., protect=...)`); a cycle in which no
  candidate passes the gate produces no report and falls through to the
  standard unprotected cull (a failed generation is culled by fitness, never
  aborts the campaign); parent draw through a
  pareto/QD tournament that mirrors the Elo tournament's shape.
- `PopulationStore.cull_bottom` gained a keyword-only `protect` set (default
  `None` preserves pre-slice behavior exactly).

## Acceptance criteria evidence

- **Pareto-front machinery integrated into EvolutionCycle / tournament
  selection** — `EvolutionCycle._selection_bookkeeping` + `_breed_island_for_mode`
  / `_breed_island_multi_objective` / `_spawn_pareto_children`;
  `test_pareto_mode_reports_front_and_stamps_rankings`,
  `test_qd_parent_draw_never_selects_unevaluated_genome`.
- **Quality/cost/latency Pareto front computed and visualized for each
  campaign** — `SelectionReport.front_table` / `front_scatter` (deterministic;
  `test_render_front_table_*`, `test_render_front_scatter_*`), produced every
  pareto/QD cycle and logged (`evolve_selection` / `evolve_selection_front`).
- **Pareto selection vs. scalarized weights compared at matched evaluation
  budget; quantified answer** — the per-cycle report carries the
  same-evidence survivor comparison (`hv_pareto_set`, `hv_scalarized_set`,
  ε both directions; `test_match_budget_comparison_quantifies_divergence`),
  and the table above is the campaign-level answer at exactly equal
  evaluation counts.
- **Novelty search / quality-diversity integrated into the same tournament** —
  `novelty.py` consumed by the same parent seam
  (`test_qd_mode_stamps_novelty_and_elites`,
  `test_qd_novelty_separates_structurally_diverse_candidates`).
- **Historical-retention gate verified: no promotion regresses a prior
  scenario without a GovernanceDecision** —
  `test_retention_gate_blocks_front_member_that_regresses_history`,
  `test_retention_gate_untouched_by_selection_mode`,
  `test_governance_override_requires_objective_change`-equivalent flow in
  `test_pareto_selection.py`; the gate is exercised through the real
  `promote_audited` path under the new modes.
- **Missing-evidence pessimistic credit (0.0) verified under novelty/QD
  selection** — `test_missing_evidence_credit_holds_under_qd_front`,
  `test_qd_never_rewards_absent_evidence`,
  `test_objective_vector_missing_evidence_gets_pessimistic_credit`,
  `test_novelty_score_empty_record_is_pessimistic_zero`,
  `test_map_elites_strict_admission`.
- **Improvement yield and generalization measured vs. fitness-only baseline** —
  improvement yield: hypervolume deltas above (conflict landscape: Pareto's
  final population covers more volume at equal budget). Generalization: the
  trade-off-free landscape acts as the out-of-distribution check for the
  Pareto policy — it is *worse* there, which is recorded rather than hidden
  (negative findings are first-class per the initiative guardrails).
- **Disposition documented with evidence** — this document.

## Comparison dimensions (epic contract)

1. **Improvement yield** — conflict landscape: +0.0747 absolute hypervolume
   (0.3829 vs 0.3082) at equal budget for Pareto selection; no yield claimed
   for live benchmarks (not run).
2. **Sample efficiency** — the comparison is at matched budget by
   construction; the pareto/QD paths consume **zero** additional evaluations
   (selection over already-measured evidence), so any front gain is free at
   the measurement level.
3. **Gaming susceptibility** — the behavior descriptor is structural
   (architecture traits), not score-derived, so novelty cannot be inflated by
   gaming the benchmarks; the evidence gate (measured, gate-passing only)
   blocks the obvious exploit of *not being evaluated* (pinned by
   `test_qd_never_rewards_absent_evidence`). The hypervolume metric itself is
   computed from measured vectors only.
4. **Reproducibility** — fixed seed ⇒ byte-identical numbers
   (`test_campaign_experiment_is_reproducible`,
   `test_qd_campaign_deterministic_across_seeded_runs`,
   `test_comparison_is_deterministic_across_runs`). Front membership is
   order-independent (`test_non_dominated_sort_is_order_independent`).
5. **Compute cost** — non-dominated sort is O(n²) comparisons per cycle
   (n ≤ population cap 200); the 3D hypervolume is O(k · n log n) over
   distinct z-levels. The whole bookkeeping ran in milliseconds in the test
   suite (56-candidate campaigns inside a 0.2 s test).
6. **Generalization beyond the optimization set** — covered qualitatively by
   the two-landscape design (the Pareto advantage is conditional on the
   landscape's conflict structure); a held-out *benchmark-family* check
   remains open, listed below.

## Governance boundary (epic contract)

Selection is intra-campaign ordering only. No mode touches promotion:
activation still flows exclusively through `PopulationStore.promote_audited`
(`PromotionContract` + human `approved_for_promotion` gate + the archive's
historical-retention gate), and the tests pin that a front-0 member wins
nothing without them. `maistro.governance.promotion` (ADR-100126-a9c4)
remains the only promotion authority.

## Open work for graduation

1. Live-benchmark campaign comparison: two real `run_cycle` campaigns
   (scalarized vs pareto) at matched frontier-model evaluation spend over the
   proxy suite, reporting the same hypervolume/ε pair on the *measured*
   fronts. This is the experiment that would move the disposition from
   INCUBATE to a GRADUATE/REJECT decision.
2. Held-out benchmark-family generalization: select on one benchmark family,
   measure the front on another.
3. If Pareto graduates, decide whether the diversity/Elo context terms should
   migrate out of the scalarized total (they are absent from the Pareto
   vector by the role split in `fitness.COMPONENT_ROLES`).
