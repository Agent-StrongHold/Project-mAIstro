---
id: ADR-113026-8c41
title: "Evolution background actor and runtime ownership"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-11-30
accepted: 2026-12-01
substrate:
  - maistro-engine#ADR-093
  - maistro-engine#ADR-088
  - maistro-engine#ADR-068
implements: []
related:
  - maistro-engine#SPEC-207
  - maistro-engine#SPEC-208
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
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_generations_link_by_the_canonical_dependency_edge
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_approve_all_approves_the_whole_stack
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_approve_prefix_leaves_the_descendant_pending
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_deny_cascades_downward_and_leaves_ancestors_approved
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_node_with_undecided_parent_cannot_be_approved
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_first_decision_wins_on_a_generation_ask
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_cadence_holds_on_a_pending_stack_and_continues_after_approval
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_rejection_starts_a_fresh_approval_chain
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_pending_stack_survives_a_process_restart
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_generation_head_recovery_searches_past_the_first_recent_page
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_a_rejected_head_is_not_resurrected_after_a_restart
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_rejection_correction_rides_the_next_generation_provenance
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_attention_surfaces_the_pending_stack_as_one_decision
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_generation_decision_routes_require_an_actor_and_map_failures
  - packages/hive-conductor/backend/tests/test_evolution_generation_stack.py::test_approve_all_route_and_unstarted_stack_listing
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
  AC-10: '@flat/hive-conductor/services.evolution'
  AC-11: '@flat/hive-conductor/services.evolution_graph'
  AC-12: '@flat/hive-conductor/services.evolution_generations'
  AC-13: '@flat/hive-conductor/services.evolution_generations'
  AC-14: '@flat/hive-conductor/services.evolution_generations'
  AC-15: '@flat/hive-conductor/services.evolution_generations'
  AC-16: '@flat/hive-conductor/services.decision_stream_registry'
  AC-17: '@flat/hive-conductor/services.evolution'
  AC-18: '@flat/hive-conductor/services.evolution'
  AC-19: '@flat/hive-conductor/services.evolution'
  AC-20: '@flat/hive-conductor/services.evolution'
  AC-21: '@flat/hive-conductor/services.evolution_graph'
  AC-22: '@flat/hive-conductor/services.attention'
  AC-23: '@flat/hive-conductor/routes.evolution'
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

> **Amended 2026-12-13 (#2870).** The owner's superseding decision (issue
> #1867, comment of that date) replaces the ``svc-evolution-cadence`` service
> charter with the user's **Workshop Agent** as the background actor: the one
> persistent Workspace Agent of the owning Workspace (#1037), principal
> ``workspace-agent:<workspace_id>``, acting under delegated authority the
> Workspace owner grants as canonical scope data. The charter mechanics
> (enumerated capability grants read deny-wins through
> ``resolve_project_authorization`` at startup and every tick), the fail-closed
> decision table, the separated manual/cadence readiness fields, and the
> canonical-admission posture are unchanged; only the actor source and the
> status vocabulary changed. Sections below record the amended decision; the
> pre-amendment charter history is kept in the history list. The amended
> cadence-readiness vocabulary is pinned as **AC-10** below, newly claimed and
> proven with #2870 so the rewritten decision closes its own evidence gap, and
> the same change's stacked dependent-generation contract is recorded as
> Decision §6 with its **AC-11**…**AC-23** decision-table criteria.

## Context

The Evolution service provides a background cadence that periodically runs evolution cycles. Pre-charter, `run_loop` invoked `_run_one_cycle()` with no actor, so canonical admission failed closed on every tick (`require_admitted_actor`), the cadence re-attempted the guaranteed-impossible admission every 300 seconds, and no principal source existed for unattended execution. Issue #1867 reserved that contract to the owner: no implementation was authorized to invent a principal, fall back to an actor, or reuse Conductor's task-service identity.

On 2026-12-01 the repository owner issued the ruling this ADR records (issue #1867 comment 7297349897, relayed by the fleet assistant on direct instruction, 2026-11-30): **Option B — capability-enumerated least privilege**. The Evolution cadence is chartered as a dedicated task-scoped service principal, `svc-evolution-cadence`, and the previously drafted version of this document (which recorded the unchartered implementation as if approved) was rejected as written and reworked to record the charter. The owner's hierarchical least-privilege framing is standing policy for all future service actors.

## Decision

### 1. The cadence actor is the user's Workshop Agent under delegated authority

The unattended Evolution cadence admits work only as the owning Workspace's
persistent Workshop Agent — principal ``workspace-agent:<workspace_id>``
(#1037, ADR-092326-7ed7) — the user's personal mAIstro acting under delegated
authority. The Conductor task-service principal (``maistro_service_principal``)
is not Evolution authority and is not reused; no new principal source is
minted. The principal sits inside the owner's hierarchical scope lattice,
nested under the user's limits:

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

- **Charter rows**: the delegation is ordinary canonical scope data configured by the Workspace owner — the enumerated capability grant carried by one `canonical_project_memberships` row on the target Workspace's Root Project, granted to the agent's deterministic `workspace-agent:` principal. No new principal source is implemented.
- **Forwarding**: `run_loop` resolves the charter at startup and re-resolves it before every tick, then forwards the chartered `actor_principal_id` — never `None` — to `_run_one_cycle`.
- **Revocation**: removing or disabling the membership row fails the next tick closed with an honest reason and stops the cadence (no admission attempt, no Run). Re-chartering takes effect on the next process start, when the cadence is scheduled again.
- **Manual independence**: manual requests with a valid human actor are admitted exactly as before, with or without delegated agent authority. The two provenance sources are reported separately and never conflated: `execution_available`/`availability`/`availability_reason` stay engine+domain readiness (manual eligibility, the Run Cycle control), while `cadence_authorized`, `cadence_authority` (stable tokens `agent-authorized` / `no agent authority`), `cadence_authority_reason`, and `cadence_principal` carry the background authority answer on `/status`. Cadence readiness reports `agent-authorized` only while the Workshop Agent's delegated authority exists for the Workspace; otherwise `no agent authority` — never an executable claim while every tick would be refused.
- **No impossible retries**: a cadence that cannot resolve valid authority does not start (or stops, mid-loop). The pre-charter every-tick retry of a guaranteed-impossible admission is gone.
- **Required tests**: the decision-table cases below are pinned through the real paths — real charter rows, real `resolve_project_authorization`, real canonical admission — with no actor-injecting autouse fixtures, no admission bypasses, no invented principals, and no task-service identity reuse.

### 4. Canonical Run provenance and recovery

Each chartered cycle still delegates to `run_canonical_evolution_cycle`, which creates one canonical Run through the canonical engine Container; the chartered principal is the Run's `actor_principal_id`, scoped to the chartered Workspace/Project. The Invocation service remains the sole dispatch/replay/usage authority and no Evolve-private execution authority is created. Recovery keeps restoring the exact durable domain a stranded Run was admitted against; an admitted Run that later fails is a Run failure with its chartered provenance intact.

### 5. Runtime ownership

- The `run_loop` background task and Evolution domain state remain owned by the `_EvolutionService` singleton, bracketed by the application lifespan (`start_evolution`/`stop_evolution`).
- The charter is owned by the repository owner (front matter `owners`); it is configured as canonical scope data, read-only to the service.
- Model authority is untouched: the cadence's LLM calls resolve the operator-declared model.chat Binding in the chartered Run's NodeContext scope; a charter grants no Binding or credential.

### 6. Stacked dependent generations and the cadence gate

Generations of one Evolution population are dependent canonical Runs:
generation N is admitted as a canonical child of generation N−1's Run through
the canonical ``parent_run_id`` edge, filed beneath the terminal parent — no
second ledger, no Evolve-private store. The pending human decision is durable
canonical state derived from those edges (``GenerationStack``) plus the shared
decision stream; ``_last_run_id`` is process memory only, recovered on restart
as the newest completed evolve Run (a bounded newest-first scan) so the stack
still surfaces and still holds the gate, while a rejected head is never
resurrected: a denial ends the chain permanently and the next cycle roots a
fresh chain. The decision table:

- **Approve all** — every undecided generation approved; the Agent continues.
- **Approve a prefix** — later nodes stay pending until each parent is
  decided; a node is approvable only when every ancestor is approved.
- **Deny** — auto-denies every undecided descendant, each carrying the
  rejection reason as the Agent's correction (a declared durable cycle input,
  ``evolve_rejection_correction``, on the next generation), and leaves
  approved ancestors untouched.
- **First decision wins**; re-decision is refused.
- Every decision is recorded once on the shared decision stream with exact
  Run correlation and an audit event; the undecided stack surfaces as one
  Attention item (the #2885 presentation is out of scope here).

While the stack has an undecided node the cadence holds: the tick admits
nothing and records an honest ``generation_gate`` reason — the same
no-impossible-retries contract as the authority gate — and a recorded
decision resumes the cadence on a later tick.

### 7. Implementation scope of this acceptance

The owner's ruling unblocks #1867 implementation and #51 convergence and closes the blank-principal admission hole. Landed with this ADR: the charter resolution and forwarding in `services/evolution.py`, the separated cadence-authority status fields (`/status` and the not-started fallback in `routes/evolution.py`), and the decision-table test suite (`test_evolution_cadence_charter.py`, inventory note `docs/testing/inventory-notes/1867-evolution-cadence-charter.md`). The decision issue's release boundary holds: no release-scope change, no new principal source, no weakening of canonical admission, no rebuild of Evolution recovery. Further changes to the background actor or runtime ownership require an update to this ADR.

## Interface

- `services.evolution.evolution_cadence_principal_id(workspace_id)` — the delegated principal id (`workspace-agent:<workspace_id>`), the actor the cadence resolves and forwards.
- `services.evolution.EVOLUTION_CADENCE_GRANTS` — the exhaustive capability set the delegation must carry.
- `_EvolutionService._resolve_cadence_actor()` — delegated-authority resolution; `(actor, reason)`, fail-closed on every unresolvable state.
- `/v1/evolution/status` gains `cadence_authorized`, `cadence_authority` (`agent-authorized` / `no agent authority`), `cadence_authority_reason`, and `cadence_principal`; `execution_available`, `availability`, `availability_reason`, and `running` keep their engine+domain meanings.

## Decision table

| Scenario | Background authority | Manual actor | Engine/domain state | Expected outcome |
|----------|----------------------|--------------|---------------------|------------------|
| Cadence tick, startup | Absent (no delegation grant) | N/A | Available | No admission attempt; cadence does not start; `cadence_authorized=false` with the `no agent authority` token; no Run, no model call; manual readiness unaffected |
| Cadence tick | Incomplete charter (a listed grant missing) | N/A | Available | No admission attempt; refusal names the missing grant(s); cadence stops; no Run |
| Cadence tick | Charter with a deny on a listed grant | N/A | Available | Deny-wins: same refusal path naming the denied grant; no Run |
| Cadence tick | Foreign-scope charter (different Workspace/Project) | N/A | Available | Charter is read only in this Workspace's Root Project, so a foreign row is invisible and treated as absent; no Run |
| Cadence tick | Valid, in-scope delegation | N/A | Available | Delegated actor forwarded; one canonical Run admitted with `actor_principal_id=workspace-agent:<ws>` in the delegated Workspace; cycle executes through canonical admission |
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
- [x] **AC-10** The amended decision-table vocabulary (#2870): cadence
  readiness carries the stable tokens — `agent-authorized` exactly while the
  Workshop Agent's delegated authority exists for this Workspace (valid
  in-scope delegation: `cadence_authorized=true`, `cadence_principal` is the
  delegated principal, no reason), and `no agent authority` otherwise (absent
  grant, foreign-scope grant) with `cadence_authorized=false`,
  `cadence_principal` unset and an honest reason — while
  `execution_available` keeps its engine+domain meaning for manual requests
  and is never read as a cadence-executable claim
  (`test_absent_charter_yields_no_run_and_honest_cadence_status`,
  `test_foreign_scope_charter_yields_no_run`,
  `test_valid_charter_admits_a_canonical_run_with_chartered_provenance`).

**Stacked dependent generations** — Decision §6's data layer (#2870, section 3;
the Attention presentation of the stack is #2885 under #2828, out of scope):

- [x] **AC-11** Generations are linked by the canonical dependency edge: a
  later generation is admitted as a canonical child of the terminal parent's
  Run — `parent_run_id` on the Run and in provenance — through the real cycle
  path (`test_generations_link_by_the_canonical_dependency_edge`).
- [x] **AC-12** Approve all approves every undecided generation and the Agent
  continues (`test_approve_all_approves_the_whole_stack`).
- [x] **AC-13** Approving a prefix leaves later nodes pending until each
  parent is decided (`test_approve_prefix_leaves_the_descendant_pending`).
- [x] **AC-14** Denial auto-denies every undecided descendant — each carrying
  the rejection reason as the Agent's correction — and leaves approved
  ancestors untouched (`test_deny_cascades_downward_and_leaves_ancestors_approved`).
- [x] **AC-15** A node whose parent is undecided cannot be approved; the
  refusal records nothing (`test_node_with_undecided_parent_cannot_be_approved`).
- [x] **AC-16** The first decision wins on a generation ask; re-decision is
  refused with the recorded outcome
  (`test_first_decision_wins_on_a_generation_ask`).
- [x] **AC-17** The cadence holds on a pending stack — no admission attempt,
  honest `generation_gate` — and a recorded decision resumes it, admitting
  the next generation as a canonical child
  (`test_cadence_holds_on_a_pending_stack_and_continues_after_approval`).
- [x] **AC-18** A rejection ends the chain: the next generation roots a fresh
  approval chain (no `parent_run_id` into the rejected Run) so it is
  approvable on its own
  (`test_rejection_starts_a_fresh_approval_chain`).
- [x] **AC-19** A completed generation awaiting approval survives a process
  restart: the newest completed evolve Run is recovered as the generation head
  from canonical state, so the stack still surfaces and still holds the gate —
  including when ≥25 newer non-Evolution Runs bury the head past the first
  recent-runs page, which the recovery scan paginates by offset
  (`test_pending_stack_survives_a_process_restart`,
  `test_generation_head_recovery_searches_past_the_first_recent_page`).
- [x] **AC-20** A rejected head is not resurrected after a restart; recovery
  answers `None` so the next cycle roots a fresh chain
  (`test_a_rejected_head_is_not_resurrected_after_a_restart`).
- [x] **AC-21** The rejection reason rides the next generation as a declared,
  durable cycle input (`evolve_rejection_correction`), not just a status
  string (`test_rejection_correction_rides_the_next_generation_provenance`).
- [x] **AC-22** The undecided stack surfaces as one Attention decision — not N
  asks — with the decision hrefs
  (`test_attention_surfaces_the_pending_stack_as_one_decision`).
- [x] **AC-23** The generation decision routes fail closed and honestly:
  anonymous 403, unknown run 404, already-decided 409, decided echo 200, and
  approve-all is one route action over the stack
  (`test_generation_decision_routes_require_an_actor_and_map_failures`,
  `test_approve_all_route_and_unstarted_stack_listing`).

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
- 2026-12-13 — Amended (#2870): the owner's superseding decision (issue #1867, comment of that date) replaces the `svc-evolution-cadence` service principal with the user's Workshop Agent (`workspace-agent:<workspace_id>`, #1037) acting under delegated authority; the delegation grant, decision-table semantics, separated readiness fields and canonical-admission posture are unchanged. Implemented in `services/evolution.py` with the decision-table tests updated to the delegation mechanism.
- 2026-12-14 — **AC-10** added and newly claimed: the amendment's new cadence-readiness vocabulary (`cadence_authority` tokens `agent-authorized` / `no agent authority`) is pinned by the same decision-table tests, so the rewritten decision is measured on the ladder instead of standing unproven (the acceptance-state decision mandate). The same round records Decision §6 (stacked dependent generations and the cadence gate, #2870 section 3) with **AC-11**…**AC-23** claimed and proven by `test_evolution_generation_stack.py` — the markers had cited `#2870/…` scenario ids that named no criterion.
