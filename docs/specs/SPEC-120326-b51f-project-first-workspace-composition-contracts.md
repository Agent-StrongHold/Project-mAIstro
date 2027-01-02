---
id: SPEC-120326-b51f
title: "Project-first Workspace composition contracts — module/widget/tool identity, host lifecycle, composition ownership, and conformance pins"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-03
history:
  - status: Proposed
    date: 2026-12-03
    reason: concrete contract drafted against accepted decision ADR-120326-b51e (issue #2551); ratification is this document's merge review
substrate:
  - maistro-engine#ADR-120326-b51e
  - maistro-engine#ADR-081226-9944
  - maistro-engine#ADR-081426-b1d3
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-081226-6e34
implements:
  - maistro-engine#ADR-120326-b51e
related:
  - maistro-engine#ADR-091626-ba4f
  - maistro-engine#ADR-070426-3a1f
  - maistro-engine#SPEC-277
  - maistro-engine#SPEC-100126-c041
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - tests/test_project_first_workspace_contracts.py
ac-modules:
  AC-1: maistro_registry.validator
  AC-2: '@tool/check-contract-markers'
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-120326-b51f: Project-first Workspace composition contracts

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) sets where this work lands. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. These contracts are implemented in the new stack.

## Finding addressed

ADR-120326-b51e accepts the owner's Project-first decision but leaves the concrete
contracts undesigned: what a module, representation, widget instance, configuration,
context and action *are* (identity and versioning), how hosts lifecycle them, who owns a
composition and what happens on conflicts, denial, offline or restart, and where the
first-party/extension boundary sits. Issue #2551 requires those contracts to be versioned
and cross-referenced before shell/module migration is accepted; children #2552–#2557
implement against them.

## Identity model

| Concept | Identity | Canonical authority | Versioning and compatibility |
| --- | --- | --- | --- |
| Module | stable `module_id` + `module_version` (semver) | module registry (#2552) — a presentation registry, **not** a second capability registry | registry entry declares supported host ids, representation ids, required scopes; unknown or incompatible version fails closed |
| Representation | `(module_id, representation_id)` — e.g. `compact-widget`, `expanded-widget`, `conversation`, `inspector`, `dialog`, `editor` | module registry | a module may add representations in a minor version; removing or breaking one is a major version with a migration note |
| Widget instance | `instance_id` (opaque, durable) inside one composition revision | composition store (#2554) — presentation projection of canonical state | binds `module_id`+`module_version`, `representation_id`, resource reference, configuration, position/size, pin |
| Configuration | typed schema owned by the module; validated at write time by the composition service | module registry schema | unknown fields rejected; schema evolution follows the module's semver; no arbitrary endpoint/method/header/script ever |
| Resource reference | `(kind, canonical id)` pointing at one existing Workspace/Project object (Goal, Run, Artifact, Session, …) | canonical stores (ADR-081226-9944) — composition never mints resources | dangling reference renders an honest empty/denied state; it never silently substitutes another object |
| Context | authenticated principal + authorized Workspace/Project + resolved scope | canonical auth (#38/#1150 access rules, ADR-081226-6e34) | revalidated server-side on every action; stale client state cannot authorize |
| Action | named governed operation resolving to an existing canonical capability or authorized service | `Capability → Provider → Binding → Invocation` (ADR-081226-6b46) | HITL, trust, sandbox, audit, quota and effect boundaries are the canonical ones; composition adds none |

## Host lifecycle

- Hosts are the shell regions that host representations: compact widget, expanded widget,
  conversation component, inspector, dialog, full-screen editor. Hosts contextualize;
  they never re-parent domain objects or fork stores.
- Expanding a compact widget into an editor/inspector preserves resource identity,
  authorized context, focus and in-progress drafts across the transition; returning
  restores the same instance, not a copy.
- Direct links resolve to canonical context and representation or refuse honestly; they
  never resurrect a retired subsystem page.
- Module unload/upgrade keeps the widget instance record and renders an explicit
  unavailable state; instance removal is an explicit composition edit with a revision.

## Composition ownership, conflicts, and state behavior

- **Ownership scope.** Layout ownership is *personal by default*; a Project may publish a
  *shared baseline composition* that members can personalize. Personalization overrides
  the baseline without editing it; editing the shared baseline requires Project-scoped
  manage permission. Sharing a composition never widens data permissions: the consumer's
  own authorization is evaluated on every render and action.
- **Revisions.** Every persisted composition edit produces a new revision (last-writer
  wins is not silent): if a consumer's base revision is stale, the write is rejected with
  an explicit conflict the user or Agent must resolve; nothing overwrites invisibly.
- **Pins.** A pinned widget instance is fixed: position/size/removal by the Agent is
  refused; by a user with permission it is an explicit edit. A fully pinned composition is
  immutable to Agent composition. Pin provenance (who set it, optional reason) is stored.
- **Responsive rearrangement** is ephemeral unless explicitly saved as a revision.
- **Offline / unavailable.** When the composition service or a module's backing capability
  is unreachable, widgets render an honest unavailable state; queued local edits are kept
  explicitly ("kept, will run when it's back") and applied on reconnect through the same
  conflict path. No fake success, no silent local authority.
- **Denied / revoked / foreign.** A widget whose resource the principal can no longer
  read renders a denied state; a widget referencing another Workspace/Project object
  without authorization renders foreign, never a copy; revocation takes effect on the
  next server-side revalidation, and the client may not self-restore.
- **Session restoration.** Restart/restore brings back authorized Workspace, Project,
  composition revision, focus and conversation continuity under the existing restoration
  contracts (#1050/#1822); un-restorable pieces are named as not restored. Path
  preferences migrate with a safe fallback; retired page paths are not restored as pages.

## Agent composition boundary

- One persistent Workspace Agent (#804) composes through the same authorized composition
  service as the user — same service, same validation, same revisions, same audit.
- The Agent may add/remove/configure/move/resize unpinned instances within the authorized
  Project context; it may not touch pinned instances, escalate its own scopes, mint
  resources, or compose in a context it cannot read.
- Agent edits are attributed in composition history like user edits; late Agent frames
  that arrive after a context switch are ignored, not applied.

## Conversation and interaction protocols

- Quick and full interactions share the same canonical conversation/turn/Run identity;
  explicit Project scope attaches where the conversation is Project-scoped.
- A2UI surfaces (if ADR-070426-3a1f / SPEC-277 are accepted by their own track) are
  transient session payloads rendered inside a conversation component; they never become
  durable Project compositions. AG-UI is an interaction transport; neither protocol is
  execution or composition authority, and neither is assumed to be implemented today.

## Global utilities and direct links

- Account/security utilities (profile, credentials, elevation, audit of own sessions) are
  reachable outside a Project where their scope requires it — as utilities, never as a
  subsystem page rail and never as a substitute Project.
- Direct links to retired subsystem routes are not resurrected: they resolve to the
  canonical Project context carrying the equivalent capability, or refuse with guidance.
  There is no route-per-module fallback.

## First-party / extension boundary

- M3 ships first-party modules only, developed in-repo, released through the normal CI
  gates. The module registry interface is designed so a future extension contract
  (#967/#968, M9) can introduce externally distributed modules without changing the
  composition, authorization or canonical-resource contracts; M3 does **not** build
  marketplace distribution, signing for external publishers, or third-party loading.
- The boundary line: registry *interface* is stable; *distribution* is out of scope.

## Conformance pins (machine-readable)

```yaml
# contract-pins: asserted by tests/test_project_first_workspace_contracts.py.
canonical_authorities_unchanged:
  workspace: ADR-081226-9944
  project: ADR-081426-b1d3           # #38/#1150 access rules
  goal_agent_graph_run: ADR-081226-a66b   # Goal -> Graph -> Run -> NodeRun -> Attempt
  capability_chain: ADR-081226-6b46       # Capability -> Provider -> Binding -> Invocation
  authorization: ADR-081226-6e34          # scoped grants, deny-wins
composition_store_is: presentation-projection   # never a second domain store
protocol_decision:
  a2ui: transient-session-payload-only      # ADR-070426-3a1f / SPEC-277 on own track
  ag_ui: interaction-transport-only
agent_boundary: same-service-same-authz-unpinned-only
layout_ownership_default: personal-with-publishable-shared-baseline
migration_rule: inventory-first-replacement-proven-deletion-last
# implementation children are bare issue numbers (a "#" would start a YAML comment)
implementation_children: [2552, 2553, 2554, 2555, 2556, 2557]
```

## Acceptance criteria

System-level criteria, checked by `scripts/check-ac-state.py`. The
document-contract coverage above (identity model, host lifecycle, ownership,
protocols, utilities, extension boundary) is carried on the ADR-032 axis: the
records declare `contracts:` kinds and the suite carries the marked evidence
for exactly those kinds (AC-2).

- [x] **AC-1** The composition contract set is valid, active-authority
  governance: both records validate under the registry schema, every governing
  citation of the accepted decision (`substrate`/`implements`) resolves to
  active authority, and no Proposed record is relied on as decision
  authority.
- [x] **AC-2** Every contract kind the records declare is evidenced: each
  `contracts:` entry has at least one runnable test carrying that kind's
  marker, per the ADR-032 cross-check.
- [ ] **AC-3** Modules, widgets and tools composed on production surfaces carry
  the identity model (module/representation/instance/configuration/resource
  reference/context/action), the host lifecycle with contextual expansion and
  restoration, ownership scope with revision-conflict and offline/denied
  behavior, and fail-closed version compatibility — enforced by the
  conformance suite against the pin block above.
  <!-- ac-state: unproven AC-3 - proven by the delivery children #2552-#2557 (the conformance suite is #2557); this issue owns the contract, not the implementation -->

## Test plan

| Test | Type | Covers |
|---|---|---|
| `tests/test_project_first_workspace_contracts.py::test_registry_records_validate_and_cite_active_authority` | unit | AC-1 (`@pytest.mark.ac`) |
| `tests/test_project_first_workspace_contracts.py::test_declared_contract_kinds_are_evidenced` | unit | AC-2 (`@pytest.mark.ac`) |
| `tests/test_project_first_workspace_contracts.py::test_conformance_pins_match_canonical_authorities` | unit | conformance pins vs canonical authorities (boundary evidence) |
| `tests/test_project_first_workspace_contracts.py::test_owner_html_is_byte_identical_reference` | unit | decision 6 of the ADR — versioned acceptance reference |
| `tests/test_project_first_workspace_contracts.py::test_acceptance_reference_identifies_fixture_only_content` | unit | fixture-only content of the acceptance reference |
| `tests/test_project_first_workspace_contracts.py::test_migration_inventory_rows_carry_required_dispositions` | unit | #2555 migration contract |
| `tests/test_project_first_workspace_contracts.py::test_cutover_plans_carry_project_first_amendment` | unit | reconciliation notices |
| `tests/test_project_first_workspace_contracts.py::test_contract_cross_references_children_and_governing_records` | unit | cross-references and no-second-authority statements |

## Dependencies

- ADR-120326-b51e (accepted) is the decision this spec concretizes.
- Children #2552–#2557 implement; none may land a competing store, execution or
  authorization authority.

## Out of scope

- Extension distribution (#967/#968, M9), any backend authority change, and the
  implementation of the runtime/registry/shell itself.

## Links

- PR: (this change)
- Issue: #2551, epic #1046
- Decision: ADR-120326-b51e
