"""Canonical Workshop composition models (#2861, epic #2860).

mAIstro's Workshop is the product layer over the canonical Workspace: workspace
templates ("patterns"), a host-governed widget registry, and the composition
runtime that renders them. Core is what every deployment needs to function
(epic decision 2), so the models these protocols exchange live here — data
only, closed vocabularies, no import of any optional package and no execution
authority of any kind. Nothing here schedules, dispatches or authorizes: the
canonical ``Goal -> Graph -> Run -> NodeRun -> Attempt`` chain stays the only
execution truth, and composition remains presentation over it (ADR-120326-b51e).

Two vocabularies are deliberately mirrors of the existing composition surface:

- :data:`HOST_SURFACES` is the contextual hosting vocabulary the first-party
  module registry already ships (``services.module_registry.HOSTS``, #2552);
  the manifest ``ui`` contribution and this model share it, and tests pin the
  two sides equal so neither can drift.
- :class:`WidgetInstance` carries the presentation-instance shape the shared
  composition runtime (#2554) already stores — typed ``wi-`` instance ids, a
  canonical resource reference the owning service resolves, and a position in
  the responsive grid. Core defines the contract; the host keeps its store.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from maistro.extensions.types import WIDGET_HOST_SURFACES

HostSurface = Literal["home", "project", "inspector", "dialog", "editor"]

_HOST_SURFACE_MAP: dict[str, HostSurface] = {
    "home": "home",
    "project": "project",
    "inspector": "inspector",
    "dialog": "dialog",
    "editor": "editor",
}


def parse_host_surface(value: str) -> HostSurface:
    """Validate and narrow a raw host string onto the closed ``HostSurface`` literal."""
    surface = _HOST_SURFACE_MAP.get(value)
    if surface is None:
        raise ValueError(f"host must be one of {HOST_SURFACES}, got {value!r}")
    return surface


#: The composition document envelope this contract serializes. Unknown
#: versions fail closed: a forward-compat guess would render a document
#: nobody reviewed.
SCHEMA_VERSION = 1

#: Surfaces a widget or view may require — the manifest pipeline's closed
#: vocabulary (:data:`maistro.extensions.types.WIDGET_HOST_SURFACES`), shared
#: here so the registry, the runtime and the importer all refuse the same
#: set. Pinned equal to the module registry's hosting vocabulary by tests on
#: both sides.
HOST_SURFACES: tuple[str, ...] = WIDGET_HOST_SURFACES

#: Canonical resource types a presentation instance may reference. The type
#: names the authority that owns the identity; composition never mints one.
RESOURCE_TYPES: frozenset[str] = frozenset(
    {"goal", "backlog_item", "run", "chat_session", "design_surface", "attention_item", "none"}
)

#: Relative widths the responsive grid honors ("1" = one cell, "2" = two).
REGION_SIZES: tuple[str, ...] = ("1", "2")

#: Typed widget-instance ids are minted by the runtime, never supplied by
#: clients. The prefix keeps a presentation identity visually distinct from a
#: canonical resource identity in every durable row and log line.
INSTANCE_ID_PREFIX = "wi-"

#: Presentation instances are cheap and bounded. A layout needing more than
#: this is a data set, not a composition; refuse rather than store it.
MAX_REGIONS = 48

_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_INSTANCE_ID_RE = re.compile(r"^wi-[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_RESOURCE_ID_RE = re.compile(r"^[^\s\x00-\x1f\x7f]{1,256}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

#: The manifest pipeline's publisher grammar, mirrored here so a registration
#: can only carry publisher identity that inspection would admit. Pinned
#: equal to ``maistro.extensions.manifest._PUBLISHER_RE`` by test, so neither
#: side can drift from the identity contract.
_PUBLISHER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

#: The manifest pipeline's permission-token grammar, mirrored for the same
#: reason; the manifest inspector remains the gate that decides which tokens
#: an operator saw.
_PERMISSION_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")


# ---------------------------------------------------------------------------
# Errors — every way a Workshop operation refuses, each with its own name.
# ---------------------------------------------------------------------------


class WorkshopError(Exception):
    """Base for every way a Workshop composition operation refuses."""


class LayoutError(WorkshopError):
    """Base for the composition runtime's revision/persistence refusals."""


class LayoutConflictError(LayoutError):
    """A save was made against a stale revision.

    Two editors conflict loudly instead of silently overwriting each other:
    the caller re-reads the current record and reapplies its change.
    """


class LayoutPersistenceError(LayoutError):
    """A write that did not land answered success.

    Every save is read back from the durable row — not from a cache — and
    refused when what came back is not what went in. A caller that received
    this error must assume the layout is whatever the durable row says.
    """


class PinnedRegionWriteError(LayoutError):
    """The Agent tried to compose space the user pinned.

    ``compose_adaptive`` is the one write path for the Workspace Agent's
    adaptive decisions, and it refuses any payload that adds a pinned region,
    unpins one, moves one, or drops one. A user who pins 100% of a composition
    has left the Agent nothing to compose, and the runtime enforces that
    rather than trusting every caller to re-derive it.
    """


class WidgetNotAvailable(WorkshopError):
    """A widget id resolves to no registration the host currently governs.

    This is the honest unavailable state, not an error to hide: an unmounted
    package, an unknown id, or a host mismatch all land here with the reason
    attached, so a renderer shows "requires package X" instead of a blank or
    a plausible substitute.
    """


class WidgetRegistrationConflict(WidgetNotAvailable):
    """A widget id was declared twice under content that does not agree.

    The same package remounting its own snapshot is an idempotent no-op; the
    same id from different declarations — a second manifest claiming it, or a
    changed manifest — means something changed what the host governs, and an
    operator must see that. Every backend refuses with this one class instead
    of overwriting, so the conformance contract holds it unchanged everywhere.
    """


class UnknownTemplate(WorkshopError):
    """No template with the requested id (and version, when given) is stored."""


class TemplateRejected(WorkshopError):
    """A template document was refused at import.

    Malformed envelope, unknown fields, bad ids, unparseable versions, missing
    required packages and widget ids the registry does not govern are all
    refusals here — an import that cannot be governed is never admitted.
    """


class RequiredPackageUnmet(TemplateRejected):
    """A template's ``required_packages`` cannot be met by trusted local
    installations.

    The package the pattern names is not installed, or is installed at a
    version outside the declared range. The import refuses before any
    mutation: installing or upgrading a package is an explicit, operator-shown
    act — an import never runs package code, never installs anything, and
    never materializes a pattern whose packages it cannot name honestly.
    """


# ---------------------------------------------------------------------------
# Composition vocabulary
# ---------------------------------------------------------------------------


class CompositionScope(BaseModel):
    """Which canonical host a composition belongs to (#2554).

    ``home`` is the Workspace-wide surface and keys the durable row by the
    bare Workspace id; ``project`` is one canonical Project of the Workspace's
    scope tree (#38) and keys beside it in the same store — never a second
    authority, never a per-principal copy.
    """

    model_config = ConfigDict(extra="forbid")

    host: Literal["home", "project"]
    workspace_id: str
    project_id: str | None = None

    @model_validator(mode="after")
    def _host_pair(self) -> CompositionScope:
        if self.host == "project" and not self.project_id:
            raise ValueError("a project composition must name its project_id")
        if self.host == "home" and self.project_id is not None:
            raise ValueError("a home composition must not carry a project_id")
        return self

    @property
    def key(self) -> str:
        """The durable row key. Stable across backends; never a free string."""
        if self.host == "project" and self.project_id is not None:
            return f"project:{self.workspace_id}:{self.project_id}"
        return f"home:{self.workspace_id}"


class WidgetInstance(BaseModel):
    """One presentation instance on a composition. Never a domain row.

    ``widget_id`` names the registry entry this instance renders; the optional
    ``version`` pins the module version it was composed against. The resource
    reference is a foreign key into the canonical service that owns the
    identity — validated as a shape here, resolved by that service on read.
    Referencing the same resource from two instances is fine and expected:
    that is a projection, not a copy.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    widget_id: str
    version: str | None = None
    representation: str | None = None
    resource_type: Literal[
        "goal",
        "backlog_item",
        "run",
        "chat_session",
        "design_surface",
        "attention_item",
        "none",
    ] = "none"
    resource_id: str | None = None
    position: int = 0
    size: Literal["1", "2"] = "1"
    pinned: bool = False
    #: Why this instance is here. The Agent fills it when it composes adaptive
    #: space; a pinned instance's reason is the user's, and a compose never
    #: rewrites it.
    reason: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _INSTANCE_ID_RE.fullmatch(value):
            raise ValueError(
                f"instance id {value!r} must be a runtime-minted {INSTANCE_ID_PREFIX} id"
            )
        return value

    @field_validator("widget_id")
    @classmethod
    def _shape_widget_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"widget id {value!r} is not a registry id")
        return value

    @field_validator("version")
    @classmethod
    def _shape_version(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _SEMVER_RE.match(value) is None:
            raise ValueError(f"version {value!r} must be semver X.Y.Z")
        return value

    @field_validator("resource_type")
    @classmethod
    def _shape_resource_type(cls, value: str) -> str:
        if value not in RESOURCE_TYPES:
            raise ValueError(f"resource_type {value!r} is not a canonical reference type")
        return value

    @field_validator("resource_id")
    @classmethod
    def _shape_resource_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _RESOURCE_ID_RE.fullmatch(value):
            raise ValueError(
                "resource_id must be 1-256 characters without whitespace or control characters"
            )
        return value

    @field_validator("reason")
    @classmethod
    def _shape_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = _CONTROL_CHARS.sub(" ", value).strip()
        return value[:512] or None


class CompositionLayout(BaseModel):
    """The composed document a host renders. Ordered by ``position``."""

    model_config = ConfigDict(extra="forbid")

    regions: list[WidgetInstance] = Field(default_factory=list)

    @field_validator("regions")
    @classmethod
    def _bounded_unique(cls, regions: list[WidgetInstance]) -> list[WidgetInstance]:
        if len(regions) > MAX_REGIONS:
            raise ValueError(f"a composition holds at most {MAX_REGIONS} instances")
        seen: set[str] = set()
        for region in regions:
            if region.id in seen:
                raise ValueError(f"duplicate instance id {region.id!r}")
            seen.add(region.id)
        return sorted(regions, key=lambda r: (r.position, r.id))

    def pinned_ids(self) -> list[str]:
        """Ids of the instances the user pinned, in layout order."""
        return [r.id for r in self.regions if r.pinned]


class CompositionRecord(BaseModel):
    """What is durably stored for one composition host, revision-stamped."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    revision: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    layout: CompositionLayout = Field(default_factory=CompositionLayout)

    @field_validator("revision")
    @classmethod
    def _shape_revision(cls, value: int) -> int:
        if value < 0:
            raise ValueError("revision must not be negative")
        return value


def check_revision(current_revision: int, expected_revision: int | None) -> None:
    """Refuse a save made against a stale revision.

    ``expected_revision=None`` is an unconditional first write; anything else
    must match the durable row exactly, or two concurrent editors would
    silently overwrite each other instead of conflicting loudly.
    """
    if expected_revision is None:
        return
    if current_revision != expected_revision:
        raise LayoutConflictError(
            f"composition was saved against revision {expected_revision}, "
            f"but the durable row is at revision {current_revision}"
        )


def version_sort_key(version: str) -> tuple[int, int, int]:
    """Order two semver X.Y.Z strings numerically, not lexically."""
    parts = version.split(".")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


# ---------------------------------------------------------------------------
# Widget registry vocabulary
# ---------------------------------------------------------------------------

#: Why a widget id does not resolve. Closed so a renderer can present each
#: state honestly instead of parsing prose.
UNAVAILABLE_REASONS: tuple[str, ...] = (
    "unknown_widget",
    "host_mismatch",
    "version_mismatch",
)


class WidgetRegistration(BaseModel):
    """One widget a host's registry governs, contributed by a mounted package.

    ``source_sha256`` anchors the registration to the exact manifest snapshot
    that declared it, so a restarted process can tell "the same package
    re-registered" from "the package changed what it declares" — the latter
    must surface to the operator, never silently overwrite. ``publisher`` and
    ``permissions`` ride the same snapshot, so a resolution carries the
    package identity and the permissions the operator was shown without a
    second lookup; the installation state itself stays the extensions
    service's authority — a registration exists only because the host mounted
    that package.
    """

    model_config = ConfigDict(extra="forbid")

    widget_id: str
    host: HostSurface
    title: str
    extension_id: str
    version: str
    source_sha256: str
    #: The package identity behind this widget, exactly as the inspected
    #: manifest snapshot attests it. ``None`` only for a durable row written
    #: before identity rode the registration — a legacy read-back, never a
    #: freshly populated registration, which always carries the manifest's
    #: publisher.
    publisher: str | None = None
    #: The permissions the operator was shown for the owning package, exactly
    #: as the inspected manifest snapshot declares them. Empty only for the
    #: same legacy rows.
    permissions: tuple[str, ...] = ()

    @field_validator("widget_id")
    @classmethod
    def _shape_widget_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"widget id {value!r} is not a registry id")
        return value

    @field_validator("publisher")
    @classmethod
    def _shape_publisher(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _PUBLISHER_RE.match(value) is None:
            raise ValueError(f"publisher {value!r} is not a manifest publisher id")
        return value

    @field_validator("permissions")
    @classmethod
    def _shape_permissions(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        seen: set[str] = set()
        for permission in value:
            if _PERMISSION_RE.match(permission) is None:
                raise ValueError(f"permission token {permission!r} is not a manifest permission")
            if permission in seen:
                raise ValueError(f"duplicate permission: {permission!r}")
            seen.add(permission)
        return value

    @field_validator("title")
    @classmethod
    def _shape_title(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 128:
            raise ValueError("title must be 1-128 characters of visible text")
        if _CONTROL_CHARS.search(value):
            raise ValueError("title must not carry control characters")
        return value

    @field_validator("extension_id")
    @classmethod
    def _shape_extension_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"extension id {value!r} is not a manifest id")
        return value

    @field_validator("version")
    @classmethod
    def _shape_version(cls, value: str) -> str:
        if _SEMVER_RE.match(value) is None:
            raise ValueError(f"version {value!r} must be semver X.Y.Z")
        return value

    @field_validator("source_sha256")
    @classmethod
    def _shape_digest(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("source_sha256 must be a lowercase 64-hex digest")
        return value


class WidgetResolution(BaseModel):
    """The honest answer to "may I render this widget here?".

    ``available`` is false with a closed ``reason`` for every state a renderer
    must present: an id nothing mounted declared, or a registration whose
    required host surface does not include the asking surface. The
    registration rides along when available so the host never re-derives it.
    """

    model_config = ConfigDict(extra="forbid")

    widget_id: str
    available: bool
    reason: Literal["unknown_widget", "host_mismatch", "version_mismatch"] | None = None
    registration: WidgetRegistration | None = None

    @model_validator(mode="after")
    def _pair(self) -> WidgetResolution:
        if self.available and (self.reason is not None or self.registration is None):
            raise ValueError("an available resolution carries its registration and no reason")
        if not self.available and (self.reason is None or self.registration is not None):
            raise ValueError("an unavailable resolution carries a reason and no registration")
        return self


# ---------------------------------------------------------------------------
# Workspace template ("pattern") vocabulary
# ---------------------------------------------------------------------------


class PackageRequirement(BaseModel):
    """One optional package a template needs, with its accepted range."""

    model_config = ConfigDict(extra="forbid")

    package_id: str
    range_spec: str

    @field_validator("package_id")
    @classmethod
    def _shape_package_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"package id {value!r} is not a package id")
        return value

    @field_validator("range_spec")
    @classmethod
    def _shape_range(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("range_spec must be a non-empty range expression")
        if _CONTROL_CHARS.search(value):
            raise ValueError("range_spec must not carry control characters")
        return value.strip()


class Worksurface(BaseModel):
    """One worksurface a template instantiates.

    ``widgets`` names the fixed widget ids the surface renders; ``adaptive_slots``
    is how many registry-resolved instances the Agent may compose into it
    (0 = a fully fixed surface). Both come from the design reference's slot
    model (#2859) via the owner decision in epic #2860.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    # Legacy templates materialize Home; other surfaces must name their host.
    host: HostSurface = "home"
    widgets: list[str] = Field(default_factory=list)
    adaptive_slots: int = Field(default=0, ge=0, le=MAX_REGIONS)

    @field_validator("id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"worksurface id {value!r} is not an id")
        return value

    @field_validator("title")
    @classmethod
    def _shape_title(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 128:
            raise ValueError("title must be 1-128 characters of visible text")
        if _CONTROL_CHARS.search(value):
            raise ValueError("title must not carry control characters")
        return value

    @field_validator("widgets")
    @classmethod
    def _shape_widgets(cls, value: list[str]) -> list[str]:
        for widget_id in value:
            if not _ID_RE.fullmatch(widget_id):
                raise ValueError(f"widget id {widget_id!r} is not a registry id")
        return value


class WorkspaceTemplate(BaseModel):
    """A versioned workspace template: the importable "pattern" envelope.

    Fixed representations and adaptive slot counts live on each worksurface;
    ``required_packages`` names the optional packages the pattern needs;
    ``run_graph_document`` is the template's Run graph document exactly as the
    canonical graph layer owns it (the pattern's 5-step approval wizard lands
    there); ``seed_data`` is the pattern's own content, opaque to this
    contract. ``layout_defaults`` is the composition a fresh import
    materializes.
    """

    model_config = ConfigDict(extra="forbid")

    template_id: str
    name: str
    version: str
    required_packages: list[PackageRequirement] = Field(default_factory=list)
    worksurfaces: list[Worksurface] = Field(default_factory=list)
    #: The template's Run graph document, exactly as the canonical graph layer
    #: owns it (the pattern's approval wizard lands there). Named
    #: ``run_graph_document`` because it is the document form the pattern
    #: carries — the executing authority stays the canonical
    #: ``Goal -> Graph -> Run -> NodeRun -> Attempt`` chain, never this field.
    run_graph_document: dict[str, Any] | None = None
    seed_data: dict[str, Any] = Field(default_factory=dict)
    layout_defaults: CompositionLayout = Field(default_factory=CompositionLayout)

    @field_validator("template_id")
    @classmethod
    def _shape_template_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"template id {value!r} is not an id")
        return value

    @field_validator("name")
    @classmethod
    def _shape_name(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 128:
            raise ValueError("name must be 1-128 characters of visible text")
        if _CONTROL_CHARS.search(value):
            raise ValueError("name must not carry control characters")
        return value

    @field_validator("version")
    @classmethod
    def _shape_version(cls, value: str) -> str:
        if _SEMVER_RE.match(value) is None:
            raise ValueError(f"version {value!r} must be semver X.Y.Z")
        return value

    @field_validator("worksurfaces")
    @classmethod
    def _unique_surfaces(cls, value: list[Worksurface]) -> list[Worksurface]:
        seen: set[str] = set()
        for surface in value:
            if surface.id in seen:
                raise ValueError(f"duplicate worksurface id {surface.id!r}")
            seen.add(surface.id)
        return value


class ImportResult(BaseModel):
    """What a successful import did, for the caller's own record."""

    model_config = ConfigDict(extra="forbid")

    template_id: str
    template_version: str
    workspace_id: str
    scope: CompositionScope
    revision: int
