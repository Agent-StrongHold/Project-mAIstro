---
id: ADR-113026-8c41
title: "Evolution background actor and runtime ownership"
repo: maistro-server
kind: adr
status: Accepted
created: 2026-11-30
accepted: 2026-12-01
substrate:
  - maistro-server#ADR-093
  - maistro-server#ADR-088
  - maistro-server#ADR-068
implements: []
related:
  - maistro-server#SPEC-207
  - maistro-server#SPEC-208
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_absent_charter_yields_no_run_and_honest_cadence_status
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_valid_charter_admits_a_canonical_run_with_chartered_provenance
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_incomplete_charter_names_the_missing_grant
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_foreign_scope_charter_yields_no_run
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_denied_grant_overrides_an_apparent_charter
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_revoked_charter_stops_the_cadence_at_the_next_tick
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_admitted_run_failure_remains_a_run_failure
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_manual_actor_stays_usable_without_a_background_charter
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_unresolvable_charter_without_a_workspace_refuses_fail_closed
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_unresolvable_charter_scope_lookup_failure_refuses_fail_closed
  - packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py::test_unresolvable_charter_authorization_failure_refuses_fail_closed
  - packages/hive-conductor/backend/tests/test_evolution_model_correlation.py::test_missing_actor_cannot_enable_background_cycle
  - packages/hive-conductor/backend/tests/test_evolution_service.py::test_start_evolution_schedules_cadence_when_owner_is_available
  - packages/hive-conductor/backend/tests/test_evolution_service.py::test_start_evolution_does_not_schedule_a_cadence_without_domain_state
  - packages/hive-conductor/backend/tests/test_evolution_service.py::test_stop_evolution_stops_the_recovery_cadence_before_clearing_the_singleton
ac-modules:
  AC-1: '@flat/hive-conductor/services.evolution'
  AC-2: '@flat/hive-conductor/services.evolution'
  AC-3: '@flat/hive-conductor/services.evolution'
  AC-4: '@flat/hive-conductor/services.evolution'
  AC-5: '@flat/hive-conductor/services.evolution'
  AC-6: '@flat/hive-conductor/services.evolution'
  AC-7: '@flat/hive-conductor/services.evolution'
  AC-8: '@flat/hive-conductor/services.evolution'
  AC-9: '@flat/hive-conductor/services.evolution'
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-11-30
  - status: Accepted
    date: 2026-12-01
---

# ADR-113026-8c41: Evolution background actor and runtime ownership

## Context

The Evolution service provides a background cadence that periodically runs evolution cycles. Pre-charter, `run_loop` invoked `_run_one_cycle()` with no actor, so canonical admission failed closed on every tick (`require_admitted_actor`), the cadence re-attempted the guaranteed-impossible admission every 300 seconds, and no principal source existed for unattended execution. Issue #1867 reserved that contract to the owner: no implementation was authorized to invent a principal, fall back to an actor, or reuse Conductor's task-service identity.

On 2026-12-01 the repository owner issued the ruling this ADR records (issue #1867 comment 7297349897, relayed by the fleet assistant on direct instruction, 2026-11-30): **Option B — capability-enumerated least privilege**. The Evolution cadence is chartered as a dedicated task-scoped service principal, `svc-evolution-cadence`, and the previously drafted version of this document (which recorded the unchartered implementation as if approved) was rejected as written and reworked to record the charter. The owner's hierarchical least-privilege framing is standing policy for all future service actors.

## Decision

### 1. The cadence actor is a chartered task-scoped service principal

The unattended Evolution cadence admits work only as `svc-evolution-cadence`, a service persona chartered by the owner. The principal sits at the **task-capability level** of the owner's scope lattice, strictly nested inside every enclosing level's limit:

```
user  >  persistent workspace agent  >  project  >  (repo / surface within project)  >  task capability
```

Least privilege required to perform the task the user asked for, limited by all hierarchical limits.

### 2. The enumerated grant is exhaustive

The charter carries exactly three capabilities, written by the owner as canonical data — a service Persona plus one `canonical_project_memberships` row on the target Workspace's Root Project (testing Workspace / default Project initially):

- `evolution.cycle.admit` — admit Evolution-cycle Runs through canonical admission
- `evolution.domain.write` — mutate Evolution domain state (population, tournament, lineage)
- `binding.invoke(model.chat)` — invoke the operator-declared model Binding via the Invocation service

Everything not listed is denied: user/admin surfaces, membership management, charter or grant self-modification, repo write authority beyond what cycle admission requires, and any capability outside the enumerated list. The cadence validates the grant through `resolve_project_authorization` (deny-wins) before forwarding the actor; missing or denied capabilities void the charter. Canonical admission is unchanged — `require_admitted_actor` still refuses a missing actor, and the chartered actor enters admission exactly the way a manual actor does.

### 3. Mechanics

- **Charter rows**: `canonical_personas` (service persona, configured by the owner) + the `canonical_project_memberships` payload carrying the enumerated capability grant. No new principal source is implemented; the charter is ordinary canonical scope data.
- **Forwarding**: `run_loop` resolves the charter at startup and re-resolves it before every tick, then forwards the chartered `actor_principal_id` — never `None` — to `_run_one_cycle`.
- **Revocation**: removing or disabling the membership row fails the next tick closed with an honest reason and stops the cadence (no admission attempt, no Run). Re-chartering takes effect on the next process start, when the cadence is scheduled again.
- **Manual independence**: manual requests with a valid human actor are admitted exactly as before, with or without a background charter. The two provenance sources are reported separately and never conflated: `execution_available`/`availability`/`availability_reason` stay engine+domain readiness (manual eligibility, the Run Cycle control), while `cadence_authorized`, `cadence_authority_reason`, and `cadence_principal` carry the background authority answer on `/status`.
- **No impossible retries**: a cadence that cannot resolve valid authority does not start (or stops, mid-loop). The pre-charter every-tick retry of a guaranteed-impossible admission is gone.
- **Required tests**: the decision-table cases below are pinned through the real paths — real charter rows, real `resolve_project_authorization`, real canonical admission — with no actor-injecting autouse fixtures, no admission bypasses, no invented principals, and no task-service identity reuse.

### 4. Canonical Run provenance and recovery

Each chartered cycle still delegates to `run_canonical_evolution_cycle`, which creates one canonical Run through the canonical engine Container; the chartered principal is the Run's `actor_principal_id`, scoped to the chartered Workspace/Project. The Invocation service remains the sole dispatch/replay/usage authority and no Evolve-private execution authority is created. Recovery keeps restoring the exact durable domain a stranded Run was admitted against; an admitted Run that later fails is a Run failure with its chartered provenance intact.

### 5. Runtime ownership

- The `run_loop` background task and Evolution domain state remain owned by the `_EvolutionService` singleton, bracketed by the application lifespan (`start_evolution`/`stop_evolution`).
- The charter is owned by the repository owner (front matter `owners`); it is configured as canonical scope data, read-only to the service.
- Model authority is untouched: the cadence's LLM calls resolve the operator-declared model.chat Binding in the chartered Run's NodeContext scope; a charter grants no Binding or credential.

### 6. Implementation scope of this acceptance

The owner's ruling unblocks #1867 implementation and #51 convergence and closes the blank-principal admission hole. Landed with this ADR: the charter resolution and forwarding in `services/evolution.py`, the separated cadence-authority status fields (`/status` and the not-started fallback in `routes/evolution.py`), and the decision-table test suite (`test_evolution_cadence_charter.py`, inventory note `docs/testing/inventory-notes/1867-evolution-cadence-charter.md`). The decision issue's release boundary holds: no release-scope change, no new principal source, no weakening of canonical admission, no rebuild of Evolution recovery. Further changes to the background actor or runtime ownership require an update to this ADR.

## Interface

- `services.evolution.EVOLUTION_CADENCE_PRINCIPAL_ID` — the chartered principal id (`svc-evolution-cadence`).
- `services.evolution.EVOLUTION_CADENCE_GRANTS` — the exhaustive capability set the charter must carry.
- `_EvolutionService._resolve_cadence_actor()` — charter resolution; `(actor, reason)`, fail-closed on every unresolvable state.
- `/v1/evolution/status` gains `cadence_authorized`, `cadence_authority_reason`, and `cadence_principal`; `execution_available`, `availability`, `availability_reason`, and `running` keep their engine+domain meanings.

## Decision table

| Scenario | Background authority | Manual actor | Engine/domain state | Expected outcome |
|----------|----------------------|--------------|---------------------|------------------|
| Cadence tick, startup | Absent (no charter row) | N/A | Available | No admission attempt; cadence does not start; `cadence_authorized=false` with the not-chartered reason; no Run, no model call; manual readiness unaffected |
| Cadence tick | Incomplete charter (a listed grant missing) | N/A | Available | No admission attempt; refusal names the missing grant(s); cadence stops; no Run |
| Cadence tick | Charter with a deny on a listed grant | N/A | Available | Deny-wins: same refusal path naming the denied grant; no Run |
| Cadence tick | Foreign-scope charter (different Workspace/Project) | N/A | Available | Charter is read only in this Workspace's Root Project, so a foreign row is invisible and treated as absent; no Run |
| Cadence tick | Valid, in-scope charter | N/A | Available | Chartered actor forwarded; one canonical Run admitted with `actor_principal_id=svc-evolution-cadence` in the chartered Workspace; cycle executes through canonical admission |
| Cadence tick | Charter revoked between ticks | N/A | Available | Next tick re-reads the charter, fails closed with an honest reason, cadence stops; no Run; `cadence_authorized=false` |
| Cadence tick | N/A | N/A | Unavailable (engine or domain state) | No admission attempt; availability refresh reports unavailable with its reason; cadence stops (pre-existing contract, unchanged) |
| Cadence tick | Charter unresolvable (scope-store failure) | N/A | Any | Fail-closed refusal with the resolution-failure reason; no fallback actor; no Run |
| Manual request | N/A | Present | Available | Admitted with the request actor — independent of any background charter |
| Manual request | N/A | Present | Unavailable | No Run; 503 with the availability reason (unchanged) |
| Manual request | N/A | Absent | Available | No Run; authentication failure (unchanged) |
| Admitted Run later fails | Any | Any | Available at admission | Run terminalized FAILED; `last_run_status`/`last_error` honest; `execution_available` and `cadence_authorized` unchanged by the Run's own failure; chartered or manual provenance preserved on the Run |

## Acceptance criteria

Layered contracts per [`engine#ADR-032`](ADR-032-contracts-as-acceptance-criteria.md).
Every criterion below is owned by this decision and pinned, through the real
paths (real charter rows written through the real membership API, real
`resolve_project_authorization`, real canonical admission), by the
`test_evolution_cadence_charter.py` test named beside it. Each carries a
`@pytest.mark.ac` marker and is anchored to `@flat/hive-conductor/services.evolution`
in the front matter's `ac-modules`, so the Acceptance-state gate measures it on
the same ladder as any spec's criterion.

**Behavioral layer** — `@flat/hive-conductor/services.evolution`:

- [x] **AC-1** Absent charter: no admission attempt, no Run, no model dispatch;
  `cadence_authorized=false` with the not-chartered reason, and
  `execution_available` stays true for manual requests
  (`test_absent_charter_yields_no_run_and_honest_cadence_status`).
- [x] **AC-2** Foreign-scope charter: a charter row in another Workspace is
  invisible here and treated as absent — no Run, and the reason names this
  Workspace (`test_foreign_scope_charter_yields_no_run`).
- [x] **AC-3** Incomplete charter: a missing enumerated capability refuses the
  cadence and names the missing grant
  (`test_incomplete_charter_names_the_missing_grant`).
- [x] **AC-4** Deny-wins: a deny on a listed grant voids an otherwise complete
  charter, and the refusal names the denied grant
  (`test_denied_grant_overrides_an_apparent_charter`).
- [x] **AC-5** Valid, in-scope charter: the chartered actor is resolved and one
  canonical Run is admitted with `actor_principal_id=svc-evolution-cadence` in
  the chartered Workspace through the unchanged canonical admission path;
  `/status` reports `cadence_authorized=true` with the principal
  (`test_valid_charter_admits_a_canonical_run_with_chartered_provenance`).
- [x] **AC-6** Revocation between ticks: `run_loop` forwards the chartered
  actor — never `None` — and the revoked next tick fails closed with an honest
  reason and stops the cadence while the lifecycle flag stands
  (`test_revoked_charter_stops_the_cadence_at_the_next_tick`).
- [x] **AC-7** An admitted Run that later fails remains a Run failure: `FAILED`
  with the chartered provenance intact, `last_run_status`/`last_error` honest,
  and `execution_available`/`cadence_authorized` unchanged by the Run's own
  failure (`test_admitted_run_failure_remains_a_run_failure`).
- [x] **AC-8** Manual independence: a valid human request actor admits a Run
  with no background charter present, and the cadence is still honestly
  unchartered for the same deployment
  (`test_manual_actor_stays_usable_without_a_background_charter`).
- [x] **AC-9** Unresolvable charter: no Workspace configured on the owner, a
  scope-store lookup that fails, or an authorization read that fails each
  refuse fail-closed with the resolution-failure reason — no fallback actor,
  no Run, no model call, cadence not started, manual readiness unaffected
  (`test_unresolvable_charter_without_a_workspace_refuses_fail_closed`,
  `test_unresolvable_charter_scope_lookup_failure_refuses_fail_closed`,
  `test_unresolvable_charter_authorization_failure_refuses_fail_closed`).

**Orchestration layer** (not separately id'd; the service tests named in the
front matter pin it): the cadence is scheduled only when the service is started
and engine+domain execution is available
(`test_start_evolution_schedules_cadence_when_owner_is_available`,
`test_start_evolution_does_not_schedule_a_cadence_without_domain_state`), and
charter authority is resolved at startup and re-resolved every tick (AC-6).

**Guard**: a missing actor still cannot enable a background cycle
(`test_missing_actor_cannot_enable_background_cycle`): the forwarding change
never reintroduces a `None`-actor admission.

**Release/layer boundary**: Evolution UI remains a v1.2 roadmap item (#14/#51);
this charter does not change release scope.

## History

- 2026-11-30 — Proposed: recorded the unchartered implementation as the decision input for #1867; implementation blocked on acceptance.
- 2026-12-01 — Accepted: owner ruling (Option B, capability-enumerated least privilege) reworked this document to record the `svc-evolution-cadence` charter; charter mechanics and decision-table tests landed with the acceptance.
- 2026-12-01 — Acceptance criteria given `AC-1`…`AC-9` ids, `ac-modules` anchors and `@pytest.mark.ac` markers so the taken decision is measured on the ADR → AC ladder (the unresolvable-charter refusal row gained its three tests).
