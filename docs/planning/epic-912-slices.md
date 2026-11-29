# Epic #912 slice plan — multi-agent organization, delegation topology, and collective reasoning

Epic: [#912](https://github.com/Agent-StrongHold/Project-mAIstro/issues/912) ([EPIC M8-M]).
Initiative: [#879](https://github.com/Agent-StrongHold/Project-mAIstro/issues/879) (M8 exploratory research). Milestone: M8.
Machine-readable companion: [epic-912-slices.json](epic-912-slices.json) (the supervisor seeds these slices into the backlog).
Prior mapping: [docs/research/912-multi-agent-organization-delegation-topology.md](../research/912-multi-agent-organization-delegation-topology.md) (merged via PR #1962) — maps the epic's hypothesis space onto real seams; every direction is currently **WATCH** with **no comparative experiment run**.

This plan decomposes the epic into ordered, individually landable slices. It is a planning document only; it adds no product code, no flag, and no runtime.

## Ground rules inherited from the epic contract

Every slice below operates inside these constraints, restated from #912 and initiative #879:

1. **One canonical execution model.** All experiments traverse `Goal -> Graph -> Run -> NodeRun -> Attempt` (`packages/maistro-core/src/maistro/runs/admission.py`). No competing scheduler, event authority, Goal store, or parallel swarm runtime.
2. **Baseline for every comparison:** the same workload on one capable agent through the single spawn funnel (`Spawner.spawn`, ADR-009, Accepted), same model tier and prompt budget.
3. **Measured dimensions per run:** task success, cost, latency, coordination overhead, correlated failure, diversity, inspectability, recovery.
4. **Terminal disposition per leaf:** GRADUATE / INCUBATE / REJECT / WATCH. GRADUATE never adopts inside M8; it routes production implementation to the Agent/orchestrator/delegation owners as normal canonical work under the earliest owning milestone.
5. **Research code stays separated** from shipped product code unless an existing test/research seam is deliberately used (initiative guardrail 2); negative findings are first-class results (guardrail 3); no benchmark-only adoption (guardrail 5).

## Seam inventory (verified at head `6455195404`)

The slices reference only machinery confirmed present and tested at the plan's base commit:

| Direction | Verified seam |
|---|---|
| Master hub | `orchestrator/master.py` (compatibility API over canonical Graph execution) |
| Peer delegation | `maistro/a2a/` broker (`DelegationBudget`, `DelegationRefused`; ADR-058, Proposed; Phases 1–2 shipped, federated transport = Phase 3) |
| Ensemble + fold | `orchestrator/waves/ensemble.py` (`ResultComparator`; ADR-071, Proposed) + `runs/aggregation.py` (`RUN_TERMINAL_PRECEDENCE`, #237) |
| Hierarchy | `graph/node_types.py` `subgraph` type; `graph/depth.py` roles + hard max-depth cap; `graph/nodes/agent_delegate_remote.py`; `orchestrator/hierarchy.py` (ADR-101, Proposed). `compute_subgraph_depths`/`validate_depth` are recorded unused in `quality/vulture-baseline.json` |
| Specialist selection | `agents/spawner/variant_selector.py` `VariantSelector` (ADR-007, Accepted); roster-first capability matching in `agents/hyperagent.py` (#221); ADR-060 persona-as-seed (Proposed) |
| Adversarial review | `agents/tournament.py` (head-to-head Elo with judge scoring) |
| Compression / shared context | `graph/compaction.py` `ContextCompactor`; `collaboration/session_collab.py` |
| Stopping rules | `graph/durable_runs/executor.py` `MAX_NODE_VISITS = 8`; ADR-100126-b118 declared DAG budgets (Proposed); `security/dag_shape/`; `security/delegability/evaluator.py` |

## Slices (dependency order)

### S1 — `m8m-harness-baseline` (P0)

**Title:** Shared experiment harness and single-agent baseline.

**Scope.** Before any comparative claim, build the one harness every later slice shares: run a representative MAIstro workload end-to-end through canonical execution, in two shapes — (a) the single-agent baseline via the single spawn funnel (ADR-009), and (b) a parameterized multi-agent configuration of the seam under study. Capture the required metric dimensions (success, cost, latency, coordination overhead, plus the raw per-NodeRun/Attempt records needed to derive correlated failure, diversity, inspectability, recovery later). Emit machine-readable, reproducible result artifacts (seeded/pinned inputs, or explicitly documented nondeterminism).

**Depends on:** nothing (root slice).

**Acceptance criteria:**
- The harness executes a representative workload through `Goal -> Graph -> Run -> NodeRun -> Attempt` and produces, per run: task success, cost, latency, coordination-overhead measurements and retained per-NodeRun/Attempt records.
- The single-agent baseline is exercised through `Spawner.spawn` (ADR-009) and baseline numbers for at least one workload are published in the research note, giving later slices a fixed comparison anchor.
- The harness is reproducible: re-running with the same inputs produces the same recorded artifacts or documents exactly which dimension is nondeterministic and why.
- No change to the canonical execution authority; research harness code lives in a clearly separated research/test location, not in product surfaces.

**Out of scope:** any comparative judgment between topologies; any product-code change.

### S2 — `m8m-stopping-rules` (P1)

**Title:** Delegation stopping rules — when not to delegate.

**Scope.** First comparative leaf, chosen first because its safety controls already ship. Using the S1 harness, measure delegate-vs-execute-in-line on representative workloads under the existing controls: `MAX_NODE_VISITS`, ADR-100126-b118 declared DAG budgets (`max_cycles`, per-node `timeout_s`), `security/dag_shape/` width proportionality (advisory), and `security/delegability/evaluator.py`'s planning-shaped answer (execute vs what-would-unlock-more). Produce evidence for when delegation improves quality-per-unit-cost and when it does not.

**Depends on:** S1.

**Acceptance criteria:**
- Delegate-vs-inline comparisons on ≥2 representative workloads report success/cost/latency/coordination-overhead against the S1 baseline.
- Existing safety controls remain enforced and unmodified during experiments; no experiment loosens a budget, cap, or authorization path.
- A terminal disposition (GRADUATE / INCUBATE / REJECT / WATCH) is recorded for the stopping-rules leaf with the measured numbers cited.

**Out of scope:** new budget-policy features; changes to Sentinel authorization semantics.

### S3 — `m8m-ensemble-aggregation` (P1)

**Title:** Independent sampling then aggregation vs baseline.

**Scope.** Measure ensemble waves (`orchestrator/waves/ensemble.py`, ADR-071: parallel waves with isolated context, per-wave timeout, `ResultComparator`) plus the canonical deterministic Run fold (`runs/aggregation.py`, `RUN_TERMINAL_PRECEDENCE`, #237) against the S1 single-agent baseline. This is also the epic's redundancy measurement: sampling N independent attempts of one task correlates with the "redundant roles" direction.

**Depends on:** S1.

**Acceptance criteria:**
- Ensemble-vs-baseline comparisons on ≥2 workloads report success/cost/latency and derive a correlated-failure measure across waves (do independent waves fail together?).
- Waves run with isolated context and ADR-056 crash checkpoints exercised, not bypassed; the Run-level fold stays the single deterministic aggregation authority (no second fold).
- A terminal disposition is recorded for the independent-sampling/redundancy leaf.

**Out of scope:** altering `RUN_TERMINAL_PRECEDENCE`; promoting ADR-071 to Accepted by side effect.

### S4 — `m8m-topology-head-to-head` (P1)

**Title:** Hub-and-spoke vs peer/debate topology.

**Scope.** Head-to-head comparison of the two shipped topologies on the same S1 workloads: hub-and-spoke via `orchestrator/master.py` (planner waves projected onto canonical Graph structure) vs peer delegation via the `a2a/` broker with `DelegationBudget`/`DelegationRefused` (ADR-058 Phases 1–2: local transport, budgets, guest-peer trust/audit). Include a debate arm using the `agents/tournament.py` shape (Elo + judge scoring) as the adversarial-review variant, so the "adversarial review/debate" direction is measured in the same harness rather than in a separate one.

**Depends on:** S1 (S3 recommended for its correlated-failure derivation, not required).

**Acceptance criteria:**
- Hub-vs-peer (and debate-arm) comparisons on ≥2 workloads report success, cost, latency, and coordination overhead against the S1 baseline; the same metric definitions as S2/S3 are used.
- Experiments stay within ADR-058 Phases 1–2: federated transport (Phase 3) is out of scope; the explicitly experimental `WorkerPool`/`TaskLifecycleManager` are not promoted to canonical by these experiments.
- Guest-peer trust and audit paths are exercised as shipped; no experiment bypasses delegation budgets.
- Terminal dispositions are recorded for the topology and adversarial-review leaves.

**Out of scope:** ADR-058 Phase 3 federated transport; any new delegation mode.

### S5 — `m8m-hierarchy-depth` (P2)

**Title:** Hierarchical delegation and depth economics.

**Scope.** Measure hierarchical delegation: quality/cost/latency as a function of delegation depth using the `subgraph` node type, `graph/depth.py` roles (`get_role`/`can_spawn`) and the existing hard max-depth cap, and `graph/nodes/agent_delegate_remote.py` (pause while a peer session runs a subgraph). Additionally rule on the recorded-unused helpers `compute_subgraph_depths`/`validate_depth`: either exercise them in the experiment or record that they should be removed/repaired — with any product change routed through the canonical owning milestone, not done as an epic side effect. Foreign-harness spawning (`orchestrator/hierarchy.py`, ADR-101) is exercised read-only in experiments or explicitly excluded with rationale.

**Depends on:** S4 (uses the hub topology measurement pattern).

**Acceptance criteria:**
- Depth-vs-quality/cost evidence exists for ≥2 depth settings within the hard cap, against the S1 baseline; the hard max-depth cap is never raised or bypassed by an experiment.
- The disposition of the unused depth helpers is recorded in the research note with a route to the owning milestone if a product change is warranted.
- A terminal disposition is recorded for the hierarchical-delegation leaf.

**Out of scope:** ADR-101 product promotion; raising `MAX_NODE_VISITS` or depth caps.

### S6 — `m8m-composition-selection-context` (P2)

**Title:** Team composition, specialist selection, redundancy vs complementarity, and shared context.

**Scope.** The composition cluster, measured together because they share the S1 metrics and the S3 aggregation machinery: (a) specialist team size and composition via recipes/personas (ADR-060 persona-as-seed) through the single spawn funnel; (b) dynamic specialist selection via `VariantSelector` Thompson sampling (ADR-007) and roster-first capability matching (#221); (c) redundant (ensemble `ResultComparator`) vs complementary (DAG multi-node) roles, reporting diversity and correlated failure; (d) communication compression and shared context: `ContextCompactor` defaults against multi-agent workloads and graded co-ownership in `session_collab.py`.

**Depends on:** S3 (aggregation/correlation machinery), S4 (team machinery under test).

**Acceptance criteria:**
- Size/composition sweeps report success/cost/latency vs team size against the S1 single-agent baseline, on ≥2 workloads.
- Diversity and correlated-failure metrics are reported for redundant vs complementary configurations, using the definitions fixed in S1/S3.
- Compaction behavior (default thresholds, kept-summary bound) is measured on multi-agent workloads; any observed defect is filed against the owning component rather than patched inside the epic.
- Terminal dispositions are recorded for the composition, selection, redundancy, and compression leaves.

**Out of scope:** changing `VariantSelector` acceptance thresholds; changing compactor defaults without an owning-milestone route.

### S7 — `m8m-dispositions-closeout` (P3)

**Title:** Evidence synthesis and terminal dispositions.

**Scope.** Close out the epic: update the dispositions table in `docs/research/912-multi-agent-organization-delegation-topology.md` from WATCH to the evidence-backed terminal disposition per leaf, citing the slice artifacts. Every GRADUATE names the canonical owning milestone/initiative and is routed to the Agent/orchestrator/delegation owners as a normal implementation issue — no adoption inside M8, no parallel runtime, no research promotion by accident.

**Depends on:** S2, S3, S4, S5, S6 (all evidence-bearing slices).

**Acceptance criteria:**
- Every leaf of #912 has a documented terminal disposition backed by measured numbers or an explicit no-experiment rationale.
- All GRADUATE results have a named canonical owner and a routed implementation issue; the epic closes only when the child chain closes (matching the closeout-audit rule that reopened #912).
- The research note's dispositions table and this slice plan agree on the final state of every leaf.

**Out of scope:** implementing any GRADUATE result inside this epic.

## Dependency graph

```
S1 (harness + baseline, P0)
├── S2 (stopping rules, P1)
├── S3 (ensemble + aggregation, P1)
│     └──────────────┐
└── S4 (topology head-to-head, P1)
    │     └─────────┤
    └── S5 (hierarchy depth, P2)
          └── S6 (composition/selection/context, P2)  [also depends on S3]
                └── S7 (dispositions closeout, P3)   [depends on S2–S6]
```

S2, S3, S4 may proceed in parallel once S1 lands. S5 requires S4's delegation measurement pattern; S6 requires S3's aggregation/correlation machinery and S4's team machinery; S7 is the join point.

## Exit

Matches #912's Exit contract: each leaf ends GRADUATE / INCUBATE / REJECT / WATCH; product adoption routes to the Agent/orchestrator/delegation owners under the earliest owning milestone — never as a parallel swarm runtime, and never by promoting research code to a second execution authority alongside `Goal -> Graph -> Run -> NodeRun -> Attempt`.
