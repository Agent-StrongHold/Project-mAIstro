# M8-M research note — multi-agent organization, delegation topology, and collective reasoning

Epic: #912. Initiative: #879. Milestone: M8. Status at this head: **no comparative
experiment against a provider-backed single-agent baseline has been run**; this
note maps the epic's hypothesis space onto the real canonical seams, records
what is and is not evidenced today, and sets a terminal disposition per
direction. One leaf — hierarchical delegation (#3012, slice S5) — has since
executed its *mechanism-level* experiment through the canonical runtime; its
record is below and its disposition is unchanged (WATCH) for the reason given
there. This note adds no product code, no flag, and no second runtime.

## Research question

When does a team of specialized Agents outperform one capable Master Agent, and
which communication/delegation topology produces the best quality per unit of
cost and coordination overhead?

## Canonical seams (verified at this head)

Everything this epic could experiment on already exists as shipped, tested
machinery under one execution model, `Workspace/Project → Graph → Run → NodeRun
→ Attempt` (`packages/maistro-core/src/maistro/runs/admission.py` — work has
exactly one execution identity; direct submissions get a trivial one-node Graph,
and the kind is checked against the registry, fail-closed):

- **Master Agent (hub).** `orchestrator/master.py` is a compatibility API over
  canonical Graph execution — it translates planner waves into Graph structure
  and projects `Graph -> Run -> NodeRun -> Attempt` back onto WorkItems rather
  than maintaining a second execution lifecycle.
- **Peer delegation.** `maistro/a2a/` (ADR-058, Proposed): one delegation
  protocol behind `A2ABroker` with `DelegationBudget`/`DelegationRefused`,
  delegation modes, and guest-peer trust/audit. Phases 1–2 (export surface,
  budgets, local transport) are implemented; federated transport is Phase 3;
  `WorkerPool`/`TaskLifecycleManager` are explicitly experimental per ADR-058
  decision 2. Tests: `packages/maistro-core/tests/a2a/` (broker, budgets,
  delegation, guest peers, lifecycle, public surface),
  `packages/maistro-server/tests/api/test_a2a_api.py`.
- **Independent sampling then aggregation.** `orchestrator/waves/ensemble.py`
  (ADR-071, Proposed; ADR-052, Deprecated, is its lineage): parallel waves with
  isolated context, per-wave timeout, a `ResultComparator` that picks one best
  result, ADR-056 checkpoints for crash recovery. The Run-level fold is
  canonical and deterministic: `runs/aggregation.py` derives one parent Run
  status from the NodeRun frontier via `RUN_TERMINAL_PRECEDENCE` (#237).
  Tests: `packages/maistro-core/tests/orchestrator/waves/test_ensemble.py`.
- **Hierarchical delegation.** Graph `subgraph` node type
  (`graph/node_types.py`, `executor_strategy="subgraph"`);
  `graph/nodes/agent_delegate_remote.py` (pause while a peer session runs a
  subgraph; tests in `tests/graph/nodes/test_agent_delegate_remote*.py`);
  `graph/depth.py` root/orchestrator/leaf roles with a hard max-depth cap —
  `get_role`/`can_spawn` are wired into `graph/nodes/agent_synth_dag.py`, while
  `compute_subgraph_depths`/`validate_depth` are recorded unused
  (`quality/vulture-baseline.json`); `orchestrator/hierarchy.py` (ADR-101,
  Proposed) for spawning across *foreign* harnesses with waves
  (`spawn_wave_across_harnesses`) and ordered fallback
  (`spawn_with_fallback`). Tests: `tests/graph/test_depth.py`,
  `tests/orchestrator/test_hierarchy.py`.
- **Dynamic specialist selection.** `VariantSelector` Thompson sampling over
  prompt variants (ADR-007, Accepted; ≥20 samples before selection, success
  threshold 7.0) behind the single spawn funnel (`agents/spawner/spawner.py`,
  ADR-009, Accepted); the meta hyperagent matches capabilities to the **first
  roster-order agent that declares them** with no hardcoded names (#221,
  `agents/hyperagent.py`).
- **Adversarial review / debate.** `agents/tournament.py`: head-to-head Elo
  with judge scoring, promotion threshold 50, minimum 10 battles; the RSI/evolve
  packages reuse the tournament shape for genome tournaments (ADR-070126-6386,
  Proposed). Tests: `tests/agents/test_tournament.py`.
- **Communication compression / shared context.** `graph/compaction.py`
  `ContextCompactor` (compact above 8000 estimated tokens, keep ≤5 summaries);
  `collaboration/session_collab.py` (graded co-ownership, presence, bounded
  live event stream). Tests: `tests/graph/test_compaction.py`.
- **Stopping rules / when not to delegate.** `MAX_NODE_VISITS = 8` in
  `graph/durable_runs/executor.py`; ADR-100126-b118 (Proposed) makes declared
  DAG budgets canonical (`max_cycles` frontier-wave budget clamped 1–20
  fail-closed, per-node `timeout_s` clamped 1–600 s as the Attempt deadline);
  `security/dag_shape/` judges synthesized DAG *width* proportionality
  (advisory, degrades explicitly) while recursion *depth* stays the hard cap;
  `security/delegability/evaluator.py` translates Sentinel authorization into a
  planning-shaped answer (execute / what would unlock more).

## Contract for any experiment under this epic

One canonical Goal ownership/control model, canonical delegation/Graph/Run
semantics, and no parallel swarm runtime. Measured dimensions per run: task
success, cost, latency, coordination overhead, correlated failure, diversity,
inspectability, recovery. Baseline for every comparison: **the same workload on
one capable agent through the single spawn funnel** (`Spawner.spawn`, ADR-009),
same model tier and prompt budget. A GRADUATE result does not authorize adoption
inside M8; it routes to the Agent/orchestrator/delegation owners as a normal
implementation issue.

## Record

No experiment against a provider-backed single-agent baseline has been run
(except the mechanism-level S5 record below). What exists today is *machinery with tests*, not
*evidence of superiority*: every seam above demonstrates safety, liveness, or
recovery properties (budgets, depth caps, deterministic aggregation, crash
checkpoints), and none of them has been measured against a single-agent
baseline on a representative MAIstro workload, which is what this epic's
research question requires. Initiative guardrail 5 ("no benchmark-only
adoption") and guardrail 3 ("negative findings are first-class") therefore both
resolve the same way at this head: nothing is evidenced, nothing graduates.

Per-direction hypothesis/baseline/metrics/cost/trust framing is inherited from
the Contract section above; a future leaf only needs to name its seam, its
workload, and its numbers.

## S5 record — hierarchical delegation and depth economics (#3012)

Slice `m8m-hierarchy-depth` (P2). Executed probe record at head `90311ea9fc` on
2026-12-21; the harness is the separated research artifact
`packages/maistro-core/tests/graph/test_m8m_hierarchy_depth_research.py` (test suite
only; 25 node IDs, delta in
`docs/testing/inventory-notes/3012-m8m-hierarchy-depth-harness.md`). Unlike the
M8-D2 harness it **executes**: every arm runs a real canonical
`Graph -> Run -> NodeRun -> Attempt` through `run_durable_graph` on the in-memory
durable store, with the real `agent.synth_dag` node enforcing the real hard cap,
the real `agent.delegate_remote` node pausing on a real in-process delegation,
and the real `a2a` hop budget. Only the *model* is scripted (synthesizer,
sub-objective planner, proportionality critic, leaf workers), each with a fixed
per-call token bill; the Sentinel/Warden pair is the node's own review seam in
its documented COMPATIBILITY construction (#1165), as in the node's unit tests.
An AST allowlist pins the import surface; a sibling test proves the harness
never passes `max_depth` and never assigns any cap.

### What is measured, and what is fixture

Counts (Runs, NodeRuns, Attempts, synthesis/review/planning calls), the cap
refusal, failure propagation, critical-path rounds and the token *ratios* are
properties of the canonical executor, read from its durable records. The
absolute token numbers (400 per synthesis, 300 per planning call, 200 per
subtask) and the leaf model are fixtures: **no number below is evidence about
real models** (M8 guardrails 3 and 5). The S1 harness (#3008) has not landed, so
the depth-0 arm is this slice's own inline baseline — the same workload done by
one node in one call through the same `Graph -> Run` path — and the S1 anchor
remains pending.

### Structural findings (each pinned by a test)

1. **Nested synthesis has one shape.** A synthesized `GraphConfig` carries no
   per-node inputs and `SynthDagIn.objective` is required, so a child Run can
   only delegate further behind a planner node that *emits* the next objective
   (`[planner -> agent.synth_dag]`). Every orchestrator level therefore costs
   one planning call, one synthesis call, one shape review, one Run, two
   NodeRuns and two Attempts before any leaf work exists.
2. **A synthesized fan-out must be wired.** The durable executor walks from the
   entry and routes one eligible sequential edge plus every `parallel` edge: an
   unwired four-leaf synthesized config ran **one** leaf; a sequentially wired
   one ran **two**; only `entry -> siblings` with `parallel: true` ran all four.
   `agent.synth_dag` does not enforce this — a synthesizer that omits edges
   silently shrinks the delegation. (Filed below as a route, not patched here.)
3. **A delegated fan-out costs an entry round.** The entry runs alone in cycle 0,
   siblings in cycle 1: minimum two model rounds per delegated wave, on top of
   plan + delegate per level.
4. **`synth_depth` on a persisted Run is not that Run's depth.** After a synth
   node dispatches, the durable fold charges the level to the *dispatching*
   Run's blackboard (`_maybe_increment_synth_depth`), so a child's final
   `synth_depth` is its launch depth plus the levels it spawned: observed
   `(2, 3, 3)` for the three children of a depth-3 chain whose launch depths
   are `(1, 2, 3)`. Consumers reading `synth_depth` off a Run must know this.
5. **The hard cap holds and propagates as failure.** A fourth-level synth node
   refuses with `SynthDagFailed: recursion depth cap reached (depth=3,
   max_depth=3)` before synthesizing; the refusal is NON_RETRYABLE, is not
   charged a level, and sinks every Run in the chain (4 of 4 FAILED). The
   refusal is the only cap-shaped error on any NodeRun.
6. **The canonical fold gives no partial credit.** With one non-entry leaf
   scripted to fail, the sibling leaves still complete (3 of 4 subtask results
   exist on durable records) but the leaf Run, and every ancestor, end FAILED:
   `depth + 1` failed Runs per one failed leaf call, no retries anywhere
   (`attempts == node_runs` in every arm).

### Depth economics inside the cap (workload: 4 subtasks; all leaves succeed)

| Arm | Run status | Runs | NodeRuns = Attempts | synth / review / plan calls | Model calls | Tokens (fixture) | Σ cost_hint | Critical-path rounds | Subtasks delivered |
|---|---|---|---|---|---|---|---|---|---|
| depth-0 inline | COMPLETED | 1 | 1 | 0 / 0 / 0 | 1 | 800 | 1.0 | 1 | 4/4 |
| depth-1 | COMPLETED | 2 | 5 | 1 / 1 / 0 | 5 | 1200 | 12.0 | 3 | 4/4 |
| depth-2 | COMPLETED | 3 | 7 | 2 / 2 / 1 | 7 | 1900 | 21.0 | 5 | 4/4 |
| depth-3 | COMPLETED | 4 | 9 | 3 / 3 / 2 | 9 | 2600 | 30.0 | 7 | 4/4 |
| depth-4 (cap) | FAILED | 4 (4 failed) | 7 | 3 / 3 / 3 | 6 | 2100 | 35.0 | 7 | 0/4 |
| one leaf fails, depth-d (d = 0..3) | FAILED | d + 1 (all failed) | as above | as above | as above | as above | as above | as above | leaf results exist, Run delivers 0 |

Depth 3 costs **3.25×** the inline token bill (leaf work is 31% of it), **7 vs
1** critical-path rounds and **4 Runs / 9 NodeRuns vs 1 / 1** for the *same*
four delivered subtasks. Quality (subtasks delivered ÷ subtasks) is 1.0 at
every depth inside the cap. On a decomposable workload under the canonical
all-children-must-succeed fold, hierarchy depth is pure coordination overhead
and pure added failure surface — the slice's negative finding, first-class.

### `agent.delegate_remote` and the second depth cap

One real in-process hop (planner → researcher through `A2ADelegator`) files one
child Run with one opaque `agent.remote_work` NodeRun and a yielded transport
Attempt, pauses the parent, and on the resumed answer adds a settling Attempt
and completes the child (`attempts 1 → 2`, receipt attached). The child is
opaque — it nests no canonical Graph — so this primitive's "depth" is A2A hops,
governed by `DelegationBudget.max_depth` (default 3): `check` allows three
`spend`ed hops and refuses the fourth (`delegation depth exhausted`). That cap
is independent of `graph/depth.py`; both default to 3; neither is raised here.

### `subgraph` node type — classification, not a seam

`DEFAULT_NODE_TYPES` resolves `subgraph` with `executor_strategy="subgraph"`, but
no node kind `subgraph` is registered (`get_node` raises) and nothing under
`maistro/` reads `executor_strategy`. The executable hierarchy seam is
`agent.synth_dag` (and `agent.spawn_harness`); the slice plan's "`subgraph`
node type" is a label. Recorded so no later slice instruments a seam that
executes nothing.

### Disposition of `compute_subgraph_depths` / `validate_depth`

Both helpers were exercised as the planning oracle. On every point measured
they agree with the live gate: `compute_subgraph_depths(d, 3, k)` returns
`[d + 1] * k` exactly where `can_spawn(get_role(d, 3))` is true, raises
`Cannot spawn subgraphs` exactly at the LEAF boundary, and the launch depths the
executor recorded (planner at level L sees L; leaves see d) equal the plan.
`validate_depth` answers a different question — whether a position *exists*
within the cap (depth == max is valid) — while `can_spawn` answers whether it
may *spawn* there; both are correct, neither is called in production, and the
synth node re-derives the same arithmetic inline from `get_role`/`can_spawn`
(`agent_synth_dag.py:424`). The banked vulture rows (`quality/vulture-baseline.json`)
are accurate: only `tests/graph/test_depth.py` and this harness import them.

**Disposition: keep the taxonomy, retire or wire the two helpers — as normal
implementation work under the earliest owning milestone, not as an epic side
effect.** Route: v1.0 / M1 trustworthy execution spine (graph runtime owners,
`maistro.graph.depth` + `agent.synth_dag`). Two acceptable outcomes for that
issue, in either of which this harness's oracle test is updated in the same
change: (a) wire `compute_subgraph_depths`/`validate_depth` into
`AgentSynthDagNode` as the single depth-arithmetic authority and drop the
inline re-derivation; or (b) delete both helpers and their unit tests, keeping
`get_role`/`can_spawn` as the taxonomy. Nothing in M8 depends on either
outcome. Reconciliation with ADR-066 (Proposed): the ADR names a
`DepthDescriptor` on each child `GraphRun` and a `DepthExceededError` at the
subgraph invocation boundary; what ships is `synth_depth` threaded through the
blackboard and a `SynthDagFailed` refusal — the boundary is the same (the
spawning node), the shapes differ; the ADR's AC-4/5/6/7 remain bound only to
`test_depth.py` unit tests, not to executor behaviour.

### Excluded: `orchestrator/hierarchy.py` (ADR-101, Proposed)

Not exercised, by rationale rather than omission: it exports an agent and POSTs
it to a *foreign* harness; it creates no nested canonical Run, `graph/depth.py`
does not govern it, no foreign harness exists in CI, and a loopback arm would
measure the loopback transport (benchmark theater). Its shipped tests
(`tests/orchestrator/test_hierarchy.py`) already cover the mechanics.

### What a real experiment must add (triggers for reassessment)

1. The S1 harness (#3008) and its single-agent baseline through `Spawner.spawn`
   (ADR-009), so the depth-0 anchor is the epic's, not this slice's.
2. A *non*-decomposable workload — one where decomposition changes the
   per-leaf difficulty — under a governed provider, so quality can differ by
   depth; this slice's workload is decomposable by construction and therefore
   can only show overhead.
3. A partial-credit or retry-aware fold (an owning-milestone question, not an
   M8 one): until one exists, every hierarchy level multiplies the probability
   that the whole Run fails, which is the dominant term in the depth economics
   measured here.

## Dispositions

| Direction (leaf of #912) | Seam | Disposition |
|---|---|---|
| Specialist team size and composition | Recipes/personas through the single spawn funnel | **WATCH** — composition knobs exist (ADR-060 persona-as-seed, Proposed); no size/composition benchmark |
| Hub-and-spoke vs peer/debate topology | `orchestrator/master.py` vs `a2a/` broker | **WATCH** — both topologies shipped (ADR-058 Proposed); no head-to-head quality/cost comparison |
| Independent sampling then aggregation | `orchestrator/waves/ensemble.py` + `runs/aggregation.py` | **WATCH** — ensemble + deterministic fold shipped and tested; never measured against single-agent baseline |
| Adversarial review/debate | `agents/tournament.py` Elo; evolve genome tournaments | **WATCH** — selection substrate exists (ADR-070126-6386 Proposed); no evidence debate improves task quality |
| Hierarchical delegation | subgraph node type, `graph/depth.py`, `agent_delegate_remote`, `orchestrator/hierarchy.py` (ADR-101 Proposed) | **WATCH** — S5 (#3012) executed depth 0–3 + cap refusal through the canonical runtime: every level is pure coordination overhead (3.25× the inline token bill, 7 vs 1 critical-path rounds, 4 Runs vs 1 at depth 3) with no quality gain on a decomposable workload, one failing leaf sinks `depth + 1` Runs, the cap holds; no provider-backed quality evidence |
| Dynamic specialist selection | `VariantSelector` (ADR-007 Accepted), roster-first matching (#221) | **WATCH** — per-variant Thompson sampling shipped; no team-level selection evidence |
| Communication compression / shared context | `graph/compaction.py`, `collaboration/session_collab.py` | **WATCH** — compactor defaults unvalidated against multi-agent workloads |
| Redundant vs complementary roles | ensemble `ResultComparator` (redundant) vs DAG multi-node (complementary) | **WATCH** — no diversity or correlated-failure measurement exists |
| Delegation stopping rules / when not to delegate | `MAX_NODE_VISITS`, ADR-100126-b118 budgets, `dag_shape`, `delegability` | **WATCH** — the most developed direction: safety controls shipped; the *quality* question (when delegating helps) is unmeasured |

WATCH, not REJECT: the seams are real and tested, so an experiment can be run
without new product scaffolding; WATCH, not INCUBATE: nothing here outperformed
anything yet, and INCUBATE would imply a kept prototype, which does not exist.
The stopping-rules family is the most likely first leaf because its controls
and instrumentation (budgets, depth caps, run aggregation) already ship.

**Terminal disposition for the hierarchical-delegation leaf (#3012): WATCH.**
S5 measured the mechanism, not the hypothesis: on a decomposable workload the
canonical fold makes every level pure overhead and pure failure surface, and
that negative result is first-class — but it is a property of the fold and of
the workload class, not evidence that depth cannot raise quality on work that
resists decomposition. REJECT would claim that evidence; INCUBATE would claim a
prototype worth keeping. Reassess on the three triggers listed in the S5
record; any product change it names (wiring or retiring the depth helpers,
enforcing fan-out wiring in synthesized configs, a partial-credit fold) routes
to the v1.0 / M1 execution-spine owners as normal implementation issues.

## Exit

Every direction is dispositioned. Any future GRADUATE routes to the
Agent/orchestrator/delegation owners as canonical-implementation work under the
earliest owning milestone — never as a parallel swarm runtime, and never by
promoting research code to a second execution authority alongside `Goal ->
Graph -> Run -> NodeRun -> Attempt`.
