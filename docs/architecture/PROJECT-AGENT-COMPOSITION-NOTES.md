# Project Agent composition (#2556) — implementation notes

> **Owner direction (2026-12-28):** [Core, server and Workshop](CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. This note records what landed in Hive Conductor and is checklist input.

Status: implemented slice; owners #2556 (this note), #1046, #2549, #1048.
Contract: `PROJECT-FIRST-WORKSPACE-COMPOSITION.md` — draft PR #2558
(`fix/project-first-workspace-composition`), **not merged** at implementation
time, so it is not linked as a repo file; the contract quotes below are from
that branch at `288d534fc`.

## What landed

The persistent Workspace Agent can now compose and operate Project widgets
through one authorized service, with no browser automation and no second
authority:

- `packages/hive-conductor/backend/services/project_composition.py` — the
  Project-scoped composition authority. It applies the Home layout contract
  (#1048) at Project scope instead of writing a competing store: same region
  model (`HomeRegion` grew an optional `module` field), same revision/pin/
  writer-settle rules, same error vocabulary. Also owns the Project host's
  first-party module manifest and the durable per-Project module preferences
  (dismiss / more / less), and builds the Agent's composition context: the
  authorized current Project, its visible canonical resource references, the
  manifest, the layout with its revision, and the preferences — nothing from
  any other Project.
- `packages/hive-conductor/backend/routes/project_widgets.py` — the HTTP door
  under `/v1/workspaces/{ws}/projects/{pid}/composition` (get/put/adaptive/
  pin/preferences/context). Fail closed: non-member, missing Project and
  foreign-Workspace Project are the same 404; viewer members read but cannot
  write — the Workspace's own rule, so composition widens no permission.
  `services/authorization.py` carves these paths out of the app-level
  `workspaces.write` gate exactly as Home is carved out: the route-level
  member boundary is the enforcement.
- `services/chat_completion.py` — three Agent tools
  (`project_composition_context`, `compose_project_adaptive`,
  `record_project_module_preference`) bound to the turn's Project context
  (`_chat_project_id`, set from the request at both entry points, never a
  model argument) and re-authorized against canonical persistence on every
  call. The same service call the HTTP route serves, so chat and API land in
  one durable row.
- `services/conversation_sessions.py` + `routes/chat.py` — the durable
  session records the Project its latest turns ran in (optional field, old
  rows keep loading), set only for a Project the owner can compose; the
  turn's own binding is fixed at admission, and stream done-frames carry it,
  so a Project switch mid-stream isolates late messages: the in-flight turn
  keeps writing only the Project it was admitted under, and its frames are
  identifiable by the client now on another Project.

Tests: `docs/testing/inventory-notes/2556-project-agent-composition.md`
(+41 backend node IDs).

## Reconciliation with the dependency chain

#2556 depends on #2551 (contract), #2552 (module registry), #2553 (Project
navigation), #2554 (composition runtime) and #804 (persistent Agent). At the
base commit `5d3ce4e6f`, the canonical Project scope authority already exists
in maistro-core (`maistro.projects`, wired through the Container and consumed
by `hitl_authorization`/`chat_runs`), and the persistent Workspace Agent
(#804/#1037) and the Home composition authority (#1048) are merged; the
#2551 contract text exists only on the unmerged draft PR #2558, and no
versioned module registry (#2552) or Project-tab runtime (#2553/#2554) is
merged. This slice therefore:

1. keys composition off the **canonical** `ProjectScopeStore` (no parallel
   Project identity, no second authorization path) and treats composition as
   presentation, exactly the contract's "Generalize existing Home layout
   authority rather than writing a competing store";
2. publishes a **composition-layer manifest view** of first-party modules
   rather than a registry: module ids are validated against it at the same
   door as every other payload field, and #2552's versioned registry supersedes
   the manifest's `module_id` vocabulary when it lands (the field is additive
   and the validation point is one function);
3. leaves Home (#1048) behavior untouched: `module` is `None` on every Home
   region and Home's default layout, save/compose semantics are unchanged;
4. does not retire any route and adds no navigation (#2274/#2553 own those).

Protocol reconciliation is #2551's explicit decision (A2UI/AG-UI); this slice
adds neither protocol surface nor renderer assumption.

## Not yet proven here

Browser/UI parity, real journey UAT (create Project → compose → invoke →
restart → resume across two Projects) beyond the API/tool/HTTP-level proofs
in the new tests, and frontend consumption remain with #1048/#2549
integration. The issue's DoD excludes browser automation, so these tests
prove the Agent/API surface; #1048 owns the integrated acceptance.
