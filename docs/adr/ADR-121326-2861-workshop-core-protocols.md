---
id: ADR-121326-2861
title: "Workshop core protocols — template store, importer/exporter, widget registry and composition runtime are core contracts; the manifest carries the ui contribution"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-13
accepted: 2026-12-13
substrate:
  - maistro-engine#ADR-120326-b51e
  - maistro-engine#ADR-081226-9944
implements: []
related:
  - maistro-engine#ADR-081226-6e34
  - maistro-engine#SPEC-180
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-core/tests/conformance/test_workshop_conformance.py
  - packages/maistro-core/tests/workshop/test_workshop_consumer.py
  - packages/maistro-core/tests/extensions/test_manifest_inspection.py
  - packages/hive-conductor/backend/tests/test_module_registry.py::test_host_vocabulary_matches_the_manifest_ui_closed_vocabulary
ac-modules:
  AC-1: maistro.protocols.workshop
  AC-2: maistro.extensions.manifest
  AC-3: maistro.workshop.runtime
  AC-4: maistro.workshop.registry
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-13
    reason: implementation contract opened for issue #2861 (epic #2860 owner decisions of 2026-12-13)
  - status: Accepted
    date: 2026-12-13
    reason: owner decisions recorded verbatim in epic #2860 (criteria 3 and the manifest ui contribution); issue #2861 is the delivery child
---

# ADR-121326-2861: Workshop core protocols

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) sets where this work lands. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. These protocols stay in `maistro-core`, are exposed by `maistro-server`, and are rendered by `packages/maistro-workshop`.

## Context

Epic #2860 (owner decisions confirmed 2026-12-13) rules that **core is what every
deployment needs to function — protocols, canonical models, in-memory references,
DI, host, minimal shell — never "legacy"**, and that packages are optional
capability implementing core protocols and contributing UI through a protocol.
Criterion 3 names the contracts: `WorkspaceTemplateStore` /
`WorkspaceImporter` / `WorkspaceExporter`, `WidgetRegistry`, `CompositionRuntime`,
an `ExtensionManifest.ui` contribution, and `WorkspaceLayoutStore` generalizing the
existing `home_layouts` durable layout boundary (#2554) with no parallel
authoritative store.

The composition architecture itself is already decided —
[ADR-120326-b51e](ADR-120326-b51e-project-first-workspace-composition.md) fixes
canonical Projects as primary surfaces, modules as capabilities, and the one
authority split. What was missing is the *core* layer those decisions consume:
hive-conductor holds the only implementations of composition, and its services
are a flat application (`packages/hive-conductor/backend`), not contracts other
packages can implement. The Workshop issues (#2862 shell split, #2863 catalog,
#2864 commerce, #2865 canvas protocols, #2866 patterns) all build on contracts
that did not yet exist.

## Decision

1. **The six Workshop protocols are core.** `WorkspaceTemplateStore`,
   `WidgetRegistry`, `WorkspaceLayoutStore`, `CompositionRuntime`,
   `WorkspaceImporter` and `WorkspaceExporter` are `runtime_checkable` protocols
   in `maistro.protocols.workshop`, re-exported from `maistro.protocols`. The
   canonical models they exchange live in `maistro.workshop.model` — data only,
   closed vocabularies (`HOST_SURFACES`, resource types, region sizes), no
   execution authority: composition stays presentation over the canonical
   `Goal -> Graph -> Run -> NodeRun -> Attempt` chain.

2. **Every protocol has an in-memory reference and durable twins, under the
   conformance discipline.** `maistro.workshop` ships the in-memory references
   and SQLite/PostgreSQL implementations (`workshop.sqlite_store`,
   `workshop.pg_store`). One contract, three legs — memory, SQLite, PostgreSQL —
   in `tests/conformance/`, exactly the generalized suite #892 incubated. The
   composition runtime, importer and exporter are real consumers wired over the
   stores, checked through that wiring, never mocked.

3. **`WorkspaceLayoutStore` is the generalization of the one durable layout
   boundary, not a second store.** It holds the #1048/#2554 contract: one
   scope-keyed row per host (`home:{workspace}` / `project:{workspace}:{project}`),
   a revision counter, the read-back discipline ("a write that did not land is
   not a success"), and loud revision conflicts. hive-conductor's existing
   `services.home_layouts` remains the host's implementation until #2862's split
   moves it; nothing in this change adds a parallel layout authority anywhere.

4. **The manifest carries the `ui` contribution; the registry is populated from
   mounted packages before any layout renders.** `ExtensionManifest.ui` is an
   optional, bytes-only contribution — declared widgets and views, each naming a
   required host surface from one closed vocabulary shared with the module
   registry's hosting vocabulary. The host populates its `WidgetRegistry` from
   exactly the manifests of the packages it mounted (a router that failed to
   mount contributes nothing) before any layout renders; an unknown widget id
   resolves to the honest unavailable state (`unknown_widget` /
   `host_mismatch`), and saving a layout that references one is refused.

5. **Templates are versioned data.** A workspace template ("pattern") is an
   envelope: identity, `required_packages`, worksurfaces (fixed widget ids +
   adaptive slot count, the #2859 slot model), the Run graph document, seed data,
   and layout defaults. Import validates envelope, shape and registry membership
   (ungoverned widget ids are refused naming them); export re-serializes the one
   canonical form so round trips are byte-stable. The full pattern schema —
   package availability, host-version compatibility, graph replay — is #2866's
   layered addition on this envelope.

## Interface

```python
# maistro.protocols.workshop — all runtime_checkable
class WorkspaceTemplateStore(Protocol):
    async def save_template(self, template: WorkspaceTemplate) -> None: ...
    async def get_template(
        self, template_id: str, *, version: str | None = None
    ) -> WorkspaceTemplate | None: ...
    async def list_templates(self) -> list[WorkspaceTemplate]: ...
    async def delete_template(self, template_id: str) -> None: ...


class WidgetRegistry(Protocol):
    async def register(self, registration: WidgetRegistration) -> None: ...
    async def resolve(self, widget_id: str, *, host: str | None = None) -> WidgetResolution: ...
    async def registered_ids(self, *, host: str | None = None) -> list[str]: ...


class WorkspaceLayoutStore(Protocol):
    async def load_layout(self, scope: CompositionScope) -> CompositionRecord | None: ...
    async def save_layout(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord: ...


class CompositionRuntime(Protocol):
    async def load_composition(self, scope: CompositionScope) -> CompositionRecord: ...
    async def save_composition(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord: ...
    async def compose_adaptive(
        self,
        scope: CompositionScope,
        regions: list[WidgetInstance],
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord: ...
    async def resolve_widget(
        self, widget_id: str, *, host: str | None = None
    ) -> WidgetResolution: ...


class WorkspaceImporter(Protocol):
    async def import_workspace(self, document: bytes, *, workspace_id: str) -> ImportResult: ...


class WorkspaceExporter(Protocol):
    async def export_workspace(self, template_id: str, *, workspace_id: str) -> bytes: ...
```

Error semantics: `LayoutConflictError` (stale revision), `LayoutPersistenceError`
(read-back mismatch), `PinnedRegionWriteError` (the Agent touched pinned space),
`WidgetNotAvailable` (ungoverned widget id, honest unavailable state),
`UnknownTemplate`, `TemplateRejected` (import refusal) — all in
`maistro.workshop.model`.

## Acceptance criteria

Layered contracts per [ADR-032](ADR-032-contracts-as-acceptance-criteria.md):

- [x] **AC-1** `WorkspaceTemplateStore`, `WorkspaceImporter`, `WorkspaceExporter`,
  `WidgetRegistry`, and `CompositionRuntime` protocols live in `maistro.protocols`
  as `runtime_checkable` protocols with in-memory references and durable
  SQLite/PostgreSQL implementations proven under the shared Workshop conformance
  suite.
- [x] **AC-2** `ExtensionManifest.ui` carries declared widgets, views, and
  required host surfaces inspectable from raw bytes without importing package
  code, validated against a closed vocabulary pinned equal to the module
  registry's host vocabulary.
- [x] **AC-3** `WorkspaceLayoutStore` generalizes the `home_layouts` durable
  layout boundary (scope-keyed Home/Project rows, loud revision conflict,
  read-back verification, and user/Agent pinned-space split) without adding a
  parallel authoritative store.
- [x] **AC-4** The host populates `WidgetRegistry` from mounted optional-router
  manifests before any layout renders; unknown or host-mismatched widget IDs
  resolve to an honest unavailable state and layouts referencing them are refused.

Contract kinds declared in front matter:

- **Boundary contracts** (Pydantic, closed vocabularies): `CompositionScope`,
  `WidgetInstance`, `CompositionLayout`, `CompositionRecord`,
  `WidgetRegistration`, `WidgetResolution`, `WorkspaceTemplate`, and
  `ExtensionManifest.ui` — `extra="forbid"`, runtime-minted `wi-` instance ids,
  semver versions, bounded layouts.
- **Behavioral contracts**: the 29-check Workshop conformance suite run
  unchanged on memory/SQLite/PostgreSQL legs, plus the consumer suite proving
  the manifest→registry→runtime→import/export flow on real stores.
- **Cross-service contracts**: none — composition is presentation over canonical
  services; no new A2A/MCP edge.

Front-matter `tests:` enumerates the test paths that prove these.

## Consequences

- #2862's shell/host split implements against these protocols; the retirement of
  hive's parallel surface follows the retirement ledger there.
- The manifest `ui` vocabulary and the module registry's `HOSTS` are pinned equal
  by a test on the hive side; drift fails loudly.
- The durable tables (`workshop_widget_registrations`, `workshop_workspace_templates`,
  `workshop_compositions`) are registered in the durable-table retention inventory
  as `undecided` pending the host wiring (#2862), per the #325 process.
