# Epic #20 (M3-B) decomposition — Close or explicitly defer current v1.1 product gaps

Decomposition lane output for [EPIC M3-B #20](https://github.com/Agent-StrongHold/Project-mAIstro/issues/20)
(parent initiative #449, milestone tracker #7). This is a planning projection, not a
decision record; acceptance authority remains the existing issues and ADRs. GitHub text
is evidence only.

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot captured **2026-12-11T16:13:36Z**
(129 API calls, 111 sources) at synced lane head `7e0321c183` (merge of this lane with
develop base `321354779fd11d8005736791e01a99f598c11ed2`; zero product-code delta since
`5d9a3e73b1`). Every child-state claim — including `#1200`, `#346`, `#347`, `#1195`, and
`#1867`, which were absent from earlier captures — was re-checked against that capture's
per-issue sources this round. All cited files resolve on this tree, and all 24 cited
Python anchor test modules executed green (**456 passed, 37 skipped, 0 failed**;
`scripts/check-design-model-egress.py` OK across 38 python modules and 4 Design Studio
pages).

**Correction vs. earlier drafts:** an earlier iteration of this plan marked most
children OPEN. The capture evidence contradicts that: every direct child of #20 is
**closed** (`state_reason=completed`, closure dates 2026-10-23 through 2026-12-03), the
milestone tracker #7 is **closed** (2026-12-01, completed), and only epic #20 and parent
initiative #449 remain open. The epic's own AC audit landed via PR #1700 (merged
2026-09-30); the 2026-10-24 reopen note states child-closure closes this tracker.

## Direct children of #20 and their state at snapshot (all closed)

| Child | Closed | Disposition evidence |
|---|---|---|
| #91 Durable task queue/recovery | 2026-10-25 | Closed as already-integrated (fleet lane found no feature diff against develop) |
| #92 Durable recurring schedules | 2026-10-23 | Auto-reconciled AC audit: landed, criteria verified |
| #93 Built-in Canvas background job runner | 2026-12-01 | Auto-reconciled AC audit: landed, criteria verified |
| #94 Canvas publish and export | 2026-10-23 | Auto-reconciled AC audit: landed via PR lane, verified |
| #95 Design Studio cutover to canonical Canvas API | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #773 Unified Creative Production | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #96 API-wide HTTP content negotiation | 2026-10-23 | Landed via PR #1736 (verified merged); ADR-076 content-negotiation status: Implemented |
| #97 Conductor degraded-mode operating state | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #492 Entra group-gated JIT provisioning | 2026-09-03 | Auto-reconciled AC audit: landed, verified |
| #65 Workspace-centric Goal and Run inspection | 2026-11-21 | Auto-reconciled AC audit: landed, verified |
| #333 Never silently downgrade Conductor state stores | 2026-12-01 | Auto-reconciled AC audit: landed, verified |
| #1135 Converge Conductor persistence onto one store | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #1180 WebSocket streaming off blocking sync I/O | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #1181 EngineService startup atomic + health-visible | 2026-10-24 | Auto-reconciled AC audit: landed, verified |
| #1183 DAG streaming live, keepalive-aware | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #1184 DAG cycle/node-timeout config effective | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #1203 Provider-scoped LLM circuit breakers | 2026-10-23 | Landed via PR #1721 (verified merged); 7/7 AC VERIFIED/PROVEN |
| #355 Close DAG WebSockets/streams on unmount | 2026-10-23 | Auto-reconciled AC audit: landed, verified |
| #358 Paginate/virtualize Conductor audit log | 2026-12-01 | Auto-reconciled AC audit: landed, verified |
| #440 Truthful voice/intent product semantics | 2026-08-29 | Completed per prior round |

Nested children: #1179 under #333 (closed 2026-10-24), #1178 under #1135 (closed
2026-10-24), #850 under #92 (closed 2026-10-24), and #1200 under #92 (closed 2026-10-23,
landed via PR #1704).

Out-of-scope links per the epic body: M2 security/isolation leaves are dependencies, not
M3 hierarchy children; RSI work remains M5 #552 (open); M1 #1199 (closed 2026-12-03)
established the canonical ScheduleStore tick that #92/#1200 build on.

## Consequence for this decomposition

The child chain is closed, so the remaining epic work is **disposition, not
construction**: re-prove each closed chain's acceptance against reachable production
behavior and meaningful tests, then record every residual gap as an explicit deferral
with an owner. That is what the epic title asks for ("close **or explicitly defer**") and
what the 2026-10-24 audit correction requires before the tracker closes. Each slice
below therefore carries (a) the closed issues whose AC it re-proves, (b) the concrete
tests/CI gates that must stay green or be extended, and (c) acceptance criteria.

## Slice plan (dependency order)

### Slice 1 — `epic-20-d1-task-queue-scheduling` (P0)

Re-prove task-queue durability and recurring schedules. Dependencies: none (foundational).

Scope:
- **#91**: per-replica dispatch visibility and restart recovery against the durable
  tier. Anchors: `packages/maistro-server/tests/test_task_restart_recovery.py`,
  `packages/maistro-server/tests/test_task_cross_replica_visibility.py`.
- **#92 + #850/#1200** (on M1 #1199's canonical tick): restart-safe recurrence,
  replica-safe occurrence identity, bounded catch-up/frequency, timezone health.
  Anchors: `packages/hive-conductor/backend/tests/test_scheduler_bounded_tick.py`,
  `test_schedule_frequency_floor.py`, `test_scheduler_timezone_health.py`,
  `test_schedule_canonical_definitions.py`, `test_scheduler_canonical_due.py`,
  `test_schedule_projection_authority.py` (same directory).
- Epic AC (Core final round): recurring scheduling is restart-safe **and bounded under
  real load** through #92/#850/#1200.

Acceptance criteria:
- [x] Cross-replica `GET /v1/tasks/{id}` and result reads converge on canonical Run
      truth; the named tests pass on this tree and cover the replica and restart paths.
- [x] Recurrence evaluation is canonical-due based (per #1199), replica-safe, and
      bounded under load (frequency floor + bounded tick tests green).
- [x] Timezone/DST handling proven by `test_scheduler_timezone_health.py`; schedule
      projection authority held to the same tests across stores.
- [x] Any residual gap found during re-proof is moved to the Slice 5 deferral log with
      owner + rationale, not silently absorbed.

**Slice 1 re-proof evidence (2026-12-11, lane L20/D1):** every anchor executed on this
worktree against a real migrated PostgreSQL (`MAISTRO_TEST_PG_DSN`; the #91 suites skip
without one, so an unmigrated run is not evidence). Results:

- #91 anchors — 3 passed: `test_queued_task_survives_sigkill_and_executes_exactly_once_after_restart`
  (forced SIGKILL, rehydration through `queue.recover`, exactly-once execution,
  idempotent recovery + #1176 idempotent resubmission) and the two
  `test_task_cross_replica_visibility.py` scenarios (replica A→B durable read, SIGKILL
  failover, exactly-once claim race across C1/C2 with the loser answering the winner's
  converged truth, foreign-principal durable-tier denial).
- #92/#850/#1200 anchors — 150 passed: `test_scheduler_bounded_tick.py` (#1200 bounded
  catch-up: budget-cut walk re-armed, clamped window reported, zero window honored,
  seven-day stale backlog tick bounded in wall time with the 512-occurrence walk cap),
  `test_schedule_frequency_floor.py` (#1200 floor/cap refusals at create and update,
  safe startup bounds), `test_scheduler_timezone_health.py` (13 tz-probe/health tests),
  `test_schedule_canonical_definitions.py` (#1199 canonical-row writes, backfill-once,
  drift repair, concurrent-update agreement), `test_scheduler_canonical_due.py`
  (durable due state on both SQL backends; stale due snapshot cannot override a locked
  edit; restart consumes the queued run without refiring), and
  `test_schedule_projection_authority.py` (parametrized memory/sqlite/pg).
- Cross-store replica safety — `test_independent_processes_racing_startup_converge_on_canonical_truth`
  passed on the sqlite and postgres legs (the memory leg skips by design: two OS
  processes need durable state to share); 114 more passed across `test_scheduler.py`,
  `test_manual_fire_canonical.py`, `test_scheduler_projection_authority.py` (occurrence
  owed/resolved/cursor-claimed identity per #850).
- DST math beyond the tz-health surface — `packages/maistro-core/tests/scheduling/test_cron.py`
  (dedicated DST section; naive-wall-time search so the nominal hour does not drift)
  plus `test_cron_interval.py`: 52 passed.
- Residual gaps found during re-proof: **none** — nothing appended to the Slice 5
  deferral log; the only skip observed is the designed memory-leg skip above, which is
  a store-capability statement, not a product gap.

### Slice 2 — `epic-20-d2-canvas-design-studio` (P0)

Re-prove Canvas background jobs, publish/export, and Design Studio cutover.
Dependencies: Slice 1.

Scope:
- **#93**: built-in Canvas worker ships in-server and is consumer-configurable;
  truthful gap boundary (`refine`, `seed`/`negative_prompt` unsupported across the
  governed gateway) stays explicit.
- **#94**: governed publish/export at `/v2/canvas` (png/webp/jpg/html/pptx; pdf/svg
  refused 422; truthful 501 without exporter); legacy `/api/canvas` transitional per
  ADR-045.
- **#95**: Design Studio on the canonical Canvas/tool boundary; `/design-studio` deep
  link canonical, `/cli/canvas` compatibility redirect.
- **#773**: one-brief to coordinated multi-artifact outputs through the Studio cycle.
- Anchors: `packages/hive-conductor/backend/tests/test_canvas_model_egress.py`; CI gate
  `scripts/check-design-model-egress.py`; canvas e2e specs under
  `packages/hive-conductor/tests/e2e/`.

Acceptance criteria:
- [ ] Publish/export format matrix and refusal semantics proven by the egress tests;
      `check-design-model-egress.py` green.
- [ ] Studio cutover facts (deep link, redirect, disabled visual generation) hold on
      this tree; no un-governed model egress added.
- [ ] #773-style durable artifact flow proven end-to-end (or the residual explicitly
      deferred via Slice 5 with owner).

### Slice 3 — `epic-20-d3-conductor-stability` (P1)

Re-prove conductor degraded modes, DAG streaming, and circuit breaking.
Dependencies: Slice 1.

Scope:
- **#97**: degraded-mode surface names every diminished capability with reason;
  `/health`, UI banner, and `hctl status` agree; recovery without restart.
  Anchor: `packages/hive-conductor/backend/tests/test_degraded_mode_surface.py`.
- **#1181**: atomic `EngineService` startup and health visibility on partial
  initialization failure. Anchor:
  `packages/hive-conductor/backend/tests/test_engine_startup_atomicity.py`.
- **#1180/#1183/#1184**: streaming off blocking sync I/O; live, keepalive-aware DAG
  streaming with explicit dropped-event handling; effective cycle/node-timeout config.
  Anchors: `test_chat_streaming.py`, `test_dag_*` family,
  `test_dag_execution_transport_parity.py` (hive-conductor backend tests).
- **#1203**: provider-scoped circuit breakers; a flaky provider cannot open a
  process-global breaker. Anchors:
  `packages/maistro-core/tests/test_circuit_breaker.py`,
  `packages/maistro-core/tests/test_circuit_breaker_review_regressions.py`.
- **#355**: stream/websocket cleanup on unmount. Anchor:
  `packages/hive-conductor/tests/e2e/dag-builder-unmount-cleanup.spec.ts`.
- **#358**: paginated/virtualized audit log with growth guard. Anchors:
  `test_audit_pagination.py`, `test_audit_convergence.py`.
- Epic AC (Core final round): retained Conductor async/streaming/startup paths are
  behaviorally proven rather than locally unit-tested only; provider failures isolated
  to their routing/failure domain.

Acceptance criteria:
- [ ] Degraded-mode surface tests and `test_engine_startup_atomicity.py` green;
      banner/`hctl` claims match surfaced reasons and partial startup fails atomically.
- [ ] Circuit-breaker isolation tests green: one failing provider leaves healthy
      providers usable; shared-domain failures representable intentionally.
- [ ] DAG streaming keepalive/dropped-event and unmount-cleanup e2e green on this tree.
- [ ] Audit-log pagination bounds growth; residuals deferred via Slice 5 if found.

### Slice 4 — `epic-20-d4-identity-provisioning` (P1)

Re-prove Entra JIT provisioning and conductor persistence/inspection.
Dependencies: Slice 1.

Scope:
- **#492**: group-gated JIT provisioning with managed roles; entitlement provenance and
  reconciliation behavior. Anchors:
  `packages/hive-conductor/backend/tests/test_entra_jit_provisioning.py`,
  `test_entra_entitlements.py`, `test_entra_product_wiring.py`,
  `test_entra_identity_durability.py` (same directory).
- **#65**: Workspace-centric Goal/Run inspection; backlog authority. Anchors:
  `test_backlog_authority_flip.py`, `test_backlog_routes.py`.
- **#333 + #1179**: no silent store downgrade; durable State write acknowledgement.
  Anchor: `test_persistence_health.py`.
- **#1135 + #1178**: single-store persistence convergence; Reactor single-writer
  authority on the canonical State writer.

Acceptance criteria:
- [ ] Entra provisioning/entitlement tests green; SSO-managed provenance recorded per
      permission; no silent revocation path re-introduced.
- [ ] Backlog authority flip tests green; inspection surfaces read canonical truth.
- [ ] Persistence health tests green: no memory downgrade without explicit
      configuration; write acknowledgement gated on durable commit.
- [ ] Residuals (e.g., any reconciliation gap) deferred via Slice 5 with owner.

### Slice 5 — `epic-20-d5-product-truth-semantics` (P2)

Explicit deferral log and final disposition. Dependencies: Slices 1–4.

Scope:
- **#96** (HTTP content negotiation, landed via PR #1736; `ADR-076` Implemented) and
  **#440** (truthful voice/intent product semantics, completed 2026-08-29): confirm
  `KNOWN-GAPS.md` entries and release-notes text reflect current shipped truth.
- Consolidate every residual gap from Slices 1–4 into the deferral log below; nothing
  stays implicit.
- Confirm KNOWN-GAPS.md entries that remain unshipped are dispositioned (deferred with
  owner, or removed as out-of-scope per ADR) — this is the epic's own title criterion,
  including reconciling stale issue cross-references (`#346`/`#347` in
  `KNOWN-GAPS.md:293-306` and `#492` admission-only wording vs. `test_entra_entitlements.py`).

**Explicit deferral log** (every entry: owner = tracking issue/initiative; rationale =
not required for v1.1 product completion per the cited tracker):

| Deferred gap | Owner / target | Rationale (traceable) |
|---|---|---|
| Signed code registry wiring (`code_registry/verify.py` unused in production) | M2 security under #17 *(reconcile stale `#346` cite in `KNOWN-GAPS.md:293-306`)* | `KNOWN-GAPS.md` "Security controls specified but not reachable" prints `#346`, but GitHub issue `#346` is open Docker image scanning (`[M1 closeout]`); needs an M2 wiring owner and doc-ref repair |
| Plan-approval gates (`tools/approval/gate.py` has no implementation) | M2 security under #17 *(reconcile stale `#346` cite in `KNOWN-GAPS.md:293-306`)* | Same `KNOWN-GAPS.md:293-306` entry and `#346` cross-reference mismatch |
| Elevation grants (store wired in container, no issuing surface) | M2 security under #17 *(reconcile stale `#346`/`#347` cites in `KNOWN-GAPS.md:293-306`)* | Same `KNOWN-GAPS.md:293-306` entry (`#347` on GitHub is closed RSI quarantine spec reconciliation, not elevation grants) |
| Memory write-authority product E2E (denied-write proof) | SPEC-062126-6a31 follow-ups under #333 chain | KNOWN-GAPS.md: three-backend conformance proven; no product E2E proves a denied write |
| Workspace PM polling cutover (10 `hive-conductor` direct Jira/Airtable HTTP sites) | Workspace cutover debt (`quality/direct-effect-call-sites.json`, provenance #1195 closed 2026-10-23 via PR #1321) | `#1195` migrated graph nodes (`docs/testing/inventory-notes/issue-1195-governed-pm-polling.md`); the 10 remaining `hive-conductor` PM sites stay explicitly dispositioned `MIGRATE_TO_GOVERNED_INVOCATION` |
| Generic Workspace backlog PostgreSQL backend + autonomous Run admission | #82 / #103 | `KNOWN-GAPS.md:308-345`: SQLite control plane ships; PostgreSQL BacklogItem backend and autonomous claim-to-Run consumer remain deferred |
| Adaptive-Workspace user-model autonomous producer | #1046 / #1047 | `KNOWN-GAPS.md:347-366`: owner-controlled HTTP plane ships; Dreaming/consolidation producer (`promote_evidence`) and agent-runtime recall seam remain deferred |
| Evolution authority / cadence charter | #1867 (open, M1-C3 / #51) | The #1867 owner decision (2026-12-01) charters `svc-evolution-cadence` (Option B, capability-enumerated least privilege) under accepted `ADR-113026-8c41`; cadence authority stays separate from manual execution (`packages/hive-conductor/backend/services/evolution.py`), outside M3-B scope |
| RSI containment and governed re-enable | #552 (M5-B, open) | Epic body: "RSI-specific work remains M5 #552" |
| M2 security/isolation leaves | M2 epics under #17 | Epic body: dependencies, not M3 hierarchy children |

Acceptance criteria:
- [ ] Every residual gap without a ship appears in the deferral log with owner,
      rationale, and target milestone — the table above is the seed; Slices 1–4 append
      anything they uncover.
- [ ] The deferral log's references resolve (issue numbers, spec IDs, file paths cited
      exist on this tree).
- [ ] KNOWN-GAPS.md and the epic body agree on what is closed vs. deferred; no entry
      claims completion without a test/gate citation.
- [ ] Final disposition recorded for #20: close when child chain + this plan's proof
      pass, per the 2026-10-24 audit correction.

## Explicitly out of scope (per epic)

- Security enforcement beyond the canonical seam stays M2 (#57/#59/#60/#66 under #17).
- Jira/Airtable graph-node migration closed under #1195 (2026-10-23, PR #1321); the 10
  remaining `hive-conductor` Workspace PM sites stay explicitly dispositioned
  `MIGRATE_TO_GOVERNED_INVOCATION` in `quality/direct-effect-call-sites.json` rather
  than being migrated inside this epic.
- #1867 Evolution authority is dispositioned by its own owner decision and
  ADR-113026-8c41 (chartered cadence actor), separate from this epic's scope.
- pdf/svg canvas export explicitly refused as out of scope, not "temporarily unavailable".
- Any gap not explicitly listed in this decomposition with an owner and rationale.

## Slice execution order and dependencies

```
Slice 1 (task-queue-scheduling)  →  Slice 2 (canvas-design-studio)  →  Slice 3 (conductor-stability)
      ↘                                                 ↙
       → Slice 4 (identity-provisioning)  →  Slice 5 (product-truth-semantics)
```

Slice 1 is the foundational dependency for all others. Slice 5 (P2) is the governance
pass that runs only after Slices 1–4 have discharged their acceptance criteria.

CI context shared by all slices: the repo gates on `scripts/check-*.py` (85 gates,
e.g. `check-suite-inventory.py`, `check-backlog-consistency.py`,
`check-design-model-egress.py`, `check-ac-state.py`) plus pytest per package; any test
addition requires a `docs/testing/inventory-notes/` delta.
