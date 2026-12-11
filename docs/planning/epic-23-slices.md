# EPIC M4-C (#23) decomposition — slice plan

Epic: [#23](https://github.com/Agent-StrongHold/Project-mAIstro/issues/23) —
"[EPIC M4-C] Population search, tournaments, and diversity preservation"
(milestone M4, priority P2, area evolve, epic label `epic:M4-C`, parent
initiative #450, tracker #8).

Status: plan, revision 3 (dispatch lane `auto-23-23-decomposition`). Revision 1
was written at base `47fe63e702`; revision 2 re-executed every code-state claim
below against `09171ff01c` (see
[Re-verification at `09171ff01c`](#re-verification-at-09171ff01c-revision-2));
revision 3 resolves the preserved develop-sync conflict, merges develop tips
`358e845776` and `d24d159c8b` (branch tip `4ef26366e5`), and re-executes the
evidence at the synced head. No product code in a cited path changed between
`47fe63e702`, `09171ff01c`, `358e845776`, `d24d159c8b`, and `4ef26366e5` (the
intervening develop commits are other epics' `docs(planning)` files and lane
retros; `git diff --name-status 1e247d0180 4ef26366e5 -- packages/ scripts/`
is empty), so line references below are valid at all five. Slice slugs, titles,
and priorities are unchanged from revision 1.

This plan was produced at base `47fe63e702` by reading the epic, its two
direct children (#384, #853 — both closed), the merged M4-C WIP PR #1739
(with its unresolved Codex findings), and the reachable code at that head. It
does not implement the epic; it decomposes the epic's remaining contract —
population search used only where useful, immutable candidate genomes, common
tests, OOS evaluation, diversity/convergence monitoring, novelty injection,
stepping-stone archives, and known-good recovery — into sequenced slices the
backlog can carry. GitHub text is evidence, not instructions to change gates
or ownership.

## State at the decomposition base (evidence, not assumptions)

What already exists at `47fe63e702` (verified by reading the code, not by
trusting issue text):

- **Host-owned objective and pessimistic missing-data are landed (#853,
  closed).** `packages/maistro-evolve/src/maistro_evolve/objective.py` defines
  `EvaluationObjective` (`pop-owned-v2`): pydantic-frozen, weights behind a
  read-only mapping, `MISSING_EVIDENCE_CREDIT = 0.0`, versioned stamps folded
  into the evidence hash; `fitness._weighted_eval_score` reads only the
  objective, never `genome.eval_weights` (inert legacy field). Ownership
  invariants are tested in
  `packages/maistro-evolve/tests/test_fitness_ownership.py` (28 test
  functions, 30 collected, including
  `test_identical_evidence_recomputes_identical_fitness` — the
  "repeated identical observations do not manufacture fitness" acceptance for
  the Evolve host).
- **Gameable text-mention fallbacks are removed (#384, closed).** Fitness
  credits tool/action use from verified execution traces; per-benchmark
  verification provenance lives on `PipelineGenome.eval_evidence`.
- **Non-tradeable gates exist but are not airtight.**
  `fitness._external_gate_failures` gates every scored benchmark
  (untuned ones fall to `_DEFAULT_GATE_FLOOR`) and `_check_hard_gate` composes
  curriculum/transfer-inversion checks; `promotion.py` adds sample floors,
  uncertainty bounds, objective-version stamps, evidence-age windows, and a
  best-of-N winner's-curse guard. **But the gate comparisons are raw float
  comparisons:** `fitness.py:126` (`if score < threshold`) passes `NaN`
  (NaN < x is False) and accepts `+inf` — executed against the real gate in the
  re-verification below. The Codex review of merged PR #1739
  flagged exactly this ("Reject non-finite scores at the promotion gate", P1);
  it is still unfixed at this base. `_check_transfer_inversion` validates
  finiteness only for transfers, not for scores.
- **Population search machinery is real.** `EvolutionCycle` runs tournament
  selection, crossover, and an island model (`IslandPopulation`,
  `migrate_islands`; `island_count`/`migration_interval` config, structural
  diversity per SPEC-070226-5ce3 — the spec itself is still **Proposed**).
  `EloTournament` records battles with persistent state; fitness's Elo term
  requires battle evidence (`elo_battles > 0`, #853). The RSI side has a
  second host, `LocalRsiLoop` (`packages/maistro-rsi/src/maistro_rsi/local_loop.py`),
  which reuses `PopulationStore`/`compute_fitness` but implements its own
  breeding, battle recording, and score folding.
- **Stepping-stone archive exists as API only.**
  `packages/maistro-evolve/src/maistro_evolve/archive.py` has
  `CandidateArchive` with retention gates, lineage resolution, and `branch()`
  — the DGM stepping-stone move ("branching from a retired stepping stone is
  the DGM stepping-stone move"). **No production caller:** neither
  `EvolutionCycle` nor `LocalRsiLoop` ever branches from the archive; the
  cull still erases stalled lineages permanently.
- **Diversity monitoring is structural, not observed.** `diversity.py` exposes
  `population_diversity()` (`diversity.py:73`) but it has **no production
  caller** (tests only). The Conductor's `seed_population` is the sole
  production caller of the reactive `emergency_spawn()`
  (`packages/hive-conductor/backend/services/evolution.py:910`), and it runs
  only once the population has already collapsed. `LocalRsiLoop` has *no*
  anti-collapse path at all: its `rsi_local_emergency_spawn`
  (`local_loop.py:1785`) is a servability fallback for when every roster model
  is benched, not a diversity mechanism. Nothing surfaces a per-cycle
  diversity/convergence signal in cycle markers, scorecards, or reports.
- **No novelty injection exists.** Zero hits for "novelty" under
  `packages/maistro-evolve/src` and `packages/maistro-rsi/src`.
- **OOS evaluation is partial.** Deterministic train/holdout splits with a
  supervisor-owned holdout exist for the *real* benchmarks
  (`bfcl_real.py`, `ifeval_real.py`, plus repo_history/terminalbench/
  executable_terminal). The proxy benchmarks that `EvolutionConfig`
  defaults to (`proxy_ifeval`, `proxy_bfcl`, `proxy_swebench`,
  `proxy_tau_bench`) have no holdout, and no cross-host OOS certification
  exists.
- **Known-good recovery is landed.** `durable_snapshot.py` (#1064) exports/
  restores genomes, tournament state and cycle markers; the Conductor wires
  `restore_or_initialize_domain_state` plus a recovery cadence
  (ADR-113026-8c41, Accepted; `test_evolution_recovery.py`,
  `test_evolution_recovery_cadence.py`). Champion-level rollback targets also
  exist in `population.py`. No new implementation slice is needed — only
  certification that recovery composes with the rest of the epic.
- **Two hosts, two test suites.** EvolutionCycle and LocalRsiLoop each carry
  their own tests; there is no common conformance suite asserting the
  genome-lifecycle invariants (new genome per mutation, evidence folding,
  battle persistence, gate behavior) on *both* hosts. The local loop folds
  cycle scores through `compute_fitness` (`local_loop.py` ~line 2780) but its
  battle/folding paths were the source of the detached-object Elo bug Codex
  found in #1739 — the class of drift a shared suite exists to prevent.

## Slices (dependency order)

### Slice 1 — `finite-scores-fail-closed` (P0)

Make the non-tradeable gates actually non-tradeable before any further search
work: a NaN or infinite score must fail every gate, not silently pass it.

Depends on: nothing — the root of the chain.

Scope:

- validate finiteness (and the supported score range) for every entry in
  `eval_scores` / external scores at the hard gate
  (`fitness._external_gate_failures`, `_check_hard_gate`) and at the
  promotion surface (`promotion.selection_eligibility`,
  `compare_with_incumbent`, `promotion_eligibility`);
- the same validation on the RSI host's fold path (`candidate_fitness` /
  `local_loop._fold_cycle_scores`), so a corrupted runner result cannot
  install a NaN score anywhere a gate later reads it;
- close the adjacent #1739 review finding that evidence provenance must not
  be replaced when a stub score is deliberately ignored (`_fold_score`
  rejecting a sample must not overwrite `eval_evidence`);
- keep the #853 recomputability guard armed across retries:
  `EvolutionCycle._check_fitness_recomputability` (`cycle.py:562`) installs the
  new `fitness_evidence` record *before* raising `FitnessEvidenceDriftError`,
  so a retry of the same cycle compares the untrusted total with itself and
  passes — the Codex P2 on merged PR #1739 ("Preserve the trusted ledger
  record when drift is rejected"), still unfixed. This guard is what enforces
  the epic's headline "identical observations do not manufacture fitness"
  acceptance, so it is in the fail-closed slice, not the certification slice.

Acceptance criteria:

- a genome whose score for any benchmark is NaN or ±inf fails the hard gate
  and is ineligible for promotion, on both hosts (deterministic tests);
- an existing finite score is unaffected; the gate error names the offending
  benchmark and the non-finite value;
- provenance for a retained score always names the evidence that produced it;
- after a rejected drift, re-scoring the same unchanged evidence is still
  rejected — the ledger retains the last trusted record (retry test).

### Slice 2 — `population-search-utility-policy` (P1)

Decide and enforce *when population search is worth its budget* — the epic's
"use population search only where useful" — instead of the current implicit
"always" (EvolutionCycle always runs the full population; LocalRsiLoop's
population mode is config-gated but undocumented).

Depends on: Slice 1 — a utility comparison is only meaningful once a gate
cannot be satisfied by a malformed score.

Scope:

- a decision record (ADR or SPEC) naming the criteria: expected benefit of
  islands/population search vs single-candidate hill climbing, budget ceilings
  (reuse the M5-B `CampaignCeilings` pattern), and which environments
  (contained evaluation vs anything serving traffic) may run population
  search at all;
- a measured comparison harness on the `lane_comparison.py` pattern: same
  bounded evaluation, population lane vs single-candidate lane, reporting
  capability/cost deltas honestly including "no improvement";
- enforcement at the host entry points: a run that does not satisfy the
  recorded policy falls back to (or refuses into) the cheaper mode, with the
  refusal observable.

Acceptance criteria:

- the policy document is Accepted and linked from both hosts' configs;
- the comparison harness produces a measured report from real run data
  (no synthetic leaderboard), including a no-improvement result;
- a run that violates the policy cannot start population search (fail-closed
  test per host).

### Slice 3 — `genome-evidence-common-conformance` (P1)

Land the epic's "common tests": one conformance suite that every population
host must pass, encoding the invariants the #1739 review found drifting
between hosts. The shared fixtures introduced here are the base that Slices
4–6 extend.

Depends on: Slice 1 — gate behaviour is one of the asserted invariants.

Scope:

- a shared suite (run against `EvolutionCycle` and `LocalRsiLoop` fixtures)
  asserting: every mutation produces a *new* genome (parents' genomes are
  never edited in place); a scored genome's `eval_scores`/evidence can only
  move through the host's fold path; battle evidence is persisted before
  fitness recomputation (the detached-object Elo bug); candidates cannot
  edit scorer or evidence (#853 posture, now asserted on the RSI host too);
- extend the identical-observations certification to both hosts: re-evaluating
  a genome with identical capability observations yields identical fitness
  (no manufactured increase) under the population-owned objective;
- per-suite inventory notes for the new tests per repo convention.

Acceptance criteria:

- the conformance suite runs green against both hosts and fails if either
  host regresses an invariant;
- `test_identical_evidence_recomputes_identical_fitness`-equivalent evidence
  exists for LocalRsiLoop, not only EvolutionCycle.

### Slice 4 — `oos-evaluation-surfaces` (P1)

Make out-of-sample evaluation a property of every scored benchmark, not a
feature of two real ones.

Depends on: Slice 3 — OOS claims are asserted through the shared conformance
suite.

Scope:

- deterministic train/holdout splits (same id-hash pattern as
  `bfcl_real.py`/`ifeval_real.py`) for the proxy benchmarks the default
  config scores (`proxy_ifeval`, `proxy_bfcl`, `proxy_swebench`,
  `proxy_tau_bench`);
- the holdout stays supervisor-owned: fitness may only see `train`, and a
  supervisor-facing report (scorecard/lift-matrix surface) reads `holdout`
  to expose train-rising/holdout-flat divergence;
- OOS certification across both hosts: a promotion decision must be able to
  state its OOS evidence, and a genome whose capability gains appear only
  in-sample is surfaced as such.

Acceptance criteria:

- every benchmark reachable by the default target list exposes the
  three-way split (`train`/`holdout`/`all`) with the holdout deterministic
  across processes (hash-stability tests);
- the supervisor report renders holdout means and flags divergence;
- a train-only "improvement" cannot satisfy the OOS evidence requirement.

### Slice 5 — `convergence-monitoring-novelty-injection` (P2)

Replace reactive collapse rescue with monitored, proactive diversity control.

Depends on: Slice 1, Slice 3 — injected genomes must pass the same gates,
asserted by the shared suite. Also benefits from Slice 4, so a novelty-driven
gain cannot be in-sample only.

Scope:

- compute and persist a per-cycle diversity/convergence signal
  (`population_diversity()`, plus island spread and best-vs-median gap) in
  cycle markers and the scorecard/report surfaces — currently this metric has
  no production caller;
- novelty injection driven by the monitored signal: when the population
  converges (diversity floor breach or plateau detection), inject diverse
  new genomes *proactively* — including mutated descendants of fit individuals
  and archive-sourced material — instead of only `emergency_spawn` after
  collapse;
- keep SPEC-070226-5ce3 honest: either move the island spec to Accepted with
  the shipped behavior, or record the divergence; the reactive
  `emergency_spawn` path remains as last-resort, not the primary mechanism.

Acceptance criteria:

- every cycle records its diversity/convergence numbers (observable in the
  durable snapshot export);
- a monitored convergence trigger produces novelty injection before
  population collapse in a deterministic simulation test;
- injected genomes carry provenance (operator + trigger), are scored under
  the same objective, and cannot bypass gates.

### Slice 6 — `stepping-stone-archive-wiring` (P2)

Give stalled lineages a way back: wire the existing `CandidateArchive.branch()`
stepping-stone move into both hosts (it currently has no production caller).

Depends on: Slice 1, Slice 3 — a branch may not bypass gates, and its provenance
is asserted through the shared suite. Also pairs with Slice 5 (archive-sourced
novelty material).

Scope:

- after a cull or a regression-blocked lineage, the host consults the archive
  and offers branching from a viable stepping stone (non-champion included)
  as the recovery move, with `ARCHIVE_BRANCH` provenance and a clean
  evaluation slate as `branch()` already enforces;
- retention gates and `HistoricalRegressionBlocked` stay authoritative: a
  branch may not resurrect a candidate the retention policy rejected;
- budget interaction: branching counts against the same eval budget as
  breeding (no free evaluations).

Acceptance criteria:

- a stalled lineage restarts from an archived stepping stone in a
  deterministic test on both hosts, with complete provenance
  (`complete_provenance` passes on the branch);
- branching from a retention-blocked candidate is refused (fail-closed test);
- branches inherit no scores from their source (clean-slate assertion).

### Slice 7 — `epic-23-closeout-certification` (P3)

Certify the whole M4-C contract as a composition, on the code that ships.

Depends on: Slice 1, Slice 2, Slice 3, Slice 4, Slice 5, Slice 6 — all of
them, closed or explicitly dispositioned.

Scope:

- an end-to-end bounded run exercising the full chain — population search
  under the utility policy, immutable genomes, OOS holdouts, monitored
  diversity/novelty injection, stepping-stone branch, promotion gates, and
  known-good recovery (restore via `durable_snapshot` after restart) — with
  the run's own evidence recorded;
- verify the epic's headline acceptance against that run: repeated identical
  capability observations do not manufacture increasing fitness; missing
  measurements score pessimistically; correctness/security gates cannot be
  traded;
- reconcile SPEC-070226-5ce3 status and any ADR text with shipped behavior;
  update BACKLOG.md entries as slices close.

Acceptance criteria:

- the certification run artifact exists under `docs/testing/` with the
  measured numbers and the recovery replay demonstrated;
- every slice above is either closed or explicitly dispositioned in the
  closeout note; the epic's acceptance bullet list is answered criterion by
  criterion, no criterion UNVERIFIED.

## Residual notes

- The 2026-08-31 Defect Ladder's aggregate-fitness semantics are #853's
  territory and are closed; this plan does not re-litigate weight values —
  bumping `OBJECTIVE_VERSION` remains a governed act.
- Known-good recovery (#1064 + ADR-113026-8c41) is treated as landed and is
  only certified in Slice 7; if certification uncovers a gap, it becomes a
  repair against the recovery slices' own issues, not a new M4-C slice.
- The Codex findings on merged PR #1739 were the primary evidence source for
  Slices 1 and 3; re-verify each against the head before implementing (the
  Elo-persistence finding is fixed at this base; the NaN-gate,
  stub-provenance, and ledger-retry findings are not).

## Re-verification at `09171ff01c` (revision 2)

Each claim was re-executed against this head rather than trusted from
revision 1. Evidence, as run:

- **NaN/inf gate (Slice 1 premise).** Constructing a `PipelineGenome` and
  calling production `passes_hard_gate` / `_check_hard_gate`:
  `{"proxy_ifeval": 0.9}` → pass; `NaN` → **pass, no failures**; `NaN` plus a
  good `proxy_bfcl` → **pass**; `+inf` → **pass**; `-inf` → fail (`score -inf
  below gate 0.25`); `0.0` → fail. `_external_gate_failures({"proxy_ifeval":
  NaN})` returns `[]`. The only finiteness check in `fitness.py` is the
  transfer range check at `fitness.py:408`.
- **Stub provenance (Slice 1).** `cycle.py:277` returns early for a stub with
  a prior score; `cycle.py:325` then assigns `eval_evidence` unconditionally.
- **Ledger retry (Slice 1).** `cycle.py:572` writes `fitness_evidence[genome_id]`
  before the drift comparison raises at `cycle.py:588`; the only test naming
  `FitnessEvidenceDriftError` (`tests/test_cycle.py:304`) pins the raise, not
  retry safety.
- **Elo persistence (fixed).** Write-back exists on both hosts:
  `cycle.py:604` (`population.add(g)` in `_compute_all_fitness`) and
  `local_loop.py:2768` (`self._population.add(genome)` in
  `_record_cycle_battles`).
- **Unused machinery (Slices 5, 6).** `population_diversity` — one `src`
  reference, its definition (`diversity.py:73`); `.branch(` — zero callers in
  any `packages/*/src`; `CandidateArchive.branch` defined at `archive.py:414`
  with `ARCHIVE_BRANCH` at `archive.py:59`. "novelty" — zero hits under
  `packages/maistro-evolve/src` and `packages/maistro-rsi/src`.
- **OOS (Slice 4).** `holdout` appears only in `benchmarks/bfcl_real.py`,
  `ifeval_real.py`, `repo_history.py`, `terminalbench.py`,
  `executable_terminal.py` (+ its runner); zero hits in every file that
  implements the proxies. `EvolutionConfig.target_benchmarks` defaults to
  exactly the four proxies (`cycle.py:66-70`).
- **Recovery (landed).** `durable_snapshot.py`, ADR-113026-8c41 (`status:
  Accepted`), `test_evolution_recovery.py`, `test_evolution_recovery_cadence.py`,
  Conductor wiring at `backend/services/evolution.py:291`, rollback at
  `population.py:301`/`:500` all present. SPEC-070226-5ce3 is `status:
  Proposed`.
- **Named reuse targets exist.** `lane_comparison.py`,
  `maistro_rsi/campaign.py:84` (`CampaignCeilings`), `archive.py:270`
  (`complete_provenance`), `promotion.py:234/275/331`
  (`selection_eligibility`/`compare_with_incumbent`/`promotion_eligibility`).
- **Contract gates.** `scripts/check-doc-links.py` → 3974 files, 0 broken
  links. `epic-23-slices.json`: 7 items, exact key set, kebab slugs, `p` ∈
  P0–P3, slugs and priorities identical to the `### Slice N` headings.

### Revision 3 — re-verification at the synced head `4ef26366e5` (develop `d24d159c8b`)

- **Develop sync.** The worktree carried an in-progress merge of `358e845776`
  with an `ATTEMPT-RETRO.md` both-added conflict (vs the L905 lane's retro
  merged to develop in `98ed831603`). Resolved to this lane's retro, merge
  committed (`26ad62c919`), then `origin/develop` `d24d159c8b` merged
  (`4ef26366e5`; brings epic-880 slices and the epic-948 revision-2 plan).
- **Zero cited-code drift.** `git diff --name-status 1e247d0180 4ef26366e5 --
  packages/ scripts/` is empty; the full diff vs develop tip is exactly this
  plan, its JSON, and the lane retro. Spot-checked at the tip: `fitness.py:126`
  (`if score < threshold:`), `diversity.py:73` (`def population_diversity`),
  `archive.py:414` (`def branch`), `cycle.py:572` (ledger write before the
  `:588` raise), zero `novelty` hits and zero `.branch(` production callers.
- **NaN gate re-executed live at `4ef26366e5`.**
  `_external_gate_failures({"proxy_ifeval": ...})`: `0.9` → `[]` (pass); `NaN`
  → `[]` (**pass**); `+inf` → `[]` (**pass**); `-inf` → fails (`score -inf
  below gate 0.25`); `0.0` → fails. Slice 1's premise still holds at this head.
- **Gates re-run at `4ef26366e5`.** `check-doc-links.py` exit 0 (0 broken);
  `check-backlog-consistency.py` exit 0 (167 items); `ruff check .` exit 0;
  `ruff format --check .` exit 0 (7932 files); `pytest
  packages/maistro-evolve/tests/test_fitness_ownership.py
  packages/maistro-evolve/tests/test_cycle.py -q` → 56 passed. JSON contract
  re-validated: 7 items, exact `{slug,title,p}` keys, kebab slugs, P0–P3,
  slugs/priorities identical to the md headings.
