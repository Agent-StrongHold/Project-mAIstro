# Epic #13 (M1-B) decomposition — One execution universe

Planning handoff for [epic #13](https://github.com/Agent-StrongHold/Project-mAIstro/issues/13)
(parent #446, milestone #5), not epic implementation or closure evidence. The seven
JSON entries are reviewable integration/verification slices, not permission to
rebuild shipped features or dispatch overlapping child issues.

## Frozen evidence and authority

- Source snapshot: supplied `dispatch-context.json`, completed
  `2026-12-11T08:54:11.712016+00:00`; no issue/PR list was fetched again.
- Starting head: `c38a6096423fd46fce75e992561fa88c239300f3`. Inspection base:
  `5d9a3e73b1dd6611a5886785af1a287a073ce37c`, merged locally before validation.
- GitHub state and issue-body checklists disagree: the November repair bodies
  describe reopened work while many captured issues are now CLOSED. Assumption:
  preserve landed work, use those bodies as regression obligations, and implement
  only a failure reproduced on the slice's exact integration head. Neither OPEN
  nor CLOSED proves runtime acceptance. No production closeout is claimed here.
- No `check-*.log` files were present in the assigned job directory. Previous
  type-check/routing/ruff claims are not reused as evidence.

### Complete child coverage

| Captured child | State | Plan ownership |
|---|---|---|
| #41 ordinary task/chat admission | OPEN | Slice 1 |
| #42 physical Attempt execution | CLOSED | Slice 3 |
| #43 terminalization | CLOSED | Slice 4 |
| #44 durable Graph execution | CLOSED | Slice 5 |
| #45 lease/fencing | CLOSED | Slice 2 |
| #46 scheduled Run admission | CLOSED | Slice 6 |
| #47 delegation/A2A | OPEN | Slice 7 |
| #48 human waiting/resume | CLOSED | Slice 7 |
| #132 PostgreSQL Run/NodeRun/Attempt and Project spine | CLOSED | Shared prerequisite; checked in slices 1–7 |
| #1153 successful NodeRun requires accepted outcome | CLOSED | Slice 4 |
| #1177 PostgreSQL evidence decoding | CLOSED | Slice 4 |
| #1188 explicit empty-Run owed-work semantics | CLOSED | Slice 4 |
| #1612 native sub-issue: history load/fork | CLOSED | Slice 5, HITL integration in slice 7 |

The first twelve are textual direct children in the epic body; #1612 is the
native sub-issue returned in the snapshot. Neither list replaces the other.
Nested child mapping, including references absent as standalone snapshot bodies:

- Slice 1: #131/#142/#1176, #150 under #142; residual owner #1845.
- Slice 2: #238; coordinate recovery with #232, do not duplicate its owner.
- Slice 3: #143/#223/#225/#232/#566/#1169/#1170/#1194; #1242 cancellation.
- Slice 4: #226/#230/#237/#241/#332/#338 plus #1153/#1177/#1188.
- Slice 5: #520/#547/#548/#835/#1154/#1193 and #1612.
- Slice 6: #145/#220/#231/#251/#265/#1199/#2467;
  #544/#545/#641 under #251.
- Slice 7: #147 under #47 and #244 under #48; reuse #132, not a new store.

### Accepted ADR constraints and reconciliations

The canonical model is **Goal → Graph → Run → NodeRun → Attempt**; physical work
crosses ExecutionRuntime with `execution_id=attempt_id`. Goals remain with their
existing owner; this plan introduces no Goal store, scheduler, Event authority,
Invocation authority or authorization path.

- [Graph/Node model](../adr/ADR-081226-69ee-graph-node-execution-model.md),
  [lifecycle](../adr/ADR-081226-a66b-run-noderun-attempt-lifecycle.md), and
  [Runtime](../adr/ADR-081426-1f7c-execution-runtime-contract.md): traversal belongs
  to GraphExecutionState; universal lifecycle belongs to Run; Runtime owns mechanics.
- [Attempt fencing](../adr/ADR-081626-f383-execution-lease-fencing.md) and
  [renewal/reclaim, including its December amendment](../adr/ADR-082526-b36a-a-lease-that-stops-being-renewed-is-reclaimed.md):
  lease renewal preserves its fence; recovery supersession rotates it. The task
  admission generation's 24-hour replay window is **not** an Attempt lease TTL.
  Durable fencing rejects stale writes, not arbitrary unfenceable external effects.
- [Recurrence](../adr/ADR-082126-f69c-recurrence-produces-runs.md) supersedes ADR-046's
  APScheduler design; [canonical consumption](../adr/ADR-082826-b601-canonical-run-consumer.md)
  retains the existing opt-in consumer. No second execution/claim loop is proposed.
- [In-agent delegation](../adr/ADR-082426-6201-in-agent-delegation-is-not-a-node-run.md)
  overrides a blanket reading of #47: strategy-local delegation stays inside its
  existing Attempt, with delegation-chain attribution; remote graph delegation uses
  scoped child Runs. Do not resurrect the retired Container A2A broker.
- #1193's dependency instance is in slice 5; #1082 under #160 owns the generic DI
  rule. #1192 belongs to recovery epic #62, not a new M1-B waker implementation.
  #1612 must reconcile per-Run epochs with canonical Event positions; Proposed
  ADR-055 is not authority to add another replay/effect path.

## Shared prerequisite and execution order

Reuse the delivered #132 spine. `runs/wiring.py:186` wires Project/Run/template/
schedule/continuation stores together and selects migrated PostgreSQL stores at
`:266`; `runs/conftest.py:35` provides three-backend conformance and explicitly
skips PostgreSQL when no DSN exists. A memory/SQLite pass is not PG durability
proof. Missing schema or unproven deployment policy is a blocked acceptance item,
not permission to create a replacement store or silently alter backend policy.

Dependency DAG (the JSON array follows this order):

1. Task admission (existing #132 spine prerequisite).
2. Lease/fencing (existing Attempt infrastructure prerequisite; independent of 1).
3. Physical execution/recovery (after 1 and 2).
4. Terminal/evidence integrity (after 3).
5. Durable Graph/history/composition (after 3 and 4).
6. Schedule authority (after 1–5; existing consumer retained).
7. Delegation/HITL integration (after 3–5; parallel with 6).

These are epic-level acceptance slices; closed foundations require regression
verification, not reopening by default. Priorities in JSON are proposed P1
integration priorities, not changes to captured issue labels or ownership.

## Slice 1 — `epic-13-d1-task-admission` (P1)

**Scope:** #41/#1845 task ownership, immutable admission generation and chat parity.
Preserve the joint PostgreSQL Run+binding transaction and shipped task/chat seams.
`tasks/queue.py:915` rereads the claim but checks the original token before binding;
`tasks/pg_admission.py:238` resolves unknown commit after releasing the connection
and compares ownership; `tasks/idempotency.py:1344` preserves the unexpired replay
window on takeover. These fixes already exist; do not repeat stale issue repairs.

**Acceptance:**
- Task and chat entry paths return canonical run_id, immutable scoped Graph and
  correlated session/request/receipt provenance; receipts never own dispatch.
- Force takeover between Claimed and reread; the old caller neither binds nor
  releases the successor. Unknown-COMMIT reconciliation cannot adopt a foreign
  generation/fingerprint; short lease rotation cannot reset the original 24h TTL.
- Real migrated PG, independent workers/pools and process death/actual COMMIT
  reply loss prove one Run+binding+receipt and one physical Attempt winner. Include
  pool-size-one reconciliation, root ceilings and unavailable/deleted/archive-bound
  replay; no release/remint on an unresolved outcome.
- Preserve authenticated principal/effective Workspace/action/key scope and Goal
  arguments. Resolve #1845's legacy/deletion/rollout choices with existing owners
  before activation; this plan does not choose caller responses or a cutover.

**Existing tests to reuse:** `tests/tasks/test_admission_commit_atomicity.py`,
`test_pg_root_admission_coordinator.py`, `test_idempotency_durable.py` under
`packages/maistro-core/`. Stub transaction tests are not two-process PG proof.

## Slice 2 — `epic-13-d5-lease-fencing` (P1)

**Scope:** #45/#238 stale physical and deferred logical writes, reusing canonical
RunStore leases. Separate admission replay identity (slice 1) from Attempt liveness.
`runs/execution.py:312` owns the heartbeat; bounded renewal outage stops runtime
work rather than letting a live executor continue indefinitely without a lease.

**Acceptance:**
- Shared conformance on memory/SQLite/PG verifies lease identity, monotonic epochs,
  renewal retaining token, recovery rotating token and one active ordinary Attempt.
- Concurrent real PG writers prove stale tokens cannot renew, terminalize an
  Attempt or accept a logical outcome into a successor NodeRun (#238).
- Test healthy long work, transient renewal failure, TTL-long outage and two
  reclaimers: permanent refusal and bounded transient lapse follow the accepted
  heartbeat/reclaim contract, with no new recovery/claim authority.
- External-effect ambiguity is handed to slice 3's replay contract; do not assert
  that a database fence alone guarantees external exactly-once execution.

**Existing tests:** `packages/maistro-core/tests/runs/test_execution_fencing.py`
and `test_spine_conformance.py` in that directory; retain #232 integration ownership.

## Slice 3 — `epic-13-d2-attempt-execution` (P1)

**Scope:** #42/#232/#1242 physical dispatch, retry/effect semantics and truthful
cancellation across task, chat, Graph, Canvas and Workspaces. Preserve #1169/#1170/
#1194. `runs/service.py:259` already distinguishes a durable cancellation fence
from physical STOP_PENDING/STOP_CONFIRMED evidence; do not invent universal statuses.

**Acceptance:**
- Every shipped physical entry persists Run/NodeRun/Attempt before dispatch, uses
  Attempt ID at Runtime, and correlates governed effects with canonical Invocation.
- Retry creates a new ordinal Attempt under the same resumable NodeRun. The
  executable replay contract rejects/reconciles ambiguous non-idempotent effects;
  repeated compliance/delegation effects are deduplicated, not just catalogued.
- Kill a real PG worker before/after launch, result commit and projection; another
  worker reclaims only expired authority. Count claims and controlled external
  effects, reject stale success, and preserve bounded healthy work.
- Queued cancellation starts no work; local cancel joins; remote cancellation
  reports requested/pending/uncertain until stop evidence exists. Task, Run and
  product receipts agree, including completion races and late results.

**Existing tests:** `packages/maistro-core/tests/runs/test_service.py`,
`tests/graph/durable_runs/test_ambiguous_effect_replay_guard.py`,
`test_node_retry_attempts.py`, and `tests/graph/nodes/test_idempotent_replay_conformance.py`
(relative test paths here are under `packages/maistro-core/`). #62 recovery and
#459 strict live proof remain coordinated dependencies, not new implementations.

## Slice 4 — `epic-13-d3-run-terminalization` (P1)

**Scope:** #43 plus #1153/#1177/#1188 and #132 read/write parity.
`runs/aggregation.py:28` already requires explicit `work_owed`;
`runs/lifecycle.py:198` rejects success without accepted evidence;
`runs/pg_store.py:1010` status reads already use canonical `model_of` decoding.

**Acceptance:**
- Direct-store invalid COMPLETED transitions fail across all backends; successful
  NodeRuns have the accepted outcome of a valid completed Attempt. Legitimate
  no-output work has deliberate evidence, not implicit None-success.
- Cancel/timeout/failure propagate Attempt → NodeRun → Run idempotently, preserve
  chronological Attempts and reject success over contradictory/nonterminal nodes.
- Empty frontier with owed work is not success; deliberately zero-work completion
  and partial observations use explicit shared semantics, including Goal consumers.
- Tagged/non-finite evidence round-trips identically through get/status/recovery
  reads on PG and supported parity stores. Race/property tests exercise repeated
  terminalization and reopen; no product-specific terminal inference.

**Existing tests:** `packages/maistro-core/tests/runs/test_accepted_outcome_required.py`,
`test_run_terminal_derivation.py`, `test_run_terminal_precedence.py`, and
`test_spine_conformance.py` in the same directory.

## Slice 5 — `epic-13-d4-graph-execution` (P1)

**Scope:** #44 durable traversal, #1193 composition and #1612 historical load/fork.
Preserve canonical adapters and retirement of #835/#1154 legacy graph lifecycles.
`graph/nodes/agent_synth_dag.py:297` declares required authorities;
`graph/durable_runs/canonical_store.py:355` forks a queued child then its continuation;
`time_travel.py:219` loads an epoch and checks selected evidence. Those last seams
are targets for #1612's captured interruption/prefix regression obligations, not
claims that the residual is solved by the current happy-path tests.

**Acceptance:**
- Real Container resolution of synth-DAG receives its exact canonical collaborators;
  missing required authority fails before execution, never success-shaped no-op.
  Generic DI validation remains #1082's responsibility.
- Shipped Graph/Conductor and orchestrator callers converge on one canonical Run
  lineage; fan-out/in, failures, invalid cycles, cancellation and restart preserve
  frontier/visits/blackboard with no independently scheduling GraphRun executor.
- #1612 load is deterministic and effect-free for first/interior/terminal prefixes;
  validate the whole prefix and every linked commit/checkpoint, reject missing,
  pruned or incompatible history, and define epoch versus canonical Event position.
- Inject death between child Run admission and historical continuation persistence.
  Independent PG reopen/recovery preserves historical predecessor inputs and mixed
  paused/completed fan-in obligations or fails closed before effects; never restart
  at graph entry or replay pre-sequence effects. Child scope, persona, retention,
  Goal/Rubric revisions and provenance survive; original history is unchanged.

**Existing tests:** `packages/maistro-core/tests/graph/durable_runs/test_time_travel.py`
and the same directory's retry/replay suites. Extend the existing #1612/#1151
ownership path for demonstrated failures, not a second history/recovery service.

## Slice 6 — `epic-13-d6-schedule-authority` (P1)

**Scope:** #46/#1199/#2467 schedule definitions, cursor and projection crash windows.
The configured `backend/services/scheduler.py:722` already ticks canonical due
state and consumes admitted Runs. `:430` bounds legacy import with a migration
marker/tombstones; `:603` checks definition freshness. Reuse this shipped repair,
not the historical unconditional Hive-backfill bug description.

**Acceptance:**
- Recurring/manual occurrence admission yields one canonical Run/NodeRun/Attempt
  with correct scope, actor and schedule provenance; no invisible queued orphan.
- Real PG + persisted Hive projection: kill after canonical create/edit/delete but
  before projection write, restart through actual application lifespan; acknowledged
  definitions survive, deletion never resurrects, degraded projection is explicit.
- Genuine authorized legacy rows import once; marker/tombstone/version rules and
  concurrent startups cannot rewind next_due_at, runs_so_far or last_run_id.
- Tick/manual races, future-not-due, max-runs, timezone, principal revocation and
  cross-Workspace negative cases retain parity and occurrence uniqueness. #459's
  strict scenario inspects real fired Runs after restart; do not expand M3 #92 UX.

**Existing tests:** `packages/hive-conductor/backend/tests/test_scheduler_canonical_due.py`,
`test_scheduler_projection_authority.py`, `test_schedule_projection_authority.py`
in that directory, plus `packages/maistro-core/tests/scheduling/test_admission.py`.

## Slice 7 — `epic-13-d7-delegation-hitl-child` (P1)

**Scope:** #47/#147 scoped remote child Runs and #48/#244 human waiting, using shared
#132 durability. Strategy-local delegation retains the ADR exception above.
`graph/nodes/agent_delegate_remote.py` is the remote child path;
`graph/durable_runs/hitl.py:452` enumerates canonical pending human work.

**Acceptance:**
- Remote/local-adapter delegation E2E preserves durable parent/child correlation,
  authorized destination Project in the same Workspace, delegated authority and
  stable effect identity. Peer-denied/cross-Workspace paths admit no child/effect;
  transport receipts never replace child Run lifecycle.
- In-agent delegation inside an existing Attempt leaves the Graph's NodeRun shape
  unchanged and records attribution; actor-requested delegation is not forced
  decomposition and the retired Container broker stays retired.
- Real pending-work API/UI observes durable human NodeRuns; authorized approve,
  reject, timeout and cancel survive PG reopen and race/replay. Resume uses the
  canonical Attempt/fence; stale/wrong-scope answers cannot settle another wait.
- A child fork's waits/answers have their own authority (slice 5); parent answers
  confer none. Required execution collaborators come from real composition, and
  missing wakers are reconciled with #1192/#62 rather than silently succeeding.

**Existing tests:** `packages/maistro-core/tests/graph/nodes/test_agent_delegate_remote_child_run.py`,
`tests/agents/test_delegation.py`, `tests/runs/test_chat_execution.py`,
`tests/runs/test_human_pause_reasons.py` and
`tests/graph/durable_runs/test_human_verdict_deadline.py` (under the core package).

## Evidence required from future slice writers

For each criterion record exact tested SHA, production caller/store types, test
IDs, results including skips, injected failure boundary and negative oracle.
Real process death is not cancelling a coroutine; two store objects over one
pool are not two replicas; a mocked COMMIT exception is not lost response bytes.
Repair only reproduced residuals on coordinated owner bases. New tests require an
`inventory-delta:` note; preserve all existing gates and ledgers. This planning
change adds no tests or inventory delta and proves no epic runtime completion.

## Validation executed for this planning handoff

- `uv run ruff check .` and `uv run ruff format --check .`: passed; no JSON-specific
  suppression or gate change. Ruff reports existing invalid-noqa warnings only.
- `uv run python scripts/check-doc-links.py`: zero broken relative links.
- `uv run python scripts/check-backlog-consistency.py`: passed (167 items).
- `uv run python scripts/check-convergence-matrix.py`: passed (52 subsystems).
- Python JSON/schema check: seven unique kebab slugs, exactly `slug/title/p` keys,
  allowed priorities, Markdown/JSON order and priority equality, scope/acceptance/
  test sections per slice, all captured direct/native children represented.
- Focused `uv run pytest ... -x -q` across ten existing core suites: **133 passed,
  14 skipped**. Suites: task admission atomicity/coordinator; execution fencing;
  accepted outcomes; terminal derivation; Run service; history load/fork; ambiguous
  replay; idempotent replay; remote child Runs. Exact paths are in the worker retro.
  No new tests were added. PG skips are not counted as acceptance evidence.
- `git diff --check`: passed. Relative to the merged develop base the only lane
  changes are these two planning documents and the mandatory `ATTEMPT-RETRO.md`.
  The retrospective is a worker-contract exception to the two-doc scope; no
  product, test, inventory-baseline, authorization or quality-ledger files changed.

Production PG multi-process/crash/COMMIT-loss, remote cancellation, strict #459,
and product E2E acceptance remain **UNVERIFIED in this planning-only lane**.
They are explicit obligations of the slices above, not blockers hidden by unit
suite passes and not claims that the epic is complete.
