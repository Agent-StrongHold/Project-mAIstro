"""Named worksurface views over the shared composition runtime (#2806 AC1, D1).

A composition host (Workspace Home, or one canonical Project) used to hold one
flat region list. A *worksurface* is a named view of that host: a stable view
id, a title, an order, and its own region list and revision. Home / Know / Do
/ Make are the seeded presets for a new host — presets, not a fixed set: users
add, rename, reorder and delete views.

Layering (owner decision D1 — personal by default over an optional published
baseline):

- **Baseline.** One document per host (`baseline:<scope key>`) lists the
  host's shared views. The *default* view's regions are not copied into it:
  they stay in the existing flat `home_layouts` row for the host. That is the
  migration contract — an existing flat layout *is* the default view, with
  no data copied or lost, and every legacy reader and writer (`GET/PUT
  /home/layout`, the granular region controls, the Agent's flat compose
  tool) keeps addressing the same row it always did.
- **Personal.** One document per (principal, host) holds that member's
  overrides of baseline views (title, order, hidden, regions) plus views only
  they have. Reads merge baseline + personal; every write through this
  service lands in the caller's personal layer. A baseline view the member
  never touched keeps following the baseline, so a later publish reaches it.
- **Publish.** The only write to the baseline here, permission-gated at the
  route: the caller's merged views become the host's baseline, and the
  caller's personal layer is cleared (it now *is* the baseline).

The Agent's adaptive write (`compose_adaptive_view`) targets the requesting
user's personal layer and keeps the pinned-region rule of
`home_layouts.compose_adaptive_scope`: it may only fill unpinned space.

Durability follows `home_layouts`: one lock (the same `_save_lock`, so a
publish and a flat write cannot interleave), revision-checked writes, and a
read-back from the durable row so a write that did not land is not a success.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import count
from typing import Any, Literal
from urllib.parse import quote

import stores
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from services import composition_modules, home_layouts
from services.dashboard_layouts import _backend, _settle
from services.home_layouts import (
    REGION_SIZES,
    CompositionScope,
    HomeLayout,
    HomeLayoutRecord,
    HomeRegion,
    LayoutConflictError,
    LayoutError,
    LayoutPersistenceError,
    PinnedRegionWriteError,
)
from services.model_store import JsonStore

logger = logging.getLogger("hive.worksurfaces")

SCHEMA_VERSION = 1
STORE_NAME = "worksurface_views"

#: The view backed by the host's flat `home_layouts` row. Stable on every host.
DEFAULT_VIEW_ID = "home"
#: Minted ids for user-added views; presets use their bare preset name.
VIEW_ID_PREFIX = "wv-"
#: A host with more views than this is a navigation problem, not a layout.
MAX_VIEWS = 24
MAX_TITLE = 64

_VIEW_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

RegionControl = Literal["pin", "configure", "move", "resize", "remove"]
REGION_CONTROLS: tuple[str, ...] = ("pin", "configure", "move", "resize", "remove")

view_store: JsonStore = stores.register_json_store(JsonStore(STORE_NAME))


class WorksurfaceView(BaseModel):
    """One named view as stored (baseline view, or a personal-only view)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    order: int = 0
    #: `home` / `know` / `do` / `make` for a seeded preset; `None` otherwise.
    preset: str | None = None
    #: The default view's regions live in the flat `home_layouts` row, so
    #: `regions`/`revision` here are unused for it.
    is_default: bool = False
    revision: int = 0
    regions: list[HomeRegion] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _shape_id(cls, value: str) -> str:
        if not _VIEW_ID.fullmatch(value):
            raise ValueError(f"view id {value!r} is not a view id")
        return value

    @field_validator("title")
    @classmethod
    def _shape_title(cls, value: str) -> str:
        return _clean_title(value)


class BaselineViews(BaseModel):
    """The host's shared views. Written by seeding/migration and by publish."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    revision: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    origin: Literal["seeded", "migrated", "published"] = "seeded"
    published_by: str | None = None
    views: list[WorksurfaceView] = Field(default_factory=list)


class ViewOverride(BaseModel):
    """One member's override of one baseline view. `None` means "follow the
    baseline" for that field."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    order: int | None = None
    hidden: bool = False
    regions: list[HomeRegion] | None = None
    revision: int = 0


class PersonalViews(BaseModel):
    """One member's personal layer for one host."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    revision: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    overrides: dict[str, ViewOverride] = Field(default_factory=dict)
    views: list[WorksurfaceView] = Field(default_factory=list)


class MergedView(BaseModel):
    """What a client renders for one view: baseline merged with the caller's layer."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    order: int
    preset: str | None
    is_default: bool
    revision: int
    regions: list[HomeRegion]
    #: Where this view's regions come from for this caller.
    layer: Literal["baseline", "personal"]
    #: A view only this caller has (not in the baseline).
    personal_only: bool = False
    #: The caller has any override of a baseline view (title/order/regions).
    personalized: bool = False


class ViewsSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The caller's personal-layer revision: list operations check against it.
    revision: int
    #: The host baseline's revision: publish checks against it.
    baseline_revision: int
    views: list[MergedView]
    #: Baseline views this caller deleted from their layer (restorable by reset).
    hidden_view_ids: list[str] = Field(default_factory=list)


def _clean_title(value: str) -> str:
    title = " ".join(str(value).split())
    if not title:
        raise ValueError("a view needs a title")
    if len(title) > MAX_TITLE:
        raise ValueError(f"a view title holds at most {MAX_TITLE} characters")
    return title


# ---------------------------------------------------------------------------
# Keys and durable documents
# ---------------------------------------------------------------------------


def _baseline_key(scope: CompositionScope) -> str:
    return f"baseline:{scope.durable_key()}"


def _personal_key(scope: CompositionScope, principal: str) -> str:
    if not isinstance(principal, str) or not principal.strip():
        raise LayoutError("a personal layout needs an authenticated principal")
    # Quoted so a principal id can never contain the ':' separator.
    return f"personal:{quote(principal, safe='')}:{scope.durable_key()}"


def _load_doc[T: BaseModel](key: str, model: type[T]) -> T | None:
    raw = view_store.get(key)
    if not isinstance(raw, dict):
        return None
    try:
        return model.model_validate(raw)
    except ValidationError:
        # A preference document a future build wrote (or a past build broke)
        # degrades to "not written yet"; the next write replaces it.
        logger.warning("worksurface document %r was unreadable; serving empty", key)
        return None


def _write_doc(key: str, doc: BaselineViews | PersonalViews) -> None:
    """Upsert, then confirm against the durable row (not the cache dict)."""
    try:
        view_store[key] = doc.model_dump(mode="json")
    except Exception as exc:
        raise LayoutPersistenceError(f"the worksurface store refused {key!r}: {exc}") from exc
    backend = _backend(view_store)
    if backend is None:
        confirmed = view_store.get(key)
    else:
        _settle(backend)
        document = backend.get_raw(STORE_NAME, key)
        confirmed = json.loads(document) if document else None
    if not isinstance(confirmed, dict) or confirmed.get("revision") != doc.revision:
        raise LayoutPersistenceError(
            f"the worksurface document {key!r} did not read back at revision {doc.revision}"
        )


# ---------------------------------------------------------------------------
# Presets and migration
# ---------------------------------------------------------------------------


def _preset_regions(preset: str) -> list[HomeRegion]:
    """Regions a seeded preset starts with. Kind references only — the
    projection read resolves what each shows; nothing here is data."""
    kinds: dict[str, list[str]] = {
        "do": ["goals", "backlog", "attention", "runs"],
        "make": ["design"],
    }
    if preset == "know":
        # No knowledge-folder module exists yet; a labelled note says so
        # rather than borrowing another module's data.
        regions = [
            HomeRegion(
                id="preset-know-note",
                kind="note",
                config={
                    "text": "Know: saved sources and briefs will appear here once the "
                    "knowledge folder module ships."
                },
            )
        ]
    else:
        regions = [
            HomeRegion(id=f"preset-{preset}-{kind}", kind=kind, position=index)  # type: ignore[arg-type]
            for index, kind in enumerate(kinds.get(preset, []))
        ]
    return home_layouts._resolve_regions(regions)


def _default_view(title: str = "Home") -> WorksurfaceView:
    return WorksurfaceView(id=DEFAULT_VIEW_ID, title=title, order=0, preset="home", is_default=True)


def seed_views() -> list[WorksurfaceView]:
    """Home / Know / Do / Make — the presets a new host starts with."""
    return [
        _default_view(),
        *(
            WorksurfaceView(
                id=preset, title=title, order=index, preset=preset, regions=_preset_regions(preset)
            )
            for index, (preset, title) in enumerate(
                (("know", "Know"), ("do", "Do"), ("make", "Make")), start=1
            )
        ),
    ]


def _initial_baseline(scope: CompositionScope) -> BaselineViews:
    """A host's first baseline: a host that already saved a flat layout
    migrates to exactly one default view (its layout, untouched); a new host
    is seeded with the presets."""
    if home_layouts.load_scope(scope).revision:
        return BaselineViews(revision=1, origin="migrated", views=[_default_view()])
    return BaselineViews(revision=1, origin="seeded", views=seed_views())


def _baseline(scope: CompositionScope) -> BaselineViews:
    """The host's baseline, written once on first touch so the seed-vs-migrate
    decision is made exactly once and later flat saves cannot flip it."""
    key = _baseline_key(scope)
    doc = _load_doc(key, BaselineViews)
    if doc is not None:
        return doc
    doc = _initial_baseline(scope)
    try:
        _write_doc(key, doc)
    except LayoutPersistenceError as exc:
        # The views can still be served; the next touch retries the write.
        logger.warning("worksurface baseline for %r was not persisted: %s", key, exc)
    return doc


def _scope_from_flat_key(key: str) -> CompositionScope | None:
    if key.startswith("project:"):
        parts = key.split(":")
        if len(parts) != 3:
            return None
        return CompositionScope(host="project", workspace_id=parts[1], project_id=parts[2])
    if not key.strip():
        return None
    return CompositionScope(host="home", workspace_id=key)


def migrate_flat_layouts() -> int:
    """Give every host that has a flat layout but no views catalog its default
    view. Idempotent; returns how many hosts it migrated. Reads do the same
    lazily, so running this is an optimization, not a precondition."""
    migrated = 0
    with home_layouts._save_lock:
        for key in list(home_layouts._store().keys()):
            if not isinstance(key, str):
                continue
            try:
                scope = _scope_from_flat_key(key)
            except ValidationError:
                scope = None
            if scope is None or _load_doc(_baseline_key(scope), BaselineViews) is not None:
                continue
            _write_doc(_baseline_key(scope), _initial_baseline(scope))
            migrated += 1
    return migrated


# ---------------------------------------------------------------------------
# Merge
# ---------------------------------------------------------------------------


def _personal(scope: CompositionScope, principal: str) -> PersonalViews:
    return _load_doc(_personal_key(scope, principal), PersonalViews) or PersonalViews()


def _merge(
    scope: CompositionScope, baseline: BaselineViews, personal: PersonalViews
) -> tuple[list[MergedView], list[str]]:
    flat = home_layouts.effective_scope(scope)
    merged: list[MergedView] = []
    hidden: list[str] = []
    for view in baseline.views:
        override = personal.overrides.get(view.id)
        if override is not None and override.hidden and not view.is_default:
            hidden.append(view.id)
            continue
        if view.is_default:
            regions, revision = list(flat.layout.regions), flat.revision
        else:
            regions, revision = list(view.regions), view.revision
        layer: Literal["baseline", "personal"] = "baseline"
        if override is not None and override.regions is not None:
            regions, revision, layer = list(override.regions), override.revision, "personal"
        merged.append(
            MergedView(
                id=view.id,
                title=(override.title if override and override.title else view.title),
                order=(override.order if override and override.order is not None else view.order),
                preset=view.preset,
                is_default=view.is_default,
                revision=revision,
                regions=regions,
                layer=layer,
                personalized=override is not None,
            )
        )
    for view in personal.views:
        merged.append(
            MergedView(
                id=view.id,
                title=view.title,
                order=view.order,
                preset=view.preset,
                is_default=False,
                revision=view.revision,
                regions=list(view.regions),
                layer="personal",
                personal_only=True,
            )
        )
    merged.sort(key=lambda v: (v.order, v.id))
    return merged, hidden


def _snapshot(
    scope: CompositionScope, baseline: BaselineViews, personal: PersonalViews
) -> ViewsSnapshot:
    views, hidden = _merge(scope, baseline, personal)
    return ViewsSnapshot(
        revision=personal.revision,
        baseline_revision=baseline.revision,
        views=views,
        hidden_view_ids=hidden,
    )


def list_views(scope: CompositionScope, principal: str) -> ViewsSnapshot:
    """The caller's views for this host: baseline merged with their layer."""
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        return _snapshot(scope, baseline, _personal(scope, principal))


def _find(views: list[MergedView], view_id: str) -> MergedView:
    for view in views:
        if view.id == view_id:
            return view
    raise LayoutError(f"no view {view_id!r} on this surface")


def _as_record(view: MergedView) -> HomeLayoutRecord:
    """A conflict carries the view's current regions so the caller can retry."""
    return HomeLayoutRecord(revision=view.revision, layout=HomeLayout(regions=view.regions))


def _list_conflict(expected: int | None, personal: PersonalViews) -> None:
    if expected is not None and expected != personal.revision:
        raise LayoutConflictError(expected, HomeLayoutRecord(revision=personal.revision))


def _commit_personal(
    scope: CompositionScope, principal: str, baseline: BaselineViews, personal: PersonalViews
) -> ViewsSnapshot:
    written = personal.model_copy(
        update={"revision": personal.revision + 1, "updated_at": datetime.now(UTC)}
    )
    _write_doc(_personal_key(scope, principal), written)
    return _snapshot(scope, baseline, written)


# ---------------------------------------------------------------------------
# View list operations (personal layer)
# ---------------------------------------------------------------------------


def add_view(
    scope: CompositionScope,
    principal: str,
    *,
    title: str,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """Add an empty view to the caller's layer, after the last view."""
    try:
        clean = _clean_title(title)
    except ValueError as exc:
        raise LayoutError(str(exc)) from exc
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        _list_conflict(expected_revision, personal)
        views, _hidden = _merge(scope, baseline, personal)
        if len(views) >= MAX_VIEWS:
            raise LayoutError(f"a surface holds at most {MAX_VIEWS} views; delete one first")
        view = WorksurfaceView(
            id=f"{VIEW_ID_PREFIX}{uuid.uuid4().hex[:12]}",
            title=clean,
            order=max((v.order for v in views), default=-1) + 1,
        )
        personal = personal.model_copy(update={"views": [*personal.views, view]})
        return _commit_personal(scope, principal, baseline, personal)


def _override(personal: PersonalViews, view_id: str) -> ViewOverride:
    current = personal.overrides.get(view_id)
    return current.model_copy() if current is not None else ViewOverride()


def _with_override(personal: PersonalViews, view_id: str, override: ViewOverride) -> PersonalViews:
    return personal.model_copy(update={"overrides": {**personal.overrides, view_id: override}})


def _with_personal_view(personal: PersonalViews, view: WorksurfaceView) -> PersonalViews:
    return personal.model_copy(
        update={"views": [view if v.id == view.id else v for v in personal.views]}
    )


def _personal_view(personal: PersonalViews, view_id: str) -> WorksurfaceView:
    return next(v for v in personal.views if v.id == view_id).model_copy()


def rename_view(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    *,
    title: str,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    try:
        clean = _clean_title(title)
    except ValueError as exc:
        raise LayoutError(str(exc)) from exc
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        _list_conflict(expected_revision, personal)
        view = _find(_merge(scope, baseline, personal)[0], view_id)
        if view.personal_only:
            stored = _personal_view(personal, view_id)
            stored.title = clean
            personal = _with_personal_view(personal, stored)
        else:
            override = _override(personal, view_id)
            override.title = clean
            personal = _with_override(personal, view_id, override)
        return _commit_personal(scope, principal, baseline, personal)


def reorder_views(
    scope: CompositionScope,
    principal: str,
    view_ids: list[str],
    *,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """Set the caller's view order. `view_ids` must name every visible view once."""
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        _list_conflict(expected_revision, personal)
        views, _hidden = _merge(scope, baseline, personal)
        if sorted(view_ids) != sorted(v.id for v in views):
            raise LayoutError("a reorder must name every view on this surface exactly once")
        by_id = {v.id: v for v in views}
        for index, view_id in enumerate(view_ids):
            if by_id[view_id].personal_only:
                stored = _personal_view(personal, view_id)
                stored.order = index
                personal = _with_personal_view(personal, stored)
            else:
                override = _override(personal, view_id)
                override.order = index
                personal = _with_override(personal, view_id, override)
        return _commit_personal(scope, principal, baseline, personal)


def delete_view(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    *,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """Delete a view from the caller's layer.

    A personal-only view is dropped with its regions. A baseline view is
    hidden for this caller only (restorable with `reset_view`); the baseline
    and other members are untouched. The default view backs the host's flat
    layout, which legacy readers and the Agent's flat compose still address,
    so it can be renamed and moved but not deleted.
    """
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        _list_conflict(expected_revision, personal)
        view = _find(_merge(scope, baseline, personal)[0], view_id)
        if view.is_default:
            raise LayoutError(
                "the default view holds the surface's main layout and cannot be deleted"
            )
        if view.personal_only:
            personal = personal.model_copy(
                update={"views": [v for v in personal.views if v.id != view_id]}
            )
        else:
            personal = _with_override(personal, view_id, ViewOverride(hidden=True))
        return _commit_personal(scope, principal, baseline, personal)


def reset_view(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    *,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """Drop the caller's override of a baseline view so it follows the
    baseline again (also restores a deleted baseline view)."""
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        _list_conflict(expected_revision, personal)
        if view_id not in {v.id for v in baseline.views}:
            raise LayoutError(f"{view_id!r} is not a shared view, so there is nothing to reset")
        overrides = {k: v for k, v in personal.overrides.items() if k != view_id}
        personal = personal.model_copy(update={"overrides": overrides})
        return _commit_personal(scope, principal, baseline, personal)


# ---------------------------------------------------------------------------
# Region writes inside one view (personal layer)
# ---------------------------------------------------------------------------


def _store_regions(
    personal: PersonalViews, view: MergedView, regions: list[HomeRegion]
) -> PersonalViews:
    if view.personal_only:
        stored = _personal_view(personal, view.id)
        stored.regions = regions
        stored.revision = view.revision + 1
        return _with_personal_view(personal, stored)
    override = _override(personal, view.id)
    override.regions = regions
    override.revision = view.revision + 1
    return _with_override(personal, view.id, override)


def _write_regions(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    build: Callable[[list[HomeRegion]], list[HomeRegion]],
    *,
    expected_revision: int | None,
) -> ViewsSnapshot:
    """One user-authority region write: build the new list from the view's
    current regions, resolve/validate it exactly like a flat save, and store
    it in the caller's personal layer."""
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        view = _find(_merge(scope, baseline, personal)[0], view_id)
        if expected_revision is not None and expected_revision != view.revision:
            raise LayoutConflictError(expected_revision, _as_record(view))
        candidate = build([r.model_copy() for r in view.regions])
        try:
            resolved = home_layouts._resolved_layout(HomeLayout(regions=candidate))
        except ValidationError as exc:
            raise LayoutError(str(exc)) from exc
        home_layouts._validate_module_kinds(resolved.regions)
        personal = _store_regions(personal, view, resolved.regions)
        return _commit_personal(scope, principal, baseline, personal)


def _dense(regions: list[HomeRegion]) -> list[HomeRegion]:
    return [r.model_copy(update={"position": i}) for i, r in enumerate(regions)]


def save_view_regions(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    regions: list[HomeRegion],
    *,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """Replace one view's regions in the caller's layer (the full-save door)."""
    return _write_regions(
        scope, principal, view_id, lambda _current: regions, expected_revision=expected_revision
    )


def add_view_region(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    *,
    module: str,
    representation: str | None = None,
    config: dict[str, Any] | None = None,
    resource_type: str = "none",
    resource_id: str | None = None,
    pinned: bool = False,
    position: int | None = None,
    reason: str | None = None,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    try:
        spec = composition_modules.resolve(module)
        region = HomeRegion(
            id=home_layouts._mint_instance_id(spec.module_id),
            kind=spec.kind,  # type: ignore[arg-type]
            pinned=pinned,
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason,
            module=spec.module_id,
            module_version=spec.version,
            representation=representation,
            config=dict(config or {}),
        )
    except (composition_modules.ModuleUnavailable, ValidationError) as exc:
        raise LayoutError(str(exc)) from exc

    def build(current: list[HomeRegion]) -> list[HomeRegion]:
        if len(current) >= home_layouts.MAX_REGIONS:
            raise LayoutError(
                f"the view holds at most {home_layouts.MAX_REGIONS} regions; remove one first"
            )
        if position is None:
            current.append(region)
        elif 0 <= position <= len(current):
            current.insert(position, region)
        else:
            raise LayoutError(f"position {position} is outside the view (0..{len(current)})")
        return _dense(current)

    return _write_regions(scope, principal, view_id, build, expected_revision=expected_revision)


def _control_update(
    control: str, *, pinned: bool | None, config: dict[str, Any] | None, size: str | None
) -> dict[str, Any]:
    """The field change one pin / configure / resize control makes."""
    if control == "pin":
        if pinned is None:
            raise LayoutError("pin needs `pinned`")
        return {"pinned": pinned}
    if control == "configure":
        if config is None:
            raise LayoutError("configure needs `config`")
        # Validated against the instance's module by the save's resolve pass.
        return {"config": dict(config)}
    if size not in REGION_SIZES:
        raise LayoutError(
            f"size {size!r} is not a known size; known sizes: {', '.join(REGION_SIZES)}"
        )
    return {"size": size}


def region_control(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    region_id: str,
    control: str,
    *,
    pinned: bool | None = None,
    config: dict[str, Any] | None = None,
    position: int | None = None,
    size: str | None = None,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """Pin / configure / move / resize / remove one region of one view."""
    if control not in REGION_CONTROLS:
        raise LayoutError(
            f"{control!r} is not a region control; known: {', '.join(REGION_CONTROLS)}"
        )

    def build(current: list[HomeRegion]) -> list[HomeRegion]:
        index = next((i for i, r in enumerate(current) if r.id == region_id), None)
        if index is None:
            raise LayoutError(f"no region {region_id!r} in the view")
        if control == "remove":
            return _dense([r for r in current if r.id != region_id])
        if control == "move":
            if position is None or position < 0 or position >= len(current):
                raise LayoutError(
                    f"position {position} is outside the view (0..{len(current) - 1})"
                )
            current.insert(position, current.pop(index))
            return _dense(current)
        update = _control_update(control, pinned=pinned, config=config, size=size)
        current[index] = current[index].model_copy(update=update)
        return current

    return _write_regions(scope, principal, view_id, build, expected_revision=expected_revision)


def compose_adaptive_view(
    scope: CompositionScope,
    principal: str,
    view_id: str,
    adaptive_regions: list[HomeRegion],
    *,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """The Agent's adaptive write for one view, into the requesting user's
    personal layer. Same boundary as `home_layouts.compose_adaptive_scope`:
    a pinned payload, an overlap with a pinned region, or a non-empty compose
    over a view the user pinned entirely is `PinnedRegionWriteError`, and the
    pinned regions keep their exact positions."""
    for region in adaptive_regions:
        if region.pinned:
            raise PinnedRegionWriteError(
                f"region {region.id!r} is pinned: the Agent composes only unpinned space"
            )
    home_layouts._validate_resource_pairs(adaptive_regions)
    home_layouts._validate_module_kinds(adaptive_regions)
    resolved = home_layouts._resolve_regions(adaptive_regions)
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        view = _find(_merge(scope, baseline, personal)[0], view_id)
        if expected_revision is not None and expected_revision != view.revision:
            raise LayoutConflictError(expected_revision, _as_record(view))
        if view.revision and adaptive_regions and not any(not r.pinned for r in view.regions):
            raise PinnedRegionWriteError(
                "the user left no unpinned space in this view, so there is nothing "
                "for the Agent to compose"
            )
        pinned = [r for r in view.regions if r.pinned]
        overlap = {r.id for r in pinned} & {r.id for r in resolved}
        if overlap:
            raise PinnedRegionWriteError(
                f"the compose payload rewrites pinned region(s) {sorted(overlap)}"
            )
        taken = {r.position for r in pinned}
        free_slots = (slot for slot in count() if slot not in taken)
        adaptive = [
            region.model_copy(update={"position": next(free_slots)})
            for region in sorted(resolved, key=lambda r: (r.position, r.id))
        ]
        try:
            layout = HomeLayout(regions=[*pinned, *adaptive])
        except ValidationError as exc:
            raise LayoutError(str(exc)) from exc
        personal = _store_regions(personal, view, layout.regions)
        return _commit_personal(scope, principal, baseline, personal)


# ---------------------------------------------------------------------------
# Publish (the only baseline write; permission-gated by the route)
# ---------------------------------------------------------------------------


def publish_views(
    scope: CompositionScope,
    principal: str,
    *,
    expected_revision: int | None = None,
) -> ViewsSnapshot:
    """Make the caller's merged views the host's shared baseline.

    The default view's regions are written to the host's flat layout (the row
    legacy readers address); every other view is stored in the baseline
    document. Baseline views the caller deleted are removed from the baseline.
    Other members' overrides of surviving views keep shadowing the baseline;
    the caller's own layer is cleared because it now *is* the baseline.
    """
    with home_layouts._save_lock:
        baseline = _baseline(scope)
        personal = _personal(scope, principal)
        if expected_revision is not None and expected_revision != baseline.revision:
            raise LayoutConflictError(
                expected_revision, HomeLayoutRecord(revision=baseline.revision)
            )
        views, _hidden = _merge(scope, baseline, personal)
        prior = {v.id: v for v in baseline.views}
        published: list[WorksurfaceView] = []
        for index, view in enumerate(views):
            if view.is_default:
                if view.layer == "personal":
                    home_layouts.save_composition(scope, HomeLayout(regions=view.regions))
                published.append(_default_view(view.title).model_copy(update={"order": index}))
                continue
            previous = prior.get(view.id)
            published.append(
                WorksurfaceView(
                    id=view.id,
                    title=view.title,
                    order=index,
                    preset=view.preset,
                    revision=max(previous.revision if previous else 0, view.revision) + 1,
                    regions=view.regions,
                )
            )
        written = BaselineViews(
            revision=baseline.revision + 1,
            origin="published",
            published_by=principal,
            views=published,
        )
        _write_doc(_baseline_key(scope), written)
        cleared = PersonalViews(revision=personal.revision + 1)
        _write_doc(_personal_key(scope, principal), cleared)
        return _snapshot(scope, written, cleared)


def reset_for_tests() -> None:
    for key in list(view_store.keys()):
        view_store.pop(key, None)
