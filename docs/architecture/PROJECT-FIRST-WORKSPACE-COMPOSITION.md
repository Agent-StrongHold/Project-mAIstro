# Project-first Workspace composition

> **Owner direction (2026-12-28):** [Core, server and Workshop](CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. This composition model is implemented in the new stack.

Decision: **accepted** — [ADR-120326-b51e](../adr/ADR-120326-b51e-project-first-workspace-composition.md).
Concrete contracts: [SPEC-120326-b51f](../specs/SPEC-120326-b51f-project-first-workspace-composition-contracts.md).
Owners: #1046, #2551; UAT #2549; integrated acceptance #1048; retirement #2274.
Milestone: M3 (#7). This is a presentation convergence correction, not a new execution spine.

## Product decision

Primary tabs/pages represent canonical Projects in the active Workspace. Workspace selection is separate; Home is Workspace-wide. The persistent Workspace Agent remains available throughout and understands the authorized current Project. Projects are domain-neutral, not fixed templates or subsystem page sets. Optional starter compositions may suggest modules but must never constrain a Project's future capabilities. No permanent Goals, Runs, Backlog, Approvals, Capabilities or Design Studio navigation destinations. Specialized editing environments are contextual hosts, not sibling products. Account/security utilities may be accessible outside a Project where scope requires it, not as a substitute subsystem rail.

Workspace → Project → composition → widget instance → governed action.
Canonical Workspace, Project, Goal, Agent, Graph, Run, artifact, capability and session authorities remain unchanged (ADR-081226-9944, ADR-081426-b1d3, ADR-081226-a66b, ADR-081226-6b46, ADR-081226-6e34). A widget is a presentation instance, never a domain object. A module provides reusable functionality and one or more representations. A tool is a governed operation; UI, Agent and API use the same authority.

## Identity, lifecycle, and compatibility

Module/representation/instance/configuration/context/action identity, host lifecycle, resource references, versioning, fail-closed compatibility, pins and the agent edit boundary are specified in [SPEC-120326-b51f](../specs/SPEC-120326-b51f-project-first-workspace-composition-contracts.md) (Identity model, Host lifecycle, Composition ownership, Agent composition boundary). Summary of binding rules:

- Module identity is `module_id` + `module_version`; unknown or incompatible versions fail closed. The module registry (#2552) is a presentation registry, not a second capability registry.
- A widget instance is durable presentation state bound to one composition revision; multiple instances may reference the same canonical object with independent configurations.
- Composition queries wait for host context resolution (authenticated principal + authorized Workspace/Project); scope is revalidated server-side on every action; stale client state cannot authorize.
- Expanding a widget (editor/inspector/dialog) preserves resource identity, authorized context, focus and drafts; direct links resolve to canonical context or refuse, they never resurrect retired pages.

## Contract boundaries

- Module registry: stable module ID/version, typed configuration and resource references, supported host/representation IDs, capabilities/actions, required scopes, availability and provenance. Unknown/incompatible versions fail closed. First-party modules in M3; consume compatible #967/#968 contracts without requiring marketplace distribution. Registry is not a second capability registry.
- Composition: durable revisioned presentation state, owner/scope, instance ID, module/version/representation, resource reference, validated configuration, position/size, pin, and optional reason. Multiple distinct instances can reference the same canonical object; each retains its own configuration. Generalize existing Home layout authority rather than writing a competing store.
- Layout ownership: personal by default, with an optional Project-published shared baseline; personalization never edits the baseline; sharing never widens data permissions. Revision conflicts are explicit, with no silent overwrite. Responsive rearrangements are ephemeral unless explicitly saved. (Decided here per the open question in draft PR #2558.)
- User and Agent may add/remove/configure/move/resize through the same authorized service. Agent may only alter unpinned regions; a fully pinned layout is immutable to Agent composition. Pin provenance is stored with the instance.
- Contextual hosting: compact widget, expanded widget, conversation component, inspector, dialog, full-screen editor. Maintain resource identity, authorized context, focus and drafts across transitions.
- Conversation: one persistent Workspace Agent; same canonical conversation/turn/Run identity across quick/full interaction, explicit Project scope where applicable. Late responses after context changes are ignored. Restore authorized Workspace/Project, composition, focus and conversation under #1050/#1822; migrate path preferences with safe fallback.
- Security: declarative validated configuration only; no arbitrary endpoint/method/header/script. A named governed action resolves an existing canonical capability or authorized service; HITL, trust, sandbox, audit, quota and effect boundaries are the canonical ones. Unknown/foreign/denied state is honest. No new external action capability from UI composition.
- Offline/unavailable: honest unavailable widget states; queued local edits are kept and applied on reconnect through the same explicit conflict path. No fake success.
- Protocol decision (explicit, not by assumption): A2UI transient sessions are not persistent composition authority; ADR-070426-3a1f and SPEC-277 remain on their own review track and, if accepted, enter as an interaction adapter below this contract. AG-UI is an interaction transport, not execution or composition authority. No incompatible renderer/catalog is invented and no protocol implementation is assumed to exist.
- Extension boundary: registry interface is stable for a future M9 distribution contract (#967/#968); M3 builds no marketplace, signing or third-party loading.

## Migration and dependencies

| Work | Issue | Dependency |
| --- | --- | --- |
| Architectural contract | #2551 | Existing ontology/security/design contracts |
| First-party module registry | #2552 | #2551, this contract |
| Canonical Project navigation | #2553 | #2551, this contract, #38 |
| Persistent composition runtime | #2554 | #2552, #2553 |
| Contextual module extraction | #2555 | #2554, [migration inventory](PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md) |
| Agent composition | #2556 | #2554, #804 |
| Integrated Home/Project | #1048 | #2554, #2555, #2556 |
| Owner UAT and onboarding | #2549 | shared shell and integrated journeys |
| Per-route retirement | #2274 | merged equivalent module behavior; not final conformance closure |
| Production conformance | #2557 | all required delivery and retirement |

The per-module inventory (owner, existing functionality, release/security disposition, contextual entry, deletion proof) is [PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md](PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md). Inventory rows are planning records, not authority: existing Goals/Run #65, backlog #99, approvals #2278, capabilities #2273, creative #773 and conversation #1822 are sources of functionality, not a reason to maintain permanent routes. Reuse existing components and services. Keep staged Evolve/RSI and Deck security boundaries. Delete old route/nav only after replacement behavior lands; honor the shrink-only retirement ledger and update route inventory. #2274 may retire each proven replacement without waiting for final UAT closure. No route-per-module fallback. No premature route deletion or staged-feature promotion.

## Acceptance and release

Original owner [Rooted Craft Co HTML](../product/reference/rooted-craft-co.html) is the visual and interaction reference, preserved byte-for-byte (Git blob `edf8f77d2ae44e96f8fb4611ac2eac7be1bdfad3`, SHA-256 `c619b13fe28ae87b65fc87d7078391501d3d254161b18abaaf7a0385498bf05b`; asserted by test). Reference only: do not serve as production UI or trust its simulated actions/external font references. Fixture-only content (sample data, simulated ledger/approvals/undo JS, demo persona, Google Fonts links) is identified in [rooted-craft-co-acceptance-reference.md](../product/reference/rooted-craft-co-acceptance-reference.md); deterministic production browser fixtures remain required (#2551/#2557). Production uses canonical data/evidence, not fake timer success or demo persona assumptions. Design direction: contextual greeting/resume, Needs-you inline actions, Goal expansion, suggestions/relevance feedback, persistent Agent status and conversation, unified actor-attributed timeline, contextual artifact inspection.

Required browser evidence (owned by #2557/#1048): create generic Project, compose widgets through user and Agent, pin/resize/configure/remove, same resource in two instances, switch two Projects in same Workspace, restart/restore, quick/full conversation continuity, expand editor and return, approval→canonical Run, artifact provenance, denied/revoked/foreign context, late frames, conflict, offline/unavailable states, desktop/mobile and light/dark visual/accessibility checks. Negative controls must reject arbitrary action/network payloads and subsystem navigation regression.

No closed issue, token integration, component-only test, mock-only/skip/unavailable required scenario or screenshot alone is integrated exit proof. Map AC to merged commit and executable test path. #2557 owns the production gate; #1046 cannot close before required children and integrated UAT. Preserve M1/M2 and scope gates. No new backend authority.
