"""Workspace-scoped Home layout: durable, revision-checked, authority-split (#1048).

Workspace Home (#1048) is a composition of miniature projections over canonical
resources. It owns no domain object: a region carries a *reference* —
``(resource_type, resource_id)`` — to a Goal, backlog item, run, chat session
or design surface that its canonical service already owns. Pinning changes
presentation only; saving a layout never copies or forks the referenced
resource, and two regions (or two surfaces) may reference the same resource.

#2554 generalizes this service into the **shared persistent adaptive
composition runtime** for Home *and* Projects. The generalization keeps one
durable store, one lock, one revision contract and one authority split:

- A region may name the first-party ``module@version`` it renders (resolved
  against ``services.composition_modules``), the representation it wants, and
  a typed, closed configuration. Kind-only payloads keep working: they
  resolve to the kind's default module at write time, so legacy rows and
  legacy clients render without migration and every newly written row is
  self-describing.
- A ``CompositionScope`` keys a composition to its canonical host: the
  Workspace-wide Home, or one canonical Project (#38's scope tree). Project
  compositions live beside Home in this same store under their own durable
  keys — no parallel authoritative store, no per-principal copy. Composition
  is host-shared by contract: personal-vs-shared layout ownership is #2551's
  undecided call, and until it lands the runtime does not invent a second,
  principal-keyed composition authority.
- The granular controls (add / configure / move / resize / remove / pin /
  adaptive compose) are all revisions-checked writes through the same lock
  and the same read-back discipline as a full-layout save, so two editors
  conflict loudly instead of silently overwriting.

This module holds the durable half of that contract, keyed by the canonical
Workspace ID — not the principal, which is what `services/dashboard_layouts.py`
keys the per-principal dashboard on. The properties it exists to hold are the
ones its dashboard sibling holds, plus one that is Home-specific:

- **A write that did not land is not a success.** Every save is written, read
  back from the durable row (not the cache dict), and refused with
  `LayoutPersistenceError` when what came back is not what went in. The same
  writer-settle discipline as the dashboard: `PersistedStore` queues the
  transaction, so a full disk fails on the writer thread after the request
  would otherwise have answered 200.
- **A save is against a revision.** A stale `expected_revision` is refused
  with `LayoutConflictError` so two concurrent editors cannot silently
  overwrite each other — the same contract `PUT /v1/dashboard/layout` already
  gives the SPA. Both error types are the dashboard module's own classes
  on purpose: one revision contract, one persistence contract, one vocabulary
  for both surfaces.
- **The Agent composes only the unpinned space.** `compose_adaptive` is the
  one write path for the Workspace Agent's adaptive decisions, and it refuses
  — with `PinnedRegionWriteError` — any payload that adds a pinned region,
  unpins one, moves one, or drops one. A user who pins 100% of Home has left
  the Agent nothing to compose, and the service enforces that rather than
  trusting every caller to re-derive it.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from datetime import UTC, datetime
from itertools import count
from typing import Any, Literal

import stores
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from services import composition_modules
from services.dashboard_layouts import (
    LayoutConflictError,
    LayoutPersistenceError,
    _backend,
    _settle,
)
from services.model_store import JsonStore

logger = logging.getLogger("hive.home")

SCHEMA_VERSION = 1

#: The `stores.py` key this service reads and writes. Named for the same
#: reason `dashboard_layouts.STORE_NAME` is: the durable read-back addresses
#: the backend directly, below the store.
STORE_NAME = "home_layouts"

#: Where a region may point. Each kind names the canonical service that owns
#: the referenced resource; `note` is the one region with no resource behind
#: it — a text region the user or the Agent wrote, stored here because it has
#: no other owner and must never masquerade as a Goal/chat/artifact identity.
RegionKind = Literal[
    "goals",
    "backlog",
    "runs",
    "chat",
    "design",
    "attention",
    "note",
    "knowledge",
]

#: Who placed a region, when that is recorded. Only the Agent's compose sets
#: it today; seeded defaults and user-placed regions carry `None`.
RegionOrigin = Literal["agent"]

REGION_KINDS: tuple[str, ...] = (
    "goals",
    "backlog",
    "runs",
    "chat",
    "design",
    "attention",
    "note",
    "knowledge",
)

#: Canonical resource types a region may reference. The type names the
#: authority that owns the identity; Home never mints any of them.
RESOURCE_TYPES: frozenset[str] = frozenset(
    {
        "goal",
        "backlog_item",
        "run",
        "chat_session",
        "design_surface",
        "attention_item",
        "knowledge_folder",
        "none",
    }
)

#: The resize vocabulary. A size is a relative width in the responsive grid
#: ("1" = one cell, "2" = two cells wide); the closed set keeps a layout from
#: carrying a size no renderer knows how to honor.
REGION_SIZES: tuple[str, ...] = ("1", "2")

#: Typed widget-instance ids minted by the runtime (`add_region`). An instance
#: id is a presentation identity and never a resource identity: the minted
#: shape keeps the two visually distinct in every durable row and log line.
INSTANCE_ID_PREFIX = "wi-"

#: Presentation instances are cheap and bounded. A layout that needs more
#: regions than this is not a layout, it is a data set; refuse rather than
#: store an unbounded array under one workspace key.
MAX_REGIONS = 48

_REGION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_MODULE_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_RESOURCE_ID = re.compile(r"^.{1,256}$", re.DOTALL)


class LayoutError(Exception):
    """Base for every way a Home layout operation refuses."""


class PinnedRegionWriteError(LayoutError):
    """The Agent tried to compose space the user pinned.

    Raised for every way a compose payload touches pinned space: adding a
    pinned region, rewriting an existing one, or omitting none — the pinned
    set must survive the compose exactly as it is. The user's pinned layout is
    not the Agent's to edit; the route and the chat tool both go through
    `compose_adaptive`, so this holds no matter which door the Agent takes.
    """


class HomeRegion(BaseModel):
    """One miniature surface slot. A presentation instance, never a domain row.

    `resource_type`/`resource_id` are a foreign reference into the canonical
    service that owns the identity. They are validated as shapes, never
    resolved here: resolving them is the projection read
    (`services.home_projections`), and this module must stay able to store a
    reference to a resource that exists only after the next Goal/Run lands.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: RegionKind
    pinned: bool = False
    resource_type: str = "none"
    resource_id: str | None = None
    position: int = 0
    size: str = "1"
    #: Why this region is here. The Agent fills it when it composes adaptive
    #: space ("this lens fills the focal-range gap you planned"); a pinned
    #: region's reason is the user's, and is never rewritten by a compose.
    reason: str | None = None
    #: Who put this region here, when it was the Agent. `"agent"` is set only
    #: by `compose_adaptive_scope` — every region that write lands is the
    #: Agent's pick and must carry a non-empty `reason` (refused otherwise).
    #: A user write can keep the mark on a region the Agent placed (move,
    #: resize, pin, configure) but can never assert it: `save_layout` clears
    #: it on any region the stored layout did not already mark, or whose
    #: kind/binding the user changed, so "Agent picked" is never a claim the
    #: UI or a PUT can fabricate. `None` means seeded default or user-placed.
    origin: RegionOrigin | None = None
    #: The first-party module this instance renders, resolved against
    #: `services.composition_modules`. `None` on a stored row means the row
    #: was written before modules existed (#1048 shape): it still loads and
    #: renders by kind, and the next write resolves and persists the identity.
    #: Both hosts (#1048 Home, #2554/#2556 Project) store this one vocabulary:
    #: the module registry is the authority, not a per-host manifest.
    module: str | None = None
    module_version: str | None = None
    #: Which of the module's hosted representations to render. `None` on a
    #: stored legacy row; resolved to the module default on the next write.
    representation: str | None = None
    #: The instance's own configuration, validated against the module's
    #: typed, closed schema on every write. Two instances of one module keep
    #: two configs; a config never names a destination — display only.
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("config")
    @classmethod
    def _shape_config(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("config must be an object")
        return value

    @field_validator("id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _REGION_ID.fullmatch(value):
            raise ValueError(f"region id {value!r} is not a presentation-instance id")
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
        if not _RESOURCE_ID.fullmatch(value):
            raise ValueError("resource_id must be 1-256 characters")
        return value

    @field_validator("module")
    @classmethod
    def _shape_module(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _MODULE_ID.fullmatch(value):
            raise ValueError(f"module {value!r} is not a module id")
        return value

    @field_validator("reason")
    @classmethod
    def _shape_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value[:512] if value else None

    @field_validator("size")
    @classmethod
    def _shape_size(cls, value: str) -> str:
        if value not in REGION_SIZES:
            raise ValueError(
                f"size {value!r} is not a known size; known sizes: {', '.join(REGION_SIZES)}"
            )
        return value


class HomeLayout(BaseModel):
    """The composed document a client renders. Ordered by `position`."""

    model_config = ConfigDict(extra="forbid")

    regions: list[HomeRegion] = Field(default_factory=list)

    @field_validator("regions")
    @classmethod
    def _bounded_unique(cls, regions: list[HomeRegion]) -> list[HomeRegion]:
        if len(regions) > MAX_REGIONS:
            raise ValueError(f"a Home layout holds at most {MAX_REGIONS} regions")
        seen: set[str] = set()
        for region in regions:
            # One UI component instance has one identity/location: a second
            # region with the same id is not "the same widget twice", it is a
            # malformed layout. Referencing the same *resource* from two
            # regions is fine and expected — that is a projection, not a copy.
            if region.id in seen:
                raise ValueError(f"duplicate region id {region.id!r}")
            seen.add(region.id)
        return sorted(regions, key=lambda r: (r.position, r.id))


class HomeLayoutRecord(BaseModel):
    """What is stored for one composition host. Same envelope as the dashboard's."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    revision: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    layout: HomeLayout = Field(default_factory=HomeLayout)


class CompositionScope(BaseModel):
    """Which canonical host a composition belongs to (#2554).

    `home` is the Workspace-wide surface (#1048) and keys the durable row
    exactly as it always has — the bare Workspace id — so rows written before
    this generalization keep loading with no migration. `project` is one
    canonical Project (#38's scope tree) inside that Workspace, keyed in its
    own namespace. Either way the composition is *host-shared*: every member
    of the host sees and (role permitting) edits the one composition. A
    per-principal layout ownership is #2551's call, not this runtime's —
    until that contract lands there is deliberately no principal dimension
    here to keep two competing authorities from appearing.
    """

    model_config = ConfigDict(extra="forbid")

    host: Literal["home", "project"]
    workspace_id: str
    project_id: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> CompositionScope:
        if not self.workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty canonical id")
        if self.host == "project":
            if not (self.project_id or "").strip():
                raise ValueError("a project composition names its canonical project")
        elif self.project_id is not None:
            raise ValueError("the home host is workspace-scoped: project_id must be omitted")
        return self

    def durable_key(self) -> str:
        """The one durable row this scope reads and writes."""
        if self.host == "home":
            return self.workspace_id
        return f"project:{self.workspace_id}:{self.project_id}"


#: Serializes read-modify-write, exactly like the dashboard's lock: the
#: revision check and the write have to be one critical section or two
#: concurrent saves both pass against revision N and the later one wins
#: without either being told. Reentrant because `set_region_pinned` is
#: specified as one pin applied through the same save path, not a second
#: write implementation.
_save_lock = threading.RLock()


#: The durable layout store, owned by this service rather than `stores.py`.
#: Every `stores.py` store is a row in the cutover retirement ledger (#1046)
#: and a retiring surface may not gain consumers, so durable state added by
#: #1048 lives beside the only code that writes it — the same move `settings`
#: made out of `stores.py` (#334) — while `stores.register_json_store` keeps
#: the deployment's persistence wiring and initialization centralized, so the
#: store cannot silently miss the configured backend and stop surviving a
#: restart.
layout_store: JsonStore = stores.register_json_store(JsonStore(STORE_NAME))


def _store() -> Any:
    return layout_store


def _mint_instance_id(module_id: str) -> str:
    """A fresh typed widget-instance id: `wi-<module>-<random>`.

    Random on purpose: the id is a presentation identity the runtime mints,
    never derived from the bound resource (a resource may be shown by two
    instances at once and may later be deleted without either id meaning
    anything about the other).
    """
    slug = re.sub(r"[^a-z0-9]+", "-", module_id.lower()).strip("-")
    return f"{INSTANCE_ID_PREFIX}{slug}-{uuid.uuid4().hex[:12]}"


def _resolve_regions(regions: list[HomeRegion]) -> list[HomeRegion]:
    """Resolve every region's module identity, or refuse the write.

    One resolution pass for every write path. For each region:

    - resolve the module — the named one, else the kind's default (the legacy
      shape, resolved lazily and then persisted so the row becomes
      self-describing);
    - refuse an unknown module, an unknown version, or an unsupported
      representation (fail closed — `ModuleUnavailable` becomes a
      `LayoutError`, so every door answers 422, never a 500);
    - refuse a module whose kind differs from the region's (a goal card does
      not masquerade in the chat section) and a binding outside the module's
      closed resource-type set;
    - validate the config against the module's typed schema and store the
      normalized result (defaults filled, nothing unknown).
    """
    resolved: list[HomeRegion] = []
    for region in regions:
        try:
            if region.module is None:
                spec = composition_modules.default_module_for_kind(region.kind)
            else:
                spec = composition_modules.resolve(region.module, version=region.module_version)
                if spec.kind != region.kind:
                    raise LayoutError(
                        f"module {spec.module_id!r} projects kind {spec.kind!r}, "
                        f"not the region's kind {region.kind!r}"
                    )
            representation = composition_modules.resolve_representation(spec, region.representation)
            composition_modules.validate_binding(spec, region.resource_type, region.resource_id)
            config = composition_modules.validate_config(spec, region.config)
        except (
            composition_modules.ModuleUnavailable,
            composition_modules.ConfigInvalid,
        ) as exc:
            # The module table's refusals join the layout's own vocabulary so
            # every door — route, Agent tool, direct service call — answers
            # the same 422-shaped error for the same reason.
            raise LayoutError(str(exc)) from exc
        resolved.append(
            region.model_copy(
                update={
                    "module": spec.module_id,
                    "module_version": spec.version,
                    "representation": representation,
                    "config": config,
                }
            )
        )
    return resolved


def _normalize_positions(regions: list[HomeRegion]) -> list[HomeRegion]:
    """Re-rank positions to a dense 0..n-1 ordinal, preserving visual order.

    Order is (position, id) — the same sort `HomeLayout` already applies — so
    re-ranking never reorders anything; it only closes the gaps that add and
    remove leave behind, which is what makes `move_region`'s ordinal insert
    and "reorder" the same operation.
    """
    ordered = sorted(regions, key=lambda r: (r.position, r.id))
    return [region.model_copy(update={"position": index}) for index, region in enumerate(ordered)]


def _resolved_layout(layout: HomeLayout) -> HomeLayout:
    """The stored form of a submitted layout: pairs checked, identity resolved,
    positions dense."""
    _validate_resource_pairs(layout.regions)
    return HomeLayout(regions=_normalize_positions(_resolve_regions(layout.regions)))


def _empty() -> HomeLayoutRecord:
    return HomeLayoutRecord(layout=HomeLayout())


def default_layout() -> HomeLayout:
    """The composition a Workspace that never saved starts from.

    Nothing is pinned: the user has expressed no pinning preference, so the
    Agent may compose any of it (pin 0%). Regions reference kinds, not
    resources — the projection read resolves what each kind shows now. This is
    offered by `GET` without being stored, like the dashboard's preset: it
    becomes durable when the user or the Agent first saves.
    """
    kinds: list[RegionKind] = [
        "goals",
        "backlog",
        "runs",
        "chat",
        "design",
        "attention",
    ]
    return HomeLayout(
        regions=[
            HomeRegion(id=f"default-{kind}", kind=kind, pinned=False, position=i)
            for i, kind in enumerate(kinds)
        ]
    )


def default_layout_for(scope: CompositionScope) -> HomeLayout:
    """The composition a host that never saved starts from.

    Home is the Workspace-wide surface, so its default is product-defined.
    A Project tab is composed for it — by the user or by the Agent — from the
    one module registry, so an untouched Project starts empty rather than
    inheriting Home's default regions. Both hosts read the same durable rows
    and the same default rule; only the host's empty state differs.
    """
    if scope.host == "project":
        return HomeLayout(regions=[])
    return default_layout()


def load(workspace_id: str) -> HomeLayoutRecord:
    """This Workspace's stored record, or an empty one if it never saved."""
    raw = _store().get(workspace_id)
    if not isinstance(raw, dict):
        return _empty()
    try:
        return HomeLayoutRecord.model_validate(raw)
    except Exception:
        # A layout is a preference: a record a future build wrote (or a past
        # build corrupted) degrades to "not saved yet" rather than bricking
        # Home. The next save replaces it wholesale.
        logger.warning("home layout for workspace %r was unreadable; serving empty", workspace_id)
        return _empty()


def effective(workspace_id: str) -> HomeLayoutRecord:
    """What Home actually renders: the stored record, else the default."""
    record = load(workspace_id)
    if record.revision:
        return record
    return record.model_copy(update={"layout": default_layout()})


def _validate_module_kinds(regions: list[HomeRegion]) -> None:
    """The module registry (#2552) governs which compositions may be stored.

    A region kind must map to a registered first-party module representation,
    that module must be currently available (release/optional-module gate and
    dependencies), and the region's resource reference must be of a type that
    representation binds. The catalog refuses ungoverned kinds and
    unavailable modules for the user route and the Agent tool alike — this
    function is the one seam both doors share. Refusals surface as
    `LayoutError` (the route's 422), never as a bare registry exception.
    """
    from services import module_registry

    try:
        module_registry.default_registry().validate_regions(regions)
    except module_registry.ModuleRegistryError as exc:
        raise LayoutError(f"the module registry refused this composition: {exc}") from exc


def _validate_resource_pairs(regions: list[HomeRegion]) -> None:
    for region in regions:
        if region.kind == "note":
            if region.resource_type != "none" or region.resource_id is not None:
                raise LayoutError("a note region references no canonical resource")
            continue
        if region.resource_type == "none" or region.resource_id is None:
            # A live region may leave the reference unset — the projection
            # read resolves the kind to whatever the canonical service holds
            # now — but it must not name a type it does not reference.
            if region.resource_type != "none" and region.resource_id is None:
                raise LayoutError(
                    f"region {region.id!r} references resource_type "
                    f"{region.resource_type!r} without a resource_id"
                )
            continue


def _write(workspace_id: str, record: HomeLayoutRecord) -> None:
    """One upsert. Any refusal becomes a persistence failure, not a 500."""
    try:
        _store()[workspace_id] = record.model_dump(mode="json")
    except Exception as exc:
        raise LayoutPersistenceError(
            f"the home layout store refused the write for workspace {workspace_id!r}: {exc}"
        ) from exc


def _read_back(workspace_id: str, written: HomeLayoutRecord) -> HomeLayoutRecord:
    """Confirm the write against the durable row, not the cache in front of it.

    Same failure, same cure as the dashboard (`services/dashboard_layouts.py`):
    the store updates its dict before the backend is touched, and the SQLite
    backend queues the transaction — so only settling the writer and reading
    the row can tell a landed write from an acknowledged one. No backend
    configured means the dict is all there is: a deployment that chose
    in-memory state, whose durability refusal lives elsewhere (#333).
    """
    store = _store()
    backend = _backend(store)
    if backend is None:
        confirmed = load(workspace_id)
    else:
        _settle(backend)
        confirmed = _from_document(backend.get_raw(STORE_NAME, workspace_id), workspace_id)
    if confirmed.revision != written.revision:
        raise LayoutPersistenceError(
            f"the home layout for workspace {workspace_id!r} read back at revision "
            f"{confirmed.revision}, not the {written.revision} just written"
        )
    return confirmed


def _from_document(document: str | None, workspace_id: str) -> HomeLayoutRecord:
    if not document:
        return _empty()
    try:
        return HomeLayoutRecord.model_validate(json.loads(document))
    except Exception:
        logger.warning("home layout document for workspace %r was unreadable", workspace_id)
        return _empty()


def _carry_agent_origin(
    regions: list[HomeRegion], stored_regions: list[HomeRegion]
) -> list[HomeRegion]:
    """A user write keeps the Agent's mark only where the Agent actually placed it.

    `origin="agent"` survives a user save only on a region the stored layout
    already marks, with the same kind and the same canonical binding — a move,
    resize, pin or configure of the Agent's pick is still the Agent's pick,
    and its reason (the Agent's, from the compose) comes with it when the
    payload omits one. Anything else — a new id, a re-bound region, a PUT that
    claims the mark — is written as unmarked: the user authority cannot
    fabricate an Agent pick, and an Agent reason never sticks to content the
    Agent did not choose.
    """
    by_id = {r.id: r for r in stored_regions}
    out: list[HomeRegion] = []
    for region in regions:
        prior = by_id.get(region.id)
        keeps = (
            prior is not None
            and prior.origin == "agent"
            and prior.reason
            and prior.kind == region.kind
            and prior.resource_type == region.resource_type
            and prior.resource_id == region.resource_id
        )
        if keeps and prior is not None:
            out.append(
                region.model_copy(
                    update={"origin": "agent", "reason": region.reason or prior.reason}
                )
            )
        elif region.origin is not None:
            out.append(region.model_copy(update={"origin": None}))
        else:
            out.append(region)
    return out


def _require_agent_reasons(regions: list[HomeRegion]) -> None:
    """Every region the Agent composes says why it is there, or nothing is written."""
    missing = sorted(r.id for r in regions if not (r.reason or "").strip())
    if missing:
        raise LayoutError(
            f"every Agent-composed region needs a non-empty reason; missing on {missing}"
        )


def save_layout(
    workspace_id: str,
    layout: HomeLayout,
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Store the user's full layout, or raise. Returns what was read back.

    This is the *user* authority: pin 0%, some, or 100% of Home; move, resize,
    add, remove. Nothing here restricts pinning, because a user save is the
    one place pinning is allowed to change.

    `expected_revision` absent means last-write-wins, exactly the dashboard's
    contract, so both surfaces behave the same way under two editors.
    """
    resolved = _resolved_layout(layout)
    _validate_module_kinds(layout.regions)
    with _save_lock:
        stored = load(workspace_id)
        if expected_revision is not None and expected_revision != stored.revision:
            raise LayoutConflictError(expected_revision, stored)
        written = HomeLayoutRecord(
            schema_version=SCHEMA_VERSION,
            revision=stored.revision + 1,
            updated_at=datetime.now(UTC),
            layout=HomeLayout(regions=_carry_agent_origin(resolved.regions, stored.layout.regions)),
        )
        _write(workspace_id, written)
        return _read_back(workspace_id, written)


def set_region_pinned(
    workspace_id: str,
    region_id: str,
    *,
    pinned: bool,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """The Home host's pin control — see `set_region_pinned_scope`."""
    return set_region_pinned_scope(
        CompositionScope(host="home", workspace_id=workspace_id),
        region_id,
        pinned=pinned,
        expected_revision=expected_revision,
    )


def compose_adaptive(
    workspace_id: str,
    adaptive_regions: list[HomeRegion],
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """The Home host's Agent path — see `compose_adaptive_scope`."""
    return compose_adaptive_scope(
        CompositionScope(host="home", workspace_id=workspace_id),
        adaptive_regions,
        expected_revision=expected_revision,
    )


def _visible_for_write(scope: CompositionScope) -> HomeLayoutRecord:
    """What the caller is looking at, as the base a write applies to.

    A host that never saved shows its default composition, so a first pin or
    a first add persists the layout the user can see — not an empty one that
    would silently drop the rest. Home starts from its product default;
    a Project starts empty.
    """
    stored = load(scope.durable_key())
    if stored.revision:
        return stored
    return stored.model_copy(update={"layout": default_layout_for(scope)})


def _conflict_check(stored: HomeLayoutRecord, expected_revision: int | None) -> None:
    if expected_revision is not None and expected_revision != stored.revision:
        raise LayoutConflictError(expected_revision, stored)


# ---------------------------------------------------------------------------
# The shared runtime's scope-keyed operations (#2554)
# ---------------------------------------------------------------------------


def load_scope(scope: CompositionScope) -> HomeLayoutRecord:
    """This host's stored record, or an empty one if it never saved."""
    return load(scope.durable_key())


def effective_scope(scope: CompositionScope) -> HomeLayoutRecord:
    """What the host renders: the stored record, else its host default."""
    record = load(scope.durable_key())
    if record.revision:
        return record
    return record.model_copy(update={"layout": default_layout_for(scope)})


def save_composition(
    scope: CompositionScope,
    layout: HomeLayout,
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Store a host's full layout — the same user authority `save_layout` is,
    addressed by scope."""
    return save_layout(scope.durable_key(), layout, expected_revision=expected_revision)


def set_region_pinned_scope(
    scope: CompositionScope,
    region_id: str,
    *,
    pinned: bool,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Pin or unpin one region — the smallest user-authority operation.

    One operation, one door: the route, the Agent tool and any future client
    all land here, so "pinning is a presentation change, not a fork" is
    enforced (and tested) once. The region must already exist in the stored
    or default layout: pinning is not creation.
    """
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        target = next((r for r in regions if r.id == region_id), None)
        if target is None:
            raise LayoutError(f"no region {region_id!r} in the layout")
        target.pinned = pinned
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
        )


def add_region(
    scope: CompositionScope,
    *,
    module: str,
    representation: str | None = None,
    config: dict[str, Any] | None = None,
    resource_type: str = "none",
    resource_id: str | None = None,
    pinned: bool = False,
    position: int | None = None,
    reason: str | None = None,
    instance_id: str | None = None,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Add one widget instance to a host's composition — the runtime's add control.

    The instance id is minted (`wi-<module>-<random>`) unless the caller
    supplies one, so instance ids are typed and never derived from the bound
    resource. Everything about the module is resolved here — version,
    representation, config — so what lands in the store is what every later
    reader (renderer, Agent tool, API) sees, with no re-resolution drift.
    Position `None` appends; a position past the end is refused rather than
    silently clamped.
    """
    spec: composition_modules.ModuleSpec
    chosen_representation: str
    normalized_config: dict[str, Any]
    try:
        spec = composition_modules.resolve(module)
        chosen_representation = composition_modules.resolve_representation(spec, representation)
        normalized_config = composition_modules.validate_config(spec, config)
        composition_modules.validate_binding(spec, resource_type, resource_id)
    except (
        composition_modules.ModuleUnavailable,
        composition_modules.ConfigInvalid,
    ) as exc:
        raise LayoutError(str(exc)) from exc
    scope_key = scope.durable_key()
    region = HomeRegion(
        id=instance_id or _mint_instance_id(spec.module_id),
        kind=spec.kind,
        pinned=pinned,
        resource_type=resource_type,
        resource_id=resource_id,
        position=0,
        size="1",
        reason=reason,
        module=spec.module_id,
        module_version=spec.version,
        representation=chosen_representation,
        config=normalized_config,
    )
    with _save_lock:
        stored = _visible_for_write(scope)
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        # Capacity is an ordinary refusal, not a crash: check here, before the
        # one added instance would push the layout past `MAX_REGIONS`, so the
        # add routes answer the existing 422 contract (`LayoutError`) instead
        # of leaking the model validator's ValidationError as a 500.
        if len(regions) >= MAX_REGIONS:
            raise LayoutError(
                f"the composition holds at most {MAX_REGIONS} regions; remove one first"
            )
        if region.id in {r.id for r in regions}:
            raise LayoutError(f"duplicate region id {region.id!r}")
        if position is None:
            region.position = len(regions)
            regions.append(region)
        else:
            if position < 0 or position > len(regions):
                raise LayoutError(f"position {position} is outside the layout (0..{len(regions)})")
            # An in-range position is an insert index: the instance takes that
            # ordinal and the later instances shift down one.
            regions.insert(position, region)
        # Re-rank by list order so the stored dense ordinal matches the
        # insert semantics: save_layout re-sorts by (position, id), so stale
        # positions on the untouched regions would reorder the insert away.
        regions = [r.model_copy(update={"position": i}) for i, r in enumerate(regions)]
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
        )


def configure_region(
    scope: CompositionScope,
    region_id: str,
    *,
    config: dict[str, Any],
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Replace one instance's configuration — the runtime's configure control.

    The config is validated against the instance's own module. A legacy row
    without stored module identity resolves to its kind's default first, so
    configuring it persists that identity too. This is a *user* door: nothing
    restricts which region may be configured here, because the Agent's only
    write path is `compose_adaptive_scope`, which can never touch a pinned
    instance at all.
    """
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        target = next((r for r in regions if r.id == region_id), None)
        if target is None:
            raise LayoutError(f"no region {region_id!r} in the layout")
        try:
            if target.module is None:
                spec = composition_modules.default_module_for_kind(target.kind)
            else:
                spec = composition_modules.resolve(target.module, version=target.module_version)
            normalized = composition_modules.validate_config(spec, config)
        except (
            composition_modules.ModuleUnavailable,
            composition_modules.ConfigInvalid,
        ) as exc:
            raise LayoutError(str(exc)) from exc
        target.config = normalized
        target.module = spec.module_id
        target.module_version = spec.version
        target.representation = composition_modules.resolve_representation(
            spec, target.representation
        )
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
        )


def move_region(
    scope: CompositionScope,
    region_id: str,
    *,
    position: int,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Move (reorder) one instance to a new ordinal position.

    Positions are a dense ordinal, so "move" is insert-at-index and
    "reorder" is a sequence of moves — one operation, not two. Pinned and
    unpinned alike may be moved by the *user*; the Agent has no door here
    (its compose path cannot rewrite pinned instances, and its unpinned
    payload fills only the slots the pinned ones leave free, never instead
    of them).
    """
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        index = next((i for i, r in enumerate(regions) if r.id == region_id), None)
        if index is None:
            raise LayoutError(f"no region {region_id!r} in the layout")
        if position < 0 or position >= len(regions):
            raise LayoutError(f"position {position} is outside the layout (0..{len(regions) - 1})")
        target = regions.pop(index)
        regions.insert(position, target)
        # Re-rank by list order (see `add_region`): the save re-sorts by
        # (position, id), so the moved list must carry fresh dense positions.
        regions = [r.model_copy(update={"position": i}) for i, r in enumerate(regions)]
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
        )


def resize_region(
    scope: CompositionScope,
    region_id: str,
    *,
    size: str,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Resize one instance within the responsive grid's closed size set."""
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        target = next((r for r in regions if r.id == region_id), None)
        if target is None:
            raise LayoutError(f"no region {region_id!r} in the layout")
        if size not in REGION_SIZES:
            raise LayoutError(
                f"size {size!r} is not a known size; known sizes: {', '.join(REGION_SIZES)}"
            )
        target.size = size
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
        )


def remove_region(
    scope: CompositionScope,
    region_id: str,
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Remove one instance from the composition. The bound canonical resource
    is untouched: removal drops a presentation instance, never a domain row."""
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        remaining = [r for r in regions if r.id != region_id]
        if len(remaining) == len(regions):
            raise LayoutError(f"no region {region_id!r} in the layout")
        return save_layout(
            scope_key,
            HomeLayout(regions=remaining),
            expected_revision=stored.revision,
        )


def compose_adaptive_scope(
    scope: CompositionScope,
    adaptive_regions: list[HomeRegion],
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Write the Agent's composition of the unpinned space. Pinned space is refused.

    This is the *Agent* authority, and its whole boundary in one function: the
    payload may only contain unpinned regions, and the stored pinned regions
    must survive the compose exactly as they are — same id, kind, pin state,
    resource reference, position, size, config and reason. Anything else
    raises `PinnedRegionWriteError` and changes nothing. A user who pinned
    100% of the host therefore cannot have their layout rewritten by the
    Agent no matter what the Agent's model decided, and the Agent never needs
    browser/UI automation to fill its share: this function is the whole
    mechanism. The payload is module-resolved before the pinned-space check,
    so an unknown module is refused the same way a pinned overwrite is: an
    invalid compose must not half-apply.

    Every region in the payload is an Agent pick, so every one must carry a
    non-empty `reason` (`LayoutError` otherwise, nothing written) and is
    stored with `origin="agent"` — the mark the UI's "Agent picked" label and
    its "Not this" control read. Seeded defaults and user-placed regions carry
    no mark and need no reason; only this function sets it.

    Unpinned regions absent from the payload are dropped: the Agent owns the
    unpinned space's *composition*, including what it removes. The unpinned
    space itself is whatever the user left unpinned — a layout with no
    unpinned region (pin 100%, or an explicitly emptied host) leaves the
    Agent nothing to compose, and a non-empty payload for one is refused
    rather than grown into the user's fixed layout.
    """
    for region in adaptive_regions:
        if region.pinned:
            raise PinnedRegionWriteError(
                f"region {region.id!r} is pinned: the Agent composes only unpinned space"
            )
    _validate_resource_pairs(adaptive_regions)
    _validate_module_kinds(adaptive_regions)
    resolved = [
        region.model_copy(update={"origin": "agent"})
        for region in _resolve_regions(adaptive_regions)
    ]
    scope_key = scope.durable_key()
    with _save_lock:
        stored = load(scope_key)
        if expected_revision is not None and expected_revision != stored.revision:
            raise LayoutConflictError(expected_revision, stored)
        # What the user is actually looking at: a never-saved host shows
        # the default composition, so that is the space being composed.
        visible = stored.layout if stored.revision else default_layout_for(scope)
        if stored.revision and not any(not r.pinned for r in visible.regions) and adaptive_regions:
            raise PinnedRegionWriteError(
                "the user left no unpinned space: every region of the composition is "
                "pinned or explicitly empty, so there is nothing for the Agent to compose"
            )
        pinned = [r for r in visible.regions if r.pinned]
        pinned_ids = {r.id for r in pinned}
        overlap = pinned_ids & {r.id for r in resolved}
        if overlap:
            raise PinnedRegionWriteError(
                f"the compose payload rewrites pinned region(s) {sorted(overlap)}"
            )
        # After the pinned-space checks, so a payload that reaches into the
        # user's space is answered with that refusal first; still before any
        # write, so a reason-less compose changes nothing.
        _require_agent_reasons(resolved)
        # Pinned positions survive byte-for-byte: re-ranking the combined list
        # would let a compose move pinned space the payload never named (an
        # empty compose over a pinned region at position 2 would drag it to 0).
        # Only the adaptive regions are re-ranked, into the ascending slots the
        # pinned positions leave free, in the payload's own visual order.
        taken = {r.position for r in pinned}
        free_slots = (slot for slot in count() if slot not in taken)
        adaptive = [
            region.model_copy(update={"position": next(free_slots)})
            for region in sorted(resolved, key=lambda r: (r.position, r.id))
        ]
        layout = HomeLayout(regions=[*pinned, *adaptive])
        written = HomeLayoutRecord(
            schema_version=SCHEMA_VERSION,
            revision=stored.revision + 1,
            updated_at=datetime.now(UTC),
            layout=layout,
        )
        _write(scope_key, written)
        return _read_back(scope_key, written)
