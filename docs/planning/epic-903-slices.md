# Epic #903 decomposition — M8-D: planning, Goal decomposition, and Graph synthesis strategies

Epic: [#903](https://github.com/Agent-StrongHold/Project-mAIstro/issues/903)
("Explore planning, Goal decomposition, and Graph synthesis strategies";
`epic:M8-D`, milestone M8 — Exploratory research and graduation, priority P3,
area runtime). Parent initiative: [#879](https://github.com/Agent-StrongHold/Project-mAIstro/issues/879)
(the M8 research control plane), program #878. This is a decomposition plan,
not an implementation: it splits the epic's remaining work into seeded,
independently verifiable slices. It does not implement the research and it
does not re-open the five closed children.

## Baseline evidence (re-verified at lane head `10db0a6dda`, 2026-12-11)

Scope is frozen to epic #903, parent initiative #879 and children #925–#929
from the supplied dispatch snapshot (captured 2026-12-11T09:39:40Z). Closed
tracker states below come from that snapshot, not fresh GitHub requests.
Production seams and research artifacts were inspected locally, and the
listed tests were executed again; earlier verification claims are not proof.

The five direct children are **closed** and their artifacts are in-tree and
green. Green lab tests establish the bounded seams below, not satisfaction of
the epic's representative-workload contract. Do not re-implement the children:

| Child | Landed artifact | Canonical seams it actually drives | Disposition (leaf note) |
|---|---|---|---|
| #925 (M8-D1) | `packages/maistro-core/tests/research/planning_benchmark/` | **Execution**: `ReactStrategy`, `PlanExecuteStrategy`, `GraphRun`/`NodeRun`, `Sentinel`, `Warden` (`_harness.py:29-37`) | INCUBATE |
| #926 (M8-D2) | `packages/maistro-core/tests/graph/test_m8d2_graph_synthesis_research.py` | **Legality only**: `validate_dag`, node catalog, `resolve_max_cycles`, seed DAG (AST allowlist, `:84`) | WATCH |
| #927 (M8-D3) | `packages/maistro-rsi/tests/test_m8d3_replanning_benchmark_research.py` | **None** — imports no maistro module (`:1450`); private world clock | WATCH |
| #928 (M8-D4) | `packages/maistro-rsi/tests/test_m8d4_plan_search_research.py` | Real `validate_dag` on compiled `GraphConfig` (`:55`); execution is a fixture oracle | INCUBATE |
| #929 (M8-D5) | `scripts/bench_graph_pattern_reuse.py`, `docs/benchmarks/graph-pattern-reuse-baseline.json`, `tests/test_bench_graph_pattern_reuse.py` | **Records**: `Run`/`GraphSnapshot`, `GraphTemplate`, `InMemoryGraphTemplateStore` (`:77-84`) | INCUBATE |
| #903 (epic) | [`docs/research/903-…`](../research/903-planning-goal-decomposition-graph-synthesis.md), `packages/maistro-rsi/tests/test_m8d_planning_strategies_research.py` | **None** — imports no maistro module (`:2088`); private executor + validator | records all five as WATCH |

Executed at this head:

- `uv run pytest packages/maistro-rsi/tests/test_m8d_planning_strategies_research.py packages/maistro-rsi/tests/test_m8d3_replanning_benchmark_research.py packages/maistro-rsi/tests/test_m8d4_plan_search_research.py -q`
  → 133 passed.
- `uv run pytest packages/maistro-core/tests/graph/test_m8d2_graph_synthesis_research.py packages/maistro-core/tests/research/planning_benchmark -q`
  → 69 passed.
- `uv run pytest tests/test_bench_graph_pattern_reuse.py -q` → 44 passed.
- Additional production-seam validation:
  `uv run pytest packages/maistro-core/tests/goals/test_goal_reconciliation_production.py packages/maistro-core/tests/goals/test_goal_container_wiring.py packages/maistro-core/tests/orchestrator/test_plan_validation.py -x -q`
  → 44 passed (executed together with the 44 reuse tests: 88 passed).
  This exercises composed-container Goal admission and the plan validation
  gate, not a provider-backed planning experiment.

### What the epic's own contract still lacks (verified, not assumed)

1. **No representative tasks.** The contract requires "representative tasks"
   and initiative guardrail 5 requires "representative MAIstro
   code/workloads". Every leaf used a pinned or synthetic corpus and names a
   real Goal corpus as its shared blocker (#926: "the M8-D epic's shared
   corpus need"; #929: "A real corpus"). No shared Goal corpus exists
   in-tree: `GoalSpec` is a private type that the #925 lab (`_world.py:56`)
   and the #928 test (`:262`) each define for their own synthetic corpus,
   `goal_family` occurs only in the #929 note, bench and its test, and
   neither name occurs under `packages/*/src`.
2. **No real-model evidence, and no place to produce it.** All numbers are
   policy-shape or fixture results. Every `scripts/bench_*.py` is offline (none
   reads `os.environ` or credentials), and pytest runs `--strict-markers` with
   only `ac`, `contract`, `scope`, `timeout` registered (`pyproject.toml:417`,
   `:448`) — there is no live-model test convention. The escalation experiment
   must be an opt-in bench with recorded results, never a collected test.
3. **Two of the epic's named strategies were never measured.** The research
   question names *hierarchical decomposition*; the candidate list names
   *hierarchical planners* and *specialist delegation and subgoal decomposition
   quality*. Across all six artifacts there is no hierarchical or delegation
   arm (`parent_goal_id`: 0 hits, `SuperPlanner`: 0, `proportionality`: 0;
   `hierarch` once, and only as the epic note restates the research
   question, `903-…md:9`). #925's note itself lists "hierarchical decomposition"
   among "the remaining M8-D arms", and the epic harness pins "the Goal's step
   list IS its decomposition".
4. **The canonical seams for those strategies exist and are unbenchmarked.**
   Production pursues every Goal as **one single-node delegation Run**:
   `FactDrivenReconciliationPolicy.decide`
   (`packages/maistro-core/src/maistro/goals/reconciliation/production.py:130`)
   admits one `run` per canonical change and `GoalRunAdmitter` (`:197`) fulfils
   it through `admit_direct_work(..., node_type=DELEGATE_NODE_KIND)`. Its
   docstring is explicit that Goal → Subgoal decomposition "stays with the
   planner that owns desired-state language; this module fulfils
   delegation-shaped execution, it does not invent the split." Subgoal lineage
   is canonical (`Goal.parent_goal_id`, `goals/model.py:140`; run provenance
   key `PARENT_GOAL_ID_KEY`, `runs/goal_context.py:44`), as are a wave planner
   (`SuperPlanner`, `orchestrator/planner.py:276`, behind the Accepted
   validation gate SPEC-062126-a05f; its original ADR-052 is **Deprecated**)
   and an advisory decomposition-proportionality critic
   (`security/dag_shape/proportionality.py`). None has been compared with the
   Graph or plan-and-execute arms.
5. **Canonical-seam evidence is not full execution-spine evidence.** #927 and
   the epic harness execute candidates on private executors and validate with
   private validators. D1 drives shipped machinery, but its ReAct and
   plan-and-execute arms call strategies directly (`_harness.py:249`, `:278`,
   `:291`), without canonical Run/NodeRun/Attempt admission; only its Graph arm
   drives `GraphRun`. D2 checks legality without executing candidates; D4's
   success is a fixture oracle; D5 constructs canonical records rather than
   executing Runs. None proves the complete epic contract for every arm.
   Slices 3–6 must supply execution evidence, not inherit it from green labs.
6. **The disposition records disagree.** `docs/research/903-…md` records D1–D5
   as WATCH. The leaf notes — authoritative under the index's own rule
   ("update the note first, then this table") — hold #925, #928 and #929 at
   INCUBATE. `docs/research/README.md` has **no row for #903 or #925**, and its
   "seven are INCUBATE" count omits #925.
7. **A recorded reassessment trigger has fired.** #926's trigger 3 is "reassess
   when the node catalog materially changes". The registry held 19 kinds at
   #926's base `0c1d2b8d` (confirmed by importing that commit's package) and
   holds **24** at this head: `discovery.curate`, `discovery.scout`,
   `discovery.source_fetch`, `human.fence_decision`,
   `infra.approval_gated_action` were added.
8. **Structural observations are unrouted.** #925 asks that two observations go
   "to the `agents` / `graph` owners as candidate backlog items":
   `PlanExecuteStrategy` returns a `ReasoningResult` without the usage fields
   the type defines (`agents/strategies/plan_execute.py:37`;
   `types/agent.py:66`), and a Graph reviewer disapproval does not fail the
   Run because success is derived from node phases (`graph/run.py:333-335`).
   `BACKLOG.md` mentions none of #903, #925–#929 or either observation.

By the initiative's exit rule ("epics close when every leaf has a documented
disposition and all GRADUATE work has been transferred"), the epic is
*closeable as tracked*: five leaves carry a disposition and none graduated.
Items 1–8 are the real open work under its own contract; the slices below
close them without re-opening the children.

## Slice plan (dependency order)

### 1. `m8d-record-reconciliation` — P2

Make the three M8-D records agree and route what the leaves asked to route.

- **Scope:** rewrite the Dispositions section of
  [`docs/research/903-…`](../research/903-planning-goal-decomposition-graph-synthesis.md)
  from the leaf notes (INCUBATE for D1, D4, D5; WATCH for D2, D3), each with
  its recorded reassessment trigger; name the two unmeasured strategies
  (hierarchical decomposition, specialist delegation) explicitly as unprobed
  and point at slice 3; add the missing #903 (epic) and #925 rows to
  [`docs/research/README.md`](../research/README.md) and correct its INCUBATE
  count; verify each structural observation against current behavior and, where
  it is a live defect against a required M0–M7 invariant, file it under the
  earliest owning milestone (guardrail 4), otherwise record it as a
  non-defect observation; record the epic harness's role pending slice 4
  (leaf labs now supply the canonical-seam evidence its private executor
  stood in for).
- **Acceptance:** epic note, index table and leaf notes carry one disposition
  per leaf and agree; no M8-D note is unindexed; every structural observation
  is a named item under an owning milestone or is recorded as not-a-defect
  with the reason; no leaf's disposition moves in this slice (it produces no
  new evidence); the doc-links gate passes.
- **Depends on:** nothing.

### 2. `m8d-goal-corpus` — P2

Build the representative Goal corpus every leaf names as its blocker.

- **Scope:** a corpus contract — per entry: desired state, success and stop
  conditions as `GoalRevisionDraft` spells them (`maistro/goals/model.py:96`),
  decomposition family and difficulty, `goal_family` / `goal_instance`
  provenance keys (the keys #929 had to invent), a human-accepted reference
  decomposition, Rubric-scored acceptance (`maistro/ontology/rubric.py`), and
  the canonical Run evidence where it exists (`Run` bound by `goal_id` /
  `goal_revision`, `runs/model.py:380-381`, over a `GraphSnapshot`, `:295`)
  with ADR-017 Outcomes. A read-only exporter (a script or test-tree lab,
  never product code) over the Goal, Run and Outcome stores producing a
  content-addressed, de-identified fixture; no new store, no write path. Source
  honesty per guardrail 5: entries exported from an operating Workspace,
  curated scenarios executed through the canonical runtime, and synthetic
  entries are three labeled classes, and only the first two count as
  representative. A held-out split per family, fixed before any experiment.
- **Acceptance:** a schema test validates every entry; re-running the exporter
  over the same store snapshot yields a byte-identical corpus and fails closed
  on missing provenance; every entry names its source class, reference
  decomposition and Rubric; no secret or PII field is present; nothing under
  `packages/*/src` changes.
- **Depends on:** nothing (slice 1 only fixes the record this slice later
  appends to; they may run in parallel).

### 3. `m8d-missing-arms-hierarchy-delegation` — P2

Measure the two strategies the epic names and no leaf measured.

- **Scope:** extend the #925 test-tree lab (one shared policy, `BenchBudget`
  and `ToolLedger`; it already executes real machinery) with two arms rather
  than a new harness. **Delegation** — the production status quo: the
  single-node `agent.delegate_remote` Run that `GoalRunAdmitter` admits, which
  becomes the true baseline. **Hierarchical** — Goal → Subgoals through the
  canonical Goal store (`parent_goal_id`), each Subgoal admitted as its own
  canonical Run with lineage carried by the `runs/goal_context.py` keys.
  Decomposition-quality measures: coverage of the reference decomposition,
  needless or overlapping Subgoals, depth, and the advisory proportionality
  judgment. Add canonical admission/execution adapters for the existing loop
  arms too: standalone strategy calls are not Run evidence. Preserve those
  older measurements as historical structural controls, not equivalent runtime
  comparisons. Invariants: every measured arm produces canonical
  Run/NodeRun/Attempt evidence; a split is recorded as Goal rows, never as a
  second scheduler. Update `test_benchmark_machinery_inert.py` to permit
  imports of existing canonical stores needed by the adapters while still
  rejecting lab-defined stores/schedulers and production imports of the lab.
- **Acceptance:** both new arms and the three adapted existing arms run the
  same corpus Goals at the same budget, scored from the shared ledger and
  never from arm self-report; every measured cell names its Goal revision,
  Graph snapshot, Run, NodeRuns and physical Attempts, with Subgoal lineage
  recoverable from canonical Goal rows; at least one new test fails against a
  mutant (for example, a split that drops a required Subgoal); findings are
  recorded in the #925 note as structural, explicitly not model evidence;
  new tests carry an inventory note with an `inventory-delta:` block.
- **Depends on:** slice 2 (reference decompositions are what quality is scored
  against).

### 4. `m8d-replanning-on-canonical-executor` — P2

Move D3 from a private world clock to canonical execution semantics.

- **Scope:** re-host the #927 policy comparison (no-replan, local repair, full
  replan with reuse or discard) in the same test-tree lab. The no-replan
  baseline is the **shipped** behavior — `execute_with_resilience` under
  `RetryBudget` (`maistro/graph/executor.py`) — with the six surprise classes
  injected at real `NodeRun` boundaries and `SteeringQueue`
  (`maistro/graph/steering.py:6`) as the human-steering contrast. Judge
  recovery by canonical completion evidence plus a provenance walk
  (`TemplateProvenance`, `RUNTIME_STATE_FIELDS`, SPEC-081226-bb3a), never by
  "the Run stopped failing". Settle the epic harness: re-host its
  cross-strategy sweep and plan-stability metric on the canonical lab, or keep
  it advisory with its import guard — but never keep two executors as evidence.
- **Acceptance:** a test pins that the measured baseline is the shipped retry
  path (disabling retries changes the no-replan result); bounded termination
  holds on real seams (replan ceilings, no livelock); a falsified-derivation
  completion counts as a failure; each private-executor harness is re-hosted
  or explicitly advisory with its no-import guard retained; nothing under
  `packages/*/src` changes.
- **Depends on:** slice 2; builds on slice 3's lab extension.

### 5. `m8d-provider-backed-benchmark` — P2

The escalation gate every leaf names: matched-budget planners with real models.

- **Scope:** an opt-in, credential-gated `scripts/bench_planning_strategies.py`
  — never collected by pytest, offline unless credentials are supplied — whose
  results are recorded to `docs/benchmarks/planning-strategies-baseline.json`
  with model identity, budgets, seeds and corpus hash (the #929 script /
  baseline / test pattern). Arms: a real ReAct loop; explicit plan-and-execute;
  LLM Graph synthesis (`LLMDagSynthesizer` through the governed inference
  seam) validated by `validate_dag` and `resolve_max_cycles`; bounded beam
  over synthesizer samples that respects `evaluate_dag_shape`; the delegation
  and hierarchical arms from slice 3. Every accepted candidate executes through
  the canonical runtime. Re-run the #926 synthesis comparison against the
  24-kind catalog. Measures per the contract: task success, recovery under
  injected failure, wall-clock p50/p95, token and tool cost, plan stability,
  unnecessary work, inspectability — tuned on an interleaved split, reported on
  the held-out split.
- **Acceptance:** without credentials the script exits with an explicit
  no-evidence status and writes nothing; recorded payloads are schema-valid,
  corpus-hash keyed and labeled as model evidence or not; the recorded
  reassessment triggers of D1, D2, D3 and D4 are each re-evaluated against
  these numbers and the disposition is updated or explicitly held; no adoption
  — a GRADUATE result is routed to the Goal/Graph/orchestrator owners, not
  implemented here.
- **Depends on:** slices 2, 3 and 4.

### 6. `m8d-reuse-over-real-runs` — P3

Replicate D5 on real Runs.

- **Scope:** feed the corpus's completed Runs to
  `scripts/bench_graph_pattern_reuse.py` in place of its four synthetic
  families, clustering by the Goal-structure taxonomy slice 2 fixes; measure
  the joint convergence of fast quarantine and slow re-mining (the seed-3
  second-staleness failure the note records) and signature-level versus
  kind-Jaccard retrieval; record, for the template owner, where per-motif
  outcome windows should live. Mined motifs stay `lifecycle="candidate"`
  (ADR-082926-65bf, Proposed; the refusal is enforced today by
  `require_template`, `maistro/graph/templates.py:172`).
- **Acceptance:** induction over real Runs is reproducible and reports cost,
  success and stale-attributable failures against from-scratch planning; the
  real-corpus library is still refused by `require_template`; each of D5's
  three recorded graduation needs is answered or explicitly deferred with the
  reason.
- **Depends on:** slice 2; uses slice 5's recorded planning costs for the
  from-scratch comparison.

### 7. `m8d-epic-disposition-closeout` — P3

Epic exit.

- **Scope:** final per-leaf dispositions, each with the artifact that proves
  it; the epic note, the index and the epic row updated to agree; every
  GRADUATE names its owning milestone and vehicle, and nothing is adopted
  inside M8; the epic's three contract sentences (research question, contract,
  exit) mapped to evidence, including the two formerly unmeasured strategies;
  confirmation that no child closure claim rests on a stale baseline.
- **Acceptance:** all six strategies in the research question map to a
  measured arm or to an explicit, reasoned deferral; each of the contract's
  seven measures has at least one record on the shared corpus; the index, the
  epic note and the leaf notes agree; the tracker is ready for acceptance
  review.
- **Depends on:** slices 1–6.

## Dependency graph

```
S1 m8d-record-reconciliation            -> S7
S2 m8d-goal-corpus                      -> S3, S4, S6
S3 m8d-missing-arms-hierarchy-delegation -> S4 (soft: lab scaffolding), S5
S4 m8d-replanning-on-canonical-executor  -> S5
S5 m8d-provider-backed-benchmark        -> S6 (soft: recorded planning costs), S7
S6 m8d-reuse-over-real-runs             -> S7
S7 m8d-epic-disposition-closeout        (depends on S1-S6)
```

S2 is the hard prerequisite for every evidence-producing slice (S3–S6).
S4 reuses S3's canonical lab adapters, not its strategy findings; S5 needs
both. S6 needs S2 and reads S5's planning costs. S1 is independent and can
land first. S7 is the sequential closeout.

### Architecture reconciliation

The Accepted SPEC-062126-a05f explicitly distinguishes SuperPlanner's
builder-WorkItem DAG from `maistro.graph` workflow execution; it does not
justify transplanting `MasterOrchestrator` into this benchmark as another
executor. Hierarchical research may use planning output as input, but its
execution evidence must come from the existing canonical admission/consumer
path. ADR-052 is Deprecated and is not adoption authority. ADR-017 remains
Accepted for Outcome evidence; the Proposed ADR-082926-65bf is context for
candidate lifecycle, not adoption permission (the existing `require_template`
refusal is independently verified in production code). No ADR status is
changed by this plan.

## What this plan deliberately does not do

- It does not re-open or re-implement #925–#929; their artifacts are landed
  and green at this head.
- It adds no planner, scheduler, Run store or execution authority. The
  canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` model stays the only
  execution path; research code stays under `tests/` or `scripts/`
  (guardrails 1–2), and a GRADUATE result routes to the existing
  Goal/Graph/orchestrator owners rather than landing inside M8.
- It does not treat the children's closed GitHub state as acceptance proof:
  slice 1 reconciles the records, and slices 2–6 produce the evidence the
  leaves themselves say is missing.
- It does not run models in CI and does not add a pytest marker to do so.
