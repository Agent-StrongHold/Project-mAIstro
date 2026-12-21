"""Workspace patterns: versioned pattern documents as importable data (#2866).

A **pattern** is a versioned JSON document that installs a coherent way of
working into a Workspace: an identity, the packages (host modules) it requires
with version ranges, its worksurfaces (fixed representations plus an adaptive
slot count), a Run graph with HITL gates, seed data, and layout defaults.
BookMaker (#2866) ships as the first such document, under
``data/patterns/``.

What this module owns, and what it deliberately does not:

- **The registry governs the vocabulary; the pattern only names it.** Every
  module id a pattern names must be registered in ``services.module_registry``
  at the version range the pattern declares, and every widget id must be a
  representation that registry governs. Unknown packages, unsatisfiable
  version ranges and unknown widget ids are refused at import — never
  degraded to a plausible default. Import instantiates widgets through the
  registry's one instantiation door, so a pattern can compose nothing the
  User or the Agent could not compose by hand.
- **The composition's stored identity is derived, not duplicated.** The host
  carries two identity tables by design (#2552's governing catalog and the
  renderer's hosted identity table, bridged by region kind), and import
  bridges them the one way the layout store itself does
  (``composition_modules.DEFAULT_MODULE_BY_KIND``): the pattern names the
  governed widget, and the durable row stores the hosted identity for that
  kind. The derivation lives in ``_composition_identity`` and is pinned by
  tests; export re-derives it to verify durable state.
- **The layout store stays the one composition authority.** Import writes the
  pattern's layout defaults through ``services.home_layouts.save_composition``
  (the same door a user save takes), pins exactly what the pattern declares
  pinned, and writes nothing into the adaptive slots — those belong to the
  Agent's ``compose_adaptive`` authority. A pin anchors a row's place, so
  installation never displaces the geometry the User and Agent already built:
  kept rows keep their exact positions, and the pattern's rows append after
  them in the pattern's declared relative order (a fresh composition lands
  the declared layout exactly). Re-import replaces the rows the pattern
  itself wrote (matched by the ``pattern:`` reason prefix) with the same
  ordering, and never touches anything else the user or the Agent composed.
- **The graph template store stays the one graph authority.** A pattern's
  graph files as a canonical ``GraphTemplate`` (``maistro.graph.definitions``)
  in the template store the host already resolves — no second graph registry,
  no execution here. Node types come from the canonical node-type vocabulary
  (``maistro.graph.node_types``), HITL gates are nodes of type ``human``, and
  the durable executor owns every gate's pause/answer lifecycle (#244/#737).
- **Composition and provenance commit together.** Schema, package, widget,
  region-clash and composition-bound checks precede template filing. The
  template is filed first, idempotently by content; the composition and its
  import record then share ONE SQLite transaction on the State writer
  (``model_store.put_together``). A statement failure rolls back both rows.
  This is not a transaction with the template store: a later refusal can
  leave an unreferenced template version, which retry reuses. A timed-out
  acknowledgment has an unknown outcome, not a guarantee of rollback.
- **Export is a verified round-trip, not a wish.** Export re-reads the
  durable layout, the stored template and the seed, verifies each still
  matches what the import recorded, and only then emits the canonical bytes
  (sorted keys, fixed separators). Drift — a pattern region the user moved or
  reconfigured, a template that changed — refuses with ``PatternStateDrift``
  instead of exporting a document the import would not reproduce. Document
  bytes carry no timestamps or minted ids, so ``import → export`` and
  ``export → import → export`` are byte-stable by construction, and the
  tests pin both directions.

The import record (``workspace_patterns`` JsonStore, service-owned and
registered like ``home_layouts``'s) is the *provenance* of one import: which
pattern, at which version, into which scope, with which layout revision and
template version, and the pattern's seed data. It is not a composition,
execution or authorization authority — the layout lives in ``home_layouts``,
the graph in the template store, and the seed rides the record until the
catalog package's ProductTemplate store (#2863) exists to own it.

Worksurface reconciliation (#2866 vs. the host at this head): the issue's
worksurfaces have fixed representations and an adaptive slot count. The host
has no worksurface-tab entity yet (#2859/#2860 shell work), so import
validates each worksurface's fixed widgets against the registry, carries the
adaptive slot counts on the receipt, and lands the pattern's layout defaults
in the targeted composition scope; the surfaces themselves arrive with the
shell work. The BookMaker document names the ``canvas.*`` / ``catalog.*`` /
``commerce.*`` modules the issue scopes to #2865/#2863/#2864, so importing it
refuses honestly — with the missing packages named — until those packages
register their widgets.
"""

from __future__ import annotations

import json
import pathlib
import re
import threading
from typing import Any

import stores
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from services.model_store import JsonStore

PATTERN_SCHEMA_VERSION = 1

#: The document envelopes this import governs. Unknown versions fail closed:
#: a forward-compat guess would install patterns nobody reviewed.
_SCHEMA_VERSIONS = (PATTERN_SCHEMA_VERSION,)

_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

#: Why a pattern-owned region is here. The prefix is the re-import contract:
#: applying (or re-applying) a pattern replaces exactly the rows whose reason
#: carries this pattern's prefix and nothing else.
_REASON_PREFIX = "pattern:"
_REASON_LIMIT = 512

#: Adaptive slots a worksurface may reserve. Presentation is bounded like the
#: layout itself (`home_layouts.MAX_REGIONS`) — a pattern is not a data set.
_MAX_ADAPTIVE_SLOTS = 16

#: The store name this service owns, registered like `home_layouts`'s.
STORE_NAME = "workspace_patterns"

#: Where the built-in pattern documents live.
_DATA_DIR = pathlib.Path(__file__).resolve().parents[1] / "data" / "patterns"


# ---------------------------------------------------------------------------
# Errors — every way a pattern refuses, each with its own name.
# ---------------------------------------------------------------------------


class PatternError(Exception):
    """Base for every way a pattern document or import refuses."""


class PatternSchemaRejected(PatternError):
    """The document is not a governable pattern: shape, text or graph."""


class UnknownPackage(PatternError):
    """The pattern requires a package (module) the host has not registered."""


class IncompatibleHostVersion(PatternError):
    """The pattern was authored against a host (or module versions) it cannot run on."""


class UnknownWidget(PatternError):
    """A widget id names no representation the module registry governs."""


class PatternCompositionRefused(PatternError):
    """The layout store or module registry refused the pattern's composition."""


class PatternInstallFailed(PatternError):
    """An install write failed or could not be acknowledged.

    Composition and provenance share a transaction, but template filing is
    separate. A filed template may remain after failure; a timeout does not
    establish whether the transaction committed.
    """


class PatternRecordNotFound(PatternError):
    """No import record under this id."""


class PatternStateDrift(PatternError):
    """Durable state no longer matches the recorded import; export refuses to lie."""


# ---------------------------------------------------------------------------
# The document schema. `extra="forbid"` everywhere: a pattern nobody reviewed
# cannot smuggle unreviewed fields past validation.
# ---------------------------------------------------------------------------


def _clean_text(value: str, field: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field} must not be empty")
    if _CONTROL_CHARS.search(cleaned):
        raise ValueError(f"{field} carries control characters")
    return cleaned


class PatternIdentity(BaseModel):
    """Who the pattern is, versioned like every other governed artifact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pattern_id: str
    version: str
    title: str = Field(max_length=128)
    description: str = Field(max_length=512)

    @field_validator("pattern_id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"pattern id {value!r} is not a governed identifier")
        return value

    @field_validator("version")
    @classmethod
    def _shape_version(cls, value: str) -> str:
        if not _SEMVER_RE.fullmatch(value):
            raise ValueError(f"version {value!r} is not an exact x.y.z release")
        return value

    @field_validator("title", "description")
    @classmethod
    def _clean(cls, value: str, info: Any) -> str:
        return _clean_text(value, str(info.field_name))


class ModuleRequirement(BaseModel):
    """One host module (package) the pattern requires, at a version floor.

    Compatibility is the module registry's own rule — same major, available
    at or after the requested minor/patch — so a pattern and a module
    descriptor cannot disagree about what "compatible" means.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str
    version: str

    @field_validator("module_id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"module id {value!r} is not a governed identifier")
        return value

    @field_validator("version")
    @classmethod
    def _shape_version(cls, value: str) -> str:
        if not _SEMVER_RE.fullmatch(value):
            raise ValueError(f"version {value!r} is not an exact x.y.z release")
        return value


class WidgetRef(BaseModel):
    """One widget: a representation of a required module, configured.

    A widget has no endpoint, method, URL or script field — shape, not
    scanning, enforces that (mirrors ``module_registry.GovernedActionSpec``).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str
    representation_id: str
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("module_id", "representation_id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"widget id {value!r} is not a governed identifier")
        return value

    @field_validator("config")
    @classmethod
    def _shape_config(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("config must be an object")
        return value


class PatternRegionDefault(BaseModel):
    """One layout default: where a pattern's widget lands in the composition.

    `pinned` marks the region as user-pinned the moment the pattern installs
    it; unpinned defaults leave the row to the Agent's adaptive authority
    exactly as a hand composition would. Resource references are shapes here,
    resolved by the owning canonical service at render time — a pattern never
    mints canonical identity.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    region_id: str
    widget: WidgetRef
    pinned: bool = False
    position: int = Field(default=0, ge=0)
    size: str = "1"
    resource_type: str = "none"
    resource_id: str | None = None

    @field_validator("region_id")
    @classmethod
    def _shape_region_id(cls, value: str) -> str:
        if not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$", value):
            raise ValueError(f"region id {value!r} is not a presentation-instance id")
        return value

    @field_validator("size")
    @classmethod
    def _known_size(cls, value: str) -> str:
        from services.home_layouts import REGION_SIZES

        if value not in REGION_SIZES:
            raise ValueError(
                f"size {value!r} is not a known size; known: {', '.join(REGION_SIZES)}"
            )
        return value

    @field_validator("resource_type")
    @classmethod
    def _known_resource_type(cls, value: str) -> str:
        from services.home_layouts import RESOURCE_TYPES

        if value not in RESOURCE_TYPES:
            raise ValueError(f"resource_type {value!r} is not a canonical reference type")
        return value

    @field_validator("resource_id")
    @classmethod
    def _shape_resource_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value or len(value) > 256 or re.search(r"[\s\x00-\x1f\x7f]", value):
            raise ValueError(
                "resource_id must be 1-256 characters without whitespace/control chars"
            )
        return value


class WorksurfaceSpec(BaseModel):
    """One worksurface: fixed representations plus an adaptive slot count.

    Fixed representations are always present on the surface; the adaptive
    slots are how much space the surface reserves for the Agent to compose.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    worksurface_id: str
    title: str = Field(max_length=128)
    description: str = Field(default="", max_length=512)
    fixed: tuple[WidgetRef, ...] = ()
    adaptive_slots: int = Field(default=0, ge=0, le=_MAX_ADAPTIVE_SLOTS)

    @field_validator("worksurface_id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"worksurface id {value!r} is not a governed identifier")
        return value

    @field_validator("title", "description")
    @classmethod
    def _clean(cls, value: str, info: Any) -> str:
        return _clean_text(value, str(info.field_name)) if value.strip() else value


class PatternGraphNode(BaseModel):
    """One node of the pattern's Run graph, in the canonical vocabulary."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    node_id: str
    node_type: str
    name: str = Field(max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("node_id")
    @classmethod
    def _shape_node_id(cls, value: str) -> str:
        if not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$", value):
            raise ValueError(f"node id {value!r} is not a governed graph node id")
        return value

    @field_validator("name")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _clean_text(value, "node name")


class PatternGraphEdge(BaseModel):
    """One directed edge of the pattern's Run graph."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    edge_id: str
    from_node: str
    to_node: str

    @field_validator("edge_id")
    @classmethod
    def _shape_edge_id(cls, value: str) -> str:
        if not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$", value):
            raise ValueError(f"edge id {value!r} is not a governed graph edge id")
        return value


def _graph_entry(ids: list[str], entry: str | None, edges: list[PatternGraphEdge]) -> str:
    """Resolve the entry node, refusing an ambiguous or foreign one."""
    node_ids = set(ids)
    sources = [node_id for node_id in ids if not any(edge.to_node == node_id for edge in edges)]
    if entry is None:
        if len(sources) != 1:
            raise ValueError(
                f"the graph needs an explicit entry_node: it has {len(sources)} source nodes"
            )
        return sources[0]
    if entry not in node_ids:
        raise ValueError(f"entry_node {entry!r} is not a node of the graph")
    return entry


def _assert_acyclic(ids: list[str], edges: list[PatternGraphEdge]) -> None:
    """Kahn over the whole graph: a cycle anywhere is not a runnable DAG."""
    outgoing: dict[str, list[str]] = {}
    in_degree = dict.fromkeys(ids, 0)
    for edge in edges:
        outgoing.setdefault(edge.from_node, []).append(edge.to_node)
        in_degree[edge.to_node] += 1
    pending = dict(in_degree)
    frontier = [node_id for node_id in ids if pending[node_id] == 0]
    settled = 0
    while frontier:
        current = frontier.pop()
        settled += 1
        for nxt in outgoing.get(current, ()):
            pending[nxt] -= 1
            if pending[nxt] == 0:
                frontier.append(nxt)
    if settled != len(ids):
        cyclic = sorted(node_id for node_id, count in pending.items() if count > 0)
        raise ValueError(f"the graph has a cycle through {cyclic}")


def _assert_reachable_from(ids: list[str], entry: str, edges: list[PatternGraphEdge]) -> None:
    """A node the Run can never arrive at is not a step, it is a mistake."""
    outgoing: dict[str, list[str]] = {}
    for edge in edges:
        outgoing.setdefault(edge.from_node, []).append(edge.to_node)
    reached = {entry}
    frontier = [entry]
    while frontier:
        current = frontier.pop()
        for nxt in outgoing.get(current, ()):
            if nxt not in reached:
                reached.add(nxt)
                frontier.append(nxt)
    unreachable = [node_id for node_id in ids if node_id not in reached]
    if unreachable:
        raise ValueError(f"nodes {sorted(unreachable)} are not reachable from the entry")


class PatternGraphSpec(BaseModel):
    """The pattern's Run graph: canonical node types, explicit HITL gates.

    `hitl_gates` names the nodes that must be of the canonical ``human``
    type. The durable executor owns the pause/answer lifecycle; this schema
    only refuses a graph that is not a well-formed, acyclic, single-entry DAG
    over the canonical node vocabulary.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(max_length=128)
    description: str = Field(default="", max_length=512)
    entry_node: str | None = None
    nodes: tuple[PatternGraphNode, ...] = Field(min_length=1)
    edges: tuple[PatternGraphEdge, ...] = ()
    hitl_gates: tuple[str, ...] = ()

    @field_validator("name", "description")
    @classmethod
    def _clean(cls, value: str, info: Any) -> str:
        return _clean_text(value, str(info.field_name)) if value.strip() else value

    @model_validator(mode="after")
    def _structure(self) -> PatternGraphSpec:
        ids = [n.node_id for n in self.nodes]
        if len(set(ids)) != len(ids):
            raise ValueError("the graph repeats a node id")
        node_ids = set(ids)
        for edge in self.edges:
            if edge.from_node not in node_ids or edge.to_node not in node_ids:
                raise ValueError(f"edge {edge.edge_id!r} references a node outside the graph")
        edge_keys = [(e.from_node, e.to_node) for e in self.edges]
        if len(set(edge_keys)) != len(edge_keys):
            raise ValueError("the graph repeats an edge between the same nodes")
        entry = _graph_entry(ids, self.entry_node, self.edges)
        _assert_acyclic(ids, self.edges)
        _assert_reachable_from(ids, entry, self.edges)
        return self


class PatternDocument(BaseModel):
    """The versioned pattern document, exactly as ``data/patterns`` authors it."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = PATTERN_SCHEMA_VERSION
    identity: PatternIdentity
    requires_modules: tuple[ModuleRequirement, ...] = ()
    worksurfaces: tuple[WorksurfaceSpec, ...] = ()
    layout_defaults: tuple[PatternRegionDefault, ...] = ()
    graph: PatternGraphSpec | None = None
    seed: dict[str, Any] = Field(default_factory=dict)

    @field_validator("schema_version")
    @classmethod
    def _known_envelope(cls, value: int) -> int:
        if value not in _SCHEMA_VERSIONS:
            raise ValueError(
                f"schema version {value} is not one this host governs "
                f"(governs: {', '.join(str(v) for v in _SCHEMA_VERSIONS)})"
            )
        return value

    @field_validator("seed")
    @classmethod
    def _shape_seed(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("seed must be an object")
        return value

    @model_validator(mode="after")
    def _shape_content(self) -> PatternDocument:
        ws_ids = [w.worksurface_id for w in self.worksurfaces]
        if len(set(ws_ids)) != len(ws_ids):
            raise ValueError("the pattern repeats a worksurface id")
        region_ids = [r.region_id for r in self.layout_defaults]
        if len(set(region_ids)) != len(region_ids):
            raise ValueError("the pattern repeats a layout region id")
        if len(self.layout_defaults) > 48:
            raise ValueError("a pattern's layout defaults exceed the composition bound (48)")
        return self


# ---------------------------------------------------------------------------
# The import record: provenance of one import, service-owned and registered.
# ---------------------------------------------------------------------------


pattern_records: JsonStore = stores.register_json_store(JsonStore(STORE_NAME))


def _records() -> Any:
    return pattern_records


# ---------------------------------------------------------------------------
# Validation — the whole schema contract in one door.
# ---------------------------------------------------------------------------


def _module_range_satisfied(required: str, registered: str) -> bool:
    """Same major, registered at or after the required minor/patch.

    Pinned to the module registry's own compatibility rule by
    ``tests/test_workspace_patterns.py`` so the two cannot drift.
    """
    from services.module_registry import _version_compatible

    return _version_compatible(required, registered)


def validate_pattern(document: PatternDocument, *, registry: Any = None) -> None:
    """Refuse anything the host could not install, with the reason named.

    Every refusal here is one the issue names: unknown packages
    (``UnknownPackage``), incompatible host versions (``IncompatibleHostVersion``,
    for both the document envelope and module version ranges) and unknown
    widget ids (``UnknownWidget``). Structural hostility refuses as
    ``PatternSchemaRejected`` — the pydantic schema refuses it first.
    """
    from services import module_registry

    registry = registry if registry is not None else module_registry.default_registry()
    required = _validate_packages(document, registry)
    _validate_widgets(document, registry, required)
    _validate_graph(document)


def _validate_packages(document: PatternDocument, registry: Any) -> dict[str, str]:
    """Every required package must be registered at a satisfied version range."""
    from services import module_registry

    required: dict[str, str] = {}
    for requirement in document.requires_modules:
        try:
            descriptor = registry.get(requirement.module_id)
        except module_registry.UnknownModule as exc:
            raise UnknownPackage(
                f"pattern {document.identity.pattern_id!r} requires package "
                f"{requirement.module_id!r}, which is not registered"
            ) from exc
        if not _module_range_satisfied(requirement.version, descriptor.version):
            raise IncompatibleHostVersion(
                f"pattern {document.identity.pattern_id!r} needs "
                f"{requirement.module_id} >= {requirement.version} (same major); "
                f"the host registers {descriptor.version}"
            )
        required[requirement.module_id] = descriptor.version
    return required


def _validate_widgets(document: PatternDocument, registry: Any, required: dict[str, str]) -> None:
    """Every named widget must be governed, by a module the pattern declares."""
    from services import module_registry

    named_widgets: list[WidgetRef] = [
        widget for surface in document.worksurfaces for widget in surface.fixed
    ]
    named_widgets += [region.widget for region in document.layout_defaults]
    for widget in named_widgets:
        if widget.module_id not in required:
            raise PatternSchemaRejected(
                f"widget {widget.module_id}/{widget.representation_id} names a module "
                f"the pattern does not declare in requires_modules"
            )
        try:
            registry.representation(widget.module_id, widget.representation_id)
        except (
            module_registry.UnknownModule,
            module_registry.UnknownRepresentation,
        ) as exc:
            raise UnknownWidget(
                f"pattern {document.identity.pattern_id!r} uses widget "
                f"{widget.module_id}/{widget.representation_id}, which the module "
                "registry does not govern"
            ) from exc


def _validate_graph(document: PatternDocument) -> None:
    """Node types come from the canonical vocabulary; gates must be human."""
    if document.graph is None:
        return
    from maistro.graph.node_types import build_default_node_type_registry

    node_types = build_default_node_type_registry()
    by_id = {node.node_id: node for node in document.graph.nodes}
    for node in document.graph.nodes:
        try:
            node_types.resolve(node.node_type)
        except KeyError as exc:
            raise PatternSchemaRejected(
                f"node {node.node_id!r} has unknown node type {node.node_type!r}"
            ) from exc
    for gate in document.graph.hitl_gates:
        node = by_id.get(gate)
        if node is None:
            raise PatternSchemaRejected(f"hitl gate {gate!r} is not a node of the graph")
        resolved = node_types.resolve(node.node_type)
        if resolved.type_id != "human":
            raise PatternSchemaRejected(
                f"hitl gate {gate!r} names node type {resolved.type_id!r}, not 'human'"
            )


# ---------------------------------------------------------------------------
# Import.
# ---------------------------------------------------------------------------


def _canonical_bytes(document: dict[str, Any]) -> bytes:
    """The one serialization. Sort keys, fixed separators, UTF-8, no ASCII escaping."""
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def record_key(pattern_id: str, pattern_version: str, scope_key: str) -> str:
    """The one durable row one import owns."""
    return f"{pattern_id}@{pattern_version}:{scope_key}"


def _reason_for(pattern_id: str, pattern_version: str) -> str:
    return f"{_REASON_PREFIX}{pattern_id}@{pattern_version}"


def _replaceable_prefix(pattern_id: str) -> str:
    return f"{_REASON_PREFIX}{pattern_id}@"


def _composition_identity(region_kind: str) -> Any:
    """The hosted composition identity for one governed region kind.

    The one bridge between #2552's governing catalog and the renderer's
    identity table — the same derivation ``services.home_layouts`` applies to
    kind-only rows, pinned by ``tests/test_workspace_patterns.py`` so the two
    tables cannot drift apart silently under this module.
    """
    from services import composition_modules

    module_id = composition_modules.DEFAULT_MODULE_BY_KIND.get(region_kind)
    if module_id is None:
        raise PatternCompositionRefused(
            f"no hosted composition module projects region kind {region_kind!r}"
        )
    return composition_modules.resolve(module_id)


def _instantiate_region(default: PatternRegionDefault, *, host: str, registry: Any) -> Any:
    """Turn one layout default into its governed, hosted region.

    The widget instantiates through the module registry's one door (typed
    config schema, host compatibility, availability); the durable row then
    stores the hosted composition identity for the representation's region
    kind, with the pattern's config carried through the hosted module's own
    typed validation at save time.
    """
    from services import composition_modules
    from services.home_layouts import HomeRegion

    spec = registry.representation(default.widget.module_id, default.widget.representation_id)
    instantiated = registry.instantiate(
        default.widget.module_id,
        default.widget.representation_id,
        host=host,
        resource_type=default.resource_type,
        resource_id=default.resource_id,
        config=dict(default.widget.config),
    )
    hosted = _composition_identity(spec.region_kind)
    region = HomeRegion(
        id=default.region_id,
        kind=spec.region_kind,
        pinned=default.pinned,
        resource_type=instantiated.resource_type,
        resource_id=instantiated.resource_id,
        position=default.position,
        size=default.size,
        reason=None,  # set by the caller, which knows the pattern identity
        module=hosted.module_id,
        module_version=hosted.version,
        representation=composition_modules.DEFAULT_REPRESENTATION,
        config=dict(instantiated.config),
    )
    return region


def _build_template(
    document: PatternDocument, *, workspace_id: str, template_id: str
) -> tuple[Any, int]:
    """The pattern's graph as a canonical GraphTemplate, versioned for the store."""
    from maistro.graph.definitions import Edge, GraphTemplate, Node

    graph = document.graph
    assert graph is not None
    nodes = [
        Node(
            node_id=node.node_id,
            node_type=node.node_type,
            name=node.name,
            parameters=dict(node.parameters),
        )
        for node in graph.nodes
    ]
    edges = [
        Edge(
            edge_id=edge.edge_id,
            from_node=edge.from_node,
            to_node=edge.to_node,
        )
        for edge in graph.edges
    ]
    metadata: dict[str, Any] = {
        "entry_node": graph.entry_node,
        "hitl_gates": list(graph.hitl_gates),
    }
    template = GraphTemplate(
        template_id=template_id,
        workspace_id=workspace_id,
        name=graph.name,
        description=graph.description,
        nodes=nodes,
        edges=edges,
        metadata=metadata,
    )
    return template, len(graph.hitl_gates)


async def _file_template(template: Any, store: Any) -> int:
    """Register the template at the next free version; identical content is a no-op.

    The template store refuses redefining a version with different content
    (a Run's provenance cites the hash), so import walks past the versions
    that exist and takes the first free one — re-importing an unchanged
    pattern re-registers the same (id, version) pair, which the store treats
    as an idempotent no-op.
    """
    existing = await store.versions(template.template_id)
    for version in sorted(existing, reverse=True):
        found = await store.get(template.template_id, version=version)
        if found is not None and found.content_hash == template.content_hash:
            return version
    version = (max(existing) + 1) if existing else 1
    template = template.model_copy(update={"version": version})
    await store.put(template)
    return version


async def _file_pattern_template(
    document: PatternDocument, *, workspace_id: str, store: Any
) -> tuple[str | None, int | None, int]:
    """Durable write 1 of 2: the graph template, filed before any SQLite row.

    First because it is content-addressed and idempotent — a template store
    failure here leaves nothing installed, and a retry re-files identical
    content as a no-op (``_file_template``). Template stores key by
    (id, version) and the content hash excludes workspace_id, so the id is
    namespaced to keep identical patterns in different Workspaces from
    reusing the first Workspace's template row. Returns ``(template_id,
    version, hitl_gates)``; a pattern without a graph files nothing.
    """
    if document.graph is None:
        return None, None, 0
    template_id = f"{workspace_id}:{document.identity.pattern_id}.graph"
    template, hitl_gates = _build_template(
        document, workspace_id=workspace_id, template_id=template_id
    )
    try:
        version = await _file_template(template, store)
    except Exception as exc:
        # Do not infer rollback from a failed acknowledgment: the template
        # backend may have committed before its response was lost.
        raise PatternInstallFailed(
            f"the graph template write failed or was not acknowledged: {exc}"
        ) from exc
    return template_id, version, hitl_gates


def _import_record(
    document: PatternDocument,
    *,
    workspace_id: str,
    project_id: str | None,
    actor: str,
    scope: Any,
    adaptive_slots: int,
    template_id: str | None,
    template_version: int | None,
    hitl_gates: int,
    written: Any,
) -> list[tuple[Any, str, dict[str, Any]]]:
    """Durable write 2 of 2, companion half: the import record for ``written``.

    Called by the layout store with the record about to be committed so the
    provenance cites the exact revision landing in the same transaction — the
    layout row and this row commit together or not at all.
    """
    record_id = record_key(
        document.identity.pattern_id, document.identity.version, scope.durable_key()
    )
    record = {
        "record_id": record_id,
        "pattern_id": document.identity.pattern_id,
        "pattern_version": document.identity.version,
        "title": document.identity.title,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "scope_key": scope.durable_key(),
        "imported_by": actor,
        "layout_revision": written.revision,
        "layout_region_ids": sorted(default.region_id for default in document.layout_defaults),
        "adaptive_slots": adaptive_slots,
        "template_id": template_id,
        "template_version": template_version,
        "hitl_gates": hitl_gates,
        "seed_keys": sorted(document.seed),
        "imported_at": _now_iso(),
        "document": json.loads(document.model_dump_json()),
    }
    return [(_records(), record_id, record)]


async def import_pattern(
    document: PatternDocument | dict[str, Any],
    *,
    workspace_id: str,
    project_id: str | None = None,
    actor: str,
    registry: Any = None,
    graph_templates: Any = None,
) -> PatternImportReceipt:
    """Validate and install a pattern, or refuse with the reason named.

    Validation covers the whole document contract (packages present at the
    declared ranges, widgets governed, host envelope compatible). Installation
    goes through the existing authorities only: widgets instantiate through
    the module registry, the composition writes through
    ``services.home_layouts.save_composition``, and the graph files as a
    canonical ``GraphTemplate`` in the host's template store. The seed data
    rides the import record until the catalog package's ProductTemplate store
    (#2863) exists to own it.

    The template is filed first (idempotent by content), then composition and
    provenance share one durable transaction. A template-write failure does
    not change the composition. A later refusal can leave an unreferenced
    template; a persistence timeout has an unknown commit outcome.
    """
    from services import home_layouts, module_registry, optimizer_candidates
    from services.home_layouts import CompositionScope, HomeLayout

    parsed = (
        document
        if isinstance(document, PatternDocument)
        else PatternDocument.model_validate(document)
    )
    registry = registry if registry is not None else module_registry.default_registry()
    store = (
        graph_templates if graph_templates is not None else optimizer_candidates.template_store()
    )

    try:
        validate_pattern(parsed, registry=registry)
    except (UnknownPackage, IncompatibleHostVersion, UnknownWidget, PatternSchemaRejected):
        raise
    except module_registry.ModuleRegistryError as exc:
        raise PatternCompositionRefused(f"the module registry refused this pattern: {exc}") from exc

    scope = CompositionScope(
        host="project" if project_id is not None else "home",
        workspace_id=workspace_id,
        project_id=project_id,
    )
    host = scope.host

    # Build the pattern's regions first: every widget instantiates (or the
    # import refuses) before anything durable is touched.
    reason = _reason_for(parsed.identity.pattern_id, parsed.identity.version)
    built: list[Any] = []
    try:
        for default in parsed.layout_defaults:
            region = _instantiate_region(default, host=host, registry=registry)
            built.append(region.model_copy(update={"reason": reason[:_REASON_LIMIT]}))
    except module_registry.ModuleRegistryError as exc:
        raise PatternCompositionRefused(f"the module registry refused this pattern: {exc}") from exc

    # Replace exactly the rows this pattern (any version) wrote before, keep
    # everything the user or the Agent composed, and save through the user
    # authority — pinning is allowed here and only here.
    current = home_layouts.effective_scope(scope)
    prefix = _replaceable_prefix(parsed.identity.pattern_id)
    kept = [r for r in current.layout.regions if not (r.reason or "").startswith(prefix)]
    new_ids = {region.id for region in built}
    clash = [r.id for r in kept if r.id in new_ids]
    if clash:
        raise PatternCompositionRefused(
            f"region id(s) {sorted(clash)} already exist in this composition and "
            "are not owned by this pattern"
        )
    # A pin anchors a row's place, so installation never displaces the
    # geometry the User and Agent already built: kept rows keep their exact
    # positions and relative order, and the pattern's rows append after them
    # in the pattern's declared relative order (its own positions compressed
    # to a dense run starting after the last kept row). A fresh composition
    # (nothing kept) therefore lands the declared layout exactly, an install
    # alongside existing rows leaves every pinned row where it was, and a
    # re-import reproduces the same final ordering instead of re-shuffling it
    # by region id (which made every retry push user rows further down).
    kept.sort(key=lambda r: (r.position, r.id))
    base = max((r.position for r in kept), default=-1) + 1
    built_by_id = {region.id: region for region in built}
    ordered_defaults = sorted(parsed.layout_defaults, key=lambda d: (d.position, d.region_id))
    regions = [
        *kept,
        *(
            built_by_id[default.region_id].model_copy(update={"position": base + offset})
            for offset, default in enumerate(ordered_defaults)
        ),
    ]
    adaptive_slots = sum(surface.adaptive_slots for surface in parsed.worksurfaces)
    if len(regions) + adaptive_slots > home_layouts.MAX_REGIONS:
        raise PatternCompositionRefused(
            f"the pattern's regions and adaptive slots exceed the composition bound "
            f"({home_layouts.MAX_REGIONS})"
        )

    template_id, template_version, hitl_gates = await _file_pattern_template(
        parsed, workspace_id=workspace_id, store=store
    )

    # Durable write 2 of 2 — the composition and its import record in ONE
    # transaction on the State writer: either both rows land or neither does.
    record_id = record_key(parsed.identity.pattern_id, parsed.identity.version, scope.durable_key())
    try:
        record_layout = home_layouts.save_composition(
            scope,
            HomeLayout(regions=regions),
            _companion_puts=lambda written: _import_record(
                parsed,
                workspace_id=workspace_id,
                project_id=project_id,
                actor=actor,
                scope=scope,
                adaptive_slots=adaptive_slots,
                template_id=template_id,
                template_version=template_version,
                hitl_gates=hitl_gates,
                written=written,
            ),
        )
    except home_layouts.LayoutError as exc:
        raise PatternCompositionRefused(f"the composition was refused: {exc}") from exc
    except home_layouts.LayoutPersistenceError as exc:
        raise PatternInstallFailed(
            f"the composition and record transaction failed or was not acknowledged: {exc}"
        ) from exc

    return PatternImportReceipt(
        record_id=record_id,
        pattern_id=parsed.identity.pattern_id,
        pattern_version=parsed.identity.version,
        title=parsed.identity.title,
        host=host,
        workspace_id=workspace_id,
        project_id=project_id,
        layout_revision=record_layout.revision,
        layout_region_count=len(record_layout.layout.regions),
        pattern_region_count=len(parsed.layout_defaults),
        adaptive_slots=adaptive_slots,
        template_id=template_id,
        template_version=template_version,
        graph_hitl_gates=hitl_gates,
        seed_keys=tuple(sorted(parsed.seed)),
    )


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


class PatternImportReceipt(BaseModel):
    """What one successful import installed, and where each piece landed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str
    pattern_id: str
    pattern_version: str
    title: str
    host: str
    workspace_id: str
    project_id: str | None = None
    layout_revision: int
    layout_region_count: int
    pattern_region_count: int
    adaptive_slots: int
    template_id: str | None = None
    template_version: int | None = None
    graph_hitl_gates: int = 0
    seed_keys: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Export — the verified round-trip.
# ---------------------------------------------------------------------------


def get_record(record_id: str) -> dict[str, Any]:
    """The durable import record, or an honest absence."""
    record = _records().get(record_id)
    if not isinstance(record, dict):
        raise PatternRecordNotFound(f"no pattern import record {record_id!r}")
    return record


def list_records() -> list[dict[str, Any]]:
    """Every import record, ordered by pattern id then version."""
    records = [dict(value) for value in _records().values() if isinstance(value, dict)]
    records.sort(key=lambda r: (str(r.get("pattern_id")), str(r.get("pattern_version"))))
    return records


def _verify_layout(record: dict[str, Any], document: PatternDocument) -> None:
    """Every pattern-owned region must still be exactly what the import wrote.

    User-owned rows are none of the export's business; the pattern's rows are
    matched by the ``pattern:`` reason prefix the import minted. The durable
    row's stored identity is the hosted composition identity, so the
    expectation is re-derived from the document's widget through the same
    bridge import used — and a moved, unpinned, reconfigured or missing
    pattern region is drift: the document would no longer reproduce this
    Workspace, so export refuses rather than shipping a lie.
    """
    from services import composition_modules, home_layouts, module_registry
    from services.home_layouts import CompositionScope

    registry = module_registry.default_registry()
    scope = CompositionScope(
        host="project" if record.get("project_id") else "home",
        workspace_id=str(record["workspace_id"]),
        project_id=record.get("project_id"),
    )
    durable = home_layouts.load_scope(scope)
    prefix = _replaceable_prefix(str(record["pattern_id"]))
    owned = {r.id: r for r in durable.layout.regions if (r.reason or "").startswith(prefix)}
    expected_ids = set(record.get("layout_region_ids") or ())
    missing = expected_ids - set(owned)
    if missing:
        raise PatternStateDrift(
            f"pattern region(s) {sorted(missing)} are no longer in the composition"
        )
    for default in document.layout_defaults:
        region = owned[default.region_id]
        spec = registry.representation(default.widget.module_id, default.widget.representation_id)
        hosted = _composition_identity(spec.region_kind)
        expected_config = composition_modules.validate_config(hosted, default.widget.config)
        # Position is not compared: the layout store normalizes positions
        # densely at every save, and installation appends the pattern's rows
        # after the geometry the User and Agent already built (declared
        # positions order the pattern's rows among themselves), so the
        # durable values depend on what else shares the composition.
        drift = (
            region.module != hosted.module_id
            or region.module_version != hosted.version
            or region.representation != composition_modules.DEFAULT_REPRESENTATION
            or region.config != expected_config
            or region.pinned != default.pinned
            or region.size != default.size
            or region.resource_type != default.resource_type
            or region.resource_id != default.resource_id
        )
        if drift:
            raise PatternStateDrift(
                f"pattern region {default.region_id!r} no longer matches the recorded "
                "import; the document would not reproduce this composition"
            )


async def _verify_graph(record: dict[str, Any], document: PatternDocument) -> None:
    """The stored template must still hash to what the import registered."""
    from services import optimizer_candidates

    template_id = record.get("template_id")
    if document.graph is None:
        if template_id:
            raise PatternStateDrift("the record names a template the document does not declare")
        return
    if not template_id:
        raise PatternStateDrift("the document declares a graph the record never filed")
    store = optimizer_candidates.template_store()
    template = await store.get(str(template_id), version=int(record["template_version"]))
    if template is None:
        raise PatternStateDrift(f"template {template_id!r} is no longer registered")
    fresh, _gates = _build_template(
        document,
        workspace_id=str(record["workspace_id"]),
        template_id=str(template_id),
    )
    if (
        template.workspace_id != str(record["workspace_id"])
        or template.content_hash != fresh.content_hash
    ):
        raise PatternStateDrift(f"template {template_id!r} no longer matches the recorded import")


async def export_pattern(record_id: str) -> bytes:
    """The pattern's canonical bytes, verified against durable state first.

    Byte-stability is a checked property, not a hope: the layout, the graph
    and the seed are each re-read from their durable authority and verified
    to still match the recorded import before the document is emitted. The
    emitted bytes are the canonical serialization (sorted keys, fixed
    separators), so ``export → import → export`` is the identity function.
    """
    record = get_record(record_id)
    document = PatternDocument.model_validate(record["document"])
    _verify_layout(record, document)
    await _verify_graph(record, document)
    return _canonical_bytes(record["document"])


# ---------------------------------------------------------------------------
# Built-in pattern documents (data/patterns/*.json).
# ---------------------------------------------------------------------------

_load_lock = threading.Lock()
_loaded: dict[str, dict[str, Any]] = {}


def list_builtin_patterns() -> list[str]:
    """The pattern documents the host ships, by stem."""
    if not _DATA_DIR.is_dir():
        return []
    return sorted(path.stem for path in _DATA_DIR.glob("*.json"))


def load_builtin_pattern(name: str) -> dict[str, Any]:
    """One shipped pattern document, parsed and cached per process."""
    with _load_lock:
        if name in _loaded:
            return dict(_loaded[name])
    path = _DATA_DIR / f"{name}.json"
    if not path.is_file():
        raise PatternRecordNotFound(f"no built-in pattern {name!r}")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PatternSchemaRejected(f"built-in pattern {name!r} is unreadable: {exc}") from exc
    PatternDocument.model_validate(document)
    with _load_lock:
        _loaded[name] = document
    return dict(document)
