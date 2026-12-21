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

import hashlib
import json
import logging
import re
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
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
from services.model_store import JsonStore, put_together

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
    "github",
]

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
        "github_repo",
        "github_issue",
        "github_pr",
        "none",
    }
)

#: The resize vocabulary. A size is a relative width in the responsive grid
#: ("1" = one cell, "2" = two cells wide); the closed set keeps a layout from
#: carrying a size no renderer knows how to honor.
REGION_SIZES: tuple[str, ...] = ("1", "2")

#: Fixed main editing area vs purple-tinted Agent adaptive rail (#2806).
SlotRole = Literal["fixed", "adaptive"]
SLOT_ROLES: tuple[str, ...] = ("fixed", "adaptive")

#: Ownership scope for nested worksurface views (#2806 AC2).
OwnerScope = Literal["personal", "baseline"]
OWNER_SCOPES: tuple[str, ...] = ("personal", "baseline")

#: The Agent adaptive rail exposes exactly two bounded adaptive slots (#2806).
MAX_ADAPTIVE_SLOTS = 2

#: 12-column desktop worksurface geometry (#2806): 9 columns for fixed editing
#: panels (e.g. 3/6 upper split + 9-column lower editor) and 3 columns for the
#: Agent adaptive rail.
FIXED_MAX_COLS = 9
ADAPTIVE_MAX_COLS = 3
WORKSURFACE_TOTAL_COLS = 12

#: Typed widget-instance ids minted by the runtime (`add_region`). An instance
#: id is a presentation identity and never a resource identity: the minted
#: shape keeps the two visually distinct in every durable row and log line.
INSTANCE_ID_PREFIX = "wi-"

#: Presentation instances are cheap and bounded. A layout that needs more
#: regions than this is not a layout, it is a data set; refuse rather than
#: store an unbounded array under one workspace key.
MAX_REGIONS = 48

_REGION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_VIEW_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_MODULE_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_RESOURCE_ID = re.compile(r"^.{1,256}$", re.DOTALL)
_MAX_IDEMPOTENCY_ENTRIES = 32
_MAX_PLACEMENT_RECEIPTS = 16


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


class AdaptiveSlotsFullError(LayoutError):
    """Both adaptive rail slots are occupied; user must choose Replace, New view, or Cancel (#2809)."""

    def __init__(
        self,
        *,
        stored: HomeLayoutRecord,
        replaceable: list[dict[str, Any]],
        dirty_blocked: list[str],
        locked_count: int,
    ) -> None:
        self.stored = stored
        self.replaceable = replaceable
        self.dirty_blocked = dirty_blocked
        self.locked_count = locked_count
        super().__init__(
            "both adaptive slots are occupied; choose a slot to replace, open a new view, or cancel"
        )


class DirtyRegionConflictError(LayoutError):
    """Agent placement or undo refused because the target panel has unsaved edits (#2809)."""

    def __init__(self, region_id: str, stored: HomeLayoutRecord) -> None:
        self.region_id = region_id
        self.stored = stored
        super().__init__(
            f"region {region_id!r} has unsaved edits; save or discard them before replacing"
        )


class PlacementUndoConflictError(LayoutError):
    """Undo refused because the placed panel no longer matches or was already reverted (#2809)."""

    def __init__(self, code: str, message: str, stored: HomeLayoutRecord) -> None:
        self.code = code
        self.stored = stored
        super().__init__(message)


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
    #: Worksurface region constraints (#2806): optional so pre-worksurface
    #: Home and Project rows keep loading unchanged. `slot_role="fixed"` lives
    #: in the 9-column main area; `slot_role="adaptive"` lives in the 3-column
    #: Agent rail (bounded to `MAX_ADAPTIVE_SLOTS = 2`).
    slot_role: SlotRole | None = None
    adaptive_slot: int | None = Field(default=None, ge=0, le=MAX_ADAPTIVE_SLOTS - 1)
    col_span: int | None = Field(default=None, ge=1, le=WORKSURFACE_TOTAL_COLS)
    min_cols: int | None = Field(default=None, ge=1, le=WORKSURFACE_TOTAL_COLS)
    #: Temporary adaptive suggestions expire on dismiss/session end unless
    #: explicitly locked (`pinned=True`), which clears `temporary` (#2806 AC3).
    temporary: bool = False

    @model_validator(mode="after")
    def _validate_worksurface_constraints(self) -> HomeRegion:
        if self.adaptive_slot is not None and self.slot_role != "adaptive":
            raise ValueError("adaptive_slot requires slot_role='adaptive'")
        if (
            self.col_span is not None
            and self.min_cols is not None
            and self.col_span < self.min_cols
        ):
            raise ValueError(
                f"col_span ({self.col_span}) cannot be smaller than min_cols ({self.min_cols})"
            )
        if self.slot_role == "fixed":
            if self.col_span is not None and self.col_span > FIXED_MAX_COLS:
                raise ValueError(
                    f"fixed panel col_span ({self.col_span}) exceeds {FIXED_MAX_COLS} columns"
                )
            if self.min_cols is not None and self.min_cols > FIXED_MAX_COLS:
                raise ValueError(
                    f"fixed panel min_cols ({self.min_cols}) exceeds {FIXED_MAX_COLS} columns"
                )
        if self.slot_role == "adaptive":
            if self.col_span is not None and self.col_span > ADAPTIVE_MAX_COLS:
                raise ValueError(
                    f"adaptive panel col_span ({self.col_span}) exceeds {ADAPTIVE_MAX_COLS} columns"
                )
            if self.min_cols is not None and self.min_cols > ADAPTIVE_MAX_COLS:
                raise ValueError(
                    f"adaptive panel min_cols ({self.min_cols}) exceeds {ADAPTIVE_MAX_COLS} columns"
                )
        return self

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
        seen_adaptive_slots: set[int] = set()
        adaptive_count = 0
        for region in regions:
            # One UI component instance has one identity/location: a second
            # region with the same id is not "the same widget twice", it is a
            # malformed layout. Referencing the same *resource* from two
            # regions is fine and expected — that is a projection, not a copy.
            if region.id in seen:
                raise ValueError(f"duplicate region id {region.id!r}")
            seen.add(region.id)
            if region.slot_role == "adaptive":
                adaptive_count += 1
                if adaptive_count > MAX_ADAPTIVE_SLOTS:
                    raise ValueError(
                        f"a worksurface holds at most {MAX_ADAPTIVE_SLOTS} adaptive slots"
                    )
                if region.adaptive_slot is not None:
                    if region.adaptive_slot in seen_adaptive_slots:
                        raise ValueError(f"duplicate adaptive_slot {region.adaptive_slot}")
                    seen_adaptive_slots.add(region.adaptive_slot)
        return sorted(regions, key=lambda r: (r.position, r.id))


class HomeLayoutRecord(BaseModel):
    """What is stored for one composition host. Same envelope as the dashboard's."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    revision: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    layout: HomeLayout = Field(default_factory=HomeLayout)
    #: Bounded idempotency receipt ring for retry-safe saves (#2806 AC4).
    idempotency_receipts: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: Bounded adaptive placement receipts for surgical Undo layout (#2809).
    placement_receipts: dict[str, dict[str, Any]] = Field(default_factory=dict)


class CompositionScope(BaseModel):
    """Which canonical host a composition belongs to (#2554, #2806).

    `home` is the Workspace-wide surface (#1048) and keys the durable row
    exactly as it always has — the bare Workspace id — so rows written before
    this generalization keep loading with no migration. `project` is one
    canonical Project (#38's scope tree) inside that Workspace, optionally
    scoped to a stable worksurface `view_id` and `owner_scope`/`owner_id`
    (personal by default, or published shared baseline per #2806 AC1/AC2).
    """

    model_config = ConfigDict(extra="forbid")

    host: Literal["home", "project"]
    workspace_id: str
    project_id: str | None = None
    view_id: str | None = None
    owner_scope: OwnerScope | None = None
    owner_id: str | None = None

    def _validate_project_scope(self) -> None:
        if not (self.project_id or "").strip():
            raise ValueError("a project composition names its canonical project")
        if self.view_id is not None and not _VIEW_ID.fullmatch(self.view_id):
            raise ValueError(f"view_id {self.view_id!r} is not a valid worksurface view id")
        if self.owner_scope == "personal":
            if not (self.owner_id or "").strip() or ":" in (self.owner_id or ""):
                raise ValueError("personal owner_scope requires a valid owner_id without ':'")
        elif self.owner_scope == "baseline":
            if self.owner_id is not None:
                raise ValueError("baseline owner_scope must not carry an owner_id")
        elif self.owner_id is not None and (not self.owner_id.strip() or ":" in self.owner_id):
            raise ValueError("owner_id must be a non-empty id without ':'")

    @model_validator(mode="after")
    def _shape(self) -> CompositionScope:
        if not self.workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty canonical id")
        if self.host == "project":
            self._validate_project_scope()
        elif self.project_id is not None:
            raise ValueError("the home host is workspace-scoped: project_id must be omitted")
        elif any(v is not None for v in (self.view_id, self.owner_scope, self.owner_id)):
            raise ValueError("the home host does not take view_id or owner scope")
        return self

    def durable_key(self) -> str:
        """The one durable row this scope reads and writes."""
        if self.host == "home":
            return self.workspace_id
        if self.view_id is None:
            return f"project:{self.workspace_id}:{self.project_id}"
        if self.owner_scope == "baseline":
            return f"project:{self.workspace_id}:{self.project_id}:baseline:v:{self.view_id}"
        if self.owner_id is not None:
            return (
                f"project:{self.workspace_id}:{self.project_id}:u:{self.owner_id}:v:{self.view_id}"
            )
        return f"project:{self.workspace_id}:{self.project_id}:v:{self.view_id}"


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


def _write(
    workspace_id: str,
    record: HomeLayoutRecord,
    companions: Sequence[tuple[JsonStore, str, Any]] = (),
) -> None:
    """One upsert. Any refusal becomes a persistence failure, not a 500.

    With companions, the layout row and every companion row are ONE durable
    write (`model_store.put_together`): a caller whose record cites this
    revision lands both or neither, so a late failure cannot leave the
    composition behind without the record that owns it (#2866). The layout
    store remains the one composition authority; companions only ride its
    transaction.
    """
    try:
        document = record.model_dump(mode="json")
        if companions:
            put_together([(_store(), workspace_id, document), *companions])
        else:
            _store()[workspace_id] = document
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


def validate_idempotency_key(idempotency_key: str | None) -> str | None:
    """Validate an optional retry idempotency key (#2806 AC4)."""
    if idempotency_key is None:
        return None
    if not isinstance(idempotency_key, str) or not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
        raise LayoutError(
            "idempotency_key must be 1-128 characters of letters, digits, '_', '.', ':', or '-'"
        )
    return idempotency_key


def payload_fingerprint(operation: str, payload: Any) -> str:
    """Stable SHA-256 fingerprint for idempotency-key replay validation."""
    encoded = json.dumps(
        {"op": operation, "payload": payload}, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def check_idempotency_replay(
    receipts: dict[str, dict[str, Any]],
    idempotency_key: str | None,
    fingerprint: str,
) -> bool:
    """Return True if this exact `(key, fingerprint)` already committed.

    Reusing a key with a *different* payload is refused so a client bug
    cannot silently drop an intended edit.
    """
    if idempotency_key is None:
        return False
    prior = receipts.get(idempotency_key)
    if prior is None:
        return False
    if prior.get("fingerprint") != fingerprint:
        raise LayoutError(
            f"idempotency_key {idempotency_key!r} was already used for a different payload"
        )
    return True


def record_idempotency_receipt(
    existing: dict[str, dict[str, Any]],
    idempotency_key: str | None,
    fingerprint: str,
    revision: int,
) -> dict[str, dict[str, Any]]:
    """Return an updated bounded receipt map (max `_MAX_IDEMPOTENCY_ENTRIES`)."""
    if idempotency_key is None:
        return dict(existing)
    updated = dict(existing)
    updated[idempotency_key] = {"fingerprint": fingerprint, "revision": revision}
    while len(updated) > _MAX_IDEMPOTENCY_ENTRIES:
        oldest = next(iter(updated))
        updated.pop(oldest, None)
    return updated


def save_layout(
    workspace_id: str,
    layout: HomeLayout,
    *,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
    _idempotency_fingerprint: str | None = None,
    _placement_receipts: dict[str, dict[str, Any]] | None = None,
    _companion_puts: Callable[[HomeLayoutRecord], Sequence[tuple[JsonStore, str, Any]]]
    | None = None,
) -> HomeLayoutRecord:
    """Store the user's full layout, or raise. Returns what was read back.

    This is the *user* authority: pin 0%, some, or 100% of Home; move, resize,
    add, remove. Nothing here restricts pinning, because a user save is the
    one place pinning is allowed to change.

    `expected_revision` absent means last-write-wins, exactly the dashboard's
    contract, so both surfaces behave the same way under two editors.

    `_companion_puts` is for the one caller that must land another store's row
    in the same durable write as this layout (pattern import, #2866): it is
    called with the record about to be written — so the companion can cite
    the exact revision — and the rows it returns are committed with the
    layout or not at all. It must not touch durable state itself.
    """
    key = validate_idempotency_key(idempotency_key)
    resolved = _resolved_layout(layout)
    _validate_module_kinds(layout.regions)
    fingerprint = (
        _idempotency_fingerprint
        if _idempotency_fingerprint is not None
        else payload_fingerprint("save_layout", resolved.model_dump(mode="json"))
    )
    with _save_lock:
        stored = load(workspace_id)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        if expected_revision is not None and expected_revision != stored.revision:
            raise LayoutConflictError(expected_revision, stored)
        next_revision = stored.revision + 1
        written = HomeLayoutRecord(
            schema_version=SCHEMA_VERSION,
            revision=next_revision,
            updated_at=datetime.now(UTC),
            layout=resolved,
            idempotency_receipts=record_idempotency_receipt(
                stored.idempotency_receipts, key, fingerprint, next_revision
            ),
            placement_receipts=(
                dict(_placement_receipts)
                if _placement_receipts is not None
                else dict(stored.placement_receipts)
            ),
        )
        companions = tuple(_companion_puts(written)) if _companion_puts is not None else ()
        _write(workspace_id, written, companions)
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
    a Project starts empty (or carries a revision-0 migrated/baseline seed).
    """
    stored = load(scope.durable_key())
    if stored.revision or stored.layout.regions:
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
    idempotency_key: str | None = None,
    _companion_puts: Callable[[HomeLayoutRecord], Sequence[tuple[JsonStore, str, Any]]]
    | None = None,
) -> HomeLayoutRecord:
    """Store a host's full layout — the same user authority `save_layout` is,
    addressed by scope."""
    return save_layout(
        scope.durable_key(),
        layout,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
        _companion_puts=_companion_puts,
    )


def set_region_pinned_scope(
    scope: CompositionScope,
    region_id: str,
    *,
    pinned: bool,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> HomeLayoutRecord:
    """Pin or unpin one region — the smallest user-authority operation.

    One operation, one door: the route, the Agent tool and any future client
    all land here, so "pinning is a presentation change, not a fork" is
    enforced (and tested) once. Locking an adaptive suggestion (`pinned=True`)
    clears `temporary` so the locked panel persists across dismissals (#2806 AC3).
    """
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("pin", {"region_id": region_id, "pinned": pinned})
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        target = next((r for r in regions if r.id == region_id), None)
        if target is None:
            raise LayoutError(f"no region {region_id!r} in the layout")
        target.pinned = pinned
        if pinned:
            target.temporary = False
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
        )


def _pick_adaptive_slot(
    existing_regions: list[HomeRegion],
    requested_slot: int | None,
) -> int:
    """Allocate a slot in the 2-slot Agent adaptive rail, refusing eviction (#2806 AC3)."""
    adaptive = [r for r in existing_regions if r.slot_role == "adaptive"]
    occupied = {r.adaptive_slot for r in adaptive if r.adaptive_slot is not None}
    if requested_slot is not None:
        if requested_slot < 0 or requested_slot >= MAX_ADAPTIVE_SLOTS:
            raise LayoutError(
                f"adaptive_slot {requested_slot} is outside 0..{MAX_ADAPTIVE_SLOTS - 1}"
            )
        if requested_slot in occupied:
            holder = next(
                (r for r in adaptive if r.adaptive_slot == requested_slot),
                None,
            )
            if holder is not None and holder.pinned:
                raise PinnedRegionWriteError(
                    f"adaptive slot {requested_slot + 1} is locked; unlock it first or use another view"
                )
            raise LayoutError(
                f"adaptive slot {requested_slot + 1} is already occupied; remove or replace it first"
            )
        return requested_slot
    if len(adaptive) >= MAX_ADAPTIVE_SLOTS:
        if all(r.pinned for r in adaptive):
            raise PinnedRegionWriteError(
                "all 2 adaptive slots are locked; unlock a slot or open another view"
            )
        raise LayoutError(
            "all 2 adaptive slots are occupied; replace an unlocked slot or open another view"
        )
    for slot in range(MAX_ADAPTIVE_SLOTS):
        if slot not in occupied:
            return slot
    raise LayoutError(
        "all 2 adaptive slots are occupied; replace an unlocked slot or open another view"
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
    slot_role: SlotRole | None = None,
    adaptive_slot: int | None = None,
    col_span: int | None = None,
    min_cols: int | None = None,
    temporary: bool = False,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> HomeLayoutRecord:
    """Add one widget instance to a host's composition — the runtime's add control."""
    key = validate_idempotency_key(idempotency_key)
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
    fingerprint = payload_fingerprint(
        "add_region",
        {
            "module": spec.module_id,
            "representation": chosen_representation,
            "config": normalized_config,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "pinned": pinned,
            "position": position,
            "reason": reason,
            "instance_id": instance_id,
            "slot_role": slot_role,
            "adaptive_slot": adaptive_slot,
            "col_span": col_span,
            "min_cols": min_cols,
            "temporary": False if pinned else temporary,
        },
    )
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        if len(regions) >= MAX_REGIONS:
            raise LayoutError(
                f"the composition holds at most {MAX_REGIONS} regions; remove one first"
            )
        chosen_slot = (
            _pick_adaptive_slot(regions, adaptive_slot) if slot_role == "adaptive" else None
        )
        if slot_role != "adaptive" and adaptive_slot is not None:
            raise LayoutError("adaptive_slot requires slot_role='adaptive'")
        try:
            region = HomeRegion(
                id=instance_id or _mint_instance_id(spec.module_id),
                kind=spec.kind,
                pinned=pinned,
                resource_type=resource_type,
                resource_id=resource_id,
                position=0,
                size="2" if (col_span is not None and col_span >= 7) else "1",
                reason=reason,
                module=spec.module_id,
                module_version=spec.version,
                representation=chosen_representation,
                config=normalized_config,
                slot_role=slot_role,
                adaptive_slot=chosen_slot,
                col_span=col_span,
                min_cols=min_cols,
                temporary=False if pinned else temporary,
            )
        except Exception as exc:
            raise LayoutError(str(exc)) from exc
        if region.id in {r.id for r in regions}:
            raise LayoutError(f"duplicate region id {region.id!r}")
        if position is None:
            region.position = len(regions)
            regions.append(region)
        else:
            if position < 0 or position > len(regions):
                raise LayoutError(f"position {position} is outside the layout (0..{len(regions)})")
            regions.insert(position, region)
        regions = [r.model_copy(update={"position": i}) for i, r in enumerate(regions)]
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
        )


def configure_region(
    scope: CompositionScope,
    region_id: str,
    *,
    config: dict[str, Any],
    representation: str | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> HomeLayoutRecord:
    """Replace one instance's configuration (and optionally representation).

    The config and representation are validated against the instance's own
    module. A legacy row without stored module identity resolves to its kind's
    default first, so configuring it persists that identity too. This is a
    *user* door: nothing restricts which region may be configured here, because
    the Agent's only write path is `compose_adaptive_scope`, which can never
    touch a pinned instance at all.
    """
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint(
        "configure",
        {"region_id": region_id, "config": config, "representation": representation},
    )
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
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
            requested_representation = (
                representation if representation is not None else target.representation
            )
            resolved_representation = composition_modules.resolve_representation(
                spec, requested_representation
            )
        except (
            composition_modules.ModuleUnavailable,
            composition_modules.ConfigInvalid,
        ) as exc:
            raise LayoutError(str(exc)) from exc
        target.config = normalized
        target.module = spec.module_id
        target.module_version = spec.version
        target.representation = resolved_representation
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
        )


def move_region(
    scope: CompositionScope,
    region_id: str,
    *,
    position: int,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> HomeLayoutRecord:
    """Move (reorder) one instance to a new ordinal position."""
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("move", {"region_id": region_id, "position": position})
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        index = next((i for i, r in enumerate(regions) if r.id == region_id), None)
        if index is None:
            raise LayoutError(f"no region {region_id!r} in the layout")
        if position < 0 or position >= len(regions):
            raise LayoutError(f"position {position} is outside the layout (0..{len(regions) - 1})")
        target = regions.pop(index)
        regions.insert(position, target)
        regions = [r.model_copy(update={"position": i}) for i, r in enumerate(regions)]
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
        )


def resize_region(
    scope: CompositionScope,
    region_id: str,
    *,
    size: str | None = None,
    col_span: int | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> HomeLayoutRecord:
    """Resize one instance within the responsive grid's closed size set and column bounds."""
    key = validate_idempotency_key(idempotency_key)
    if size is None and col_span is None:
        raise LayoutError("resize requires size or col_span")
    fingerprint = payload_fingerprint(
        "resize", {"region_id": region_id, "size": size, "col_span": col_span}
    )
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        target = next((r for r in regions if r.id == region_id), None)
        if target is None:
            raise LayoutError(f"no region {region_id!r} in the layout")
        if size is not None:
            if size not in REGION_SIZES:
                raise LayoutError(
                    f"size {size!r} is not a known size; known sizes: {', '.join(REGION_SIZES)}"
                )
            target.size = size
        if col_span is not None:
            max_cols = (
                ADAPTIVE_MAX_COLS
                if target.slot_role == "adaptive"
                else FIXED_MAX_COLS
                if target.slot_role == "fixed"
                else WORKSURFACE_TOTAL_COLS
            )
            min_cols = target.min_cols or 1
            if col_span < min_cols or col_span > max_cols:
                raise LayoutError(
                    f"col_span {col_span} violates region bounds ({min_cols}..{max_cols})"
                )
            target.col_span = col_span
            if size is None:
                target.size = "2" if col_span >= 7 else "1"
        return save_layout(
            scope_key,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
        )


def remove_region(
    scope: CompositionScope,
    region_id: str,
    *,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> HomeLayoutRecord:
    """Remove one instance from the composition. The bound canonical resource
    is untouched: removal drops a presentation instance, never a domain row."""
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("remove", {"region_id": region_id})
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        _conflict_check(stored, expected_revision)
        regions = [r.model_copy() for r in stored.layout.regions]
        remaining = [r for r in regions if r.id != region_id]
        if len(remaining) == len(regions):
            raise LayoutError(f"no region {region_id!r} in the layout")
        return save_layout(
            scope_key,
            HomeLayout(regions=remaining),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
        )


def clear_unlocked_adaptive_scope(
    scope: CompositionScope,
    *,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> HomeLayoutRecord:
    """Expire/clear unlocked adaptive and temporary regions only (#2806 AC3).

    Every locked (`pinned=True`) region and every fixed panel survives untouched.
    """
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("clear_unlocked_adaptive", {"scope": scope.durable_key()})
    scope_key = scope.durable_key()
    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        _conflict_check(stored, expected_revision)
        kept = [
            r.model_copy()
            for r in stored.layout.regions
            if r.pinned or (r.slot_role != "adaptive" and not r.temporary)
        ]
        return save_layout(
            scope_key,
            HomeLayout(regions=kept),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
        )


def _assign_worksurface_adaptive_slots(
    pinned: list[HomeRegion],
    resolved: list[HomeRegion],
) -> list[HomeRegion]:
    """Place incoming adaptive-rail regions into unlocked slots; refuse locked slot overwrite (#2806 AC3)."""
    locked_adaptive = [r for r in pinned if r.slot_role == "adaptive"]
    locked_slots = {r.adaptive_slot for r in locked_adaptive if r.adaptive_slot is not None}
    locked_unslotted = sum(1 for r in locked_adaptive if r.adaptive_slot is None)
    free_slots = [s for s in range(MAX_ADAPTIVE_SLOTS) if s not in locked_slots]
    free_capacity = max(0, len(free_slots) - locked_unslotted)

    incoming_adaptive = [r for r in resolved if r.slot_role == "adaptive"]
    for region in incoming_adaptive:
        if region.adaptive_slot is not None and region.adaptive_slot in locked_slots:
            raise PinnedRegionWriteError(
                f"adaptive slot {region.adaptive_slot + 1} is locked: unlock it before replacing"
            )
    if len(incoming_adaptive) > free_capacity:
        raise PinnedRegionWriteError(
            "adaptive rail has no free unlocked slot for this compose; unlock a slot or open another view"
        )

    explicit = {r.adaptive_slot for r in incoming_adaptive if r.adaptive_slot is not None}
    allocatable = iter([s for s in free_slots if s not in explicit])
    assigned: list[HomeRegion] = []
    for region in resolved:
        if region.slot_role == "adaptive":
            slot = region.adaptive_slot if region.adaptive_slot is not None else next(allocatable)
            assigned.append(region.model_copy(update={"adaptive_slot": slot}))
        else:
            assigned.append(region)
    return assigned


def compose_adaptive_scope(
    scope: CompositionScope,
    adaptive_regions: list[HomeRegion],
    *,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
    _idempotency_fingerprint: str | None = None,
    _placement_receipts: dict[str, dict[str, Any]] | None = None,
) -> HomeLayoutRecord:
    """Write the Agent's composition of the unpinned space. Pinned space is refused."""
    key = validate_idempotency_key(idempotency_key)
    for region in adaptive_regions:
        if region.pinned:
            raise PinnedRegionWriteError(
                f"region {region.id!r} is pinned: the Agent composes only unpinned space"
            )
    _validate_resource_pairs(adaptive_regions)
    _validate_module_kinds(adaptive_regions)
    resolved = _resolve_regions(adaptive_regions)
    fingerprint = (
        _idempotency_fingerprint
        if _idempotency_fingerprint is not None
        else payload_fingerprint(
            "compose_adaptive",
            [r.model_dump(mode="json") for r in resolved],
        )
    )
    scope_key = scope.durable_key()
    with _save_lock:
        stored = load(scope_key)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            return stored
        if expected_revision is not None and expected_revision != stored.revision:
            raise LayoutConflictError(expected_revision, stored)
        visible = (
            stored.layout
            if (stored.revision or stored.layout.regions)
            else default_layout_for(scope)
        )
        is_worksurface_adaptive = scope.view_id is not None and all(
            r.slot_role == "adaptive" for r in resolved
        )
        pinned = [r for r in visible.regions if r.pinned]
        if (
            stored.revision
            and not is_worksurface_adaptive
            and not any(not r.pinned for r in visible.regions)
            and adaptive_regions
        ):
            raise PinnedRegionWriteError(
                "the user left no unpinned space: every region of the composition is "
                "pinned or explicitly empty, so there is nothing for the Agent to compose"
            )
        # On worksurface views, fixed panels (pinned OR explicitly fixed) survive
        # untouched when the Agent composes the adaptive rail (#2806).
        preserved = (
            [r for r in visible.regions if r.pinned or r.slot_role == "fixed"]
            if is_worksurface_adaptive
            else pinned
        )
        preserved_ids = {r.id for r in preserved}
        overlap = preserved_ids & {r.id for r in resolved}
        if overlap:
            raise PinnedRegionWriteError(
                f"the compose payload rewrites pinned region(s) {sorted(overlap)}"
            )
        assigned = (
            _assign_worksurface_adaptive_slots(pinned, resolved)
            if any(r.slot_role == "adaptive" for r in resolved)
            else resolved
        )
        taken = {r.position for r in preserved}
        free_positions = (slot for slot in count() if slot not in taken)
        adaptive = [
            region.model_copy(update={"position": next(free_positions)})
            for region in sorted(assigned, key=lambda r: (r.position, r.id))
        ]
        layout = HomeLayout(regions=[*preserved, *adaptive])
        next_revision = stored.revision + 1
        written = HomeLayoutRecord(
            schema_version=SCHEMA_VERSION,
            revision=next_revision,
            updated_at=datetime.now(UTC),
            layout=layout,
            idempotency_receipts=record_idempotency_receipt(
                stored.idempotency_receipts, key, fingerprint, next_revision
            ),
            placement_receipts=(
                dict(_placement_receipts)
                if _placement_receipts is not None
                else dict(stored.placement_receipts)
            ),
        )
        _write(scope_key, written)
        return _read_back(scope_key, written)


# ---------------------------------------------------------------------------
# Governed "bring it here" adaptive placement & surgical Undo layout (#2809)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AdaptivePlaceOutcome:
    """Result of one governed adaptive placement attempt (#2809)."""

    outcome: Literal["placed", "replaced", "focused_existing"]
    record: HomeLayoutRecord
    placed_region: HomeRegion | None
    replaced_region: HomeRegion | None
    matched_region_id: str | None
    reason: str
    provenance: dict[str, Any]
    undo: dict[str, Any] | None


@dataclass(frozen=True)
class AdaptiveUndoOutcome:
    """Result of one surgical adaptive placement undo (#2809)."""

    record: HomeLayoutRecord
    removed_region_id: str
    restored_region: HomeRegion | None
    undo_token: str


def _region_placement_fingerprint(region: HomeRegion) -> str:
    """Stable content fingerprint of a placed region so Undo only reverts an unmodified match."""
    return payload_fingerprint(
        "placed_region",
        {
            "id": region.id,
            "module": region.module,
            "module_version": region.module_version,
            "representation": region.representation,
            "config": region.config,
            "resource_type": region.resource_type,
            "resource_id": region.resource_id,
            "slot_role": region.slot_role,
            "adaptive_slot": region.adaptive_slot,
        },
    )


def _record_placement_receipt(
    existing: dict[str, dict[str, Any]],
    token: str,
    receipt: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    updated = dict(existing)
    updated[token] = receipt
    while len(updated) > _MAX_PLACEMENT_RECEIPTS:
        oldest = next(iter(updated))
        updated.pop(oldest, None)
    return updated


def _matching_open_region(
    regions: list[HomeRegion],
    *,
    module_id: str,
    resource_type: str,
    resource_id: str | None,
    config: dict[str, Any],
) -> HomeRegion | None:
    """Prefer an already-open panel showing the same module & binding (#2809 Contract #5)."""
    for region in regions:
        region_module = region.module
        if region_module != module_id:
            continue
        if resource_id is not None:
            if region.resource_type == resource_type and region.resource_id == resource_id:
                return region
        elif region.resource_type in ("none", None) and region.resource_id is None:
            if module_id == "note":
                if region.config.get("text", "") == config.get("text", ""):
                    return region
            else:
                return region
    return None


def _replay_placement_outcome(
    stored: HomeLayoutRecord,
    key: str | None,
    clean_reason: str,
    provenance: dict[str, Any],
) -> AdaptivePlaceOutcome:
    matching_receipt = next(
        (
            r
            for r in reversed(list(stored.placement_receipts.values()))
            if r.get("idempotency_key") == key
        ),
        None,
    )
    placed = (
        next(
            (
                reg
                for reg in stored.layout.regions
                if matching_receipt and reg.id == matching_receipt.get("placed_region_id")
            ),
            None,
        )
        if matching_receipt
        else None
    )
    prev_raw = matching_receipt.get("previous_region") if matching_receipt else None
    return AdaptivePlaceOutcome(
        outcome="replaced" if prev_raw else "placed",
        record=stored,
        placed_region=placed,
        replaced_region=HomeRegion.model_validate(prev_raw) if isinstance(prev_raw, dict) else None,
        matched_region_id=None,
        reason=clean_reason,
        provenance=provenance,
        undo=(
            {
                "token": matching_receipt["token"],
                "placedRegionId": matching_receipt["placed_region_id"],
                "adaptiveSlot": matching_receipt["adaptive_slot"],
                "afterRevision": matching_receipt["after_revision"],
            }
            if matching_receipt and not matching_receipt.get("undone")
            else None
        ),
    )


def _resolve_placement_target(
    stored: HomeLayoutRecord,
    *,
    replace_region_id: str | None,
    dirty_ids: set[str],
) -> tuple[int, list[HomeRegion], HomeRegion | None]:
    adaptive_existing = [r for r in stored.layout.regions if r.slot_role == "adaptive"]
    unlocked_adaptive = [r for r in adaptive_existing if not r.pinned]
    locked_adaptive = [r for r in adaptive_existing if r.pinned]
    occupied_slots = {r.adaptive_slot for r in adaptive_existing if r.adaptive_slot is not None}

    if replace_region_id is not None:
        target = next((r for r in stored.layout.regions if r.id == replace_region_id), None)
        if target is None:
            raise LayoutError(f"no region {replace_region_id!r} in this view")
        if target.slot_role != "adaptive":
            raise PinnedRegionWriteError("fixed panels cannot be displaced by adaptive placement")
        if target.pinned:
            raise PinnedRegionWriteError(
                f"region {target.id!r} is locked; unlock it before replacing"
            )
        if target.id in dirty_ids:
            raise DirtyRegionConflictError(target.id, stored)
        target_slot = (
            target.adaptive_slot
            if target.adaptive_slot is not None
            else next((s for s in range(MAX_ADAPTIVE_SLOTS) if s not in occupied_slots), 0)
        )
        kept = [r.model_copy() for r in unlocked_adaptive if r.id != target.id]
        return target_slot, kept, target

    free_slots = [s for s in range(MAX_ADAPTIVE_SLOTS) if s not in occupied_slots]
    if free_slots and len(adaptive_existing) < MAX_ADAPTIVE_SLOTS:
        return free_slots[0], [r.model_copy() for r in unlocked_adaptive], None

    if len(locked_adaptive) >= MAX_ADAPTIVE_SLOTS or not unlocked_adaptive:
        raise PinnedRegionWriteError(
            "both adaptive slots are locked; unlock a slot or open a new view"
        )
    replaceable = [
        {
            "id": r.id,
            "module": r.module,
            "adaptiveSlot": r.adaptive_slot,
            "title": (composition_modules.resolve(r.module).title if r.module else r.kind.title()),
        }
        for r in unlocked_adaptive
        if r.id not in dirty_ids
    ]
    dirty_blocked = [r.id for r in unlocked_adaptive if r.id in dirty_ids]
    raise AdaptiveSlotsFullError(
        stored=stored,
        replaceable=replaceable,
        dirty_blocked=dirty_blocked,
        locked_count=len(locked_adaptive),
    )


def place_adaptive_scope(
    scope: CompositionScope,
    *,
    module: str,
    representation: str | None = None,
    config: dict[str, Any] | None = None,
    resource_type: str = "none",
    resource_id: str | None = None,
    reason: str | None = None,
    replace_region_id: str | None = None,
    dirty_region_ids: set[str] | None = None,
    force_new_slot: bool = False,
    actor_id: str = "",
    request_id: str | None = None,
    run_id: str | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> AdaptivePlaceOutcome:
    """Governed 'bring it here' placement routed through `compose_adaptive_scope` (#2809).

    Policy (Contract #3-#5):
    1. Validate module, representation, closed config schema, and resource binding
       (unknown module -> LayoutError/422; no arbitrary URLs or operations).
    2. Check expectedRevision atomically under `_save_lock` (stale -> 409, never retry).
    3. Prefer an already-open matching panel without duplicating or stealing focus.
    4. Else place into an empty adaptive slot without displacing fixed or locked panels.
    5. If both adaptive slots are full, never silently evict:
       - If all slots are locked -> PinnedRegionWriteError (403).
       - Else if no explicit `replace_region_id` -> AdaptiveSlotsFullError (409) with choices.
       - If explicit `replace_region_id` is fixed/locked -> PinnedRegionWriteError (403);
         if dirty -> DirtyRegionConflictError (409).
    6. Persist through `compose_adaptive_scope` and record an undo receipt on the same row.
    """
    key = validate_idempotency_key(idempotency_key)
    dirty_ids = set(dirty_region_ids or ())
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

    clean_reason = (reason or f"Opened {spec.title} in Agent space").strip()[:512]
    provenance = {
        "actorId": actor_id,
        "requestId": request_id,
        "runId": run_id,
        "source": "workspace_agent",
        "module": f"{spec.module_id}@{spec.version}",
    }
    op_fingerprint = payload_fingerprint(
        "place_adaptive",
        {
            "module": spec.module_id,
            "representation": chosen_representation,
            "config": normalized_config,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "reason": clean_reason,
            "replace_region_id": replace_region_id,
            "force_new_slot": force_new_slot,
        },
    )

    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, op_fingerprint):
            return _replay_placement_outcome(stored, key, clean_reason, provenance)

        _conflict_check(stored, expected_revision)

        if replace_region_id is None and not force_new_slot:
            existing = _matching_open_region(
                stored.layout.regions,
                module_id=spec.module_id,
                resource_type=resource_type,
                resource_id=resource_id,
                config=normalized_config,
            )
            if existing is not None:
                return AdaptivePlaceOutcome(
                    outcome="focused_existing",
                    record=stored,
                    placed_region=None,
                    replaced_region=None,
                    matched_region_id=existing.id,
                    reason=f"{spec.title} is already open in this view",
                    provenance=provenance,
                    undo=None,
                )

        target_slot, kept_unlocked, replaced_region = _resolve_placement_target(
            stored, replace_region_id=replace_region_id, dirty_ids=dirty_ids
        )

        new_region = HomeRegion(
            id=_mint_instance_id(spec.module_id),
            kind=spec.kind,
            pinned=False,
            resource_type=resource_type,
            resource_id=resource_id,
            position=len(stored.layout.regions),
            size="1",
            reason=clean_reason,
            module=spec.module_id,
            module_version=spec.version,
            representation=chosen_representation,
            config=normalized_config,
            slot_role="adaptive",
            adaptive_slot=target_slot,
            col_span=ADAPTIVE_MAX_COLS,
            min_cols=ADAPTIVE_MAX_COLS,
            temporary=True,
        )

        undo_token = f"undo-{uuid.uuid4().hex[:12]}"
        next_revision = stored.revision + 1
        receipt = {
            "token": undo_token,
            "placed_region_id": new_region.id,
            "placed_fingerprint": _region_placement_fingerprint(new_region),
            "adaptive_slot": target_slot,
            "previous_region": (
                replaced_region.model_dump(mode="json") if replaced_region is not None else None
            ),
            "after_revision": next_revision,
            "reason": clean_reason,
            "provenance": provenance,
            "idempotency_key": key,
            "undone": False,
        }
        next_receipts = _record_placement_receipt(stored.placement_receipts, undo_token, receipt)
        record = compose_adaptive_scope(
            scope,
            [*kept_unlocked, new_region],
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=op_fingerprint,
            _placement_receipts=next_receipts,
        )
        placed_saved = next(
            (r for r in record.layout.regions if r.id == new_region.id),
            new_region,
        )
        return AdaptivePlaceOutcome(
            outcome="replaced" if replaced_region is not None else "placed",
            record=record,
            placed_region=placed_saved,
            replaced_region=replaced_region,
            matched_region_id=None,
            reason=clean_reason,
            provenance=provenance,
            undo={
                "token": undo_token,
                "placedRegionId": placed_saved.id,
                "adaptiveSlot": target_slot,
                "afterRevision": record.revision,
            },
        )


def undo_adaptive_placement_scope(
    scope: CompositionScope,
    *,
    undo_token: str,
    dirty_region_ids: set[str] | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> AdaptiveUndoOutcome:
    """Surgically revert ONLY the still-matching adaptive placement (#2809 Contract #5).

    Never undoes external edits, never touches fixed panels, and refuses 403 if
    the placed panel was locked (`pinned=True`) after placement.
    """
    key = validate_idempotency_key(idempotency_key)
    dirty_ids = set(dirty_region_ids or ())
    fingerprint = payload_fingerprint("undo_adaptive", {"undo_token": undo_token})
    scope_key = scope.durable_key()

    with _save_lock:
        stored = _visible_for_write(scope)
        if check_idempotency_replay(stored.idempotency_receipts, key, fingerprint):
            receipt = stored.placement_receipts.get(undo_token) or {}
            prev = receipt.get("previous_region")
            return AdaptiveUndoOutcome(
                record=stored,
                removed_region_id=str(receipt.get("placed_region_id", "")),
                restored_region=HomeRegion.model_validate(prev) if isinstance(prev, dict) else None,
                undo_token=undo_token,
            )

        _conflict_check(stored, expected_revision)

        receipt = stored.placement_receipts.get(undo_token)
        if not isinstance(receipt, dict) or receipt.get("undone"):
            raise PlacementUndoConflictError(
                "undo_not_available",
                "That layout placement can no longer be undone.",
                stored,
            )

        placed_id = str(receipt.get("placed_region_id", ""))
        target = next((r for r in stored.layout.regions if r.id == placed_id), None)
        if target is None:
            raise PlacementUndoConflictError(
                "placement_not_found",
                "That placed panel was already removed; undo skipped to preserve your layout.",
                stored,
            )
        if target.pinned:
            raise PinnedRegionWriteError(
                "Cannot undo layout: this panel was locked. Unlock it first."
            )
        if target.id in dirty_ids:
            raise DirtyRegionConflictError(target.id, stored)

        if _region_placement_fingerprint(target) != receipt.get("placed_fingerprint"):
            raise PlacementUndoConflictError(
                "placement_modified",
                "That panel was edited after placement; undo skipped to preserve your edits.",
                stored,
            )

        remaining = [r.model_copy() for r in stored.layout.regions if r.id != placed_id]
        restored: HomeRegion | None = None
        prev_raw = receipt.get("previous_region")
        if isinstance(prev_raw, dict):
            candidate = HomeRegion.model_validate(prev_raw)
            occupied_slots = {
                r.adaptive_slot
                for r in remaining
                if r.slot_role == "adaptive" and r.adaptive_slot is not None
            }
            existing_ids = {r.id for r in remaining}
            if candidate.id not in existing_ids and (
                candidate.adaptive_slot is None or candidate.adaptive_slot not in occupied_slots
            ):
                remaining.append(candidate)
                restored = candidate

        next_receipts = dict(stored.placement_receipts)
        next_receipts[undo_token] = {**receipt, "undone": True}
        record = save_layout(
            scope_key,
            HomeLayout(regions=remaining),
            expected_revision=stored.revision,
            idempotency_key=key,
            _idempotency_fingerprint=fingerprint,
            _placement_receipts=next_receipts,
        )
        return AdaptiveUndoOutcome(
            record=record,
            removed_region_id=placed_id,
            restored_region=restored,
            undo_token=undo_token,
        )
