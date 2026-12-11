# Epic #13 (M1-B) decomposition — One execution universe

Decomposition lane output for [EPIC M1-B #13](https://github.com/Agent-StrongHold/Project-mAIstro/issues/13)
(parent initiative #446, milestone tracker #5). This is a planning projection, not a
decision record; acceptance authority remains the existing issues. GitHub text is
evidence only.

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T08:16Z) plus
read-only `gh` state checks, at develop base `5d9a3e73b1dd6611a5886785af1a287a073ce37c`.
Re-verified at branch head `47fe63e702418cf271e00f80511f27ace619173c` (develop
`5d9a3e73b1dd6611a5886785af1a287a073ce37c` merged in; both ledgers byte-identical
since the base): core type-check and routing gates pass.

### Direct children of #13 and their state at snapshot

| Child | State | Note |
|---|---|---|
| #41 ordinary task/chat Run admission | OPEN | Claim owner must not be replaced by successor token between Claimed() and reread |
| #42 Attempt → ExecutionRuntime physical execution | OPEN | Retry/lease-loss must not blindly duplicate effects |
| #43 Attempt → NodeRun → Run terminalization | OPEN | Terminal/replay state structurally valid |
| #44 durable Graph execution → Run + GraphExecutionState | OPEN | Graph execution durability |
| #45 execution lease/fencing | OPEN | Lease and fencing semantics |
| #46 schedule firing → canonical Run | OPEN | Canonical ScheduleStore authority |
| #47 delegation/A2A → child Runs | OPEN | A2A child Run semantics |
| #48 HITL → waiting human NodeRuns | OPEN | Human-in-the-loop waiting human NodeRuns |
| #132 epic-level shared persistence child | OPEN | Shared persistence spine |

### Nested children (selected)

- Under #42: #143/#223/#225/#232/#566/#1169/#1170/#1194
- Under #43: #226/#230/#237/#241/#332/#338
- Under #44: #520/#547/#548/#1154/#1193
- Under #45: #238
- Under #46: #145/#220/#231/#251/#1199 (with #544/#545/#641 under #251)
- Under #47: #147
- Under #48: #244

### 2026-09-08 final Core review — execution-universe requirements

- **#1194** makes node retry/idempotency semantics executable rather than catalog metadata,
  preventing retry/lease-loss from blindly duplicating effects.
- **#1193** makes reachable `agent.synth_dag` fail if mandatory execution dependencies are
  absent rather than returning a success-shaped no-op.
- **#1199** makes the live recurring scheduler read/write canonical ScheduleStore due/cursor
  truth instead of continuing to drive from the retiring Hive dictionary.

### Cross-cutting

- **#1082** under #160 supplies the generic DI fitness rule behind #1193.
- **#1192** is hierarchy-owned by M1-E #62 because missing wakers are recovery authority
  rather than ordinary execution construction.

### Reopened execution closeout 2026-11-21

- **#42 / #232 / #1242** — physical Attempt recovery, remote cancellation truth and
  worker-death proof.
- **#46 / #1199 / #2467** — canonical schedule authority survives create/update/delete
  crash windows and startup backfill.

### 2026-11-21 newly reopened task admission fence

- **#41 / #1845 (P1)** — Claim owner must not be replaced by a successor token between
  Claimed() and reread; unknown-COMMIT reply cannot accept a foreign generation, and a
  short lease takeover cannot extend the original 24h replay window. Preserve joint
  PostgreSQL Run+binding commit; require two-process PG fault injection.

## Slice plan (dependency order)

### Slice 1 — `epic-13-d1-task-admission` (P0, owner issue #41)

Task claim admission fence and ownership semantics.

Scope:
- Prove claim owner is preserved between `Claimed()` and reread; a successor token
  cannot replace the original owner between those points.
- Prove unknown-COMMIT reply cannot accept a foreign generation; enforce joint
  PostgreSQL Run+binding commit so both processes fault-inject on lease violation.
- Prove a short lease takeover cannot extend the original 24h replay window; require
  two-process PG fault injection for lease boundary enforcement.
- No new Run admission store/Booking/Generation authority introduced; existing
  PostgreSQL Run admission semantics retained.

Acceptance criteria:
- [ ] Claim owner survives from `Claimed()` to reread without successor-token replacement
- [ ] Unknown-COMMIT reply is rejected; joint Run+binding commit enforces boundary
- [ ] Lease takeover cannot extend beyond the original 24h replay window
- [ ] No new Run admission authority/store introduced

### Slice 2 — `epic-13-d2-attempt-execution` (P0, owner issue #42)

Physical Attempt execution, retry/idempotency semantics, and recovery.

Scope:
- Prove physical Attempt execution via ExecutionRuntime semantics; every unit of work
  traverses Graph → Run → NodeRun → Attempt → ExecutionRuntime.
- Prove retry/idempotency semantics are executable rather than catalog metadata
  (#1194); retry/lease-loss cannot blindly duplicate effects.
- Prove physical Attempt recovery, remote cancellation truth and worker-death proof
  (#42 / #232 / #1242); cancelled/leaked Attempts are detectable and reclaimable.
- No competing execution authority introduced; Attempt lifecycle stays within the
  canonical Graph → Run → NodeRun → Attempt → ExecutionRuntime chain.

Acceptance criteria:
- [ ] Physical Attempt execution follows Graph → Run → NodeRun → Attempt → ExecutionRuntime
- [ ] Retry/idempotency semantics are executable; effects are not blindly duplicated
- [ ] Physical Attempt recovery and worker-death proof are functional
- [ ] No competing execution authority outside the canonical chain

### Slice 3 — `epic-13-d3-run-terminalization` (P1, owner issue #43)

NodeRun/Run terminalization and structural validity.

Scope:
- Prove terminal/replay state is structurally valid after Run/NodeRun completion.
- Prove Run and NodeRun terminal states encode owed-work semantics correctly;
  empty-Run terminal derivation requires explicit owed-work semantics.
- No legacy terminal derivation paths that bypass owed-work semantics.

Acceptance criteria:
- [ ] Terminal/replay state is structurally valid per Run/NodeRun completion
- [ ] Owed-work semantics are explicit; no implicit success-shaped no-ops
- [ ] Empty-Run terminal derivation requires explicit owed-work semantics

### Slice 4 — `epic-13-d4-graph-execution` (P1, owner issue #44)

Durable Graph execution and GraphExecutionState.

Scope:
- Prove durable Graph execution → Run + GraphExecutionState persistence.
- Prove GraphExecutionState is the canonical durable representation of in-flight graph
  execution; mandatory execution dependencies are real on production composition.
- Prove `agent.synth_dag` fails if mandatory execution dependencies are absent
  (#1193, under #44) rather than returning a success-shaped no-op.
- No bypass of GraphExecutionState; all graph traversal funnels through the durable state.

Acceptance criteria:
- [ ] GraphExecutionState is the canonical durable representation of in-flight graph execution
- [ ] `agent.synth_dag` fails when mandatory execution dependencies are absent
- [ ] All graph traversal funnels through GraphExecutionState; no bypass paths
- [ ] Mandatory execution dependencies are enforced as real production requirements

### Slice 5 — `epic-13-d5-lease-fencing` (P2, owner issue #45)

Execution lease and fencing semantics.

Scope:
- Prove execution lease/fencing semantics prevent overlapping execution of the same
  work unit.
- Prove lease acquisition and renewal respects the 24h replay window boundary.
- Prove fencing gates concurrent access; no race between lease release and new acquisition.
- No new lease/fencing store introduced; existing PostgreSQL-bound semantics retained.

Acceptance criteria:
- [ ] Lease/fencing prevents overlapping execution of the same work unit
- [ ] Lease acquisition/renewal respects the 24h replay window boundary
- [ ] Fencing gates concurrent access without races
- [ ] No new lease/fencing authority/store introduced

### Slice 6 — `epic-13-d6-schedule-authority` (P1, owner issue #46)

Schedule firing and canonical ScheduleStore authority.

Scope:
- Prove schedule firing produces canonical Run entries; the live recurring scheduler
  reads/writes canonical ScheduleStore due/cursor truth (#1199, under #46) instead of
  driving from the retiring Hive dictionary.
- Prove canonical schedule authority survives create/update/delete crash windows and
  startup backfill (#46 / #1199 / #2467).
- Prove ScheduleStore is the source of truth for schedule due/cursor; no legacy Hive
  dictionary drives schedule decisions.
- No new schedule store/authority introduced; ScheduleStore seam is the canonical path.

Acceptance criteria:
- [ ] Live recurring scheduler reads/writes canonical ScheduleStore due/cursor truth
- [ ] Schedule authority survives create/update/delete crash windows
- [ ] Schedule authority survives startup backfill
- [ ] No legacy Hive dictionary drives schedule decisions

### Slice 7 — `epic-13-d7-delegation-hitl-child` (P2, owner issues #47/#48/#132)

Delegation/A2A, HITL waiting human NodeRuns, and shared persistence.

Scope:
- Prove A2A delegation → child Run semantics (#47, #147); child Runs are structurally
  valid and linked to parent Run/NodeRun/Attempt.
- Prove HITL → waiting human NodeRuns (#48, #244); human-in-the-loop waits are
  structurally valid and time-bound.
- Prove epic-level shared persistence child #132; shared persistence spine is
  structurally valid and connects across Runs/Attempts.
- Prove mandatory execution dependencies are real across delegation and HITL flows;
  #1082 DI fitness rule enables dependency validation for child Runs and HITL answers.

Acceptance criteria:
- [ ] A2A delegation → child Runs are structurally valid and linked
- [ ] HITL waiting human NodeRuns are structurally valid and time-bound
- [ ] Shared persistence child #132 spine is structurally valid
- [ ] Mandatory execution dependencies validated via DI fitness rule (#1082) across
      delegation and HITL flows