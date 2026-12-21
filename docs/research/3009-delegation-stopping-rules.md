# M8-M slice note — delegation stopping rules: when not to delegate

Slice: [#3009](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3009)
(`m8m-stopping-rules`, P1) of epic [#912](https://github.com/Agent-StrongHold/Project-mAIstro/issues/912).
Status: the first comparative experiment of the epic has been run. This note
records the method, the measured numbers, and the leaf's terminal disposition.
It adds no product code, no flag, and no second runtime.

## What was measured

Delegate-vs-execute-in-line on a delegation-width-scaled Goal corpus, both
arms driven through the shipped canonical `GraphRun`/`NodeRun` machinery under
one matched budget, with the same deterministic competent policy and the same
tool world as the #925 planning lab. The measured x-axis is **width**: the
number of independent lookup subtasks a planner could fan out (1 → 5).

Lab: `packages/maistro-core/tests/research/delegation_stopping/` (test-tree
machinery only; guarded inert by `test_machinery_inert.py` — nothing under
`packages/*/src` imports it, and it defines no scheduler/store state).

Arms:

- **inline** — one capable agent executes the whole program in line: a
  single-node graph (`AgentRole.CODER`) whose turn performs every program
  step and submits.
- **delegate** — planner fans the lookups out to `min(width, 3)` specialist
  nodes (PM-domain roles `RESEARCH`/`DELIVERY`/`RISK_DEPENDENCY`, each scoped
  by its own system prompt), then an aggregator node (`REPORTING`) folds and
  submits. Canonical structure: `PLANNER → specialists (parallel wave) →
  REPORTING`, `parallel=True` edges (the shipped fan-out semantics).

Both arms run under the declared budgets (`max_cycles=4`), the same per-node
deadline handed to `GraphRun.start`, and the same retry allowance. Costs are
read from the shared `ToolLedger` and the policy's per-call surface log —
never self-reported.

## Reconciliation with the S1 dependency

The slice plan makes S2 depend on S1 (`m8m-harness-baseline`). At this head no
S1 harness has landed, so this slice builds the shared deterministic harness
it needs (world/policy/arm split, `ToolLedger`-read costs, pinned cells) and
**publishes the single-agent inline baseline here**: the inline arm's numbers
below are the comparison anchor later slices (S3 ensemble, S4 topology) reuse.
No S1 acceptance claim is made from this slice; the harness is structured so
an S1 slice can absorb it without rework.

## Measured cells (recorded run, pinned in `test_delegation_stopping_research.py`)

Latency constants (from #925, deliberately unchanged): 50 ms per model call,
5 ms per tool step, serialized ("additive") unless labeled parallel-model.
The **parallel model** gives the delegate arm full parallel credit (the
specialist wave costs only its slowest turn) and inline none — the fairest
case for delegation over recorded structure, never a wall-clock read.

| Goal (class) | width | inline: calls / tools / coord / lat₁ | delegate: calls / tools / coord / lat₁ / lat∥ |
|---|---|---|---|
| single-lookup (trivial) | 1 | 1 / 2 / 0 / 60 ms | 3 / 2 / 1 / 160 ms / 155 ms |
| pair-rotation (linear) | 2 | 1 / 4 / 0 / 70 ms | 4 / 4 / 1 / 220 ms / 160 ms |
| inventory-fanout (fan_out) | 3 | 1 / 5 / 0 / 75 ms | 5 / 5 / 1 / 275 ms / 160 ms |
| wide-inventory-audit (wide) | 5 | 1 / 7 / 0 / 85 ms | 5 / 7 / 1 / 285 ms / 160 ms |
| ghost-dependency (dead end) | 1 | 1 / 1 / 0 / 55 ms | 3 / 1 / 2 / 155 ms / 150 ms |

(lat₁ = additive model; lat∥ = parallel model; coord = model calls that
executed no program step, measured from the policy's surface log.)

### Findings

1. **Success is identical.** Both arms complete all four completable goals
   and report the dead end instead of guessing. Delegation neither helped nor
   hurt quality under competent execution.
2. **Tool work is identical.** Delegation re-splits the same minimal program:
   zero wasted tool calls in either arm at every width. The delegation
   overhead is pure coordination structure, not duplicated work.
3. **Delegation costs k+1 extra model calls at every width** (planner + one
   extra fold call beyond the specialists it opens), and one coordination
   call on completable goals — **two on the dead end**: a delegated doomed
   goal pays the planner *and* an aggregator with nothing to fold. Do not
   delegate work that might be infeasible; probe it in line first.
4. **Both latency models favor inline at every measured width (1–5).** Even
   with full parallel credit, the planner + aggregator waves cost ~2 model
   calls (~100 ms) of fixed coordination against a wave that saves at most a
   few tool-steps (~5–10 ms). Extrapolating the same recorded structure, the
   parallel-model crossover sits near **≈30 independent lookups** at these
   constants (`160 + 5·⌈w/3⌉ ≤ 60 + 5·(w+2)`; equal at w≈30–31, delegate
   wins from w≈32). Below the crossover, the measured stopping rule is:
   **execute in line**.

## Safety controls (verified enforced, unmodified)

The experiments change no product code; the following shipped controls were
exercised and pinned as still binding:

- **ADR-100126-b118 declared budgets.** `resolve_max_cycles` clamps into
  `[1, 20]` and resolves unreadable declarations to the tightest cap;
  `resolve_node_timeout_s` clamps into `[1, 600]` and keeps the 120 s
  incumbent for non-positive/unreadable declarations;
  `declared_node_timeout_s`/`declared_dag_max_cycles` record provenance;
  `GraphConfig` itself rejects out-of-envelope `max_cycles`.
- **`MAX_NODE_VISITS = 8`.** `_visit_budget` clamps a node's declared
  `max_attempts` to the ceiling; a typo is one try, not zero.
- **Declared budgets bind the topology.** A delegate graph declaring
  `max_cycles=2` (below its three-wave depth) stops after the specialist
  wave: the aggregator never runs, nothing is submitted, and the goal fails —
  the goal oracle catches the truncation the in-memory runner's node-level
  verdict misses; the durable walk additionally fails the Run outright
  (`CycleBudgetExhausted`, pinned in
  `packages/maistro-core/tests/graph/durable_runs/test_declared_budgets.py`).
- **`security/delegability/evaluator.py`.** The planning-shaped answer still
  says *execute* only for granted reversible actions; ungranted actions get
  `not_yet_delegable` with named unlock requirements; `within_budget=False`
  names the budget as the unlock; host-tier `BLOCKED` blocks outright; an
  irreversible granted action routes to self-elevation as the unlock path.
- **`security/dag_shape/` width proportionality (advisory).** `evaluate_dag_shape`
  returns `approved` on an affirmative judgment, `needs_revision` with the
  specific add/drop fix on a denial, and `approved_degraded` when the critic
  is unavailable — a distinct status that never collapses into affirmative
  allow evidence (#1191), while `can_execute` stays true so the advisory
  critic cannot become an availability dependency.

## Limitations (explicit)

- The competent deterministic policy measures **structure**, not model
  quality: per-call latency is a constant, so a real specialist turn's
  shorter prompt is not credited, and correlated failure/diversity are out
  of this slice's scope (they belong to S3).
- The measured width axis stops at 5. The ≈30-lookup crossover is an
  extrapolation of the recorded structure under the documented parallel
  model, not a measured cell; real-model wall-clock experiments are the
  follow-up that would move the leaf further.
- Specialist identity reuse, shared-context compaction, and compaction
  defaults are S6's leaf, not measured here.

## Disposition: **INCUBATE**

The stopping-rules leaf moves from **WATCH** to **INCUBATE** on this
evidence. INCUBATE, not GRADUATE: nothing here routes to product owners — no
product change is warranted by this evidence alone, and the shipped controls
already implement the measured rule's hard parts (budgets, caps, gates).
INCUBATE, not REJECT: the measured loss holds only below the crossover and
under constant per-call latency; the parallel-latency and specialist-isolation
upside at realistic per-call costs and widths ≥ ~30 lookups is unmeasured,
and the lab itself is the kept prototype — the standing delegate-vs-inline
comparison harness for the remaining M8-M slices (S3/S4 reuse the corpus,
world, and budget frame).

**The measured stopping rule, for practitioners:** on lookup-shaped programs,
execute in line until the independent-subtask count reaches the parallel
crossover (≈30 at 50 ms/5 ms constants with three specialists); never delegate
a goal that may be infeasible (a delegated dead end pays coordination twice);
and rely on the shipped controls — declared wave budgets below a topology's
depth already fail the run honestly — rather than layering new caps.
