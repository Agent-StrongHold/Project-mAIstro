# Known Gaps

> **Owner direction (2026-12-28):** [Core, server and Workshop](docs/architecture/CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. Gaps in Hive Conductor below are carried as checklist items for the rebuild.

This document is the source for the v1.0.0 release notes' "Known
limitations" section. Each item below is shipped surface area whose current
behavior is intentionally limited or degraded. The entries are v1.1 tracking
inputs, not promises that the capability is complete in v1.

## Deferred To v1.1

### Task queue persistence

Updated by #91 (M3-B1): with a database configured, the queue is now durable
and recoverable. Admission commits a QUEUED canonical Run before the `202`,
lifespan startup rehydrates those Runs through `queue.recover` (announcing
each as `task_recovered`), RUNNING residue with no execution evidence is
failed visibly instead of stranding, terminal receipts the shutdown abandoned
are reconciled from the Run (#849), and a resubmission under the same
idempotency key replays the original admission through the durable claim
store (#1176). The product path across a forced (SIGKILL) restart — recover,
execute exactly once on the same Run, idempotent replay — is pinned by
`packages/maistro-server/tests/test_task_restart_recovery.py`.

What remains limited: task **dispatch** is per-process — a replica's queue runs
what it admitted or recovered at its own startup, so a queued task waits for
its accepting replica (or a successor's recovery) rather than being dequeued by
a peer mid-flight — and the in-memory receipt store holds only this process's
own tasks. Cross-replica **visibility** is closed (#1690): `GET /v1/tasks/{id}`
and `GET /v1/tasks/{id}/result` read the shared durable tier (TaskRecord row,
then canonical Run, projected over both) when the local queue cannot answer,
and `DELETE /v1/tasks/{id}` cancels through the canonical Run from any replica,
so behind round-robin a client that creates a task and polls it converges on
the Run's truth from every replica; a foreign principal gains nothing through
the durable lookup. Historical receipts for tasks a process never admitted are
served by projection rather than rehydrated into memory; without a database the
spine is in-process only, so admitted tasks are still lost on restart
(`run_store_in_process_only`). Wave-level crash recovery (crash-loop
quarantine, checkpoint version gating) remains
[ADR-056](docs/adr/ADR-056-task-crash-recovery.md)'s orchestrator path.

### Canvas built-in worker — product E2E still pending

The built-in Canvas worker described by SPEC-203 now ships: jobs admitted
through the Canvas generation routes are claimed, executed, retried, and
recovered by `CanvasJobRunner` over the canonical Run/NodeRun/Attempt spine,
and a supported deployment can run the worker as a first-class service
(`maistro-canvas-worker`, configured entirely through the environment) or
in-process with the router lifecycle — no external ad-hoc runner is
required, and multiple workers never double-process one job (atomic claims,
fenced writes, lease reaping). Since #2311 the default composition also
starts a runner inside the maistro-server process itself: when a Canvas
store is wired and the spine is durable, the server lifespan builds the
runtime through `build_canvas_runtime` and runs the claim/lease/reap loop
with the app's lifecycle, with a truthful logged skip otherwise. A
deployment that runs the `maistro-canvas-worker` service instead sets
`CANVAS_SERVER_CONSUMER_ENABLED=false` so the server never starts that
in-process consumer: claiming is not capability-filtered, and the server's
governed egress cannot execute `refine`, so an unfiltered server claim
could burn a `refine` (or `reference` side/back-stage) job's attempts and
terminalize it as failed before the external worker ever saw it.

The server-composed runner's image provider is the governed egress
(`maistro_server.canvas_runtime`): every generation crosses the Binding →
Invocation → approved-provider boundary and stores bytes in `canvas_blobs`,
replacing the retired `canvas/tool.py` direct LiteLLM POST (the unowned
image-generation bypass under the #56 umbrella). Two truthful gaps remain
by design: `refine` is unsupported (the governed gateway exposes no
image-edits endpoint — deployments that need it supply an adapter through
`maistro-canvas-worker`, and must also set
`CANVAS_SERVER_CONSUMER_ENABLED=false`, since the server-consumer race
described above would otherwise claim those jobs first), and `seed` / `negative_prompt` / conditioning
args are not yet part of the governed image request contract, so the
server-composed client ignores them rather than smuggling them around the
boundary. The default draft model comes from
`MAISTRO_CANVAS_DEFAULT_DRAFT_MODEL`; unset, model-default admissions fail
with a configuration error naming the variable rather than guessing, and
an unreadable gateway model list leaves the registry fail-closed.

What keeps this entry open is proof at the product level: the #773/#95
Design Studio cutover E2E — delegate a Canvas-backed artifact branch, leave
and reload the UI, and observe the same durable work complete — has not run
yet. Until it does, canvas jobs as exercised by the shipped product surfaces
cannot be described as end-to-end self-progressing.

Tracking: close this entry after the #773 product E2E exercises the built-in
worker durably.

### Orphaned `character_references` table in deployed POC databases

The retired legacy canvas tool (#2311) was the only in-repo creator of the
`character_references` table — its DDL was dead code ("migration managed
separately" never landed; no alembic revision creates it), so the durable
table inventory no longer carries an entry for it. Deployed POC databases
may still hold the table with rows of user content: it is now ownerless
durable data pending #325's retention contract. Nothing in this repository
reads or writes it; a future migration should either adopt it under an
owner or drop it explicitly behind #325's decision — never by accident.

### Canvas publish and export

Updated by #94 (M3-B4): the `/v2/canvas` product boundary now implements
publish/export as a governed capability (`design.export`) instead of a 501
stub. With `app.state.canvas_exporter` wired, `POST /designs/{id}/publish` and
`GET /designs/{id}/export/{format}` cross the Capability -> Provider ->
Binding -> Invocation seam, record a governed Invocation, and append an
immutable export version per accepted state (re-export after an edit yields a
new version with its own provenance). Supported formats: `png`, `webp`, `jpg`
(compositor), `html` (plugin-free fixed page), and `pptx` when python-pptx is
installed (absent dependency is a truthful failure, not fake bytes). `pdf` and
`svg` are deliberately unsupported and refused with a machine-readable 422 —
they are out of scope, not "temporarily unavailable". Without a configured
exporter the endpoints still return a truthful 501; the engine never falls
back to an ungoverned direct compositor call. Outbound delivery to external
destinations (print-on-demand, stores, media platforms) remains out of this
repository; #773 coordinates those connectors, which must consume accepted
versions through governed capabilities. The legacy `maistro_canvas` package
routes (mounted at `/api/canvas`) keep their direct encode path as a
declared-transitional compatibility surface per ADR-045 until the #95 cutover
retires them.

Tracking: close this entry fully when the supported paths pass product E2E
under #773 (Design Studio cutover #95 wires the exporter in deployed stacks).

### Conductor degraded modes

Updated by #97 (M3-B7): degradation is now a complete user-facing operating
state, not only startup logging. `/health` answers *what* is degraded and
*why*: `degraded_services` names every diminished capability (LLM gateway,
memory decay, ADR-064 log redaction, identity, and each optional feature
router that failed to mount) with an actionable reason, alongside the raw
`optional_routers` mount outcomes; `degraded` remains the boolean liveness
signal. A degraded router entry is also written to the `/v1/audit` trail as a
warning, so entry is queryable next to the capability changes it resembles.
The UI surfaces the same facts: an app-shell banner (rendered from
`degraded_services`, disappearing on its own when `/health` recomputes clean)
and `hctl status` on the CLI page print the degraded list verbatim.
Unsupported actions still refuse honestly rather than fake success: an
unmounted route family answers 404, the LLM refusal names both fixes
(`StubLLMNotAllowedError`), capability routes degrade with cause, and
`/health`'s `task_clear_supported` gates the missions bulk-clear UI.
Recovery is defined on the same surfaces: `/health` recomputes per request
(so the banner and CLI follow on the next poll when a service returns),
capability providers re-enter via `/v1/capabilities/discover` without a
restart, and an optional router recovers by the restart re-running its mount.

Tracking: close this entry when the degraded-mode product E2E
(`frontend/e2e/degraded-mode.spec.ts`, banner + `hctl status` halves) passes
in a deployed stack under F3 (#302).

### Design Studio production availability and Canvas boundary

Design Studio is the parent creative-production surface; Canvas is one
visual/fixed-page/rendering capability it consumes, not the identity of the
Studio. The product information architecture is now cut over (#95): the
canonical deep link is `/design-studio`, the route is a first-class primary
navigation entry, and the implementation-era `/cli/canvas` path survives only
as a compatibility redirect that browser E2E asserts. Backend capability APIs
keep their `/v1/canvas/**` and `/v1/design/**` namespaces; product routing no
longer borrows the Canvas tool's name. The shipped Design Studio currently
supports resource discovery, artifact-mode selection, and prompt entry only.
Visual generation is disabled and server-side artifact publish/export are not
available; durable artifact state is browser-local rather than
server-persisted. The product does
not simulate those unavailable operations.

The repository contains and mounts Canvas capability routes, but the default
shipped `maistro-server` does not inject the required Canvas store into that
router. The mounted Canvas data routes therefore return `503` in the shipped
configuration. This is a separate limitation from Design Studio's product
cutover: neither the currently mounted route surface nor the current Studio UI
is yet the complete end-to-end production boundary.

Tracking: complete #95 under the continuing #286 Design Studio product lane
(the supported built-in Canvas worker from #93 has shipped; the Studio's
cutover to it has not).
[SPEC-070226-8239](docs/specs/SPEC-070226-8239-canvas-studio-cutover.md)
remains the Proposed `maistro-server` Canvas capability boundary; its historical
filename and legacy migration notes must not be read as a separate current
product identity.

### HTTP API content negotiation

Closed by #96 (M3-B6): [ADR-076](docs/adr/ADR-076-http-api-versioning.md) is
now implemented across the business API. Both `maistro-server` and
`hive-conductor` run the shared `maistro.api_versioning` middleware: a request
selects a version via `Accept: application/vnd.maistro.vN`, an `api_version`
query parameter, or an `api_version` JSON body field; every response advertises
`Maistro-API-Version` / `Maistro-API-Default`; an unsupported selector is a
`406`. Business routes remain on their stable `/v1` mounts — the ADR's stable
resource mount with negotiated behavior — and the canvas
`application/vnd.canvas+json;version=2` media-type check stays a canvas-local
mechanism, distinct from the general scheme.

### Recurring schedules created through the API survive a restart (was: did not)

Recurrence is correct and durable:
[ADR-082126-f69c](docs/adr/ADR-082126-f69c-recurrence-produces-runs.md)
replaced the two disagreeing cron matchers with one verified POSIX dialect,
gave schedules a timezone with explicit DST rules, added catchup and overlap
policies, and shipped a schedule store with in-memory, SQLite, and PostgreSQL
implementations held to the same tests. A fired schedule produces a canonical
Run.

Closed by #1199: Hive's `/v1/schedules` routes write the canonical
`ScheduleStore` behind the unchanged HTTP contract (`routes/schedules.py`
`_write_canonical`), keeping the in-memory `stores.schedules` row only as a
response projection and a one-time migration source, and the live scheduler
tick enumerates candidates from `ScheduleStore.due()` rather than the legacy
dictionary. A schedule created through the live API is durable on every
deployment whose spine has a database (PostgreSQL or SQLite — the same backend
order `wire_execution_spine` gives every canonical store); only the
no-database in-memory POC composition still loses rows, exactly as it loses
every other store.

Closed by the #2467 repair (still under #1199): that migration is now
genuinely one-time and tombstone-aware. Routes commit the canonical store
first and the Hive row second, so a crash in that window used to leave a
stale projection that startup pushed back OVER the canonical row — reverting
acknowledged edits or resurrecting deleted schedules. Startup now repairs
the projection from canonical (never the reverse), `delete` records a
durable tombstone (`schedule_deletions`, alembic `069`) that a restart can
never re-import past, a create-crash orphan is surfaced back into the
projection, and the by-id routes repair the projection at read time — an
update whose projection write fails after the canonical commit answers with
an explicit degraded 503 instead of a silent rollback.

Two smaller follow-ups from the same ADR remain: the Hive schedule row has no
timezone column, so recurrence there is evaluated in UTC until one is added,
and `maistro_schedule_fires_total` / the `schedule.fire` span are not emitted
yet (Run identity is in the audit trail today).

Tracking: the "not yet" rows in
[ADR-082126-f69c](docs/adr/ADR-082126-f69c-recurrence-produces-runs.md)'s
implementation-status table. ADR-046 and SPEC-080126-3a7c are superseded.

### Trace export is build- and config-gated, and the default stack sends none

The conductor agent path and the Conductor's chat path emit
OpenTelemetry spans, but export is deliberately opt-in at two doors: the
image must be built with `INSTALL_OBSERVABILITY=1` to carry the OTLP
exporter packages ([Dockerfile](packages/hive-conductor/Dockerfile), #668),
and the process must be given `OTEL_EXPORTER_OTLP_ENDPOINT`/`_HEADERS`. The
default compose stack runs a Langfuse service, but no service in it exports
traces there — the `LANGFUSE_*` variables configure the Langfuse service's
own UI/API, not trace export. With no endpoint configured, spans are emitted
to a no-op tracer at negligible cost and nothing leaves the process (#63's
doc audit; see `packages/hive-conductor/backend/adapters/telemetry_langfuse.py`).

Tracking: decide whether a compose profile should wire
`OTEL_EXPORTER_OTLP_ENDPOINT` to the bundled Langfuse/Phoenix services when
the image is built with the observability extra.

### Reliability signals declared without a producer

ADR-038 declares that circuit state changes also emit a `circuit.state_change`
event, and the resilience layer ships `context_probe`, `rate_coordination` and
`retry_policy` primitives. The `maistro_circuit_state` metric is emitted by the
real conductor circuit path, but the event and the three primitives have no
production call path — their intended producer is the Invocation/provider
effect path (#55/#56), which nothing constructs yet (see #63's audit and the
`resilience-unwired` reachability disposition).

Tracking: wire reliability signals when #55 makes the Invocation the real
effect path; do not invent a producer for them sooner.

### Memory write-authority enforcement (ADR-057) — wired at store boundaries, no reachable E2E yet

ADR-057's exposure-mode control is now enforced by every production memory
store: each authoring or curation mutation entry (`store`, `record`,
`check_auto_promotions`, and — since the M4-B lifecycle sync — `supersede`,
`consolidate` and `advance_stage`, gated behind an explicit ADR-057 principal
kept distinct from the ADR-103 attribution string) calls the write-authority
gate first, so an undeclared mode refuses to mutate at all (fail-closed), an
agent-actor write/promotion under `system_managed` raises `MemoryWriteDenied`
before any state changes, and the decision reads only the declared mode, the
actor and the per-block tag — never model or persona content. The container
declares `agent_managed` from `AgentConfig.memory.exposure_mode` (the engine's
existing posture, now explicit; set `system_managed` to strip agent write
authority). Residual limitations until reachable E2E proves enforcement end to
end: the read path is not gated per-call; bookkeeping mutations that move no
claim into or out of the active set (hit counters, outcome tallies, confidence
reinforce/contradict/decay, anti-pattern reclassification decided by the gated
promoter) are treated as telemetry outside the authority matrix; `hybrid` mode
fails closed for agent writes because no durable block type carries a
per-block exposure tag yet; and the `memory.write.denied` event (ADR-037) has
no store-boundary emitter yet. Durable-store enforcement is proven by a
three-backend conformance suite (in-memory, SQLite, live PostgreSQL); no
product-level E2E exercises a denied write yet.

Tracking: close this entry when a product-reachable E2E proves a denied write
and the read-path/event residuals above are decided (per-store follow-ups of
SPEC-062126-6a31).

### Security controls specified but not reachable

Three controls have modules, tests, and specs, but no production call path.
`COMPLIANCE.md` and `SECURITY.md` have been corrected to say so rather than
citing the module paths as evidence the controls operate (#346):

- **Signed code registry** (`code_registry/verify.py`) — `CodeRegistry.register()`
  is never called; no code is signature-checked at load.
- **Plan-approval gates** (`tools/approval/gate.py`) — the `ApprovalGate`
  Protocol has no implementations.
- **Elevation grants** — the store is wired into the container (#347), but no
  surface issues grants, so no elevation can be requested or cleared.

Tracking: each needs a wiring design, not just a call site — see #346.

### Generic Workspace backlog control plane (#82)

Updated by #7 validation (2026-11-26): the M3 exit condition for #82 required
the generic Workspace BacklogItem/service/claim/campaign path to be either
durably cut over or explicitly release-deferred. The durable control plane
ships; the earlier "release-deferred, nothing exists" statement here was
written against a stale tree and was false after the develop sync that landed
the #98/#100/#103 slices (`05070ff077`, `5ca5a969d1`). What is reachable in
production today: `maistro.workspaces.backlog` defines the canonical
Workspace `BacklogItem` and store contract with atomic, fenced claim/lease
semantics (claim/renew/release/active_claim as one CAS transition, receipts
on every claim and release), with an in-memory reference and a SQLite durable
store wired off the deployment's Project backend (`wire_backlog_store` in the
canonical container); maistro-server exposes it at
`/{workspace_id}/backlog` (CRUD, claim, dependencies, children, history).
Campaign operator policy — pin-next/pause/exclude/human-only controls, parks,
per-item policy records, every write attributed with its policy version —
ships as durable state (`maistro.workspaces.campaigns` with a SQLite twin,
plus `/{workspace_id}/campaigns` routes; without a database the fallback is
in-memory and says so loudly). Hive's Conductor backlog board (`/v1/backlog`
over `services.backlog`) remains the product editing surface for Conductor
work, and `maistro.backlog.agent_surface` (list/select/claim/write/release/
close behind one fail-closed authorization hook) backs the `maistro` backlog
CLI. Hive's `/v1/work-items` routes stay a suggest/draft Jira surface.

What remains limited: the Workspace `BacklogItem` store has no PostgreSQL
backend yet, so a deployment whose Projects are PostgreSQL keeps its
BacklogItems in-process (lost on restart) behind a logged startup warning;
and no shipped service drives campaign selection or claims autonomously —
`select_next` and the claim service are durable primitives with no production
caller that turns a selection or a claim into canonical Runs, so work still
starts through tasks, schedules, and agent/operator action. The control plane
cannot launch work by itself.

Tracking: finish under #82/#103 — a PostgreSQL BacklogItem backend and a
designated production consumer for selection/claims that admits canonical
Runs; do not add a background scheduler outside the canonical Run admission
path.

### Adaptive-Workspace user-model memory ships wired for owner control; the autonomous producer is deferred

`maistro.memory.user_model` (#1047) ships the owner-only, audited fact
ground — `promote_evidence`, revisions, corrections, tombstones, and the
`UserModelStore` protocol — and it is wired: maistro-server constructs a
`PostgresUserModelStore` + `UserModelService` at startup
(`main.py::_configure_user_model`) and mounts the owner-scoped
`/user-model` HTTP control plane (recall/correct/forget/history/private
marking) with a 503-offline fallback when unconfigured. Relevance-gated
same-user retrieval (`RecallQuery` conditions) is deterministically tested,
including the cross-Workspace case where a fact surfaces in another
Workspace only when Persona/Goal context makes it relevant, while
workspace-private facts that were never promoted stay invisible. What
remains deferred: no production caller invokes `promote_evidence` — the
Dreaming/consolidation cadence that would feed it eligible evidence
(#1046) is not built yet — and no Agent-runtime path calls
`recall_for_task`; retrieval today is owner-invoked over HTTP.

Tracking: wire the Dreaming/consolidation producer (#1046) and the
Workspace Agent's recall seam; do not invent a producer for it sooner.

### Entra JIT provisioning gates admission only

#492's group-gated first-login provisioning is wired into the Entra login
path (see `services/entra_jit.py`): an unlinked identity is admitted only
through explicitly configured eligible groups, decided on a fresh Graph
membership read, and receives only the mapped permissions. What it does not
do is reconcile: an already-provisioned account keeps its grants after group
removal, because permission rows carry no provenance distinguishing
SSO-managed grants from local/manual ones, and silent revocation could
delete grants an operator made on purpose.

Tracking: ship entitlement reconciliation that records SSO-managed
provenance per permission and reconciles on login (`SSOManagedEntitlements`
is the seam) before advertising group removal as revocation.

## Release-Notes Text

The following text is intended to be copied verbatim into the release notes.

> Task admission is durable when a database is configured: startup recovers
> queued canonical Runs, while dispatch remains per-process. Without a database,
> admitted tasks are lost on restart. Memory write-authority enforcement
> (ADR-057) is active at every
> memory store boundary — deployments run agent-managed by default and can set
> `system_managed` to strip agent write authority — but read-path gating,
> hybrid per-block tags and denial events are not wired, and no product-level
> E2E proves a denied write yet. The built-in Canvas worker ships and advances
> jobs durably; the Design Studio product E2E over it (#773) is still pending.
> Canvas publish/export is governed at `/v2/canvas` (png/webp/jpg/html/pptx
> where configured; pdf/svg are explicitly unsupported), while print-on-demand
> and external destinations are not implemented. The mounted Canvas data
> routes are unconfigured in the default shipped service and return `503`.
> Design Studio can discover resources and select artifact modes, but visual
> generation and editing/preview still need wired providers. Conductor can run
> in degraded mode when optional services are unavailable. The generic Workspace
> backlog control plane (#82) ships as durable state — BacklogItems with
> fenced claim/lease semantics and campaign operator policy over SQLite —
> but has no PostgreSQL BacklogItem backend yet (Projects-PostgreSQL
> deployments keep items in-process), and no shipped service converts campaign
> selections or claims into canonical Runs autonomously; work still starts
> through tasks, schedules, and agent/operator action. Entra group-gated JIT
> provisioning (#492) gates account creation only; removing a user from an
> eligible group does not revoke an already-provisioned account's permissions.
