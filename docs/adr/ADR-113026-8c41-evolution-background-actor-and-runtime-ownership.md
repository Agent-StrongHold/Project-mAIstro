---
id: ADR-113026-8c41
title: "Evolution background actor and runtime ownership"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-11-30
substrate:
  - maistro-engine#ADR-093
  - maistro-engine#ADR-088
implements:
  - maistro-engine#SPEC-207
  - maistro-engine#SPEC-208
related: []
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/hive-conductor/backend/tests/test_evolution_service.py::test_start_evolution_schedules_cadence_when_owner_is_available
  - packages/hive-conductor/backend/tests/test_evolution_service.py::test_start_evolution_does_not_schedule_a_cadence_without_domain_state
  - packages/hive-conductor/backend/tests/test_evolution_service.py::test_stop_evolution_stops_the_recovery_cadence_before_clearing_the_singleton
  - packages/hive-conductor/backend/tests/test_evolution_model_correlation.py::test_missing_actor_cannot_enable_background_cycle
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-11-30
---

# ADR-113026-8c41: Evolution background actor and runtime ownership

## Context

The Evolution service provides a background cadence that periodically runs evolution cycles to improve the system through self-modification. The service must clarify:

- Whether the unattended cadence is enabled and under what conditions.
- Who owns the background actor (the run_loop) and how it is configured.
- The runtime ownership of Evolution domain state (population, tournament, lineage).
- How manual evolution requests interact with the background cadence.
- How the service interacts with the canonical execution engine for Run execution.
- How availability and readiness are reported and what guarantees are provided.

This proposal records the existing implementation as the decision input for the owner-gated decision in #51/#1867; it does not itself accept that decision (front matter `status: Proposed`), and implementation stays blocked on acceptance per §6.

## Decision

### 1. Unattended Evolution execution is retained as blocked (no authorized principal)
The Evolution service runs an unattended cadence via a background asyncio task (`_EvolutionService.run_loop`) that wakes every 300 seconds to attempt an evolution cycle, provided the service is started and execution is available. The cadence is a scheduler, not an admission authority: `run_loop()` invokes `_run_one_cycle()` with no actor, so `run_canonical_evolution_cycle` forwards `actor_principal_id=None` to `create_run()`, and `require_admitted_actor()` fails the admission closed (`ValueError: actor_principal_id is required`). `test_missing_actor_cannot_enable_background_cycle` pins this refusal: no canonical Run is admitted unattended, no model call is dispatched, and the repair must never mint or reuse a service actor (#1867 retained). A scheduled task and an operator-declared model Binding together do not constitute delegated admission authority; authorizing a background principal (its identity, delegation, and scope contract) is explicitly out of scope here and requires a future ADR update per §6.

### 2. Authoritative background actor source and ownership
- **Source**: The background actor is the `run_loop` method of the `_EvolutionService` class in `packages/hive-conductor/backend/services/evolution.py`.
- **Ownership**: The `_EvolutionService` is a singleton managed by the application lifecycle. It is started by `start_evolution()` and stopped by `stop_evolution()`, both called from the Conductor's lifespan context in `packages/hive-conductor/backend/main.py`.
- **Authentication/delegation provenance**: The service obtains its LLM callable via `_build_llm_call()`, which resolves bindings from the canonical engine's `BindingStore` using the operator-declared model.chat Binding in the NodeContext scope. The Invocation service remains the sole dispatch/replay/usage authority.
- **Workspace/Project scope**: The service derives its workspace ID from the canonical engine Container's config (`workspace_id` property). Evolution domain state is scoped to this workspace.

### 3. Manual request readiness versus cadence readiness
- **Manual readiness**: A manual evolution request (POST `/v1/evolution/cycle`) is admitted if the EvolutionService is initialized (`population` and `tournament` non-None) and the canonical engine is available (`execution_available` true). The request uses the HTTP request's actor for LLM calls.
- **Cadence readiness**: The background cadence attempts a cycle only if `execution_available` is true, which requires (readiness alone does not admit a Run; admission additionally requires an actor principal that only the manual path supplies today, per §1):
  - The canonical engine Container is present with a valid `run_store`, `graph_run_store`, and `project_scope_store`.
  - The EvolutionService's domain state (`population` and `tournament`) is initialized (via `initialize_domain_state` or durable restore).
  - No durable restore failure has occurred (`_restore_failed_reason` is None).
- **Capabilities**: No separate capability representation is needed; both paths use the same governed model call seam that respects the operator-declared Binding.
- **Manual actor usability**: A valid manual actor remains usable even if background authority is absent, as manual readiness depends only on engine availability and domain state, not on the background task's state.

### 4. Startup, pre-tick and post-refusal behavior
- **Startup**: `start_evolution()` initializes domain state (or restores from durable store) and starts the recovery cadence. If domain initialization fails, the service logs the error and marks itself unavailable.
- **Pre-tick**: Before each cycle, the run_loop refreshes execution availability. If unavailable, it logs the reason and breaks the loop (stopping further attempts).
- **Post-refusal**: The two refusal classes behave differently, and the distinction is part of the pending owner decision (deliverable 4 of #1867):
  - *Engine or domain-state refusal* (checked by `_refresh_execution_availability` before each tick and again inside `_run_one_cycle_locked`): the service sets `execution_available` to false and records the reason in `_availability_reason`; on the cadence's next availability check `run_loop` breaks. This class does not repeatedly attempt a guaranteed-impossible cycle.
  - *Actor refusal at canonical admission* (the unattended case in the current release): with engine and domain state available, every tick still calls `_run_one_cycle()` with no actor, so `create_run()` raises `ValueError("actor_principal_id is required")` via `require_admitted_actor`. `run_loop` catches the failure, logs it, and records `last_cycle_error`; `running` and `execution_available` stay true (`execution_available` reflects engine+domain readiness only) and the cadence re-attempts at the next 300-second tick — fail-closed every time (no Run minted, no model call), but the loop does keep retrying the currently guaranteed-impossible admission. Whether unattended ticks must back off or stop instead of retrying is decision deliverable 4 of #1867 and remains open until this ADR is accepted.

### 5. Canonical Run provenance and recovery
- The EvolutionService does not create a private execution authority. Each evolution cycle delegates to `run_canonical_evolution_cycle` in `packages/hive-conductor/backend/services/evolution_graph.py`, which creates a canonical Run using the canonical engine Container.
- The authorized actor/scope from the governing Binding is preserved in the NodeContext passed to the Graph execution.
- Recovery honors the authorized actor/scope: the recovery resolver reads the same Container to admit work, and the EvolutionService's domain state (population/tournament) is restored from durable storage or reinitialized, ensuring the recovered process does not fabricate a fresh population as the domain a stranded Run was admitted against.

### 6. Implementation owner and follow-on scope
- **Implementation owner**: '@BlakeMatthews-dev'
- **Follow-on scope**: Any changes to the Evolution background actor or runtime ownership must be approved via an update to this ADR. Implementation tasks that modify the background actor, domain state ownership, or readiness contract are blocked on acceptance of this ADR.

## Interface

No new public interfaces are introduced by this decision. The existing public interfaces are:

- `packages/hive-conductor/backend/services/evolution.py`:
  - `start_evolution() -> None`
  - `stop_evolution() -> None`
  - `get_evolution_service() -> _EvolutionService`
  - `_EvolutionService.run_loop() -> None` (internal background task)
  - `_EvolutionService.execution_available` (bool)
  - `_EvolutionService._availability_reason` (str | None)

## Decision table

| Condition | Background authority | Manual actor | Engine/domain state | Expected outcome |
|-----------|----------------------|--------------|---------------------|------------------|
| Unattended cadence tick | Absent (current release: `run_loop` forwards no actor) | N/A | Available | Admission refused fail-closed at `create_run` (`require_admitted_actor` raises) on every tick; no Run spawned, no model call; error logged and `last_cycle_error` set; `running` and `execution_available` remain true; cadence re-attempts at the next 300-second tick (back-off policy is decision deliverable 4, open) |
| Unattended cadence tick | N/A | N/A | Unavailable (engine or domain state) | No admission attempt: availability refresh sets `execution_available` false with `_availability_reason`; cadence stops |
| Unattended cadence tick | Present, owner-approved and forwarded as the actor | N/A | Available | Not reachable in the current release (requires the future ADR update per §6); must yield a properly scoped canonical Run or a fail-closed refusal — exact semantics to be fixed at acceptance |
| Manual request | N/A | Present | Available | Evolution cycle admitted, canonical Run spawned with request actor |
| Manual request | N/A | Present | Unavailable | No Run spawned, returns 503 with `_availability_reason` |
| Manual request | N/A | Absent | Available | No Run spawned, returns 401/403 (authentication failure) |
| Admitted Run later fails | Present/N/A | N/A | Available at admission | Run marked FAILED, `last_run_status` updated, `last_cycle_error` set, `_availability_reason` unchanged if due to executor error |

## Acceptance criteria

Layered contracts per [`engine#ADR-032`](ADR-032-contracts-as-acceptance-criteria.md):

- **Orchestration layer**: The EvolutionService singleton is correctly started and stopped by the application lifespan. The background `run_loop` task is scheduled only when the service is started and execution is available.
- **Behavioral layer**: 
  - Unattended cadence never yields a canonical Run: even with execution available and domain state initialized, admission fails closed because no actor principal exists for the background task (retained per §1, pinned by `test_missing_actor_cannot_enable_background_cycle`).
  - Manual evolution requests yield a canonical Run when execution is available and domain state is initialized, using the request actor.
  - When execution is unavailable (missing engine or domain state), both unattended cadence and manual requests return an honest failure status without spawning a Run.
  - An admitted Run that later fails (e.g., due to executor error) is recorded as a Run failure, and the EvolutionService updates its `last_run_status` and `last_cycle_error` accordingly.
- **Release/layer boundary**: This ADR does not change the release scope, security policy, or implementation of Evolution/recovery beyond documenting the existing contract.

## History

- 2026-11-30: Proposed as the decision input for the #1867 owner-gated decision by documenting the existing Evolution background actor and runtime ownership contract.