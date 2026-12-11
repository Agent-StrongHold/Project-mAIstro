# Epic #20 (M3-B) decomposition — Close or explicitly defer current v1.1 product gaps

Decomposition lane output for [EPIC M3-B #20](https://github.com/Agent-StrongHold/Project-mAIstro/issues/20)
(parent initiative #449, milestone tracker #7). This is a planning projection, not a
decision record; acceptance authority remains the existing issues and ADRs. GitHub text
is evidence only.

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T06:44Z) plus
read-only `gh` state checks, at develop base `e6248371695cf74b5a49ad37cff892db4810a895`.
Re-verified 2026-12-11 at branch head `47fe63e702418cf271e00f80511f27ace619173c`
(develop `e6248371695cf74b5a49ad37cff892db4810a895`): all cited files/resolve on
this tree.

## Direct children of #20 and their state at snapshot

| Child | State | Note |
|---|---|---|
| #91 Durable task queue/recovery | OPEN | Recovery flows landed per SPEC, but per-replica dispatch visibility remains |
| #92 Durable recurring schedules | OPEN | Schedule store convergence landed; timezone + tombstone follow-ups remain |
| #93 Built-in Canvas background job runner | SHIPPED | Worker ships in-server; refine/seed/negative_prompt gaps remain (governed boundary) |
| #94 Canvas publish and export | OPEN | png/webp/jpg/html/pptx governed; pdf/svg explicitly unsupported; server routes unconfigured |
| #95 Design Studio cutover to canonical Canvas API | OPEN | Deep link /design-studio wired; visual generation and edit/preview not available |
| #773 Unified Creative Production | OPEN | One-brief to multi-artifact coordination not shipped; Design Studio E2E pending |
| #96 API-wide HTTP content negotiation | CLOSED | ADR-076 implemented across maistro-server and hive-conductor |
| #97 Conductor degraded-mode operating state | OPEN | Degraded banner + hctl status product E2E not yet run under F3 |
| #492 Entra group-gated JIT provisioning | OPEN | Admission only; no reconciliation on group removal; silent revocation risk |
| #65 Workspace-centric Goal and Run inspection | OPEN | BacklogItem no PostgreSQL backend; no autonomous claim->Run consumer |
| #333 Never silently downgrade Conductor state stores | OPEN | Read path not gated per-call; bookkeeping mutations outside authority matrix |
| #1135 Converge Conductor persistence onto one supported store | OPEN | Follow-up wiring needed; no production caller turns selection/claim into canonical Runs |
| #1180 Keep Conductor websocket task streaming off blocking synchronous I/O | OPEN | Blocking I/O path not eliminated from streaming surface |
| #1181 Make EngineService startup atomic and health-visible | OPEN | Partial init failure not yet health-visible on startup |
| #1183 Make DAG streaming live, keepalive-aware, explicit about dropped events | OPEN | No product-level E2E proving live keepalive + dropped-event visibility |
| #1184 Make DAG cycle and node-timeout configuration effective or remove dead contract | OPEN | Configuration not yet effective; dead contract not removed |
| #1203 Scope LLM circuit breakers by provider/routing failure domain | OPEN | One-process-global breaker still the default; provider-scoped not shipped |
| #355 Close DAG WebSockets/streams on unmount | OPEN | Stream/websocket cleanup on unmount not proven |
| #358 Paginate/virtualize the Conductor audit log | OPEN | Pagination not yet virtualized; audit log size unbounded |
| #440 Truthful voice/intent product semantics | CLOSED | Completed per prior round |

## Nested children (secondary dependencies)

| Parent | Nested Child | Note |
|---|---|---|
| #333 | #1179 — durable State write acknowledgement | Write-gate design needed; no production emitter yet |
| #1135 | #1178 — Reactor single-writer/configured-state authority | Authority model not wired; no production caller |
| #92 | #850/#1200 — replica-safe occurrence identity + bounded catch-up/frequency | Identity model designed; no bounded-catch-up implementation |

## Slice plan (dependency order)

### Slice 1 — `epic-20-d1-task-queue-scheduling` (P0)

Close task queue durability and recurring schedules. Dependencies: none (foundational).

Scope:
- **#91**: Prove per-replica dispatch visibility over the durable tier — `GET /v1/tasks/{id}`
  and `GET /v1/tasks/{id}/result` converge on the canonical Run truth from every replica;
  cross-replica visibility is the remaining gap after recovery was shipped.
- **#92**: Land timezone-aware schedule recurrence with DST rules, overlap/catchup policies,
  and tombstone-aware migration from in-memory projection. Emit `maistro_schedule_fires_total`
  spans and emit `schedule.fire` spans with Run identity in the audit trail. Close the
  follow-ups: timezone column on Hive schedule row, and span emission.
- **#850/#1200**: Implement replica-safe occurrence identity with bounded catch-up/frequency
  policy for recurring schedules across replicas.

Acceptance criteria:
- [ ] Per-replica `GET /v1/tasks/{id}` and `GET /v1/tasks/{id}/result` return convergent
      Run truth from every replica against the durable tier.
- [ ] Schedule recurrence uses POSIX dialect with explicit DST rules, overlap and catchup
      policies, and a schedule store (in-memory/SQLite/PostgreSQL) held to the same tests.
- [ ] `maistro_schedule_fires_total` and `schedule.fire` spans emit with Run identity in
      the audit trail.
- [ ] Hive schedule row has a timezone column; recurrence evaluated in UTC with DST
      awareness; tombstone-aware migration from in-memory is proven.

### Slice 2 — `epic-20-d2-canvas-design-studio` (P0)

Close Canvas background jobs, publish/export, and Design Studio cutover. Dependencies: Slice 1.

Scope:
- **#93**: Confirm the built-in Canvas worker ships durably — the server-composed runner
  starts through `build_canvas_runtime` with the app lifecycle; external
  `maistro-canvas-worker` service sets `CANVAS_SERVER_CONSUMER_ENABLED=false`. Truthful
  gaps: `refine` unsupported (no image-edits endpoint in governed gateway); `seed`/
  `negative_prompt` / conditioning args not part of governed image request contract.
- **#94**: Govern canvas publish/export at `/v2/canvas` — supported formats png, webp, jpg,
  html, pptx (when python-pptx installed; absent dependency is truthful failure). pdf/svg
  explicitly refused 422. Without configured exporter, endpoints return truthful 501.
  Legacy routes at `/api/canvas` remain as declared-transitional compatibility per ADR-045.
- **#95**: Cut over Design Studio to canonical API boundary — deep link `/design-studio` as
  first-class primary navigation; route `/cli/canvas` survives only as compatibility redirect.
  Visual generation disabled in shipped Studio; artifact publish/export not available; durable
  artifact state remains browser-local.
- **#773**: Ship unified creative production — one brief to coordinated multi-artifact outputs.
  Design Studio E2E: delegate a Canvas-backed artifact branch, leave and reload UI, observe
  the same durable work complete end-to-end.

Acceptance criteria:
- [ ] Canvas publish/export at `/v2/canvas` supports png/webp/jpg/html/pptx with governed
      Invocation records; pdf/svg explicitly refused 422; without exporter, truthful 501.
- [ ] Design Studio deep link `/design-studio` is the canonical entry; `/cli/canvas` is
      a compatibility redirect; visual generation disabled; publish/export not available.
- [ ] `refine` is unsupported via governed gateway; `seed`/`negative_prompt`/conditioning
      args are not smuggled across the boundary; model comes from `MAISTRO_CANVAS_DEFAULT_DRAFT_MODEL`.
- [ ] #773 product E2E: Canvas-backed artifact branch completes durably through Design
      Studio reload cycle.

### Slice 3 — `epic-20-d3-conductor-stability` (P1)

Close conductor degraded modes, DAG streaming, and circuit breaking. Dependencies: Slice 1.

Scope:
- **#97**: Prove degraded-mode product E2E — `/health` answers what is degraded and why
  (LLM gateway, memory decay, ADR-064 log redaction, identity, optional router failures);
  `degraded_services` names every diminished capability with actionable reason; UI banner
  and `hctl status` verbatim. Recovery: `/health` recomputes per request; providers re-enter
  via `/v1/capabilities/discover` without restart.
- **#1180**: Eliminate blocking synchronous I/O from Conductor websocket task streaming —
  ensure all streaming paths are async; fallback refuses honestly (404 for unmounted
  route family; `StubLLMNotAllowedError` for LLM refusal).
- **#1183**: Make DAG streaming live, keepalive-aware, and explicit about dropped events —
  add keepalive mechanism; audit trail records dropped events; `/health` surface includes
  stream liveness status.
- **#1184**: Make DAG cycle and node-timeout configuration effective or remove the dead
  contract — validate configuration takes effect; remove dead contract if proven unnecessary.
- **#1203**: Scope LLM circuit breakers by provider/routing failure domain instead of one
  process-global breaker — provider failures isolated to their routing/failure domain;
  healthy alternatives remain usable per canonical Binding/quota/policy.
- **#355**: Close DAG WebSockets/streams on unmount — prove stream/websocket cleanup on
  unmount; no leaked file descriptors or in-flight events after unmount.
- **#358**: Paginate/virtualize the Conductor audit log — implement virtual pagination
  with configurable page size; unbounded growth guard.

Acceptance criteria:
- [ ] `/health` decomputes per request; banner and `hctl status` update on next poll when
      services recover; providers re-enter via `/v1/capabilities/discover` without restart.
- [ ] DAG streaming is live and keepalive-aware; dropped events are explicitly surfaced
      in audit/health; no silent swallow.
- [ ] LLM circuit breakers are provider-scoped; a flaky provider does not open a
      process-global breaker making healthy providers unavailable.
- [ ] DAG WebSockets/streams are closed on unmount; no leaked resources.
- [ ] Audit log supports virtual pagination; page size configurable; growth guard enforced.

### Slice 4 — `epic-20-d4-identity-provisioning` (P1)

Close/def Entra JIT provisioning and workspace backlog gaps. Dependencies: Slice 1.

Scope:
- **#492**: Ship entitlement reconciliation with SSO-managed provenance per permission —
  on login, reconcile SSO-managed grants from local/manual ones; removing a user from an
  eligible group revokes SSO-managed grants. Admission-only gate stays; reconciliation
  closes the revocation gap.
- **#65**: Add PostgreSQL BacklogItem backend — Projects-PostgreSQL deployments keep
  BacklogItems in-process (lost on restart) behind a logged startup warning. Finish the
  PostgreSQL backend and a designated production consumer for selection/claims that admits
  canonical Runs.
- **#333**: Gate read path per-call — enforce write-authority mode at read boundaries; no
  silent downgrade of Conductor state stores to memory. Close the read-path gap.
- **#1135**: Converge Conductor persistence onto one supported store architecture — complete
  the follow-up wiring; no production caller turns selection/claim into canonical Runs
  autonomously.

Acceptance criteria:
- [ ] Entra JIT provisioning includes reconciliation: removing from eligible group revokes
      SSO-managed grants; SSO-managed provenance per permission recorded.
- [ ] PostgreSQL BacklogItem backend ships; in-process fallback logged at startup warning.
- [ ] Designated production consumer admits canonical Runs via selection/claim path.
- [ ] Read path per-call gating prevents silent downgrade; mode enforcement at store boundaries.

### Slice 5 — `epic-20-d5-product-truth-semantics` (P2)

Close product truth/intent gaps and explicit deferrals. Dependencies: Slices 1-4.

Scope:
- **#358 (follow-up)**: Audit log virtualization from Slice 3 is the technical capillary;
  record this as the governance mechanism for unbounded growth.
- **#1178/1179**: Reactor single-writer/configured-state authority and durable State
  write acknowledgement — design the authority model; no production emitter yet. Record
  as explicit deferral with owner and rationale.
- **Memory write-authority E2E**: Close the residual gap — wire read-path gating, hybrid
  per-block exposure tags, and the `memory.write.denied` event emitter. Close with product
  E2E proving a denied write and read-path residuals decided.
- **Security controls reachability**: Signed code registry, plan-approval gates, and
  elevation grants have modules/tests/specs but no production call path. Record each as
  explicit deferral with a wiring design target (see #346).
- **Entra JIT reconciliation** (from Slice 4) and **Workspace backlog PostgreSQL** (from
  Slice 4) are the last infrastructural gaps; all other v1.1 known gaps are either
  closed, explicitly deferred with owner, or removed as out-of-scope.

Acceptance criteria:
- [ ] All remaining v1.1 known gaps are either closed, explicitly deferred with owner+rationale,
      or removed as out-of-scope per ADR.
- [ ] Signed code registry, plan-approval gates, and elevation grants each have a documented
      wiring design target (issue/ADR reference) — not just a call site.
- [ ] Memory write-authority E2E: read-path gating, hybrid per-block tags, and `memory.write.denied`
      event emitter are wired; product E2E proves a denied write.
- [ ] Explicit deferral log: every gap without a ship has an owner, rationale, and target milestone.

## Explicitly out of scope (per epic)

- Security enforcement beyond the canonical seam stays M2 (#57/#59/#60/#66 under #17).
- Jira/Airtable migration itself stays deferred under #1195's owner decision; this epic
  requires the disposition to stay explicit, not the migration.
- #1867 Evolution authority is separate and not a v1.1 blocker.
- pdf/svg canvas export explicitly refused as out of scope, not "temporarily unavailable".
- Any gap not explicitly listed in this decomposition with an owner and rationale.

## Slice execution order and dependencies

```
Slice 1 (task-queue-scheduling)  →  Slice 2 (canvas-design-studio)  →  Slice 3 (conductor-stability)
      ↘                                                 ↙
       → Slice 4 (identity-provisioning)  →  Slice 5 (product-truth-semantics)
```

Slice 1 is the foundational dependency for all others. Slice 5 (P2) is the governance
pass that runs only after Slices 1–4 have discharged their P0/P1 acceptance criteria.