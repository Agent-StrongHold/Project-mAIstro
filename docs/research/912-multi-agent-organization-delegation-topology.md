# M8-M research note — multi-agent organization, delegation topology, and collective reasoning

Epic: #912. Initiative: #879. Milestone: M8. Status at this head: **no comparative
experiment against a provider-backed single-agent baseline has been run**; this
note maps the epic's hypothesis space onto the real canonical seams, records
what is and is not evidenced today, and sets a terminal disposition per
direction. One leaf — independent sampling then aggregation (#3010, slice S3) —
has since executed its *mechanism-level* experiment through the canonical
runtime; its record is below and its disposition is unchanged (WATCH) for the
reason given there. This note adds no product code, no flag, and no second runtime.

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

No experiment against a provider-backed single-agent baseline has been run (the
mechanism-level S3 record below is not one). What exists today is *machinery with tests*, not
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

## S3 record — independent sampling then aggregation vs baseline (#3010)

#3384 retired the wave executor. The harness now runs each sample as its own
canonical NodeRun on a parallel fan-out, then a compare NodeRun. The findings
below are the earlier probe, when the ensemble still ran inside one NodeRun
through `WaveOrchestrator`. The rewritten harness pins the canonical fold:
any crashed sample fails the Run, and a node deadline fails the Run and then
cancels the open sample NodeRuns.

Slice `m8m-ensemble-aggregation` (P1). Executed probe record at head `90311ea9fc` on
2026-12-21; the harness is the separated research artifact
`packages/maistro-core/tests/orchestrator/waves/test_m8m_ensemble_aggregation_research.py`
(test suite only; 56 node IDs, delta in
`docs/testing/inventory-notes/3010-m8m-ensemble-aggregation-harness.md`). Every arm runs a
real canonical `Graph -> Run -> NodeRun -> Attempt` through `run_durable_graph` on the in-memory
durable store, and the ensemble arm puts the real `WaveOrchestrator` — per-wave isolated
contexts, per-wave timeout, `QualityComparator`, ADR-056 checkpoints, resume / refusal /
quarantine — inside one canonical NodeRun. Only the *model* is scripted (one deterministic
sample with a fixed token bill, told per trial whether it answers correctly, answers wrong,
crashes or is slow); the shipped defaults are pinned and never overridden except the width,
which is the independent variable. An AST allowlist pins the import surface; a sibling test
proves the harness references `RUN_TERMINAL_PRECEDENCE` only to pin it and never defines a fold.

### What is measured, and what is fixture

Counts (NodeRuns, Attempts, checkpoints, events), the concurrency witness, the recovery
paths, the fold, the pattern → outcome map and the token *ratios* are properties of the
canonical executor and the orchestrator, read from durable records. The absolute token bill
(120 per sample), the error rates and the quality ladder are fixtures: **no number below is
evidence about real models** (M8 guardrails 3 and 5). The S1 harness (#3008) has not landed, so
the baseline is this slice's own single-agent arm — the same workload, the same scripted model,
the same `Graph -> Run` path, one node, one call — and the S1 anchor through `Spawner.spawn`
remains pending.

### Structural findings (each pinned by a test)

1. **Width is invisible to the spine.** The ensemble is one NodeRun with one Attempt at every
   width; N model samples happen inside one unit of work across the Attempt firewall. Cost is
   exactly N × the sample bill, the durable trace is two checkpoints (`wave.fan_out` with
   `waves_planned`, then `wave.completed` with `waves_complete`) and 2N + 2 events.
2. **Waves run concurrently, so latency does not grow with width.** Every wave starts before
   the first one ends (the witness is a scheduling-order fact, and a sequential control turns
   it false); the critical path is one sample round at every width, the same as the baseline.
3. **The comparator selects; the fold aggregates.** `QualityComparator` picks the maximum
   `quality_score` among *non-errored* waves, earliest on ties. The Run status never reflects
   that choice: it comes only from `derive_run_terminal_status` over the NodeRun frontier
   (every Run in the record agrees with it), and tracks *wave* failure, not task failure.
4. **The comparator has no floor.** A wave that answers wrong is not an error; an all-wrong
   ensemble therefore **completes successfully** with a wrong answer (quality 0, winner
   `wave_0`, no NodeRun error). Task success must be judged from the output, never from the Run
   status.
5. **Only a unanimous crash fails the Run.** Of the 2^N joint crash patterns, exactly one —
   every wave failing — raises `WaveEnsembleError` and fails the Run (`WaveEnsembleError: all
   waves failed …` on the NodeRun, no retries, `attempts == node_runs`).
6. **`waves_complete` is written before the comparison.** A total failure is therefore a
   *finished* ensemble with no winner: under `recovery_strategy="resume"`, resume replays the
   failure from saved results and re-runs no wave, charging a recovery attempt each time, and
   the ADR-056 crash-loop breaker quarantines the call after `max_recovery_attempts` (3)
   recorded attempts (`WaveRecoveryQuarantined: recovered 3 time(s) without completing`).
   Only `recovery_strategy="restart"` re-runs the waves. A transient total failure is never
   retried by resume.
7. **Recovery is exercised, not bypassed.** After a loss *after* the `waves_complete`
   checkpoint, a fresh Run over the same store re-runs **zero** waves and returns the saved
   winner (`recovery.resumed complete=True`, `waves.compared recovered=True`). After a loss
   *before* it (a wave raising `CancelledError`: the executor persists a CANCELLED Run), the
   next Run records `recovery.attempted`, **re-plans** (a second `wave.fan_out`) and re-runs
   every wave. Checkpoints from another recipe version are refused (`recovery.refused`) and
   the waves re-run.
8. **Two seams the slice had to supply.** `WaveEnsembleStrategy` is a legacy `NodeStrategy`
   wrapper, not a durable-executor `BaseNode`, so running an ensemble inside a canonical Run
   needs an adapter (test-only here). `task_to_wave_task` mints a fresh random task id per
   call, so cross-Run recovery needs a caller-derived stable id, which the adapter derives.

### Correlated failure across waves — the measure

For width N the harness executed **every** joint failure pattern (2^N Runs) through the real
orchestrator and fold, giving the exact map pattern → {Run failed, task failed}. From that map
it derives, under a dependence model that assigns each pattern a weight: the mean pairwise
**φ** of wave failure (0 = independent, 1 = perfectly correlated), the **joint/marginal**
ratio P(all fail) / Π P(wave i fails) (1 = independent, > 1 = common-mode), and the Run- and
task-failure probabilities. Two models are recorded, with closed-form cross-checks:

| Width | Patterns | Run failed | Independent (p = 1/2): P(Run fails), φ, J/M | Common-mode (q = 1/5, p = 1/4): P(Run fails), φ, J/M |
|---|---|---|---|---|
| 0 (baseline) | 2 | 1 | 1/2, —, 1 | 2/5, —, 1 |
| 1 | 2 | 1 | 1/2, —, 1 | 2/5, —, 1 |
| 3 | 8 | 1 | 1/8, 0.0, 1 | 17/80, 0.375, 425/128 |
| 5 | 32 | 1 | 1/32, 0.0, 1 | 257/1280, 0.375, 160625/8192 |

Under independence the fold fails with probability p^N — the observed failed fraction equals
the weighted probability — with φ = 0 exactly. Under common-mode dependence the Run-failure
probability is q + (1 − q)·p^N: it **floors at q whatever the width**, φ is 0.375 at every width
(it is a property of the dependence, not of N), and J/M grows with width only because the
marginals shrink while the joint stays ≥ q. At width 5 the residual failure is 99.6%
common-mode. The same holds for *wrong* answers: an independent share of error is removed, a
shared blind spot is not (task failure 2/5 → 17/80 → 257/1280), and the fold sees none of it.
A third common-mode source is measured directly: with every wave on one slow provider, the
per-wave timeout fires for all of them and the Run fails like any common-mode failure, while a
single slow wave fails alone and the Run completes (the timed-out wave is still billed).

### Ensemble vs baseline (fixture numbers; ratios are the finding)

| Workload | Arm | Success | E[quality] | Tokens | Rounds | Success / token |
|---|---|---|---|---|---|---|
| exact-answer | baseline | 1/2 | 1/2 | 120 | 1 | 1/240 |
| exact-answer | width 1 | 1/2 | 1/2 | 120 | 1 | 1/240 |
| exact-answer | width 3 | 7/8 | 7/8 | 360 | 1 | 7/2880 |
| exact-answer | width 5 | 31/32 | 31/32 | 600 | 1 | 31/19200 |
| graded (3 rungs, success ≥ 0.6) | baseline | 2/3 | 3/5 | 120 | 1 | 1/180 |
| graded | width 1 | 2/3 | 3/5 | 120 | 1 | 1/180 |
| graded | width 3 | 26/27 | 4/5 | 360 | 1 | 13/4860 |
| graded | width 5 | 242/243 | 116/135 | 600 | 1 | 121/72900 |

Width raises success toward one and cost linearly while latency stays flat, so **success per
unit cost is maximal at the baseline and falls monotonically with width** on both workloads
(E[max] on the ladder grows 3/5 → 4/5 → 116/135: diminishing returns). A one-wave ensemble
has exactly the baseline's odds plus two checkpoints and four events of pure orchestration
overhead.

**Terminal disposition for the independent-sampling / redundancy leaf (#3010): WATCH.** The
mechanism is measured, not the hypothesis: independent sampling converts an *independent*
failure share from p to p^N at N× cost and flat latency, leaves a *correlated* share untouched,
and its shipped comparator cannot tell a wrong answer from a right one — all first-class
findings, but all properties of the orchestration and the fold under a scripted model. REJECT
would claim a real-model quality result; INCUBATE would claim a kept prototype. Reassess on:
(1) the S1 harness and its `Spawner.spawn` baseline under a governed provider, so the quality
numbers are the epic's; (2) a verifier- or judge-backed comparator (the shipped `LLMJudgeComparator`
is a Phase-2 stub), without which best-of-N has no floor to stand on; (3) a resume path that
retries rather than replays a total failure, and a durable-executor node kind for the ensemble —
both owning-milestone (v1.0 / M1 execution-spine and orchestrator owners) questions, not
epic side effects. The correlated-failure definitions here (φ, joint/marginal, the pattern →
outcome map) are the ones S6 should reuse for redundant-vs-complementary roles.

## Dispositions

| Direction (leaf of #912) | Seam | Disposition |
|---|---|---|
| Specialist team size and composition | Recipes/personas through the single spawn funnel | **WATCH** — composition knobs exist (ADR-060 persona-as-seed, Proposed); no size/composition benchmark |
| Hub-and-spoke vs peer/debate topology | `orchestrator/master.py` vs `a2a/` broker | **WATCH** — both topologies shipped (ADR-058 Proposed); no head-to-head quality/cost comparison |
| Independent sampling then aggregation | `orchestrator/waves/ensemble.py` + `runs/aggregation.py` | **WATCH** — S3 (#3010) executed widths 1/3/5 vs the single-agent baseline on two workloads through the canonical runtime, enumerating every joint failure pattern: width buys success 1/2 → 7/8 → 31/32 at N× the token bill and one critical-path round, so success per token falls monotonically; P(Run fails) = p^N under independence but floors at the common-mode share q (φ = 0.375 at every width); the comparator has no floor (an all-wrong ensemble completes); no provider-backed quality evidence |
| Adversarial review/debate | `agents/tournament.py` Elo; evolve genome tournaments | **WATCH** — selection substrate exists (ADR-070126-6386 Proposed); no evidence debate improves task quality |
| Hierarchical delegation | subgraph node type, `graph/depth.py`, `agent_delegate_remote`, `orchestrator/hierarchy.py` (ADR-101 Proposed) | **WATCH** — depth cap wired only via synth-DAG; `compute_subgraph_depths`/`validate_depth` unused; no depth-vs-quality evidence |
| Dynamic specialist selection | `VariantSelector` (ADR-007 Accepted), roster-first matching (#221) | **WATCH** — per-variant Thompson sampling shipped; no team-level selection evidence |
| Communication compression / shared context | `graph/compaction.py`, `collaboration/session_collab.py` | **WATCH** — compactor defaults unvalidated against multi-agent workloads |
| Redundant vs complementary roles | ensemble `ResultComparator` (redundant) vs DAG multi-node (complementary) | **WATCH** — the redundant arm now has a correlated-failure measure (S3, #3010: φ and joint/marginal over enumerated wave-failure patterns); no complementary-arm or diversity measurement exists |
| Delegation stopping rules / when not to delegate | `MAX_NODE_VISITS`, ADR-100126-b118 budgets, `dag_shape`, `delegability` | **WATCH** — the most developed direction: safety controls shipped; the *quality* question (when delegating helps) is unmeasured |

WATCH, not REJECT: the seams are real and tested, so an experiment can be run
without new product scaffolding; WATCH, not INCUBATE: nothing here outperformed
anything yet, and INCUBATE would imply a kept prototype, which does not exist.
The stopping-rules family is the most likely first leaf because its controls
and instrumentation (budgets, depth caps, run aggregation) already ship.

## Exit

Every direction is dispositioned. Any future GRADUATE routes to the
Agent/orchestrator/delegation owners as canonical-implementation work under the
earliest owning milestone — never as a parallel swarm runtime, and never by
promoting research code to a second execution authority alongside `Goal ->
Graph -> Run -> NodeRun -> Attempt`.
