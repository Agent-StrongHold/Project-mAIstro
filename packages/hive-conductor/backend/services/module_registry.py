"""Host-owned Workspace module registry (#2552, epic #1046 / contract #2551).

A **module** is a reusable capability of the Workspace; a **representation**
is a configured presentation a module offers to a host surface (widgets are
composition instances of one); a **governed action** is a named operation the
module exposes. This registry is the host's catalog of all three, and the
single authority composition asks "what may exist here?" of.

What this module owns, and what it deliberately does not:

- **It is not a second capability registry.** The canonical provider registry
  lives in maistro-core (`maestro.capabilities`; ``services.engine`` exposes
  it). A governed action may *name* a canonical capability — and resolution
  queries that registry rather than recording a parallel copy of it — but
  slots, providers, health and activation are never stored or decided here.
- **Actions carry names, never endpoints.** A governed action resolves to
  either a canonical capability ref (slot + provider in the engine registry)
  or a host service seam named in this module's closed ``GOVERNED_SEAMS``
  table. The method/path/handler facts live in that table, widened only in
  reviewed code; a descriptor that tries to smuggle an ``endpoint``,
  ``url``, ``method`` or ``script`` field is rejected outright (unknown
  fields are forbidden everywhere below), so a model-authored or
  client-authored payload can never teach the host to call something new.
  Execution stays with the canonical seams the refs name — the route keeps
  re-deciding every action (approval policy, the Run mutation gate), so the
  registry adds *addressing*, never a second authorization path.
- **Discovery fails honestly.** Compatibility is computed per query — host,
  resource type, caller scopes, release availability (setup optional-module
  gates via ``services.optional_modules``) and declared module dependencies.
  Unknown module/representation/action ids, unknown versions, incompatible
  hosts and gated-off modules raise typed errors instead of degrading to a
  plausible default.
- **User and Agent share one contract.** The Workspace Agent composes through
  ``services.home_layouts`` and a user saves through the same service; both
  now pass through :func:`validate_regions` here, so a region kind whose
  module is not registered (or is not currently available) is refused for
  both doors alike, and neither can instantiate a representation the catalog
  does not govern.

Descriptors are strictly typed (``extra="forbid"`` everywhere): schema
rejections, duplicate ids, hostile payloads (control characters, oversized
text, unknown fields, unknown permission strings, unknown seams) and
incompatible versions are refused at registration — a module that cannot be
governed is never admitted.

First-party modules register programmatically at import (via
:func:`default_registry`) — M3 adds no install routes and no marketplace
dependency (M9 distribution, #967/#968, stays behind the extension pack
boundary; this registry neither imports nor requires it).
"""

from __future__ import annotations

import re
import threading
from importlib import import_module
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from maistro.tools.contracts import ToolArgumentError, validate_tool_arguments

MODULE_DESCRIPTOR_VERSION = 1

#: The descriptor envelope this registry accepts. Unknown versions fail
#: closed: a forward-compat guess would admit modules nobody reviewed.
_DESCRIPTOR_VERSIONS = (MODULE_DESCRIPTOR_VERSION,)

#: Surfaces a representation may be hosted on. First-party M3 modules ship
#: Home representations; the other hosts exist so the descriptor vocabulary
#: matches the contextual hosting contract (#2551) without new syntax later.
HOSTS: tuple[str, ...] = ("home", "project", "inspector", "dialog", "editor")

#: The Home composition region kinds a representation may instantiate as.
#: Mirrors ``services.home_layouts.REGION_KINDS`` (#1048) without an import
#: edge — the layout store stays the owner of region *documents*, this
#: registry owns the module *catalog*. ``tests/test_module_registry.py`` pins
#: the two vocabularies equal, so one cannot drift from the other silently.
REGION_KINDS: tuple[str, ...] = (
    "goals",
    "backlog",
    "runs",
    "chat",
    "design",
    "attention",
    "note",
    "github",
)

#: Canonical resource types a representation may reference. Mirrors
#: ``services.home_layouts.RESOURCE_TYPES``; same anti-drift pin.
RESOURCE_TYPES: frozenset[str] = frozenset(
    {
        "goal",
        "backlog_item",
        "run",
        "chat_session",
        "design_surface",
        "attention_item",
        "github_repo",
        "github_issue",
        "github_pr",
        "none",
    }
)

_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_ACTION_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

#: A resource reference is a foreign key into a canonical service. It is
#: validated as a shape here (the registry never resolves canonical identity —
#: the owning service does); refusal is about hostile payloads, not existence:
#: canonical ids never carry whitespace or control characters.
_RESOURCE_ID_RE = re.compile(r"^[^\s\x00-\x1f\x7f]{1,256}$")

_SCHEMA_TYPE_NAMES = frozenset(
    {"object", "array", "string", "integer", "number", "boolean", "null"}
)
_SCHEMA_KEYS = frozenset(
    {"type", "properties", "required", "items", "enum", "additionalProperties"}
)
_MAX_SCHEMA_DEPTH = 4


# ---------------------------------------------------------------------------
# Errors — every way the registry refuses, each with its own name.
# ---------------------------------------------------------------------------


class ModuleRegistryError(Exception):
    """Base for every way the module registry refuses."""


class DescriptorRejected(ModuleRegistryError):
    """The descriptor is not a governable module: shape, text or schema."""


class DuplicateModule(ModuleRegistryError):
    """A module with this id is already registered (M3 has no upgrade path)."""


class UnknownModule(ModuleRegistryError):
    """No module with this id is registered."""


class UnknownModuleVersion(ModuleRegistryError):
    """The module exists but not at the requested version."""


class UnknownRepresentation(ModuleRegistryError):
    """The module does not offer this representation."""


class UnknownAction(ModuleRegistryError):
    """The module does not offer this governed action."""


class UnknownDependency(ModuleRegistryError):
    """The descriptor depends on a module that is not registered."""


class IncompatibleDependency(ModuleRegistryError):
    """A declared dependency is registered at an incompatible version."""


class UnknownServiceSeam(ModuleRegistryError):
    """The action names a service seam the host does not govern."""


class IncompatibleHost(ModuleRegistryError):
    """The representation is not hosted on the requested surface."""


class IncompatibleResourceType(ModuleRegistryError):
    """The representation cannot bind the requested resource type."""


class UnavailableModule(ModuleRegistryError):
    """The module is registered but not currently available (gate/dependency)."""


class ActionUnavailable(ModuleRegistryError):
    """The action's canonical ref does not resolve right now."""


class PermissionRefused(ModuleRegistryError):
    """The principal does not hold the action's permission, re-checked now."""


class SchemaRejected(ModuleRegistryError):
    """A configuration/context payload violates the representation's schema."""


# ---------------------------------------------------------------------------
# Closed host facts
# ---------------------------------------------------------------------------


class GovernedSeam(BaseModel):
    """One canonical host seam a governed action may resolve to.

    Closed table (``GOVERNED_SEAMS``): the method, path and handler live
    here — never in a descriptor — so widening the vocabulary is a reviewed
    code change, mirroring ``maistro.extensions.ui``'s ``GOVERNED_ROUTES``
    posture. ``authority`` records the seam's own re-authorization rule, which
    stays authoritative on every call; the registry's permission check is the
    module-level scope on top of it, never a replacement.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    method: str
    path: str
    handler: str
    authority: str


GOVERNED_SEAMS: dict[str, GovernedSeam] = {
    "runs.cancel": GovernedSeam(
        method="POST",
        path="/v1/dag-runs/{run_id}/cancel",
        handler="routes.dag_runs:cancel_run",
        authority=(
            "the canonical Run mutation gate (initiator or Workspace administrator, "
            "RunStoreBoundary) re-decides every cancellation"
        ),
    ),
    "approvals.resolve": GovernedSeam(
        method="POST",
        path="/v1/capabilities/approvals/{request_id}",
        handler="routes.capabilities:resolve_approval",
        authority="approvals.resolve plus the action-specific approval policy",
    ),
    "hitl.answer": GovernedSeam(
        method="POST",
        path="/v1/hitl/{run_id}/{node_id}/answer",
        handler="routes.hitl:answer_human_work",
        authority=(
            "the canonical HITL door re-decides every answer: Project hitl.answer "
            "authority, the pause receipt, and the durable store's answerable fence"
        ),
    ),
    "hitl.cancel": GovernedSeam(
        method="POST",
        path="/v1/hitl/{run_id}/{node_id}/cancel",
        handler="routes.hitl:cancel_human_work",
        authority=(
            "the canonical HITL door re-decides every cancellation: Project "
            "hitl.cancel authority plus live membership inside the store write"
        ),
    ),
    "hitl.reassign": GovernedSeam(
        method="POST",
        path="/v1/hitl/{run_id}/{node_id}/reassign",
        handler="routes.hitl:reassign_human_work",
        authority=(
            "the canonical HITL door re-decides every reassignment: Project "
            "hitl.cancel authority plus live membership; the store's rebind "
            "revokes the stale reviewer in the same durable write"
        ),
    ),
    "interactions.remind": GovernedSeam(
        method="POST",
        path="/v1/workspaces/{workspace_id}/interactions/{run_id}/{node_id}/remind",
        handler="routes.interactions:remind_workspace_interaction",
        authority=(
            "the interactions door re-decides every reminder: Workspace membership, "
            "Project hitl.inspect authority, and a fresh canonical pending re-read"
        ),
    ),
}


def known_permissions() -> frozenset[str]:
    """The closed permission vocabulary descriptors may draw scopes from.

    Derived from the shipped policy tables (``services.authorization`` and
    ``services.permission_policy``) rather than re-listed: the middleware's
    matrix stays the one authority, and a descriptor naming a permission the
    host does not enforce is refused instead of silently meaningless.
    """
    from services import authorization
    from services.permission_policy import PROTECTED_OPERATIONS, UI_MUTATIONS

    names = {p for table in authorization.PROTECTED_OPS.values() for p in table.values()}
    names |= {
        surface["permission"]
        for surface in authorization.SURFACE_POLICY.values()
        if surface.get("permission")
    }
    names |= {op.permission for op in (*PROTECTED_OPERATIONS, *UI_MUTATIONS)}
    return frozenset(names)


# ---------------------------------------------------------------------------
# Descriptors
# ---------------------------------------------------------------------------


class ModuleDependency(BaseModel):
    """A declared dependency on another registered module, at a version."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str
    version: str

    @field_validator("module_id")
    @classmethod
    def _shape_module_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"module id {value!r} is not a governed module id")
        return value

    @field_validator("version")
    @classmethod
    def _shape_version(cls, value: str) -> str:
        if not _SEMVER_RE.fullmatch(value):
            raise ValueError(f"version {value!r} is not an exact x.y.z release")
        return value


class CapabilityRef(BaseModel):
    """A canonical capability in the maistro-core provider registry.

    Resolution always queries the live registry (``services.engine``) — the
    ref is an address, never a recorded copy of capability state.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    slot: str
    provider: str

    @field_validator("slot", "provider")
    @classmethod
    def _shape_names(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"capability name {value!r} is not a governed identifier")
        return value


class ServiceRef(BaseModel):
    """A canonical host service seam, named in the closed ``GOVERNED_SEAMS`` table."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seam: str

    @field_validator("seam")
    @classmethod
    def _shape_seam(cls, value: str) -> str:
        if value not in GOVERNED_SEAMS:
            raise UnknownServiceSeam(f"{value!r} is not a governed host service seam")
        return value


class GovernedActionSpec(BaseModel):
    """One named governed action a module exposes.

    Exactly one canonical ref, one host permission from the shipped
    vocabulary, and nothing else: there is no field here that could carry an
    endpoint, method, URL or script, and unknown fields are forbidden — the
    "never model-selected endpoint/method/script" rule is enforced by shape,
    not by scanning for bad words after the fact.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    action_id: str
    description: str = Field(max_length=512)
    capability: CapabilityRef | None = None
    service: ServiceRef | None = None
    permission: str
    resource_type: str = "none"

    @field_validator("action_id")
    @classmethod
    def _shape_action_id(cls, value: str) -> str:
        if not _ACTION_ID_RE.fullmatch(value):
            raise ValueError(f"action id {value!r} is not a governed action id")
        return value

    @field_validator("description")
    @classmethod
    def _clean_description(cls, value: str) -> str:
        return _clean_text(value, "action description")

    @field_validator("permission")
    @classmethod
    def _known_permission(cls, value: str) -> str:
        if value not in known_permissions():
            raise ValueError(f"permission {value!r} is not a host-enforced permission")
        return value

    @field_validator("resource_type")
    @classmethod
    def _known_resource_type(cls, value: str) -> str:
        if value not in RESOURCE_TYPES:
            raise ValueError(f"resource_type {value!r} is not a canonical resource type")
        return value

    @model_validator(mode="after")
    def _exactly_one_ref(self) -> GovernedActionSpec:
        if (self.capability is None) == (self.service is None):
            raise ValueError("a governed action names exactly one canonical ref")
        return self


class RepresentationSpec(BaseModel):
    """One presentation a module offers to host surfaces."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    representation_id: str
    description: str = Field(max_length=512)
    hosts: tuple[str, ...] = Field(min_length=1)
    region_kind: str
    resource_types: tuple[str, ...] = Field(min_length=1)
    config_schema: dict[str, Any] | None = None
    context_schema: dict[str, Any] | None = None
    required_scopes: tuple[str, ...] = ()

    @field_validator("representation_id")
    @classmethod
    def _shape_representation_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"representation id {value!r} is not a governed id")
        return value

    @field_validator("description")
    @classmethod
    def _clean_description(cls, value: str) -> str:
        return _clean_text(value, "representation description")

    @field_validator("hosts")
    @classmethod
    def _known_hosts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = [h for h in value if h not in HOSTS]
        if unknown:
            raise ValueError(f"host(s) {unknown} are not governed host surfaces")
        if len(set(value)) != len(value):
            raise ValueError("duplicate host entries")
        return value

    @field_validator("region_kind")
    @classmethod
    def _known_region_kind(cls, value: str) -> str:
        if value not in REGION_KINDS:
            raise ValueError(f"region_kind {value!r} is not a governed composition kind")
        return value

    @field_validator("resource_types")
    @classmethod
    def _known_resource_types(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = [r for r in value if r not in RESOURCE_TYPES]
        if unknown:
            raise ValueError(f"resource type(s) {unknown} are not canonical references")
        if len(set(value)) != len(value):
            raise ValueError("duplicate resource type entries")
        return value

    @field_validator("required_scopes")
    @classmethod
    def _known_scopes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = [s for s in value if s not in known_permissions()]
        if unknown:
            raise ValueError(f"scope(s) {unknown} are not host-enforced permissions")
        return value

    @model_validator(mode="after")
    def _shape_schemas(self) -> RepresentationSpec:
        for name, schema in (
            ("config_schema", self.config_schema),
            ("context_schema", self.context_schema),
        ):
            if schema is not None:
                _check_schema_object(schema, name, depth=0)
        return self


class ModuleDescriptor(BaseModel):
    """The stable, versioned contract one module registers under."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    descriptor_version: int = MODULE_DESCRIPTOR_VERSION
    module_id: str
    version: str
    title: str = Field(max_length=128)
    description: str = Field(max_length=512)
    provenance: Literal["first-party"] = "first-party"
    release: Literal["ga", "preview"] = "ga"
    optional_gate: str | None = None
    dependencies: tuple[ModuleDependency, ...] = ()
    representations: tuple[RepresentationSpec, ...] = ()
    actions: tuple[GovernedActionSpec, ...] = ()

    @field_validator("descriptor_version")
    @classmethod
    def _known_envelope(cls, value: int) -> int:
        if value not in _DESCRIPTOR_VERSIONS:
            raise ValueError(f"descriptor version {value} is not one this registry governs")
        return value

    @field_validator("module_id")
    @classmethod
    def _shape_module_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"module id {value!r} is not a governed module id")
        return value

    @field_validator("version")
    @classmethod
    def _shape_version(cls, value: str) -> str:
        if not _SEMVER_RE.fullmatch(value):
            raise ValueError(f"version {value!r} is not an exact x.y.z release")
        return value

    @field_validator("title", "description")
    @classmethod
    def _clean_text_fields(cls, value: str, info: Any) -> str:
        return _clean_text(value, str(info.field_name))

    @field_validator("optional_gate")
    @classmethod
    def _shape_gate(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"optional gate {value!r} is not a governed module gate id")
        return value

    @model_validator(mode="after")
    def _shape_content(self) -> ModuleDescriptor:
        ids = [r.representation_id for r in self.representations]
        if len(set(ids)) != len(ids):
            raise DescriptorRejected(f"module {self.module_id!r} repeats a representation id")
        names = [a.action_id for a in self.actions]
        if len(set(names)) != len(names):
            raise DescriptorRejected(f"module {self.module_id!r} repeats an action id")
        if self.optional_gate is None and self.release == "preview":
            raise DescriptorRejected(
                f"module {self.module_id!r} is preview but names no availability gate"
            )
        return self


class InstantiatedRepresentation(BaseModel):
    """What a successful instantiation returns: the governed instance spec.

    The composition runtime (#2554) turns this into its durable instance; the
    registry's part is that every field below has passed its module's typed
    schemas, host compatibility, resource-type compatibility and availability.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str
    module_version: str
    representation_id: str
    host: str
    region_kind: str
    resource_type: str
    resource_id: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)


class ResolvedAction(BaseModel):
    """What a successful (and re-authorized) action resolution returns."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str
    action_id: str
    ref_kind: Literal["capability", "service"]
    capability_slot: str | None = None
    capability_provider: str | None = None
    service_seam: str | None = None
    handler: str | None = None
    permission: str
    reauthorized: Literal[True] = True


class RepresentationEntry(BaseModel):
    """One discovery hit: a representation plus its governing module facts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str
    module_version: str
    module_title: str
    representation_id: str
    description: str
    hosts: tuple[str, ...]
    region_kind: str
    resource_types: tuple[str, ...]
    required_scopes: tuple[str, ...]
    available: bool
    availability_reason: str | None = None


# ---------------------------------------------------------------------------
# Registration / resolution helpers
# ---------------------------------------------------------------------------


def _clean_text(value: str, field: str) -> str:
    """Descriptor text: stripped and free of control characters.

    Length is bounded by the descriptor fields' own ``max_length`` (pydantic
    enforces it before this validator runs); this check refuses what length
    bounds cannot: control characters — and therefore smuggled newlines,
    NULs and terminal escapes — make a descriptor hostile regardless of
    intent, and the refusal lands at registration, before the module can be
    discovered by anyone.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field} must not be empty")
    if _CONTROL_CHARS.search(cleaned):
        raise ValueError(f"{field} carries control characters")
    return cleaned


def _check_schema_object(schema: dict[str, Any], field: str, *, depth: int) -> None:
    """Structural check of a typed schema at registration time.

    Only the JSON-schema subset the host's own validator
    (``maistro.tools.contracts.validate_tool_arguments``) enforces is
    accepted, so a schema the registry admitted is one it can actually
    enforce at instantiation — no advertised-but-unenforceable schemas.
    """
    if depth > _MAX_SCHEMA_DEPTH:
        raise ValueError(f"{field} nests deeper than {_MAX_SCHEMA_DEPTH} levels")
    unknown = set(schema) - _SCHEMA_KEYS
    if unknown:
        raise ValueError(f"{field} carries unsupported schema key(s): {sorted(unknown)}")
    if schema.get("type") != "object":
        raise ValueError(f"{field} must declare type 'object'")
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise ValueError(f"{field} has invalid properties/required declarations")
    if not set(required) <= set(properties):
        raise ValueError(f"{field} requires properties it does not declare")
    additional = schema.get("additionalProperties", True)
    if not isinstance(additional, bool):
        raise ValueError(f"{field} additionalProperties must be a boolean")
    for prop_name, prop_schema in properties.items():
        _check_schema_property(prop_schema, f"{field}.{prop_name}", depth=depth + 1)


def _check_schema_property(prop_schema: Any, field: str, *, depth: int) -> None:
    """One property of a typed object schema: closed keys, enforceable types."""
    if not isinstance(prop_schema, dict):
        raise ValueError(f"{field} is not a schema object")
    unexpected = set(prop_schema) - _SCHEMA_KEYS
    if unexpected:
        raise ValueError(f"{field} has unsupported key(s): {sorted(unexpected)}")
    prop_type = prop_schema.get("type")
    if prop_type not in _SCHEMA_TYPE_NAMES:
        raise ValueError(f"{field} has unsupported type {prop_type!r}")
    if prop_type == "object":
        _check_schema_object(prop_schema, field, depth=depth)
    if prop_type == "array" and "items" in prop_schema:
        items = prop_schema["items"]
        if not isinstance(items, dict):
            raise ValueError(f"{field} has an unsupported items schema")
        # The item schema must clear the same closed-key, type and structural
        # checks as a top-level property: an admitted array is one whose
        # contents the host validator can actually enforce, with no depth- or
        # key-evading constraints smuggled inside ``items``.
        _check_schema_property(items, f"{field} items", depth=depth + 1)


def _version_compatible(requested: str, available: str) -> bool:
    """Same major, available at or after the requested minor/patch."""
    requested_major, requested_minor, requested_patch = (
        int(p) for p in _SEMVER_RE.match(requested).groups()
    )
    available_major, available_minor, available_patch = (
        int(p) for p in _SEMVER_RE.match(available).groups()
    )
    if requested_major != available_major:
        return False
    return (available_minor, available_patch) >= (requested_minor, requested_patch)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------


class ModuleRegistry:
    """One host's module catalog. Registration is import-time and first-party."""

    def __init__(self) -> None:
        self._modules: dict[str, ModuleDescriptor] = {}
        self._kind_defaults: dict[str, tuple[str, str]] = {}
        self._lock = threading.RLock()

    # -- registration --

    def register(self, descriptor: ModuleDescriptor | dict[str, Any]) -> ModuleDescriptor:
        """Admit one module, or refuse it with the reason named.

        Every admission rule is enforced here, once: envelope version, unique
        id, declared dependencies registered and version-compatible, actions
        resolved to governed refs, and availability gates well-formed.
        """
        try:
            parsed = (
                descriptor
                if isinstance(descriptor, ModuleDescriptor)
                else ModuleDescriptor.model_validate(descriptor)
            )
        except ModuleRegistryError:
            raise
        except Exception as exc:
            raise DescriptorRejected(f"module descriptor refused: {exc}") from exc
        with self._lock:
            if parsed.module_id in self._modules:
                raise DuplicateModule(
                    f"module {parsed.module_id!r} is already registered at version "
                    f"{self._modules[parsed.module_id].version}; M3 has no upgrade path"
                )
            for dep in parsed.dependencies:
                self._check_dependency(parsed, dep)
            self._modules[parsed.module_id] = parsed
            # ``_kind_defaults`` is the Home composition seam: only a
            # representation that is actually hosted on ``home`` may seed it,
            # so an editor- or dialog-only representation can never become the
            # default for its kind (Home would advertise and validate a region
            # that ``instantiate(host="home")`` refuses).
            for representation in parsed.representations:
                if "home" not in representation.hosts:
                    continue
                self._kind_defaults.setdefault(
                    representation.region_kind, (parsed.module_id, representation.representation_id)
                )
            return parsed

    def _check_dependency(self, parsed: ModuleDescriptor, dep: ModuleDependency) -> None:
        registered = self._modules.get(dep.module_id)
        if registered is None:
            raise UnknownDependency(
                f"module {parsed.module_id!r} depends on {dep.module_id!r}, which is not registered"
            )
        if not _version_compatible(dep.version, registered.version):
            raise IncompatibleDependency(
                f"module {parsed.module_id!r} needs {dep.module_id} >= {dep.version} "
                f"(same major); the host registers {registered.version}"
            )

    # -- lookup --

    def get(self, module_id: str, *, version: str | None = None) -> ModuleDescriptor:
        """The registered descriptor, honestly absent when it is not there."""
        with self._lock:
            descriptor = self._modules.get(module_id)
        if descriptor is None:
            raise UnknownModule(f"no module {module_id!r} is registered")
        if version is not None and version != descriptor.version:
            raise UnknownModuleVersion(
                f"module {module_id!r} is registered at {descriptor.version}, not {version!r}"
            )
        return descriptor

    def module_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._modules))

    def representation(self, module_id: str, representation_id: str) -> RepresentationSpec:
        descriptor = self.get(module_id)
        found = next(
            (r for r in descriptor.representations if r.representation_id == representation_id),
            None,
        )
        if found is None:
            raise UnknownRepresentation(
                f"module {module_id!r} does not offer representation {representation_id!r}"
            )
        return found

    def action(self, module_id: str, action_id: str) -> GovernedActionSpec:
        descriptor = self.get(module_id)
        found = next((a for a in descriptor.actions if a.action_id == action_id), None)
        if found is None:
            raise UnknownAction(f"module {module_id!r} does not offer action {action_id!r}")
        return found

    # -- availability --

    def availability(self, module_id: str) -> tuple[bool, str | None]:
        """Whether the module is currently usable, and honestly why not.

        A module is available when its release gate (setup optional-module
        choice) is enabled and every declared dependency is itself available.
        Unavailable is a normal state, not an error — discovery reports it,
        instantiation and actions refuse it.
        """
        descriptor = self.get(module_id)
        if descriptor.optional_gate is not None:
            from services.optional_modules import module_enabled

            if not module_enabled(descriptor.optional_gate):
                return False, f"optional module {descriptor.optional_gate!r} is not enabled"
        for dep in descriptor.dependencies:
            dep_ok, dep_reason = self.availability(dep.module_id)
            if not dep_ok:
                return False, f"dependency {dep.module_id!r} unavailable: {dep_reason}"
        return True, None

    # -- discovery --

    def discover(
        self,
        *,
        host: str | None = None,
        resource_type: str | None = None,
        scopes: frozenset[str] | set[str] | None = None,
        include_unavailable: bool = False,
    ) -> tuple[RepresentationEntry, ...]:
        """Representations compatible with the query, with honest availability.

        ``host`` and ``resource_type`` narrow to what can actually be hosted or
        bound; ``scopes`` keeps only representations whose required scopes the
        caller holds (``None`` skips scope filtering — the entries still carry
        ``required_scopes`` so every caller can see the gate); modules that are
        gated off or have unavailable dependencies are left out unless
        ``include_unavailable`` asks for them by name.
        """
        if host is not None and host not in HOSTS:
            raise IncompatibleHost(f"{host!r} is not a governed host surface")
        if resource_type is not None and resource_type not in RESOURCE_TYPES:
            raise IncompatibleResourceType(f"{resource_type!r} is not a canonical resource type")
        entries: list[RepresentationEntry] = []
        for module_id in self.module_ids():
            descriptor = self.get(module_id)
            available, reason = self.availability(module_id)
            if not available and not include_unavailable:
                continue
            for representation in descriptor.representations:
                if host is not None and host not in representation.hosts:
                    continue
                if resource_type is not None and resource_type not in representation.resource_types:
                    continue
                if scopes is not None and not set(representation.required_scopes) <= set(scopes):
                    continue
                entries.append(
                    RepresentationEntry(
                        module_id=module_id,
                        module_version=descriptor.version,
                        module_title=descriptor.title,
                        representation_id=representation.representation_id,
                        description=representation.description,
                        hosts=representation.hosts,
                        region_kind=representation.region_kind,
                        resource_types=representation.resource_types,
                        required_scopes=representation.required_scopes,
                        available=available,
                        availability_reason=reason,
                    )
                )
        return tuple(entries)

    def default_home_region_kinds(self) -> tuple[str, ...]:
        """The composition kinds Home can start from, in catalog order."""
        return tuple(k for k in REGION_KINDS if k in self._kind_defaults)

    # -- instantiation (the User and Agent shared contract) --

    def instantiate(
        self,
        module_id: str,
        representation_id: str,
        *,
        host: str,
        resource_type: str = "none",
        resource_id: str | None = None,
        config: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
    ) -> InstantiatedRepresentation:
        """Turn (module, representation, host, resources, config) into a governed instance.

        This is the whole instantiation contract in one door: representation
        known, hosted on the requested surface, module currently available,
        resource reference of a type the representation binds and shaped like
        a reference, configuration and context valid against the
        representation's typed schemas. The User path and the Agent path both
        go through here (the Agent through ``services.home_layouts``), so
        neither can instantiate what the other cannot.
        """
        descriptor = self.get(module_id)
        representation = self.representation(module_id, representation_id)
        if host not in representation.hosts:
            raise IncompatibleHost(
                f"representation {module_id}/{representation_id} is not hosted on {host!r} "
                f"(hosts: {', '.join(representation.hosts)})"
            )
        available, reason = self.availability(module_id)
        if not available:
            raise UnavailableModule(f"module {module_id!r} is unavailable: {reason}")
        if resource_type not in representation.resource_types:
            raise IncompatibleResourceType(
                f"representation {module_id}/{representation_id} binds "
                f"{', '.join(representation.resource_types)}, not {resource_type!r}"
            )
        if resource_type == "none":
            if resource_id is not None:
                raise IncompatibleResourceType("a 'none' resource reference carries no resource id")
        else:
            if not resource_id or not _RESOURCE_ID_RE.fullmatch(resource_id):
                raise IncompatibleResourceType(
                    "resource_id must be 1-256 characters with no whitespace or control characters"
                )
        validated_config = self._validated_payload(representation.config_schema, config, "config")
        validated_context = self._validated_payload(
            representation.context_schema, context, "context"
        )
        return InstantiatedRepresentation(
            module_id=module_id,
            module_version=descriptor.version,
            representation_id=representation_id,
            host=host,
            region_kind=representation.region_kind,
            resource_type=resource_type,
            resource_id=resource_id,
            config=validated_config,
            context=validated_context,
        )

    def _validated_payload(
        self, schema: dict[str, Any] | None, payload: dict[str, Any] | None, field: str
    ) -> dict[str, Any]:
        if schema is None:
            if payload:
                raise SchemaRejected(f"representation declares no {field} schema; none is accepted")
            return {}
        try:
            validate_tool_arguments(schema, payload or {})
        except ToolArgumentError as exc:
            raise SchemaRejected(f"{field} rejected by the representation's schema: {exc}") from exc
        return dict(payload or {})

    # -- governed actions --

    def resolve_action(self, module_id: str, action_id: str, principal: Any) -> ResolvedAction:
        """Resolve a named action to its canonical ref, re-authorizing now.

        Every call re-runs the whole chain — module availability, ref
        resolution against the live canonical registries, and the principal's
        permission against the host policy tables — so a receipt from an
        earlier resolution authorizes nothing, and a client that forged an
        ``available: true`` into rendered metadata gains nothing.
        """
        self.get(module_id)
        action = self.action(module_id, action_id)
        available, reason = self.availability(module_id)
        if not available:
            raise UnavailableModule(f"module {module_id!r} is unavailable: {reason}")
        if action.capability is not None:
            resolved = self._resolve_capability(action)
            receipt = ResolvedAction(
                module_id=module_id,
                action_id=action_id,
                ref_kind="capability",
                capability_slot=action.capability.slot,
                capability_provider=resolved,
                permission=action.permission,
            )
        else:
            seam = GOVERNED_SEAMS[action.service.seam]  # type: ignore[union-attr]
            resolved = self._resolve_seam(seam)
            receipt = ResolvedAction(
                module_id=module_id,
                action_id=action_id,
                ref_kind="service",
                service_seam=action.service.seam,  # type: ignore[union-attr]
                handler=resolved,
                permission=action.permission,
            )
        self._reauthorize(principal, action.permission)
        return receipt

    def _resolve_capability(self, action: GovernedActionSpec) -> str:
        """The provider name, or an honest refusal — never a guess."""
        from services.engine import get_engine

        ref = action.capability
        registry = get_engine().capabilities
        if ref.slot not in registry.slots():
            raise ActionUnavailable(f"capability slot {ref.slot!r} does not exist")
        if ref.provider not in registry.installed(ref.slot):
            raise ActionUnavailable(
                f"provider {ref.provider!r} is not installed in slot {ref.slot!r}"
            )
        if not registry.is_enabled(ref.slot):
            raise ActionUnavailable(f"capability slot {ref.slot!r} is disabled")
        active = registry.active_name(ref.slot)
        if active is not None and active != ref.provider:
            raise ActionUnavailable(
                f"slot {ref.slot!r} is served by {active!r}, not {ref.provider!r}"
            )
        return ref.provider

    def _resolve_seam(self, seam: GovernedSeam) -> str:
        """The handler dotted path, verified importable right now."""
        module_name, _, attr = seam.handler.partition(":")
        if not attr:
            raise ActionUnavailable(f"seam handler {seam.handler!r} is not module:attr shaped")
        try:
            module = import_module(module_name)
            getattr(module, attr)
        except (ImportError, AttributeError) as exc:
            raise ActionUnavailable(
                f"seam handler {seam.handler!r} does not resolve: {type(exc).__name__}"
            ) from exc
        return seam.handler

    def _reauthorize(self, principal: Any, permission: str) -> None:
        from services.authorization import principal_has_permission

        if not principal_has_permission(principal, permission):
            raise PermissionRefused(
                f"the principal does not hold {permission!r}; the action is refused, not hidden"
            )

    # -- the Home composition seam --

    def validate_regions(self, regions: Any) -> None:
        """Refuse a composition the catalog does not govern.

        Every region kind must map to a registered representation (a kind the
        layout store grew without a module is exactly the drift this check
        exists to catch), its module must be currently available, and its
        resource reference must be of a type that representation binds.
        """
        for region in regions:
            kind = getattr(region, "kind", None)
            default = self._kind_defaults.get(kind) if kind is not None else None
            if default is None:
                raise IncompatibleHost(
                    f"region kind {kind!r} has no registered module representation"
                )
            module_id, representation_id = default
            available, reason = self.availability(module_id)
            if not available:
                raise UnavailableModule(
                    f"region kind {kind!r} belongs to module {module_id!r}, which is unavailable: {reason}"
                )
            representation = self.representation(module_id, representation_id)
            resource_type = getattr(region, "resource_type", "none")
            if resource_type not in representation.resource_types:
                raise IncompatibleResourceType(
                    f"region {getattr(region, 'id', '?')!r} references {resource_type!r}, but "
                    f"{module_id}/{representation_id} binds {', '.join(representation.resource_types)}"
                )


_registry_lock = threading.Lock()
_default_registry: ModuleRegistry | None = None


def default_registry() -> ModuleRegistry:
    """The host's registry, with the first-party modules registered in it.

    First-party registration is programmatic and idempotent-per-process: M3
    adds no install routes and pulls in no marketplace (M9) dependency.
    """
    global _default_registry
    with _registry_lock:
        if _default_registry is None:
            registry = ModuleRegistry()
            for descriptor in _first_party_descriptors():
                registry.register(descriptor)
            _default_registry = registry
        return _default_registry


def _first_party_descriptors() -> list[dict[str, Any]]:
    """The shipped M3 modules, each naming what it is and what it governs.

    One Home representation per shipped region kind, referencing exactly the
    canonical resource types its kind's regions already reference (#1048).
    ``core.approvals`` is the first action-only module: it exposes the
    approval resolution as a governed capability action instead of a widget.
    """

    def home_repr(
        representation_id: str, region_kind: str, resource_types: tuple[str, ...], description: str
    ) -> dict[str, Any]:
        return {
            "representation_id": representation_id,
            "description": description,
            "hosts": ("home",),
            "region_kind": region_kind,
            "resource_types": resource_types,
        }

    return [
        {
            "module_id": "core.goals",
            "version": "1.0.0",
            "title": "Goals",
            "description": "Workspace Goal summaries projected from the canonical Goal authority.",
            "representations": [
                home_repr(
                    "goal.summary",
                    "goals",
                    ("goal", "none"),
                    "Compact Goal lens; references a canonical Goal or the Workspace's active goals.",
                )
            ],
        },
        {
            "module_id": "core.backlog",
            "version": "1.0.0",
            "title": "Backlog",
            "description": "Workspace backlog work items from the canonical backlog authority.",
            "representations": [
                home_repr(
                    "backlog.board",
                    "backlog",
                    ("backlog_item", "none"),
                    "Backlog work lens; references a canonical backlog item or the ranked list.",
                )
            ],
        },
        {
            "module_id": "core.runs",
            "version": "1.0.0",
            "title": "Runs",
            "description": "Execution evidence projected from the canonical Run spine.",
            "representations": [
                home_repr(
                    "run.activity",
                    "runs",
                    ("run", "none"),
                    "Run activity lens; references a canonical Run or the recent activity.",
                )
            ],
            "actions": [
                {
                    "action_id": "cancel_run",
                    "description": "Cancel one canonical Run through the canonical cancellation seam.",
                    "service": {"seam": "runs.cancel"},
                    "permission": "dags.write",
                    "resource_type": "run",
                }
            ],
        },
        {
            "module_id": "core.chat",
            "version": "1.0.0",
            "title": "Conversations",
            "description": "Persistent conversation sessions from the canonical chat authority.",
            "representations": [
                home_repr(
                    "chat.thread",
                    "chat",
                    ("chat_session", "none"),
                    "Conversation lens; references a canonical chat session or the active thread.",
                )
            ],
        },
        {
            "module_id": "core.design",
            "version": "1.0.0",
            "title": "Design",
            "description": "Design surfaces from the canonical design service.",
            "representations": [
                home_repr(
                    "design.surface",
                    "design",
                    ("design_surface", "none"),
                    "Design lens; references a canonical design surface or the open surface.",
                )
            ],
        },
        {
            "module_id": "core.attention",
            "version": "1.0.0",
            "title": "Attention",
            "description": "Workspace attention items from the canonical attention projection.",
            "representations": [
                home_repr(
                    "attention.feed",
                    "attention",
                    ("attention_item", "none"),
                    "Attention lens; references a canonical attention item or the live feed.",
                )
            ],
        },
        {
            "module_id": "core.notes",
            "version": "1.0.0",
            "title": "Notes",
            "description": "Free-text note regions with no canonical resource behind them.",
            "representations": [
                home_repr(
                    "note.card", "note", ("none",), "A text note the user or the Agent wrote."
                )
            ],
        },
        {
            "module_id": "core.approvals",
            "version": "1.0.0",
            "title": "Approvals",
            "description": (
                "Resolution of pending capability approvals through the canonical approval inbox."
            ),
            "actions": [
                {
                    "action_id": "resolve_approval",
                    "description": "Resolve one pending capability approval through the approval inbox.",
                    "capability": {"slot": "approval", "provider": "inbox"},
                    "permission": "approvals.resolve",
                }
            ],
        },
        {
            "module_id": "core.interactions",
            "version": "1.0.0",
            "title": "Interactions",
            "description": (
                "Project-scoped management of pending and answered external interactions, "
                "projected from the canonical HITL pause state (#2722)."
            ),
            "representations": [
                {
                    "representation_id": "interaction.tracker",
                    "description": (
                        "Interaction tracker; references a canonical attention item or the "
                        "Project's pending interactions. Hosted contextually — there is no "
                        "interactions nav destination."
                    ),
                    "hosts": ("project",),
                    "region_kind": "attention",
                    "resource_types": ("attention_item", "run"),
                }
            ],
            "actions": [
                {
                    "action_id": "answer_interaction",
                    "description": "Answer one pending interaction through the canonical HITL answer door.",
                    "service": {"seam": "hitl.answer"},
                    "permission": "dags.write",
                    "resource_type": "run",
                },
                {
                    "action_id": "remind_interaction",
                    "description": (
                        "Request one idempotent reminder for a pending interaction through the "
                        "interactions door."
                    ),
                    "service": {"seam": "interactions.remind"},
                    "permission": "dags.write",
                    "resource_type": "attention_item",
                },
                {
                    "action_id": "reassign_interaction",
                    "description": (
                        "Rebind a pending interaction to a new reviewer; the store's rebind "
                        "revokes the stale reviewer binding."
                    ),
                    "service": {"seam": "hitl.reassign"},
                    "permission": "dags.write",
                    "resource_type": "run",
                },
                {
                    "action_id": "cancel_interaction",
                    "description": "Cancel a pending interaction through the canonical HITL cancel door.",
                    "service": {"seam": "hitl.cancel"},
                    "permission": "dags.write",
                    "resource_type": "run",
                },
            ],
        },
        {
            "module_id": "core.github",
            "version": "1.0.0",
            "title": "GitHub Worksurface",
            "description": (
                "Read-only governed GitHub issue, linked PR, and check-run projections "
                "bound to an authorized Project repository (#2808)."
            ),
            "representations": [
                {
                    "representation_id": "github.issues",
                    "description": "Paginated issue browser over an authorized Project GitHub repository.",
                    "hosts": ("home", "project"),
                    "region_kind": "github",
                    "resource_types": ("github_repo", "none"),
                },
                {
                    "representation_id": "github.change_inspector",
                    "description": (
                        "Linked PR and change inspector with explicit vs heuristic linkage "
                        "and Files/Diff/Why tabs."
                    ),
                    "hosts": ("project",),
                    "region_kind": "github",
                    "resource_types": ("github_repo", "github_issue", "github_pr", "none"),
                },
                {
                    "representation_id": "github.checks",
                    "description": (
                        "Head-SHA-pinned check-run strip that never fabricates passing status "
                        "and quarantines stale heads."
                    ),
                    "hosts": ("project",),
                    "region_kind": "github",
                    "resource_types": ("github_repo", "github_pr", "none"),
                },
            ],
        },
    ]
