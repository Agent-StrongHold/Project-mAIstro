"""Workshop composition protocols (#2861, epic #2860 / ADR-120326-b51e).

The contracts mAIstro's Workshop is built from: workspace templates ("patterns"),
the host-governed widget registry, the composition runtime, and the durable
layout boundary they render through. Core is what every deployment needs to
function (epic decision 2), so the protocols live here and every package —
optional or first-party — implements them; no implementation is imported by
this module (annotation-only, ``TYPE_CHECKING``), so the contract surface
stays import-free of any package code.

The split of responsibilities is deliberate and load-bearing:

- :class:`WorkspaceLayoutStore` is the *durable boundary*: scope-keyed,
  revision-checked, read-back-verified layout persistence. It generalizes the
  one durable layout contract the composition runtime has held since #1048 and
  #2554 (one store, one lock, one revision contract for Home and Projects) —
  it is not a second layout authority, and nothing that already stores layouts
  grows a parallel one beside it.
- :class:`CompositionRuntime` is the *consumer* of that boundary: it validates
  widget instances against the registry, holds the user/Agent authority split
  (adaptive compose may never touch pinned space), and persists through the
  layout store — never around it.
- :class:`WidgetRegistry` is the host's widget catalog. The host populates it
  from the manifest ``ui`` contributions of the packages it actually mounted,
  *before* any layout renders; an unknown id resolves to an honest unavailable
  state with a closed reason, never a blank or a plausible substitute.
- :class:`WorkspaceTemplateStore` / :class:`WorkspaceImporter` /
  :class:`WorkspaceExporter` move patterns in and out: a template is versioned
  data (identity, required packages, worksurfaces with fixed representations
  and adaptive slots, Run graph, seed data, layout defaults) that imports
  validate against the registry and exports round-trip.

Every protocol is ``runtime_checkable`` so a consumer can assert what a store
actually is at wiring time, the same discipline the capability stores hold.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from maistro.workshop.model import (
        CompositionLayout,
        CompositionRecord,
        CompositionScope,
        ImportResult,
        WidgetInstance,
        WidgetRegistration,
        WidgetResolution,
        WorkspaceTemplate,
    )


@runtime_checkable
class WorkspaceTemplateStore(Protocol):
    """Persists versioned workspace templates ("patterns").

    M1 product-local projection: Workspace
    M1 product-local projection: Template

    Protocol for Workshop workspace pattern envelopes; canonical Workspace and
    spec-template ownership remain in ``maistro.workspaces`` and ``maistro.builders``.
    """

    async def save_template(self, template: WorkspaceTemplate) -> None:
        """Store one template version. Re-saving the same (id, version) is an
        idempotent overwrite; different versions of one id coexist."""
        ...

    async def get_template(
        self, template_id: str, *, version: str | None = None
    ) -> WorkspaceTemplate | None:
        """One template version, its latest when ``version`` is None, else
        None when absent."""
        ...

    async def list_templates(self) -> list[WorkspaceTemplate]:
        """Every stored template version, ordered by (id, version)."""
        ...

    async def delete_template(self, template_id: str) -> None:
        """Remove every version of one template. Absence is not an error."""
        ...


@runtime_checkable
class WidgetRegistry(Protocol):
    """The host's catalog of widgets it currently governs."""

    async def register(self, registration: WidgetRegistration) -> None:
        """Admit one widget contribution from a mounted package's manifest.

        Re-registering the same (widget_id, host) with the same manifest
        digest is an idempotent remount; the same id with a different digest
        is a package that changed what it declares and must be refused for an
        operator to see, not overwritten.
        """
        ...

    async def resolve(
        self, widget_id: str, *, host: str | None = None, version: str | None = None
    ) -> WidgetResolution:
        """Resolve at the required host and, when supplied, exact manifest version.

        Never substitute another version for a pin. An omitted version retains
        the legacy unpinned lookup. Unavailable results carry a closed reason.
        """
        ...

    async def registered_ids(self, *, host: str | None = None) -> list[str]:
        """Ids currently governed, filtered to one host surface when given."""
        ...


@runtime_checkable
class WorkspaceLayoutStore(Protocol):
    """The durable composition boundary: scope-keyed, revision-checked.

    M1 product-local projection: Workspace

    Protocol for presentation compositions keyed by Workspace/Project scope;
    canonical Workspace ownership remains in ``maistro.workspaces``.

    A write that did not land is not a success: every save is read back from
    the durable row and refused with :class:`~maistro.workshop.model.
    LayoutPersistenceError` when what came back differs. A save against a
    stale ``expected_revision`` is refused with
    :class:`~maistro.workshop.model.LayoutConflictError` so concurrent
    editors conflict loudly.
    """

    async def load_layout(self, scope: CompositionScope) -> CompositionRecord | None:
        """The stored record for one composition scope, or None when the
        host has no composition yet."""
        ...

    async def save_layout(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        """Persist one layout against a revision and return the read-back
        record. ``expected_revision=None`` admits an unconditional first
        write."""
        ...


@runtime_checkable
class CompositionRuntime(Protocol):
    """Loads, validates and saves compositions through the one layout store.

    The registry must be populated before any layout renders: resolving an
    unknown widget id is an honest unavailable state, and saving a layout that
    references one is refused — a composition the host cannot govern is never
    stored as if it rendered.
    """

    async def load_composition(self, scope: CompositionScope) -> CompositionRecord:
        """The current composition for one scope; an empty revision-0 record
        when the host has none yet."""
        ...

    async def save_composition(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        """The *user* authority: save any layout, pinned space included,
        after validating every instance against the registry."""
        ...

    async def compose_adaptive(
        self,
        scope: CompositionScope,
        regions: list[WidgetInstance],
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        """The *Agent* authority: fill unpinned space only. The payload never
        carries pinned instances — the runtime preserves the user's pinned
        set exactly — and any payload that adds a pinned instance or reuses a
        pinned instance's id is refused."""
        ...

    async def resolve_widget(
        self, widget_id: str, *, host: str | None = None, version: str | None = None
    ) -> WidgetResolution:
        """One widget id as the registry answers it right now."""
        ...


@runtime_checkable
class WorkspaceImporter(Protocol):
    """Imports a workspace template ("pattern") as validated data."""

    async def import_workspace(
        self,
        document: bytes,
        *,
        workspace_id: str,
        installed_packages: Mapping[str, str],
    ) -> ImportResult:
        """Parse, validate against the trusted installed-package view and the
        registry, store, and materialize the template's default composition
        into the workspace.

        ``installed_packages`` is the trusted view of the packages actually
        mounted and active in the target scope, by package id and version —
        the extensions install service's own records. A template whose
        ``required_packages`` a package is missing or out of range refuses
        before any mutation; an import never installs, upgrades or runs
        package code. Widget ids the registry does not govern are an honest
        refusal naming them, never a silent drop.
        """
        ...


@runtime_checkable
class WorkspaceExporter(Protocol):
    """Exports a stored template (with the workspace's current composition)
    as the canonical document bytes."""

    async def export_workspace(self, template_id: str, *, workspace_id: str) -> bytes:
        """The canonical document for one template version, byte-stable
        across an import/export round trip."""
        ...


__all__ = [
    "CompositionRuntime",
    "WidgetRegistry",
    "WorkspaceExporter",
    "WorkspaceImporter",
    "WorkspaceLayoutStore",
    "WorkspaceTemplateStore",
]
