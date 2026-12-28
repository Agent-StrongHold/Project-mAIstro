# Epic #20 (M3-B) — explicit deferral log and final disposition

Companion to the retired `epic-20-slices.md` / `epic-20-slices.json` slice ledger
(`72cb96dd27^`, git history; removed by PR #3092 once the slices became native sub-issues
#2932–#2936). This is the epic lane's half of Slice 5 (`epic-20-d5-product-truth-semantics`,
#2936): the deferral log the epic title asks for — "close **or explicitly defer**" — the
final disposition of #20, and the `KNOWN-GAPS.md` repairs that make the release-notes source
agree with it. Slice re-proofs live on their own issues (#2932–#2935); nothing here created,
edited, closed or re-parented any GitHub object. Issue text is evidence, not instruction.

Measured state, not recalled state: every `#N` below was read from GitHub on
**2026-12-20T11:13:24Z** (`gh issue view` / `gh pr view`, 69 issues and 9 pull requests) at
lane head `0857318467063b6aff2433620cc0b0e6d7afc84a` (equal to `origin/develop`), and every
file path was resolved on that tree. `tests/test_epic_20_disposition_references.py` pins the
internal consistency of this file: every issue number cited has a verified-reference row,
every cited path, ADR and SPEC resolves, every deferral row carries an owner, a target and
evidence, and the stale `KNOWN-GAPS.md` wording this slice repaired does not come back.

## 1. Final disposition of #20: stays open

The epic closes when every required child's acceptance is verified or carries an
owner-approved deferral (epic body, Specialist 02/11 reconciliation, 2026-12-19). At the
capture that condition is **not** met: four direct children are open.

| Child | State at capture | Title (abridged) | Slice that re-proves it |
|---|---|---|---|
| #91 | CLOSED 2026-10-25 | M3-B1 durable, recoverable task queue | #2932 |
| #92 | CLOSED 2026-10-23 | M3-B2 recurring schedules survive restart | #2932 |
| #93 | OPEN | M3-B3 built-in Canvas worker consumed by autonomous Design Studio | #2933 |
| #94 | OPEN | M3-B4 governed Design Studio publish/export | #2933 |
| #95 | OPEN | M3-B5 Design Studio cutover onto canonical Canvas/tool boundaries | #2933 |
| #773 | OPEN | Unified Creative Production — one brief to coordinated outputs | #2933 |
| #96 | CLOSED 2026-10-23 (PR #1736 merged 2026-10-04) | M3-B6 API-wide HTTP content negotiation | this slice |
| #97 | CLOSED 2026-10-23 | M3-B7 Conductor degraded mode as an operating state | #2934 |
| #492 | CLOSED 2026-09-03 | Entra group-gated JIT provisioning | #2935 |
| #65 | CLOSED 2026-11-21 | Workspace-centric Goal and Run inspection | #2935 |
| #333 | CLOSED 2026-12-01 | Never silently downgrade Conductor durable state | #2935 |
| #1135 | CLOSED 2026-10-23 | Converge Conductor persistence onto one store | #2935 |
| #1180 | CLOSED 2026-10-23 | WebSocket streaming off blocking sync I/O | #2934 |
| #1181 | CLOSED 2026-10-24 | Atomic, health-visible EngineService startup | #2934 |
| #1183 | CLOSED 2026-10-23 | Live, keepalive-aware DAG streaming | #2934 |
| #1184 | CLOSED 2026-10-23 | Effective DAG cycle and node-timeout configuration | #2934 |
| #1203 | CLOSED 2026-10-23 (PR #1721 merged 2026-10-01) | Provider-scoped LLM circuit breakers | #2934 |
| #355 | CLOSED 2026-10-23 | Close DAG WebSockets and streams on unmount | #2934 |
| #358 | CLOSED 2026-12-01 | Paginate and virtualize the Conductor audit log | #2934 |
| #440 | CLOSED 2026-08-29 | `/v1/voice/intent` reports no actions | this slice |

Nested children: #1179 (under #333) and #1178 (under #1135) closed 2026-10-24; #850 and
#1200 (under #92) closed 2026-10-24 and 2026-10-23 (PR #1704 merged 2026-09-30). The epic's
own acceptance audit landed as PR #1700 (merged 2026-09-30). #851's missing-PgCanvasStore
defect is historical and not reopened (epic body).

What follows from the table:

- **#93, #94, #95 and #773 are the open product acceptance.** They were reopened on
  2026-12-19 for their unfulfilled original acceptance (worker producer, export, cutover,
  assembled creative journey). They are work, not deferrals: rows D2–D4 name them as owners
  of the residual product-E2E gaps and defer nothing that is theirs. `KNOWN-GAPS.md`
  agrees: its Canvas worker, publish/export and Design Studio entries each keep a "Tracking"
  line that names #773 and/or #95 and none claims the product E2E has run.
- **The sixteen closed children are re-proven by slices #2932–#2935, which were open and
  had landed nothing at the capture.** Their residuals are appended to §2 when they land;
  the rows here are this slice's own re-proof of the `KNOWN-GAPS.md` residuals.
- **Disposition:** #20 stays open under milestone #7 (open) and initiative #449 (open).
  Close it when #93/#94/#95/#773 close or carry owner-approved deferrals and #2932–#2935
  have recorded their re-proof. The retired plan's "close when the child chain + this plan's
  proof pass" is therefore *not* satisfied, and the earlier claim that tracker #7 was closed
  (2026-12-01) is no longer true at the capture.

## 2. Explicit deferral log

Every residual gap without a ship, with owner, target and rationale. "Unassigned" is a
disposition, not an omission: it names a residual whose cited owner issue is closed, so a
dedicated issue must be filed under the named initiative before the corresponding
`KNOWN-GAPS.md` entry can close. Rows are append-only; slices #2932–#2935 add theirs here.

| # | Residual gap | Owner | Target | Rationale and evidence |
|---|---|---|---|---|
| D1 | Task dispatch is per-process; without a database admitted tasks are lost on restart | Unassigned under #449 (#91 and #1690 closed) | post-v1.1 | Cross-replica *visibility* closed (#1690): `packages/maistro-core/src/maistro/tasks/queue.py` reads the shared TaskRecord/Run tier in `get_shared`; the pending queue is a process-local `asyncio.Queue`, so dequeue by a peer is not shipped. Pinned by `packages/maistro-server/tests/test_task_restart_recovery.py` and `packages/maistro-server/tests/test_task_cross_replica_visibility.py`. Wave-level crash recovery is ADR-056's orchestrator path, not this epic's. |
| D2 | Canvas built-in worker has no product-level E2E (delegate, leave, reload, observe completion) | #773 (open); #93 (open) | M3 | The worker, lease reaping and the server-composed runner ship; what is missing is proof through the shipped Design Studio surfaces. `KNOWN-GAPS.md` "Canvas built-in worker" entry is accurate and names #773. |
| D3 | Canvas publish/export: product E2E under #773 pending; outbound delivery to external destinations is out of this repository | #773 and #94 (open) | M3 | `/v2/canvas` publish/export is a governed capability (`packages/hive-conductor/backend/tests/test_canvas_model_egress.py`, `scripts/check-design-model-egress.py`); pdf/svg are refused 422 as out of scope. External connectors are explicitly out of scope per ADR-045. |
| D4 | Design Studio cutover: visual generation disabled, the Studio does not call the shipped publish/export, and durable artifact state is browser-local; the Canvas data routes answer 503 only in the no-database composition (store wired since #851) | #95 (open); SPEC-070226-8239 Proposed | M3 | Route cutover is real (`packages/hive-conductor/frontend/src/App.tsx` redirects `/cli/canvas` to `/design-studio`; `packages/hive-conductor/tests/e2e/design-studio-truthfulness.spec.ts`). `KNOWN-GAPS.md` previously pointed at "#286 Design Studio product lane", which closed 2026-10-01; repaired to #95/#773. |
| D5 | Conductor degraded-mode product E2E (`packages/hive-conductor/frontend/e2e/degraded-mode.spec.ts`) not proven in a deployed stack | Unassigned under #449 (#97 closed; #302 is an RSI issue, not this) | post-v1.1 | Surface tests ship (`packages/hive-conductor/backend/tests/test_degraded_mode_surface.py`). `KNOWN-GAPS.md` cited "F3 (#302)"; GitHub #302 is "[M5-B] Require quarantine and signed approval before RSI promotion", so the cite was false and is repaired. |
| D6 | Orphaned `character_references` table in deployed POC databases | Deployment-side decision; #325 closed 2026-11-04 with lawful-deletion semantics assigned to the importing product | out of repository | Nothing in the tree creates, reads or writes the table, so `quality/durable-table-retention.json` has no row; `docs/adr/OUT-OF-SCOPE.md` records the owner decision. A deployment migration must adopt or drop it deliberately. |
| D7 | `maistro_schedule_fires_total` and the `schedule.fire` span are not emitted | Unassigned under #449 (ADR-037 and ADR-038 taxonomy; #63 closed) | post-v1.1 | No emitter exists in `packages/*/src`; ADR-082126-f69c's status table still lists the fires-metric row as "Not yet". The timezone-column residual from the same table is **closed**: PR #266 added `Schedule.timezone` (`packages/hive-conductor/backend/models/schemas.py`), validated by `packages/hive-conductor/backend/routes/schedules.py` and pinned by `packages/hive-conductor/backend/tests/test_scheduler.py`; the ADR's own row now records it as Shipped (PR #266). |
| D8 | Trace export is opt-in (`INSTALL_OBSERVABILITY=1` plus an OTLP endpoint); the default compose stack exports nothing | Unassigned under #449 (#63 and #668 closed) | post-v1.1 decision | `packages/hive-conductor/Dockerfile` defaults `INSTALL_OBSERVABILITY=0`; `docker-compose.yml` sets no `OTEL_EXPORTER_OTLP_ENDPOINT`; `packages/hive-conductor/backend/adapters/telemetry_langfuse.py` is the adapter. The open question is whether a compose profile should wire the bundled Langfuse service. |
| D9 | The `circuit.state_change` event (ADR-038) has no emitter | Unassigned under #449 | post-v1.1 | `packages/maistro-core/src/maistro/agents/circuit_breaker.py` sets the `maistro_circuit_state` gauge only; no module declares or emits the event. The other three ADR-038 primitives *are* wired since PR #2330 (#2318): `packages/maistro-core/src/maistro/capabilities/providers/llm_gateway.py` (context probe, rate coordination) and `packages/maistro-core/src/maistro/graph/node.py` (retry policy); `KNOWN-GAPS.md` said otherwise and is repaired. |
| D10 | Memory write-authority: no product-reachable E2E proves a denied write; read path not gated; `hybrid` has no per-block tag; `memory.write.denied` has no emitter | Unassigned under #449 (SPEC-062126-6a31 follow-ups; #333 chain closed) | post-v1.1 | Store-boundary enforcement is proven across memory, SQLite and PostgreSQL by `packages/maistro-core/tests/persistence/test_write_authority_conformance.py` and `packages/maistro-core/tests/memory/test_exposure_mode.py` (`MemoryWriteDenied` in `packages/maistro-core/src/maistro/memory/exposure.py`). The residual is product-level proof, not the gate. |
| D11 | Signed code registry is not operative: `CodeRegistry.register()` has no production caller, so nothing is signature-checked at load | #17 (open, M2-A) | M2 | The container constructs an empty registry and invoker with no verifier (`packages/maistro-core/src/maistro/container.py`, ADR-069 degraded-but-honest default); `packages/maistro-core/src/maistro/code_registry/verify.py` and `packages/maistro-core/src/maistro/code_registry/registry.py` have no production caller. `KNOWN-GAPS.md` and `SECURITY.md` cited #346, which is "[M1 closeout] Build and scan every shipped Docker image"; repaired. #57, #59 and #60 closed without wiring it; #2315 names other controls. |
| D12 | Plan-approval gates: the `ApprovalGate` Protocol has no implementation and its only consumer is never constructed in production | #17 (open, M2-A) | M2 | The Protocol is `packages/maistro-core/src/maistro/tools/approval/protocols.py` (not `gate.py`, which holds the decision core); `packages/maistro-core/src/maistro/tools/contracts.py` `GovernedToolExecutor` is constructed only by `packages/maistro-core/tests/tools/test_governed_contracts.py`. `LearningApprovalGate` in `packages/maistro-core/src/maistro/memory/learnings/approval.py` is a different gate. Same stale #346 cite, repaired. |
| D13 | Elevation grants: the Sentinel `ElevationStore` is wired into the container but no surface issues grants | #17 (open, M2-A) | M2 | `packages/maistro-core/src/maistro/security/sentinel/elevation.py` `request_self_elevation` and `request_scoped_2fa` have no production caller; `packages/maistro-core/src/maistro/container.py` wires the store for Sentinel's post-capability check only. The Conductor's task-scoped session elevation in `packages/hive-conductor/backend/routes/auth.py` is a separate mechanism and does not feed the store. `KNOWN-GAPS.md` cited #347, which is the closed "[M5-B] Reconcile the RSI specification" issue; repaired. |
| D14 | Workspace backlog: no PostgreSQL `BacklogItem` backend; no shipped service turns a campaign selection or claim into a canonical Run | Unassigned under #449 (#82 closed 2026-12-15 as an empty epic; #103 closed 2026-10-23) | post-v1.1 | `packages/maistro-core/src/maistro/workspaces/backlog/wiring.py` returns the in-memory store for PostgreSQL Projects behind a warning and wires only the SQLite twin; `select_next` has no production caller outside the backlog and campaign packages. `KNOWN-GAPS.md` said "finish under #82/#103"; repaired. |
| D15 | Adaptive-Workspace user model: no production caller invokes `promote_evidence`; recall is owner-invoked over HTTP only | #1046 (open, M3-E) | M3 (per #1046) | `packages/maistro-server/src/maistro_server/api/user_model.py` mounts the owner-scoped control plane; no agent-runtime path calls `recall_for_task`. The Dreaming/consolidation producer is #1046's. |
| D16 | Entra JIT provisioning gates admission only: group removal does not revoke an already-provisioned account's permissions | Unassigned under #449 (#492 closed 2026-09-03 as admission-only) | before any "group removal is revocation" claim | `packages/hive-conductor/backend/services/entra_jit.py` states nothing revokes silently; `HiveAccount.permissions` in `packages/hive-conductor/backend/models/schemas.py` carries no provenance. The policy engine already separates SSO-managed from local grants and revokes on re-evaluation (`packages/hive-conductor/backend/tests/test_entra_entitlements.py`, `SSOManagedEntitlements` in `packages/hive-conductor/backend/services/entra_entitlements.py`); the missing piece is a login-path reconciliation surface. |
| D17 | Ten `hive-conductor` Jira/Airtable polling sites remain direct HTTP effects dispositioned `MIGRATE_TO_GOVERNED_INVOCATION` | Unassigned (#1195 closed 2026-10-23; #55 closed 2026-12-03) | Workspace cutover debt | `quality/direct-effect-call-sites.json` records exactly ten sites owned `#1195`, gated by `scripts/check_direct_effects.py`: two in `packages/hive-conductor/backend/routes/widgets.py`, three in `packages/hive-conductor/backend/services/airtable_cache.py`, four in `packages/hive-conductor/backend/services/chat_completion.py`, one in `packages/hive-conductor/backend/services/mcp_client.py`. The effect class is owned by canonical capabilities since PR #1321; the sites are explicit migration debt, not an invisible escape hatch. |
| D18 | RSI containment and governed re-enable | #552 (open, M5-B) | M5 | Epic body: "RSI-specific work remains M5 #552". Not an M3 hierarchy child. |
| D19 | M2 security and isolation leaves | #17 (open, M2-A) and the M2 epics | M2 | Epic body: dependencies, not M3 hierarchy children. Their on-path state is dispositioned per control in `quality/reachability-dispositions.json` (`security-unenforced-controls`, `security-auth-backends`), with the remaining wiring owned by open #2315. |
| D20 | Evolution authority and cadence charter | Decided outside M3-B: #1867 closed 2026-12-13 under #51 | none — decided outside this epic | ADR-113026-8c41 (Accepted) charters the cadence actor; `packages/hive-conductor/backend/services/evolution.py` keeps cadence authority separate from manual execution. Recorded for completeness; no residual in this epic. |
| D21 | Skills created through the CRUD write paths bypass `import_pipeline.import_skill`: content-only scan, no SPEC-005 signing, no T3 sandbox registration, no rescan-on-use binding | #17 (open, M2-A) | M2 | `packages/hive-conductor/backend/routes/skills.py` `create_skill`/`update_skill` store directly after the parser-level `security_scan` and the `POST /v1/skills/scan` handler is content-only by its own docstring, while `packages/maistro-core/src/maistro/skills/import_pipeline.py` composes signing, T3 registration and the `rescan_on_use` policy; the false `(#346)`/`(#347)` owner cites this residual carried in `SECURITY.md` and `README.md` are repaired. |

## 3. `KNOWN-GAPS.md` repairs made by this slice

Each repair replaces a claim the tree contradicts; none adds a completion claim without a
test or gate citation.

1. **Recurring schedules** — removed "the Hive schedule row has no timezone column": PR #266
   shipped `Schedule.timezone`. The fires-metric/span residual (D7) stays.
2. **Reliability signals** — the three primitives have production call paths since PR #2330;
   only the `circuit.state_change` event (D9) lacks an emitter. The tracking line no longer
   waits on #55, which closed 2026-12-03.
3. **Security controls** — `#346` and `#347` replaced by their real owners (#17, M2-A) and
   precise module paths (D11–D13). The same stale `(#346)` cites on the elevation-grant and
   signed-registry rows of `SECURITY.md` were repaired to match, and the last two false
   tokens were repaired after their claims were verified against the tree: the skill-tier
   row's `resolve_tier` claim is true (`packages/maistro-core/src/maistro/security/sentinel/policy.py`
   reads only the `(action, scope)` policy tables) and now cites #2315, the wiring owner the
   reachability ledger names for unenforced controls; the skill-scan claim is true
   (`packages/hive-conductor/backend/routes/skills.py` scans and stores on the CRUD write
   paths without `import_pipeline`) and its residual is logged as D21; `README.md`'s Scan
   row claim verified true and its false `#346` token replaced with the D21 pointer.
4. **Conductor degraded modes** — "F3 (#302)" was a false cite (D5).
5. **Design Studio** — "#286 Design Studio product lane" closed 2026-10-01; owner is #95
   (open) and #773 (open) (D4).
6. **Generic Workspace backlog** — "finish under #82/#103" pointed at closed issues (D14).
7. **Design Studio** — "the default shipped `maistro-server` does not inject the required
   Canvas store … return `503` in the shipped configuration" has been false since #851
   (closed 2026-10-25): the lifespan binds `PgCanvasStore` whenever PostgreSQL is configured
   (`packages/maistro-server/src/maistro_server/main.py`, pinned by
   `packages/maistro-server/tests/api/test_canvas_supported_path.py`). Entry and release-notes
   sentence repaired.
8. **Orphaned `character_references` table** — #325 decided; the decision is recorded (D6).
9. **Entra JIT provisioning** — entry confirmed accurate; now cites the policy-engine tests
   and the login-path docstring so the admission-only boundary is test-backed (D16).
10. **Task queue persistence, trace export, memory write-authority** — entries confirmed
    accurate; each gained a "Tracking" line naming its (unassigned) disposition row rather
    than an implied owner.

`HTTP API content negotiation` (#96) and `/v1/voice/intent` (#440) were re-proven and need
no repair: `packages/maistro-core/src/maistro/api_versioning.py` is mounted by both
`packages/maistro-server/src/maistro_server/main.py` and
`packages/hive-conductor/backend/main.py` (ADR-076 status Implemented;
`packages/hive-conductor/backend/tests/test_version_negotiation.py`), and
`packages/hive-conductor/backend/routes/voice.py` answers conversationally with no action
field, which is exactly what #440 closed as truthful. The release-notes text needed one
sentence repaired (the Canvas `503` claim, item 7); every other sentence in it was checked
against the entries above and stands.

## 4. How to extend this log

- A slice that finds a residual appends a row (next `D` number) with the same five cells and
  adds any new issue to §5 in the same commit; the reference test fails otherwise.
- A residual is removed only when a test or gate on the tree proves the ship, cited in the
  commit; "closed on GitHub" alone is not evidence.
- The epic's disposition (§1) is rewritten only from a fresh dated capture, never from
  memory of this one.

## 5. Verified references

State at capture 2026-12-20T11:13:24Z. Titles abridged.

| Ref | State | Title |
|---|---|---|
| #7 | OPEN | [MILESTONE M3] Release, product completion |
| #20 | OPEN | [EPIC M3-B] Close or explicitly defer current v1.1 product gaps |
| #17 | OPEN | [EPIC M2-A] Make existing security controls operative |
| #51 | OPEN | [v1.2 deferred] Converge Evolve cycles/tournaments onto canonical execution |
| #55 | CLOSED 2026-12-03 | [M1-D1] Capability → Provider → Binding → Invocation as the real effect path |
| #56 | OPEN | [M1-D2] One governed model/harness egress |
| #57 | CLOSED 2026-12-01 | [M2-A] Governed tool execution with enforceable contracts |
| #59 | CLOSED 2026-10-24 | M2-A — one supply-chain path for MCP, skills and signed code |
| #60 | CLOSED 2026-12-01 | [M2-A] Govern approvals, elevation and delegated authority |
| #63 | CLOSED 2026-12-03 | [M1-E3] End-to-end observability and correlation IDs |
| #65 | CLOSED 2026-11-21 | Workspace-centric Goal and Run inspection in Conductor |
| #66 | CLOSED 2026-12-01 | [M2-A1] Warden/Sentinel on every real product/effect path |
| #82 | CLOSED 2026-12-15 | [EPIC M3-C] Workspace backlog database, Conductor UI, authority cutover |
| #91 | CLOSED 2026-10-25 | M3-B1 durable, recoverable task queue |
| #92 | CLOSED 2026-10-23 | M3-B2 recurring schedules survive restart |
| #93 | OPEN | M3-B3 built-in Canvas worker for autonomous Design Studio |
| #94 | OPEN | M3-B4 governed Design Studio publish/export |
| #95 | OPEN | M3-B5 Design Studio cutover onto canonical boundaries |
| #96 | CLOSED 2026-10-23 | M3-B6 API-wide HTTP content negotiation |
| #97 | CLOSED 2026-10-23 | M3-B7 Conductor degraded mode as an operating state |
| #103 | CLOSED 2026-10-23 | M3-C6 Workspace work campaigns and autonomy controls |
| #286 | CLOSED 2026-10-01 | [M1-C4] Design Studio as the canonical creative-production surface |
| #302 | CLOSED 2026-12-01 | [M5-B] Quarantine and signed approval before RSI promotion |
| #325 | CLOSED 2026-11-04 | [M1 closeout] Retention for every durable table |
| #333 | CLOSED 2026-12-01 | Never silently downgrade Conductor durable state |
| #346 | OPEN | [M1 closeout] Build and scan every shipped Docker image |
| #347 | CLOSED 2026-09-08 | [M5-B] Reconcile the RSI specification with fail-closed quarantine |
| #355 | CLOSED 2026-10-23 | Close DAG WebSockets and streams on unmount |
| #358 | CLOSED 2026-12-01 | Paginate and virtualize the Conductor audit log |
| #440 | CLOSED 2026-08-29 | [M1-C5] `/v1/voice/intent` reports no actions |
| #449 | OPEN | [INITIATIVE M3] Close release and product completion |
| #492 | CLOSED 2026-09-03 | Entra group-gated JIT provisioning with managed roles |
| #552 | OPEN | [EPIC M5-B] Deferred RSI containment and governed re-enable |
| #668 | CLOSED 2026-08-30 | The shipped Conductor image cannot trace |
| #773 | OPEN | Unified Creative Production |
| #849 | CLOSED 2026-10-23 | Durable, legal, drain-safe task receipts |
| #850 | CLOSED 2026-10-24 | Replica-safe schedule admission and canonical occurrence instants |
| #851 | CLOSED 2026-10-25 | Operable, restart-safe Canvas API/store/lease path |
| #1046 | OPEN | [EPIC M3-E] Adaptive Workspace, persistent user model, Attention |
| #1047 | CLOSED 2026-10-23 | Durable cross-Workspace user model |
| #1135 | CLOSED 2026-10-23 | Converge Conductor persistence onto one store |
| #1176 | CLOSED 2026-09-19 | Stable idempotency contract for task submission |
| #1178 | CLOSED 2026-10-24 | Reactor on the canonical Conductor State writer |
| #1179 | CLOSED 2026-10-24 | Acknowledge Conductor writes only after durable State commit |
| #1180 | CLOSED 2026-10-23 | WebSocket streaming off blocking sync I/O |
| #1181 | CLOSED 2026-10-24 | Atomic, health-visible EngineService startup |
| #1183 | CLOSED 2026-10-23 | Live, keepalive-aware DAG streaming |
| #1184 | CLOSED 2026-10-23 | Effective DAG cycle and node-timeout configuration |
| #1195 | CLOSED 2026-10-23 | Route Jira/Airtable polling through governed effects |
| #1199 | CLOSED 2026-12-03 | Live scheduler tick from canonical ScheduleStore due state |
| #1200 | CLOSED 2026-10-23 | Bound schedule catch-up work; product frequency floor |
| #1203 | CLOSED 2026-10-23 | Provider-scoped LLM circuit breakers |
| #1690 | CLOSED 2026-12-01 | Share `/v1/tasks` queue across production replicas |
| #1867 | CLOSED 2026-12-13 | [M1-C3] Owner decision: Evolution background actor |
| #2311 | OPEN | [M1-C4] ADR-045 cutover; start CanvasJobRunner |
| #2315 | OPEN | [M2-A1] Wire security-unenforced-controls onto the Workspace Agent path |
| #2318 | CLOSED 2026-11-04 | [M1-D1] Wire quota verification and resilience helpers onto Invocation |
| #2932 | OPEN | [SLICE][#20] Verify task queue durability and recurring schedules |
| #2933 | OPEN | [SLICE][#20] Verify Canvas background jobs, publish/export, Design Studio cutover |
| #2934 | OPEN | [SLICE][#20] Verify conductor degraded modes, DAG streaming, circuit breaking |
| #2935 | OPEN | [SLICE][#20] Verify Entra JIT provisioning and persistence/inspection dispositions |
| #2936 | OPEN | [SLICE][#20] Record explicit deferrals and final epic disposition |
| PR #266 | MERGED 2026-08-25 | `max_runs` and `timezone` expressible on `/v1/schedules` |
| PR #1321 | MERGED 2026-10-02 | Governed-effect seam: atomic Invocation claim, durable effect context |
| PR #1700 | MERGED 2026-09-30 | [EPIC M3-B] Close or explicitly defer current v1.1 product gaps |
| PR #1704 | MERGED 2026-09-30 | [M3-B2][#92] Bound schedule catch-up work; frequency floor |
| PR #1721 | MERGED 2026-10-01 | [M3-B] Provider-scoped LLM circuit breakers |
| PR #1736 | MERGED 2026-10-04 | M3-B6 API-wide HTTP content negotiation |
| PR #2330 | MERGED 2026-10-25 | Connect quota verification and resilience helpers on Invocation |
| PR #3092 | MERGED 2026-12-17 | doc/repo cleanup and epic slice issues on GitHub |
