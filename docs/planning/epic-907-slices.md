# Epic #907 slice plan — autonomous software-engineering orchestration and multi-agent repository execution

Epic: [#907](https://github.com/Agent-StrongHold/Project-mAIstro/issues/907) ([EPIC M8-H]).
Initiative: [#879](https://github.com/Agent-StrongHold/Project-mAIstro/issues/879) (M8 exploratory research). Milestone: M8. Epic priority: P3.
Machine-readable companion: [epic-907-slices.json](epic-907-slices.json) (the supervisor seeds these slices into the backlog).
Prior mapping: [docs/research/907-autonomous-swe-orchestration-multi-agent-repo-execution.md](../research/907-autonomous-swe-orchestration-multi-agent-repo-execution.md) (merged via PR #1966 at `c4f6a4f6818f`) — maps the hypothesis space onto real seams; every direction is **WATCH** with **no comparative experiment run**.

This plan decomposes the epic into ordered, individually landable research slices. It is a planning document only; it adds no product code, no flag, no orchestrator, and no second runtime. Every seam cited below was re-verified in the tree at base `47fe63e702`; where that verification contradicts the merged research note (written at `c4f6a4f6818f`, merged 2026-10-05; this base commit is dated 2026-12-09), the drift is called out explicitly because it changes which slices can run at all.

## Ground rules inherited from the epic contract

Restated from #907 and initiative #879; every slice operates inside them:

1. **One canonical execution model.** All work under this epic traverses `Goal → Graph → Run → NodeRun → Attempt`, admitted fail-closed against the node registry in `packages/maistro-core/src/maistro/runs/admission.py`. No competing scheduler, Goal store, event authority, or execution queue may be introduced by an experiment. Where a seam is not yet on that spine, the slice must say so rather than imply the guarantee.
2. **Canonical repository authority is not bypassable from inside an experiment.** `develop`→`main` protection (ADR-095, Accepted), required checks pinned by `scripts/check-branch-protection.py` to `docs/ci/REQUIRED-CHECKS.md`, base-owned admissibility in `scripts/check-autonomous-merge.py`, and the merge queue in `scripts/check-enqueue-merge-queue.py` all apply to a research orchestrator exactly as to any other actor. A slice that needs a relaxed gate is out of contract.
3. **Baseline for every comparison:** the same issue set through **one serial worker** on the canonical model, same model tier, same prompt budget.
4. **Measured dimensions per experiment** (the epic's contract list): accepted/merged changes, defect escape, collisions, duplicated work, wall-clock and compute cost, human interventions, rollback/rework.
5. **Terminal disposition per leaf:** GRADUATE / INCUBATE / REJECT / WATCH. GRADUATE never adopts inside M8 — it routes production implementation to the earliest owning milestone (orchestrator/agent capability owners, the Workspace-agent chain #804, the RSI chain #552, and the factory featureset #2625 for anything that is a build-system contract rather than a research finding).
6. **Research code stays separated** from shipped product code (initiative guardrail 2) — the established M8 convention is a test-only artifact under `packages/*/tests/research/…` or `packages/*/tests/test_m8*_research.py` plus a disposition note in `docs/research/`, as landed for #925, #935, #885 and siblings. Negative findings are first-class (guardrail 3); no benchmark-only adoption (guardrail 5).

## Seam inventory (re-verified at base `47fe63e702`)

| Direction (candidate from #907) | Verified seam today |
|---|---|
| Worker loop over a work pool | `maistro.backlog` durable item store (`store.py`, `pg_store.py`, `sqlite_store.py`) + `AgentBacklogSurface` list/select/claim/write/release/close (`backlog/agent_surface.py`, #102) + `maistro_rsi/work_source.py` / `canonical_wiring.py` as the consuming loop (epic #552 / #50) |
| Goal substrate for that loop | **Drift:** the canonical Goal store **now exists** — `maistro/goals` (#1572) with in-memory/SQLite/PostgreSQL twins and `ScopedGoalStore`, plus the durable reconciliation control loop `maistro/goals/reconciliation` (#806 mechanics, #805 decide-half, #804 activation bridge) |
| Campaign narrowing / lane scoping | **Drift:** `maistro/workspaces/campaigns` **ships code** — `policy.py` (`selection-score-v1`, tier order pin-next → human priority → score → `item_id`, `human-only` absolute) and `store.py::select_next`; ADR-092626-c1e7 remains **Proposed** |
| Active-owner / collision detection | `BacklogClaim` item lease (`DEFAULT_LEASE_SECONDS = 900.0`, one unexpired claim per item) in `backlog/store.py`; `quality/branch-independence.json` (registry `quality_roots` is still `["quality"]`, so non-ledger aggregates are outside the freeze); conflict-based `maistro_rsi/merge.py` `greedy_merge` / `select_with_fallback` (no region model); `collaboration/session_collab.py` |
| Abandoned-lane recovery | ADR-056 (Accepted) durable resume; `Container.recover_abandoned_attempts` (`container.py`); stale-completion fences `runs/model.py::ExecutionLease`, `runs/store.py::StaleExecutionFence`, `runs/reconciliation.py`, `runs/execution.py::ExecutionLeaseLapsed`; `maistro_rsi/intervention.py` `ObjectiveParked`, `maistro_rsi/quarantine.py` |
| Dependency-aware issue selection | `blocked-by` is machine-readable in the item model (`backlog/model.py` `dependencies`) and cycles are refused on write (`store.py`, `pg_store.py`, `sqlite_store.py` decomposition) and on Markdown load (`backlog/markdown_io.py`); **still unenforced repo-wide** — `scripts/check-backlog-consistency.py` greps no `blocked-by` edges and detects no cycles |
| Reviewer specialization / adversarial review | `maistro_evolve/tournament.py::EloTournament` (live, imported by RSI autorun/runner/local_loop, ADR-070126-6386 Proposed); `maistro.agents.tournament.Tournament` is **no longer dormant** — `agents/wiring.py:132` constructs it onto the roster path (#2312), still as a rater of caller-supplied scores; `maistro_rsi/regression_judge.py` fail-closed second opinion (#307); `security/dag_shape/` (advisory width), `security/delegability/evaluator.py` |
| Merge-readiness prediction | `scripts/check-autonomous-merge.py` (base-owned classification, refuses candidate edits to gates/workflows/CODEOWNERS), `scripts/check-enqueue-merge-queue.py` (`gates-ran`, ADR-091226-1341), `scripts/check-merge-queue-issue-reconcile.py` (#2645 close-at-merge), `maistro_rsi/promotion_review.py` RLPHD, gate battery in `docs/quality-gates.md` |
| Automatic rebase / revalidation | Nothing ships an automatic rebase strategy (`grep -l rebase scripts/*.py` → no hits). Merge-queue freshness re-check against the fetched base; `ac-state-notes` folded notes; the two-merge floor-raise rule is recorded human policy. Shadow-git rollback ADR-049 is Deprecated |
| Agent assignment from repository evidence | Roster-first capability matching (`agents/hyperagent.py`, #221, heuristic), `VariantSelector` Thompson sampling over prompt variants (ADR-007, Accepted) behind the single spawn funnel (ADR-009, Accepted); `maistro_rsi/scout.py` reads module/tests/coverage and proposes *work*, not agents — still nothing joins scout output to agent selection |
| Throughput vs parallelism | Lane-aware admission `tasks/lanes.py` (`LIVE` reserved vs `BACKGROUND` shared, ADR-010 Accepted; tier queue order per ADR-070426-b5e9, Proposed) — measured for **latency**, not work quality; `maistro_evolve/lane_comparison.py` as the budgeted two-lane measured-harness shape; `orchestrator/waves/ensemble.py` + `runs/aggregation.py` (`RUN_TERMINAL_PRECEDENCE`) |
| Decomposition / planning | `orchestrator/planner.py` SuperPlanner (ADR-071, Proposed), `orchestrator/master.py`, `orchestrator/hierarchy.py` (ADR-101, Proposed). `docs/architecture/CONVERGENCE-MATRIX.md` still records planning/wave orchestration and RSI autorun as **MIGRATE** rows: wave state and RSI cycles are coordinator/result records, not yet Graph nodes with per-branch NodeRuns, so experiments on those seams do not inherit canonical admission/recovery/identity |
| Factory (build-system contracts) | `maistro/factory` (#2625) ships pure predicates: `certification.py` (contract replay at pinned SHA, adversarial verifier, claim-stake cannot be certified), `dependency_gates.py` (landing record, prose is never a contract), `completion.py` (finish_reason-complete, cost is a column), `ledger_reconcile.py` (close-at-merge sweep), `verdicts.py` |

## Slices (dependency order)

### S1 — `m8h-harness-baseline` (P0)

**Title:** Comparative harness and serial single-worker baseline over a real issue sample.

**Scope.** Before any comparative claim, land the one harness every later slice shares. Draw a fixed, reproducible sample of real repository work (backlog items/Goals with known landing outcomes, seeded through `maistro.backlog` + `maistro.goals`), run it through the existing consumption path — `AgentBacklogSurface` select/claim → canonical `Goal → Graph → Run → NodeRun → Attempt` — in two shapes: (a) one serial worker (the contract baseline), and (b) a parameterized N-lane configuration of whatever seam the calling slice studies. Record all seven contract dimensions per run: accepted/merged, defect escape, collisions, duplicated work, wall-clock/compute cost, human interventions, rollback/rework, plus the raw per-NodeRun/Attempt and per-claim records needed to derive the rest later. Ship as a test-only research artifact in the established M8 location; extend `docs/research/907-…md` rather than inventing a second note tree.

**Depends on:** nothing (root slice).

**Acceptance criteria:**
- The harness executes the sampled work through the canonical model only — the run artifacts carry real `run_id`/NodeRun/Attempt identity from `runs/admission.py`, and no experiment-only scheduler, queue, or store is added.
- Baseline numbers for the serial worker over ≥1 pinned issue sample are published in the research note and pinned by a test, giving every later slice a fixed comparison anchor; the model tier and prompt budget are recorded in the artifact.
- All seven contract dimensions have a named, machine-readable source in the harness output (cost from the Invocation/quota accounting seam, collisions from claim conflicts and patch-apply outcomes, defect escape from the gate battery / regression-judge outcome), and any dimension that cannot be measured is recorded as *unmeasurable at this head* with the reason, not silently dropped.
- Reproducibility: re-running with the same pinned inputs reproduces the recorded artifacts, or the harness documents exactly which dimension is nondeterministic and why; model egress stays inside the existing policy.
- No product-code change, no gate weakening; any test additions carry a `docs/testing/inventory-notes/<name>.md` delta note.

**Out of scope:** any comparative judgement between strategies; any new orchestrator, lease primitive, or Goal/backlog surface.

### S2 — `m8h-merge-readiness-and-revalidation` (P1)

**Title:** Merge-readiness prediction precision and rebase/revalidation cost.

**Scope.** The epic's own note names this the most instrumentation-ready leaf: the deterministic gate battery, the base-owned admissibility classifier, and the merge queue already produce per-candidate verdicts, so only the measurement over a real sample is missing. Using the S1 harness: (a) score historical and live candidates with `scripts/check-autonomous-merge.py` classifications and the RSI RLPHD `promotion_review.py` predictor, and report precision/recall against what actually merged or was reverted, plus reviewer burden and human-intervention counts; (b) measure the revalidation half — cost of re-verifying after the base moves (merge-queue freshness re-check, the two-merge floor-raise path) — and record the terminal disposition for the automatic-rebase direction against the verified fact that no automatic rebase ships.

**Depends on:** S1.

**Acceptance criteria:**
- A precision/recall (or explicitly-degraded, with the reason) table for merge-readiness prediction over ≥1 pinned candidate sample, with cost as a reporting column and never a quality penalty (factory `completion.py` posture).
- Revalidation cost is quantified per candidate (gate runtime, compute, human interventions) with the no-automatic-rebase finding recorded as a measured gap, not an assumption.
- Terminal dispositions are recorded in the research note for the merge-readiness and rebase/revalidation leaves; any defect found in a shipped gate is filed against its owning milestone rather than patched inside this epic.
- All experiments read candidate state the way the base-owned gate already does (git objects, no candidate-code import); nothing weakens branch protection, required checks, or the enqueue policy.

**Out of scope:** implementing an automatic rebase strategy; changing any `scripts/check-*.py` policy or ledger.

### S3 — `m8h-collision-and-recovery` (P1)

**Title:** Lane collision, duplicate work, and abandoned-lane recovery.

**Scope.** The other leaf the note names as ready, plus the recovery leaf it calls most developed. Measure collision and duplicate work across concurrent lanes using what already exists: `BacklogClaim` item leases (conflict/expiry/renewal behaviour under contention), the `quality/*.json` branch-independence freeze and its documented blind spots (`quality_roots` = `["quality"]` only, so aggregates like `docs/testing/inventory/baseline.json` are outside the freeze), and `maistro_rsi/merge.py` conflict-based `greedy_merge` / `select_with_fallback` — specifically whether a clean `git apply` still overlaps a kept candidate's conceptual region, and how often context drift rejects independent work. Then measure abandoned-lane recovery end-to-end: kill a lane, and count what `recover_abandoned_attempts`, the stale-execution fences, claim expiry, and quarantine actually recover, and what they lose.

**Depends on:** S1.

**Acceptance criteria:**
- Collision/duplicate-work counts for ≥2 concurrent lane configurations against the S1 serial baseline, distinguishing claim-level conflicts (visible today) from patch-level overlap (the recorded blind spot) with a concrete measured rate for each.
- The branch-independence coverage gap is quantified on this repository's own history (which shared files actually collide outside the frozen roots), with the finding routed as a normal implementation issue to the owning milestone if a broader registry is warranted.
- Recovery experiments prove the shipped path — no lane is left un-recoverable and no fence bypassed — and report recovery latency, lost work, and any item left claimed-but-abandoned; the hard caps and lease semantics are not loosened to make an experiment pass.
- Terminal dispositions are recorded for the collision-detection and abandoned-lane-recovery leaves.

**Out of scope:** building a cross-branch owner/lease primitive; changing `DEFAULT_LEASE_SECONDS`, the branch-independence registry, or the merge kernel.

### S4 — `m8h-pool-topologies-and-parallelism` (P1)

**Title:** Pool-consumption topologies and throughput-vs-quality under parallelism levels.

**Scope.** The epic's headline question, measured with the drift-dependent parts now unblocked: a Goal store and reconciliation control loop exist (#1572/#804/#805/#806), so the Symphony-style worker-pool loop is measurable rather than hypothetical. Compare, on the S1 sample and harness: (a) one serial worker; (b) N independent workers pulling through `AgentBacklogSurface` select/claim; (c) a dynamically decomposed set of non-overlapping lanes narrowed by the shipped campaign policy (`selection-score-v1` tiers), which is selection policy only and never a scheduler. Sweep parallelism levels (e.g. N = 1, 2, 4, 8) with `tasks/lanes.py` reservation semantics left as shipped, and report the epic's throughput-vs-quality curve: merged work per unit of model compute, collisions, duplicate work, and reviewer burden at each N. Where an arm runs on the wave/planning seams, state explicitly that those rows are **MIGRATE** in `docs/architecture/CONVERGENCE-MATRIX.md` and therefore do not carry canonical identity/recovery guarantees.

**Depends on:** S1 (S3 strongly recommended for its collision definitions, not required).

**Acceptance criteria:**
- A throughput/quality-vs-parallelism table on ≥1 pinned issue sample, all seven contract dimensions, against the S1 serial baseline, with the same metric definitions used by S2/S3.
- No second scheduler is introduced: campaign policy only narrows eligibility, the reconciliation loop remains the only control plane, and every arm's work lands as canonical Runs; ADR-092626-c1e7's narrowing-only contract is asserted by an experiment that would fail if a campaign ever granted permission or owned a Goal.
- Duplicate-work and lane-collision counts per arm are reported alongside cost, and the result names the strategy that wins the epic's research question *on this workload* — or records REJECT/WATCH with the numbers that produced it.
- Terminal dispositions are recorded for the Symphony-style, dynamic-decomposition, and parallelism leaves.

**Out of scope:** promoting ADR-071/ADR-092626-c1e7 to Accepted as a side effect; converging the wave seams onto Graph nodes (that is canonical M-series work, not an M8-H leaf); any Factory productization work under #2625.

### S5 — `m8h-dependency-selection-and-assignment` (P2)

**Title:** Dependency-aware issue selection and assignment from repository evidence.

**Scope.** Two selection-side leaves that share the S1 harness and the S4 lane configuration. (a) Dependency truth: the item model carries `dependencies` (`blocked-by`) and stores refuse cycles, but nothing repo-wide enforces them — `scripts/check-backlog-consistency.py` parses no edges. Measure how often a dependency-unaware selector admits blocked or cyclic work, and what that costs in rework versus a topologically-aware selector over the same pool (SuperPlanner's sort or campaign tiering as the candidate strategies). (b) Assignment from evidence: today the roster-first match is a heuristic and `VariantSelector` samples prompt variants; `maistro_rsi/scout.py` reads module source/tests/coverage but proposes work, not agents. Run the first measured comparison of scout-evidence-informed assignment against roster-order and variant-sampling baselines on the same pool, through the single spawn funnel (ADR-009).

**Depends on:** S1, S4 (needs the lane configuration and its collision/duplicate-work definitions).

**Acceptance criteria:**
- A measured error rate for dependency-unaware selection (blocked/cyclic items admitted) and the downstream rework it caused, versus a dependency-aware arm, on ≥1 pinned pool.
- The enforcement gap is stated as evidence, not assumed: the slice records whether the backlog gate truly validates dependency edges at this head and routes any proposed enforcement to the owning milestone as a normal implementation issue.
- Agent-assignment comparison reports success/cost/duplicate-work for ≥2 assignment strategies on the same pool, with scout output joined to selection only inside the experiment (no new production assignment authority).
- Terminal dispositions are recorded for the dependency-selection and evidence-based-assignment leaves, including an explicit REJECT/WATCH if evidence-based assignment turns out to be unbuilt rather than merely unmeasured.

**Out of scope:** adding dependency validation to a shipped gate; changing `VariantSelector` acceptance thresholds or the spawn funnel.

### S6 — `m8h-reviewer-specialization` (P2)

**Title:** Reviewer specialization and adversarial review versus one competent reviewer.

**Scope.** Measure the review cluster on the work produced by S2–S5: `EloTournament` (live, RSI/evolve) as the head-to-head/adversarial shape, the fail-closed `regression_judge.py` second opinion (an unavailable verdict must fail, never masquerade as a pass), `security/dag_shape/` advisory width, and `security/delegability/evaluator.py`. Include the two-router comparison the seam inventory demands: `maistro.agents.tournament.Tournament` is now wired onto the roster path (#2312) but still only rates caller-supplied scores, so a slice claim of "shipped adversarial review" must name which implementation produced it. Compare specialized/multi-reviewer configurations against one competent reviewer on the same candidate set, scoring defect escape (escaped findings later reverted or fixed), reviewer burden (human comments, rounds, wall-clock), and cost.

**Depends on:** S1, S2 (its candidate sample and merge outcomes supply the defect-escape signal).

**Acceptance criteria:**
- Defect-escape and reviewer-burden numbers for ≥2 reviewer configurations against the single-reviewer arm on the same candidate set, with every claim naming the exact implementation (`maistro_evolve.tournament.EloTournament` vs `maistro.agents.tournament.Tournament`) that produced it.
- Fail-closed behaviour is exercised as shipped: the judge-unavailable path is measured, not bypassed, and no experiment promotes a research reviewer to an authorization path.
- The dormant-vs-live tournament distinction is recorded in the research note so no later leaf can conflate them again (PR #1966 review finding, still worth pinning).
- Terminal disposition is recorded for the reviewer-specialization leaf.

**Out of scope:** changing `check-autonomous-merge.py` or any human-for-high-blast-radius rule; adopting a new reviewer authority inside M8.

### S7 — `m8h-dispositions-closeout` (P3)

**Title:** Evidence synthesis, terminal dispositions, and productization routing.

**Scope.** Close the epic: rewrite the dispositions table in `docs/research/907-autonomous-swe-orchestration-multi-agent-repo-execution.md` from **WATCH** to the evidence-backed terminal disposition for each of the epic's ten candidate directions, citing the S2–S6 artifacts, and correcting the note's stale seam claims (Goal store, campaigns, tournament wiring) against the current tree. Answer the research question explicitly: which orchestration strategy maximizes completed, mergeable work per unit of compute on *this* repository's workload, and at what cost. Every GRADUATE names the canonical owner and opens a normal implementation route — orchestration/agent capability owners, the Workspace-agent chain, the RSI chain, or the factory featureset #2625 — never adoption inside M8.

**Depends on:** S2, S3, S4, S5, S6 (all evidence-bearing slices).

**Acceptance criteria:**
- All ten candidate directions from #907 carry a documented terminal disposition backed by measured numbers or an explicit no-experiment rationale (initiative guardrail 3 satisfied either way).
- Every GRADUATE has a named owning milestone/initiative and a routed implementation issue; nothing in the epic ships a new canonical authority, and the research artifacts remain separated from product code.
- The research note, this slice plan, and the seeded backlog items agree on the final state of every leaf; the epic closes only when its child chain closes.
- If the evidence shows a live defect against an already-required M0–M7 invariant, it is filed/reopened under the earliest owning milestone rather than left in M8 (initiative guardrail 4).

**Out of scope:** implementing any GRADUATE result inside this epic.

## Dependency graph

```
S1 (harness + serial baseline, P0)
├── S2 (merge-readiness + revalidation, P1)
│     └──────────────┐
├── S3 (collision + recovery, P1)      [S4 recommends S3's collision defs]
├── S4 (pool topologies + parallelism, P1)
│     ├── S5 (dependency selection + evidence assignment, P2)  [needs S1+S4]
│     └── S6 (reviewer specialization, P2)                     [needs S1+S2]
└────────────────────── S7 (dispositions closeout, P3)  ← S2, S3, S4, S5, S6
```

S2, S3 and S4 may proceed in parallel once S1 lands. S5 requires S4's lane configuration; S6 requires S2's candidate sample; S7 is the join point and the only slice that rewrites dispositions.

## Exit

Matches #907's Exit contract: each candidate direction ends GRADUATE / INCUBATE / REJECT / WATCH and routes productization to the appropriate orchestration/agent-capability owner as canonical work under the earliest owning milestone. Nothing in this plan may create a parallel execution authority beside `Goal → Graph → Run → NodeRun → Attempt`, a second Goal/backlog/campaign owner, or a merge path that bypasses base-owned policy and branch protection.
