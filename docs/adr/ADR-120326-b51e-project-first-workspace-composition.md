---
id: ADR-120326-b51e
title: "Project-first Workspace composition — canonical Projects are the primary surface, modules are capabilities, and no second UI authority exists"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-03
accepted: 2026-12-03
substrate:
  - maistro-engine#ADR-081226-9944
  - maistro-engine#ADR-081426-b1d3
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-081226-6e34
  - maistro-engine#ADR-091626-ba4f
implements: []
related:
  - maistro-engine#ADR-061
  - maistro-engine#ADR-062
  - maistro-engine#ADR-070426-3a1f
  - maistro-engine#SPEC-277
  - maistro-engine#SPEC-100126-c041
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
tests:
  - tests/test_project_first_workspace_contracts.py
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-03
    reason: draft implementation contract opened as PR #2558 against develop
  - status: Accepted
    date: 2026-12-03
    reason: owner decision recorded verbatim in issue #2551 (2026-11-28); delivery children #2552-#2557 opened against it
---

# ADR-120326-b51e: Project-first Workspace composition

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) sets where this work lands. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. This composition model is implemented in the new stack.

## Context

The Workspace is the fourth product surface (after the three Conductor attempts), and it
has accumulated a subsystem-shaped navigation: permanent Goals, Runs, Backlog, Approvals,
Capabilities and Design Studio destinations that mirror backend machinery instead of the
user's work. The owner ruled on 2026-11-28 (issue #2551, epic #1046, milestone M3 #7):

> Primary tabs/pages are canonical Projects, not subsystem destinations. Workspace selector
> and Home provide shared context. Project is domain-neutral, not a mandatory type or
> predetermined page set. Modules are reusable capabilities; widgets are configured
> representations; tools are governed operations; editors/inspectors are contextual
> expansion modes. One persistent Workspace Agent can compose within authorized Project
> context. No second UI application or domain authority.

The canonical model already has the container this decision needs. ADR-081226-9944 fixes
`Workspace → Root Project → Project[]` as the product hierarchy, with Projects holding
Goals, Graphs, Runs, Sessions, Artifacts and Policies; ADR-081426-b1d3 fixes the Project
scope tree and its access rules; ADR-081226-a66b fixes `Run → NodeRun → Attempt`;
ADR-081226-6b46 fixes `Capability → Provider → Binding → Invocation`; ADR-081226-6e34
fixes scoped grants with deny-wins. The gap was presentation: nothing said which surface
is primary, what a module/widget/tool *is* on that surface, or who may compose what.
Two prior directions are also on record and must be reconciled rather than silently
superseded:

- The two Workspace cutover plans
  ([WORKSPACE-CUTOVER-PLAN.md](../architecture/WORKSPACE-CUTOVER-PLAN.md) and
  [WORKSPACE-CUTOVER-FINISH-PLAN.md](../architecture/WORKSPACE-CUTOVER-FINISH-PLAN.md))
  govern the Conductor→Workspace convergence at the seam level (principal, routes, typed
  client, audit, effects). They are authority for those seams; this decision adds the
  composition layer and corrects their remaining subsystem-page implications.
- ADR-070426-3a1f (Proposed) and SPEC-277 (Proposed) propose adopting the A2UI
  declarative UI protocol. Both remain unratified. This decision resolves their
  relationship to Project-first composition explicitly (below), not by assumption.

## Decision

1. **Primary tabs/pages are canonical Projects.** Every primary navigation destination
   renders one authorized Project of the active Workspace; Home renders Workspace-wide
   authorized projections; the Workspace selector is separate from Project navigation.
   Project is domain-neutral: no mandatory project type, no predetermined page set, no
   capability rail. There are no permanent Goals/Runs/Backlog/Approvals/Capabilities/
   Design Studio navigation destinations; specialized editing environments are contextual
   hosts inside a Project, not sibling products.
2. **Modules, widgets, tools have exactly one meaning each.** A *module* is a reusable
   first-party capability with a stable identity and version. A *widget* is a configured
   presentation instance of one module representation inside one Project composition —
   presentation state only, never a domain object. A *tool* is a governed operation that
   resolves to an existing canonical capability or authorized service; UI, Agent and API
   share that one authority. Composition writes flow through one authorized service;
   nothing in the UI layer becomes a second execution, storage or authorization authority.
3. **The persistent Workspace Agent composes inside authorized Project context.** Agent
   edits obey the same authorization and pin boundaries as user edits: unpinned regions
   only, explicit revision conflicts, no silent overwrite, no permission widening.
4. **Composition state is durable, revisioned, presentation-scoped.** A composition binds
   widget instances (module id/version, representation, resource reference, validated
   configuration, position/size, pin) to canonical Project resources. Multiple widget
   instances may reference the same canonical object with independent configurations.
   Personal vs shared layout ownership is decided in the composition contract
   ([PROJECT-FIRST-WORKSPACE-COMPOSITION.md](../architecture/PROJECT-FIRST-WORKSPACE-COMPOSITION.md))
   before production persistence changes.
5. **A2UI and AG-UI protocol adoption is resolved explicitly.** A2UI transient surfaces
   are session payloads, never durable composition authority: a durable Project
   composition is engine-native state under this contract. ADR-070426-3a1f / SPEC-277
   remain on their own review track; if that track accepts A2UI later, it enters as an
   interaction adapter below this contract, not as a competing composition store.
   AG-UI is likewise an interaction transport, not execution or composition authority.
   No renderer/catalog is invented and no protocol implementation is assumed to exist.
6. **The owner's original design is the acceptance reference.** The original owner HTML
   is preserved byte-for-byte as a versioned, reference-only asset
   ([rooted-craft-co.html](../product/reference/rooted-craft-co.html)); production
   proves actual canonical state, visual regression and end-to-end actions instead of its
   simulated fixtures. The owner design is not replaced with a new template.
7. **Migration is inventory-first, deletion-last.** Every production module/route carries
   a migration row (owner issue, existing functionality, release/security disposition,
   contextual entry, deletion proof) in
   [PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md](../architecture/PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md).
   No route is deleted before its replacement behavior lands and proves itself; the
   shrink-only retirement ledger and route inventory keep governing deletions (#2274).

### Reconciliation of prior records

- **ADR-091626-ba4f (Accepted)** — the first-party bundled design system remains the
  token/component authority; Project-first surfaces consume it unchanged. No conflict:
  ba4f governs *how* the Workspace looks; this ADR governs *what the surface is*.
- **ADR-070426-3a1f / SPEC-277 (both Proposed)** — deliberately not substrates: an
  Accepted decision may not rest on Proposed authority (citation gate #374). Their
  protocol question is resolved by decision 5 and stays on its own track.
- **Workspace cutover plans** — seam contracts (one principal, default-deny routes, typed
  client, durable audit, durable effects) are untouched; each plan now carries an
  amendment notice deferring page-shape authority to this ADR.
- **INTEROP-ONTOLOGY-v1** — composition/widget instance is a presentation projection of
  canonical concepts; it adds no canonical identity, so the ontology v1 freeze is
  unaffected (a projection note is recorded there).
- **FEATURE-PARITY-MATRIX** — remains the entry-point traceability record; its UI-column
  semantics are annotated, not rewritten.

## Consequences

- Delivery children own implementation: #2552 (module registry), #2553 (Project
  navigation), #2554 (composition runtime), #2555 (module extraction), #2556 (agent
  composition), #2557 (conformance); integrated acceptance #1048, UAT #2549, retirement
  #2274. This ADR owns the contract, not the implementation.
- The concrete composition contract (identity model, lifecycle, ownership, conflicts,
  offline/denied behavior, restoration, first-party/extension boundary) lives in
  [PROJECT-FIRST-WORKSPACE-COMPOSITION.md](../architecture/PROJECT-FIRST-WORKSPACE-COMPOSITION.md)
  and its spec record
  [SPEC-120326-b51f](../specs/SPEC-120326-b51f-project-first-workspace-composition-contracts.md).
- Contract merge precedes shell/module migration acceptance; all changes remain subject
  to CI, the cutover seam checks, and the retirement ledger.

## Out of scope

- M9 extension distribution (#967/#968): M3 consumes compatible contracts only; no
  marketplace, no third-party module loading.
- Any backend authority change: this decision moves no store, scheduler, event authority
  or authorization path.
- Implementing the runtime, registry, or shell (children own those).

## Links

- PR: #2558 (draft, superseded by this record's PR)
- Issue: #2551, epic #1046, milestone #7
- Owner decision: #2551 issue body, 2026-11-28
