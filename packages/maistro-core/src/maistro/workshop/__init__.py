"""mAIstro's Workshop core: canonical composition models, protocols and
reference implementations (#2861, epic #2860).

Core is what every deployment needs to function, so the Workshop contracts
live here: the canonical models (:mod:`maistro.workshop.model`), the
``runtime_checkable`` protocols wired in :mod:`maistro.protocols.workshop`,
and the in-memory references the durable twins must agree with. The SQLite
and PostgreSQL implementations (:mod:`maistro.workshop.sqlite_store`,
:mod:`maistro.workshop.pg_store`) carry the durability contract under the
repo's conformance discipline.

Nothing in this package schedules, dispatches or authorizes: composition is
presentation over the canonical execution model, and the layout boundary is
generalized from the one durable contract the composition runtime has always
held — no parallel authoritative store.
"""

from __future__ import annotations

from maistro.workshop.exporter import WorkspaceTemplateExporter
from maistro.workshop.importer import (
    WorkspaceTemplateImporter,
    canonical_document_bytes,
    parse_template_document,
    template_document_digest,
)
from maistro.workshop.library_file import (
    LayoutDefinition,
    WidgetDefinition,
    backup,
    parse_jsonl,
    parse_yaml,
)
from maistro.workshop.model import (
    MAX_REGIONS,
    SCHEMA_VERSION,
    CompositionLayout,
    CompositionRecord,
    CompositionScope,
    HostSurface,
    ImportResult,
    LayoutConflictError,
    LayoutError,
    LayoutPersistenceError,
    PackageRequirement,
    PinnedRegionWriteError,
    UnknownTemplate,
    WidgetInstance,
    WidgetNotAvailable,
    WidgetRegistration,
    WidgetResolution,
    WorkshopError,
    WorkspaceTemplate,
    Worksurface,
)
from maistro.workshop.pg_store import (
    PgWidgetRegistry,
    PgWorkspaceLayoutStore,
    PgWorkspaceTemplateStore,
)
from maistro.workshop.registry import (
    InMemoryWidgetRegistry,
    WidgetRegistrationConflict,
    populate_widget_registry,
)
from maistro.workshop.runtime import WorkshopCompositionRuntime
from maistro.workshop.sqlite_store import (
    SqliteWidgetRegistry,
    SqliteWorkspaceLayoutStore,
    SqliteWorkspaceTemplateStore,
)
from maistro.workshop.stores import (
    InMemoryWorkspaceLayoutStore,
    InMemoryWorkspaceTemplateStore,
)

__all__ = [
    "MAX_REGIONS",
    "SCHEMA_VERSION",
    "CompositionLayout",
    "CompositionRecord",
    "CompositionScope",
    "HostSurface",
    "ImportResult",
    "InMemoryWidgetRegistry",
    "InMemoryWorkspaceLayoutStore",
    "InMemoryWorkspaceTemplateStore",
    "LayoutConflictError",
    "LayoutDefinition",
    "LayoutError",
    "LayoutPersistenceError",
    "PackageRequirement",
    "PgWidgetRegistry",
    "PgWorkspaceLayoutStore",
    "PgWorkspaceTemplateStore",
    "PinnedRegionWriteError",
    "SqliteWidgetRegistry",
    "SqliteWorkspaceLayoutStore",
    "SqliteWorkspaceTemplateStore",
    "UnknownTemplate",
    "WidgetDefinition",
    "WidgetInstance",
    "WidgetNotAvailable",
    "WidgetRegistration",
    "WidgetRegistrationConflict",
    "WidgetResolution",
    "WorkshopCompositionRuntime",
    "WorkshopError",
    "WorkspaceTemplate",
    "WorkspaceTemplateExporter",
    "WorkspaceTemplateImporter",
    "Worksurface",
    "backup",
    "canonical_document_bytes",
    "parse_jsonl",
    "parse_template_document",
    "parse_yaml",
    "populate_widget_registry",
    "template_document_digest",
]
