"""Shared composition runtime routes (#2554) — Home and Project hosts.

This router is the HTTP surface of the shared persistent adaptive composition
runtime. It owns no authority of its own: every write is a
`services.home_layouts` call (one store, one lock, one revision contract),
project-host authorization is the canonical Project scope tree's own
(#38, `maistro.projects`), and the widget-data read dispatches through the
named canonical readers in `services.home_projections` — never a URL from a
widget's configuration.

Hosts and paths:

- `/{workspace_id}/home/...` granular controls and widget data — the same
  Home host `routes/home.py` serves; these are the controls #1048's shell
  did not need yet (add/configure/move/resize/remove).
- `/{workspace_id}/projects/{project_id}/composition...` — one canonical
  Project's composition, keyed to the Project tree, not to a URL or persona.
  The Project GET / full-save PUT / pin paths are `routes/project_widgets.py`
  (#2556, the surface the Agent's chat tool writes through); this router owns
  the granular add/configure/move/resize/remove/widget-data paths and the
  `/adaptive/compose` alias. Both routers resolve to the same
  `project_composition` → `home_layouts` project scope, so the split is
  surface ownership, not a second authority.

Authorization, fail closed like every Workspace surface: anonymous 401,
non-member 404 (no existence oracle), viewer member 403 on writes, and a
project that does not exist *in this Workspace, for this caller* is the same
404 a foreign project gets.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from services import (
    composition_modules,
    github_worksurface,
    home_layouts,
    home_projections,
    project_composition,
    research_focus,
    worksurface_views,
)
from services.home_layouts import (
    AdaptiveSlotsFullError,
    CompositionScope,
    DirtyRegionConflictError,
    HomeLayout,
    LayoutConflictError,
    LayoutError,
    LayoutPersistenceError,
    PinnedRegionWriteError,
    PlacementUndoConflictError,
    SlotRole,
)
from services.maistro_projects_scope import project_scope_store_or_unavailable
from services.request_principal import require_actor_id
from services.workspace_authority import member_role, visible_view
from services.worksurface_views import ViewConflictError, ViewNotFoundError

from routes.home import (
    AdaptiveComposeBody,
    HomeLayoutBody,
    RegionPinBody,
    _layout_dict,
    _refuse,
    _regions_from,
)

router = APIRouter(tags=["composition"])
logger = logging.getLogger("hive.composition")


async def _require_member(request: Request, workspace_id: str) -> str:
    """Same membership gate as the Home routes: not a member and not a
    Workspace look identical (404) — no existence oracle."""
    user_id = require_actor_id(request)
    if await visible_view(user_id, workspace_id) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return user_id


async def _require_writer(request: Request, workspace_id: str) -> str:
    user_id = await _require_member(request, workspace_id)
    if await member_role(user_id, workspace_id) == "viewer":
        raise HTTPException(
            status_code=403, detail="read-only Workspace members cannot change compositions"
        )
    return user_id


async def _authorize_project_host(user_id: str, workspace_id: str, project_id: str) -> None:
    """The composition host must be a Project this caller can see *in this
    Workspace*. Authorization is the canonical Project tree's own: the same
    store, the same principal check the DAG execution scope and Project tabs
    use. A foreign, deleted or denied project is the same 404 a missing one
    is — the route is not a project existence oracle."""
    store = project_scope_store_or_unavailable()
    if store is None:
        raise HTTPException(
            status_code=503, detail="the canonical Project scope store is unavailable"
        )
    from maistro.projects.scope import ProjectScopeDenied

    try:
        project = await store.get(project_id, principal_id=user_id)
    except ProjectScopeDenied:
        project = None
    if project is None or project.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="project not found")


def _home_scope(workspace_id: str) -> CompositionScope:
    return CompositionScope(host="home", workspace_id=workspace_id)


def _project_scope(workspace_id: str, project_id: str) -> CompositionScope:
    return CompositionScope(host="project", workspace_id=workspace_id, project_id=project_id)


async def _require_owner(request: Request, workspace_id: str) -> str:
    """Only a Workspace owner may publish a shared Project baseline (#2806 AC2)."""
    user_id = await _require_member(request, workspace_id)
    if await member_role(user_id, workspace_id) != "owner":
        raise HTTPException(
            status_code=403,
            detail="only Workspace owners may publish a shared Project baseline",
        )
    return user_id


def _view_refuse(exc: Exception, what: str) -> HTTPException:
    if isinstance(exc, ViewNotFoundError):
        return HTTPException(
            status_code=404,
            detail={
                "error": str(exc),
                "view_id": exc.view_id,
                "recovery": "select_available_view",
            },
        )
    if isinstance(exc, ViewConflictError):
        return HTTPException(
            status_code=409,
            detail={
                "message": f"{what} changed since you loaded it",
                "expectedRevision": exc.expected,
                "revision": exc.stored.revision,
                "views": [v.model_dump(mode="json") for v in exc.stored.views],
            },
        )
    if isinstance(exc, AdaptiveSlotsFullError):
        return HTTPException(
            status_code=409,
            detail={
                "code": "adaptive_slots_full",
                "message": str(exc),
                "choices": ["replace", "new_view", "cancel"],
                "replaceable": exc.replaceable,
                "dirtyBlocked": exc.dirty_blocked,
                "lockedCount": exc.locked_count,
                "revision": exc.stored.revision,
                "regions": [r.model_dump(mode="json") for r in exc.stored.layout.regions],
            },
        )
    if isinstance(exc, DirtyRegionConflictError):
        return HTTPException(
            status_code=409,
            detail={
                "code": "dirty_region_conflict",
                "message": str(exc),
                "regionId": exc.region_id,
                "revision": exc.stored.revision,
                "regions": [r.model_dump(mode="json") for r in exc.stored.layout.regions],
            },
        )
    if isinstance(exc, PlacementUndoConflictError):
        return HTTPException(
            status_code=409,
            detail={
                "code": exc.code,
                "message": str(exc),
                "revision": exc.stored.revision,
                "regions": [r.model_dump(mode="json") for r in exc.stored.layout.regions],
            },
        )
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=422,
            detail=exc.errors(include_url=False, include_context=False, include_input=False),
        )
    if isinstance(exc, research_focus.FocusIntentError):
        return HTTPException(status_code=422, detail=str(exc))
    return _write_refuse(exc, what)


def _write_refuse(exc: Exception, what: str) -> HTTPException:
    """`_refuse`, plus the module-table refusals a granular control can raise
    directly (resolve/configure validate before they touch the layout)."""
    if isinstance(exc, (composition_modules.ModuleUnavailable, composition_modules.ConfigInvalid)):
        return HTTPException(status_code=422, detail=str(exc))
    return _refuse(exc, what)


class AddRegionBody(BaseModel):
    """One new widget instance. The runtime mints the instance id unless the
    caller names one; the module must be hosted by this build."""

    model_config = ConfigDict(extra="forbid")

    module: str = Field(min_length=1, max_length=64)
    representation: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    resourceType: str = "none"
    resourceId: str | None = None
    pinned: bool = False
    position: int | None = None
    reason: str | None = None
    instanceId: str | None = Field(default=None, min_length=1, max_length=64)
    slotRole: SlotRole | None = None
    adaptiveSlot: int | None = Field(default=None, ge=0, le=1)
    colSpan: int | None = Field(default=None, ge=1, le=12)
    minCols: int | None = Field(default=None, ge=1, le=12)
    temporary: bool = False
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class ConfigureRegionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any]
    representation: str | None = None
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class MoveRegionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: int = Field(ge=0)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class ResizeRegionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: str | None = Field(default=None, min_length=1, max_length=8)
    colSpan: int | None = Field(default=None, ge=1, le=12)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class CreateViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=80)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class RenameViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=80)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class DuplicateViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=80)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class ReorderViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order: int = Field(ge=0)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class CloseViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hidden: bool = True
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class ClearAdaptiveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class PlaceAdaptiveBody(BaseModel):
    """Governed 'bring it here' adaptive placement request (#2809).

    Every module, representation, config and binding is validated against the
    hosted module registry; arbitrary URLs and client-supplied operations have
    nowhere to land.
    """

    model_config = ConfigDict(extra="forbid")

    module: str = Field(min_length=1, max_length=64)
    representation: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    resourceType: str = "none"
    resourceId: str | None = None
    reason: str | None = Field(default=None, max_length=512)
    replaceRegionId: str | None = Field(default=None, min_length=1, max_length=64)
    dirtyRegionIds: list[str] = Field(default_factory=list, max_length=48)
    forceNewSlot: bool = False
    requestId: str | None = Field(default=None, min_length=1, max_length=128)
    runId: str | None = Field(default=None, min_length=1, max_length=128)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class FocusBody(BaseModel):
    """Agent-composed Focus for one worksurface view (#3098).

    The intent is closed (`research_focus.FocusIntent`): no scope, pin or slot
    field, so neither a model nor a client can aim Focus anywhere the path
    did not already authorize. The switch controls are the same governed
    placement controls as `adaptive/place` (#2809): an explicit panel to
    replace, the panels with unsaved edits, and the revision/idempotency
    pair the layout service checks.
    """

    model_config = ConfigDict(extra="forbid")

    intent: research_focus.FocusIntent
    replaceRegionId: str | None = Field(default=None, min_length=1, max_length=64)
    dirtyRegionIds: list[str] = Field(default_factory=list, max_length=48)
    forceNewSlot: bool = False
    requestId: str | None = Field(default=None, min_length=1, max_length=128)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class UndoAdaptiveBody(BaseModel):
    """Surgical undo of one still-matching adaptive placement (#2809)."""

    model_config = ConfigDict(extra="forbid")

    undoToken: str = Field(min_length=1, max_length=64)
    dirtyRegionIds: list[str] = Field(default_factory=list, max_length=48)
    expectedRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class PublishBaselineBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedBaselineRevision: int | None = None
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=128)


class AdoptBaselineBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRevision: int | None = None


@router.get("/{workspace_id}/composition/modules")
async def list_composition_modules(workspace_id: str, request: Request) -> dict[str, Any]:
    """The hosted module catalog: identity, supported representations and
    config schemas. Discovery for the renderer — never dispatch targets, and
    never a second capability registry (#2552 owns governed actions)."""
    await _require_member(request, workspace_id)
    return {"modules": composition_modules.list_modules()}


# ---------------------------------------------------------------------------
# Home host: granular controls and bound widget data
# ---------------------------------------------------------------------------


@router.post("/{workspace_id}/home/regions")
async def add_home_region(
    workspace_id: str, body: AddRegionBody, request: Request
) -> dict[str, Any]:
    """Add one widget instance to the Workspace Home composition."""
    await _require_writer(request, workspace_id)
    try:
        record = home_layouts.add_region(
            _home_scope(workspace_id),
            module=body.module,
            representation=body.representation,
            config=body.config,
            resource_type=body.resourceType,
            resource_id=body.resourceId,
            pinned=body.pinned,
            position=body.position,
            reason=body.reason,
            instance_id=body.instanceId,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "region") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/home/regions/{region_id}/configure")
async def configure_home_region(
    workspace_id: str, region_id: str, body: ConfigureRegionBody, request: Request
) -> dict[str, Any]:
    """Replace one Home instance's configuration (validated by its module)."""
    await _require_writer(request, workspace_id)
    try:
        record = home_layouts.configure_region(
            _home_scope(workspace_id),
            region_id,
            config=body.config,
            representation=body.representation,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "configuration") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/home/regions/{region_id}/move")
async def move_home_region(
    workspace_id: str, region_id: str, body: MoveRegionBody, request: Request
) -> dict[str, Any]:
    """Move one Home instance to a new ordinal position (reorder)."""
    await _require_writer(request, workspace_id)
    try:
        record = home_layouts.move_region(
            _home_scope(workspace_id),
            region_id,
            position=body.position,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "move") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/home/regions/{region_id}/resize")
async def resize_home_region(
    workspace_id: str, region_id: str, body: ResizeRegionBody, request: Request
) -> dict[str, Any]:
    """Resize one Home instance within the closed size set."""
    await _require_writer(request, workspace_id)
    try:
        record = home_layouts.resize_region(
            _home_scope(workspace_id),
            region_id,
            size=body.size,
            col_span=body.colSpan,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "resize") from exc
    return {"ok": True, **_layout_dict(record)}


@router.delete("/{workspace_id}/home/regions/{region_id}")
async def remove_home_region(workspace_id: str, region_id: str, request: Request) -> dict[str, Any]:
    """Remove one Home instance. The bound canonical resource is untouched."""
    await _require_writer(request, workspace_id)
    expected = request.query_params.get("expectedRevision")
    try:
        record = home_layouts.remove_region(
            _home_scope(workspace_id),
            region_id,
            expected_revision=int(expected) if expected is not None else None,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "removal") from exc
    return {"ok": True, **_layout_dict(record)}


@router.get("/{workspace_id}/home/widget-data/{instance_id}")
async def home_widget_data(workspace_id: str, instance_id: str, request: Request) -> dict[str, Any]:
    """One Home instance's bound data, read through its canonical service.

    The instance's binding comes from the stored composition — a client
    cannot aim this route at an arbitrary `(type, id)` pair, because the pair
    must already be a region of *its* Workspace's composition.
    """
    user_id = await _require_member(request, workspace_id)
    record = home_layouts.effective_scope(_home_scope(workspace_id))
    region = next((r for r in record.layout.regions if r.id == instance_id), None)
    if region is None:
        raise HTTPException(status_code=404, detail="no such widget instance")
    if region.resource_type in ("none", None) or region.resource_id is None:
        return {
            "workspace_id": workspace_id,
            "instance_id": instance_id,
            "status": "unsupported",
            "reason": "this instance does not bind a canonical resource",
            "data": None,
        }
    result = await home_projections.widget_data(
        user_id,
        workspace_id,
        resource_type=region.resource_type,
        resource_id=region.resource_id,
    )
    return {"instance_id": instance_id, **result}


# ---------------------------------------------------------------------------
# Project host: the same runtime, one canonical Project's composition
# ---------------------------------------------------------------------------


@router.post("/{workspace_id}/projects/{project_id}/composition/regions")
async def add_project_region(
    workspace_id: str, project_id: str, body: AddRegionBody, request: Request
) -> dict[str, Any]:
    """Add one widget instance to the Project composition."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        record = home_layouts.add_region(
            _project_scope(workspace_id, project_id),
            module=body.module,
            representation=body.representation,
            config=body.config,
            resource_type=body.resourceType,
            resource_id=body.resourceId,
            pinned=body.pinned,
            position=body.position,
            reason=body.reason,
            instance_id=body.instanceId,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "region") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/regions/{region_id}/configure")
async def configure_project_region(
    workspace_id: str, project_id: str, region_id: str, body: ConfigureRegionBody, request: Request
) -> dict[str, Any]:
    """Replace one Project instance's configuration (validated by its module)."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        record = home_layouts.configure_region(
            _project_scope(workspace_id, project_id),
            region_id,
            config=body.config,
            representation=body.representation,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "configuration") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/regions/{region_id}/move")
async def move_project_region(
    workspace_id: str, project_id: str, region_id: str, body: MoveRegionBody, request: Request
) -> dict[str, Any]:
    """Move one Project instance to a new ordinal position (reorder)."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        record = home_layouts.move_region(
            _project_scope(workspace_id, project_id),
            region_id,
            position=body.position,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "move") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/regions/{region_id}/resize")
async def resize_project_region(
    workspace_id: str, project_id: str, region_id: str, body: ResizeRegionBody, request: Request
) -> dict[str, Any]:
    """Resize one Project instance within the closed size set."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        record = home_layouts.resize_region(
            _project_scope(workspace_id, project_id),
            region_id,
            size=body.size,
            col_span=body.colSpan,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "resize") from exc
    return {"ok": True, **_layout_dict(record)}


@router.delete("/{workspace_id}/projects/{project_id}/composition/regions/{region_id}")
async def remove_project_region(
    workspace_id: str, project_id: str, region_id: str, request: Request
) -> dict[str, Any]:
    """Remove one Project instance. The bound canonical resource is untouched."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    expected = request.query_params.get("expectedRevision")
    try:
        record = home_layouts.remove_region(
            _project_scope(workspace_id, project_id),
            region_id,
            expected_revision=int(expected) if expected is not None else None,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "removal") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/adaptive/compose")
async def compose_project_adaptive(
    workspace_id: str, project_id: str, body: AdaptiveComposeBody, request: Request
) -> dict[str, Any]:
    """The Agent's write path for a Project composition: fill the unpinned
    space, leave pinned space alone. The same service function the Home
    route serves — one authority split for both hosts."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    regions = _regions_from(body.regions)
    try:
        record = home_layouts.compose_adaptive_scope(
            _project_scope(workspace_id, project_id),
            regions,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _refuse(exc, "adaptive composition") from exc
    return _layout_dict(record)


@router.get("/{workspace_id}/projects/{project_id}/composition/widget-data/{instance_id}")
async def project_widget_data(
    workspace_id: str, project_id: str, instance_id: str, request: Request
) -> dict[str, Any]:
    """One Project instance's bound data, read through its canonical service.

    The instance must belong to *this Project's stored composition*, and the
    read is the caller's own authorized Workspace view — stale client state
    cannot aim the route at a resource the composition does not hold."""
    user_id = await _require_member(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    record = home_layouts.effective_scope(_project_scope(workspace_id, project_id))
    region = next((r for r in record.layout.regions if r.id == instance_id), None)
    if region is None:
        raise HTTPException(status_code=404, detail="no such widget instance")
    if region.module in github_worksurface.GITHUB_WIDGET_MODULES:
        req_id = getattr(request.state, "request_id", None)
        return await github_worksurface.project_widget_data(
            user_id,
            workspace_id,
            project_id,
            region,
            correlation_id=str(req_id) if req_id else None,
        )
    if region.resource_type in ("none", None) or region.resource_id is None:
        return {
            "workspace_id": workspace_id,
            "project_id": project_id,
            "instance_id": instance_id,
            "status": "unsupported",
            "reason": "this instance does not bind a canonical resource",
            "data": None,
        }
    result = await home_projections.widget_data(
        user_id,
        workspace_id,
        resource_type=region.resource_type,
        resource_id=region.resource_id,
    )
    return {"instance_id": instance_id, **result}


# ---------------------------------------------------------------------------
# Project host: nested worksurface views (#2806)
# ---------------------------------------------------------------------------


@router.get("/{workspace_id}/projects/{project_id}/composition/views")
async def list_project_worksurface_views(
    workspace_id: str, project_id: str, request: Request
) -> dict[str, Any]:
    """List this member's nested worksurface views for one Project (#2806 AC1/AC2)."""
    user_id = await _require_member(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    payload = worksurface_views.list_views(workspace_id, project_id, owner_id=user_id)
    payload["modules"] = composition_modules.list_modules()
    return payload


@router.post("/{workspace_id}/projects/{project_id}/composition/views")
async def create_project_worksurface_view(
    workspace_id: str, project_id: str, body: CreateViewBody, request: Request
) -> dict[str, Any]:
    """Create a new empty worksurface view inside this Project."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        created, _record = worksurface_views.create_view(
            workspace_id,
            project_id,
            owner_id=user_id,
            title=body.title,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "worksurface views") from exc
    listing = worksurface_views.list_views(workspace_id, project_id, owner_id=user_id)
    return {"ok": True, "view_id": created.view_id, **listing}


@router.get("/{workspace_id}/projects/{project_id}/composition/views/baseline/diff")
async def get_project_worksurface_baseline_diff(
    workspace_id: str, project_id: str, request: Request
) -> dict[str, Any]:
    """Preview the sanitized diff between this member's views and the published baseline."""
    user_id = await _require_member(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    return worksurface_views.baseline_diff(workspace_id, project_id, owner_id=user_id)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/baseline/publish")
async def publish_project_worksurface_baseline(
    workspace_id: str, project_id: str, body: PublishBaselineBody, request: Request
) -> dict[str, Any]:
    """Publish a sanitized shared baseline (owner-only, never overwrites personal views)."""
    user_id = await _require_owner(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        return worksurface_views.publish_baseline(
            workspace_id,
            project_id,
            owner_id=user_id,
            expected_baseline_revision=body.expectedBaselineRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "baseline") from exc


@router.post("/{workspace_id}/projects/{project_id}/composition/views/baseline/adopt")
async def adopt_project_worksurface_baseline(
    workspace_id: str, project_id: str, body: AdoptBaselineBody, request: Request
) -> dict[str, Any]:
    """Explicit opt-in to adopt the published Project baseline into personal views."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        listing = worksurface_views.adopt_baseline(
            workspace_id,
            project_id,
            owner_id=user_id,
            expected_revision=body.expectedRevision,
        )
    except (ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "worksurface views") from exc
    return {"ok": True, **listing}


@router.get("/{workspace_id}/projects/{project_id}/composition/views/{view_id}")
async def get_project_worksurface_view(
    workspace_id: str, project_id: str, view_id: str, request: Request
) -> dict[str, Any]:
    """Read one worksurface view's metadata and durable layout."""
    user_id = await _require_member(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        return worksurface_views.get_view(workspace_id, project_id, view_id, owner_id=user_id)
    except ViewNotFoundError as exc:
        raise _view_refuse(exc, "worksurface view") from exc


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/rename")
async def rename_project_worksurface_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: RenameViewBody,
    request: Request,
) -> dict[str, Any]:
    """Rename a worksurface view in place (stable `view_id` never changes)."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        worksurface_views.rename_view(
            workspace_id,
            project_id,
            view_id,
            owner_id=user_id,
            title=body.title,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (ViewNotFoundError, ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "worksurface view") from exc
    return {"ok": True, **worksurface_views.list_views(workspace_id, project_id, owner_id=user_id)}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/duplicate")
async def duplicate_project_worksurface_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: DuplicateViewBody,
    request: Request,
) -> dict[str, Any]:
    """Duplicate a view's presentation layout without duplicating canonical assets."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        created, _record = worksurface_views.duplicate_view(
            workspace_id,
            project_id,
            view_id,
            owner_id=user_id,
            title=body.title,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (ViewNotFoundError, ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "worksurface view") from exc
    listing = worksurface_views.list_views(workspace_id, project_id, owner_id=user_id)
    return {"ok": True, "view_id": created.view_id, **listing}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/reorder")
async def reorder_project_worksurface_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: ReorderViewBody,
    request: Request,
) -> dict[str, Any]:
    """Move a worksurface view tab to a new ordinal position."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        worksurface_views.reorder_view(
            workspace_id,
            project_id,
            view_id,
            owner_id=user_id,
            order=body.order,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (ViewNotFoundError, ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "worksurface view") from exc
    return {"ok": True, **worksurface_views.list_views(workspace_id, project_id, owner_id=user_id)}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/close")
async def close_project_worksurface_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: CloseViewBody,
    request: Request,
) -> dict[str, Any]:
    """Close (hide) or reopen a view tab without deleting its layout or assets."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        worksurface_views.set_view_hidden(
            workspace_id,
            project_id,
            view_id,
            owner_id=user_id,
            hidden=body.hidden,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (ViewNotFoundError, ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "worksurface view") from exc
    return {"ok": True, **worksurface_views.list_views(workspace_id, project_id, owner_id=user_id)}


@router.delete("/{workspace_id}/projects/{project_id}/composition/views/{view_id}")
async def delete_project_worksurface_view(
    workspace_id: str, project_id: str, view_id: str, request: Request
) -> dict[str, Any]:
    """Delete one presentation view only; never touches canonical Project assets."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    expected = request.query_params.get("expectedRevision")
    idempotency = request.query_params.get("idempotencyKey")
    try:
        worksurface_views.delete_view(
            workspace_id,
            project_id,
            view_id,
            owner_id=user_id,
            expected_revision=int(expected) if expected is not None else None,
            idempotency_key=idempotency,
        )
    except (ViewNotFoundError, ViewConflictError, LayoutPersistenceError, LayoutError) as exc:
        raise _view_refuse(exc, "worksurface view") from exc
    return {"ok": True, **worksurface_views.list_views(workspace_id, project_id, owner_id=user_id)}


@router.put("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/layout")
async def save_project_worksurface_view_layout(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: HomeLayoutBody,
    request: Request,
) -> dict[str, Any]:
    """Full revision-checked, idempotency-keyed layout save for one worksurface view."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        layout = HomeLayout(regions=_regions_from(body.regions))
        record = home_layouts.save_composition(
            scope,
            layout,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        ValidationError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "view layout") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions")
async def add_project_view_region(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: AddRegionBody,
    request: Request,
) -> dict[str, Any]:
    """Add one widget instance to a specific worksurface view."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        record = home_layouts.add_region(
            scope,
            module=body.module,
            representation=body.representation,
            config=body.config,
            resource_type=body.resourceType,
            resource_id=body.resourceId,
            pinned=body.pinned,
            position=body.position,
            reason=body.reason,
            instance_id=body.instanceId,
            slot_role=body.slotRole or "fixed",
            adaptive_slot=body.adaptiveSlot,
            col_span=body.colSpan,
            min_cols=body.minCols,
            temporary=body.temporary,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "region") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions/{region_id}/configure"
)
async def configure_project_view_region(
    workspace_id: str,
    project_id: str,
    view_id: str,
    region_id: str,
    body: ConfigureRegionBody,
    request: Request,
) -> dict[str, Any]:
    """Configure one widget instance inside a worksurface view."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        record = home_layouts.configure_region(
            scope,
            region_id,
            config=body.config,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "configuration") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions/{region_id}/move"
)
async def move_project_view_region(
    workspace_id: str,
    project_id: str,
    view_id: str,
    region_id: str,
    body: MoveRegionBody,
    request: Request,
) -> dict[str, Any]:
    """Reorder one widget instance inside a worksurface view."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        record = home_layouts.move_region(
            scope,
            region_id,
            position=body.position,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "move") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions/{region_id}/resize"
)
async def resize_project_view_region(
    workspace_id: str,
    project_id: str,
    view_id: str,
    region_id: str,
    body: ResizeRegionBody,
    request: Request,
) -> dict[str, Any]:
    """Resize one widget instance inside a worksurface view (honors `min_cols`)."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        record = home_layouts.resize_region(
            scope,
            region_id,
            size=body.size,
            col_span=body.colSpan,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "resize") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions/{region_id}/pin"
)
async def pin_project_view_region(
    workspace_id: str,
    project_id: str,
    view_id: str,
    region_id: str,
    body: RegionPinBody,
    request: Request,
) -> dict[str, Any]:
    """Lock or unlock one widget instance inside a worksurface view (#2806 AC3).

    Maps directly to the protected pin invariant: a locked adaptive slot
    cannot be moved, resized, reconfigured, overwritten, or evicted by Agent
    `compose_adaptive`.
    """
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        record = home_layouts.set_region_pinned_scope(
            scope,
            region_id,
            pinned=body.pinned,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "lock") from exc
    return {
        "ok": True,
        **_layout_dict(record),
        "region": next(
            (r.model_dump(mode="json") for r in record.layout.regions if r.id == region_id),
            None,
        ),
    }


@router.delete(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions/{region_id}"
)
async def remove_project_view_region(
    workspace_id: str,
    project_id: str,
    view_id: str,
    region_id: str,
    request: Request,
) -> dict[str, Any]:
    """Remove one widget instance from a worksurface view (assets untouched)."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    expected = request.query_params.get("expectedRevision")
    idempotency = request.query_params.get("idempotencyKey")
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        record = home_layouts.remove_region(
            scope,
            region_id,
            expected_revision=int(expected) if expected is not None else None,
            idempotency_key=idempotency,
        )
    except (
        ViewNotFoundError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "removal") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/adaptive/compose")
async def compose_project_view_adaptive(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: AdaptiveComposeBody,
    request: Request,
) -> dict[str, Any]:
    """Agent adaptive composition for one worksurface view (#2806 AC3).

    Refuses with 403 any attempt to touch fixed/pinned panels or locked
    adaptive slots, and refuses rather than evicting when both adaptive slots
    are locked.
    """
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        regions = _regions_from(body.regions)
        record = home_layouts.compose_adaptive_scope(
            scope,
            regions,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        ValidationError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "adaptive composition") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/adaptive/clear")
async def clear_project_view_adaptive(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: ClearAdaptiveBody,
    request: Request,
) -> dict[str, Any]:
    """Expire/clear unlocked adaptive panels on one view; locked panels survive."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        record = home_layouts.clear_unlocked_adaptive_scope(
            scope,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "clear adaptive") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/adaptive/place")
async def place_project_view_adaptive(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: PlaceAdaptiveBody,
    request: Request,
) -> dict[str, Any]:
    """Governed 'bring it here' adaptive placement for one worksurface view (#2809).

    Routes through `#2806`'s `compose_adaptive_scope` under `_save_lock`,
    respects Lock protection and dirty-input boundaries, prefers an already
    open matching panel, refuses silent eviction when both adaptive slots are
    full, and returns a surgical undo token with provenance.
    """
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        outcome = home_layouts.place_adaptive_scope(
            scope,
            module=body.module,
            representation=body.representation,
            config=body.config,
            resource_type=body.resourceType,
            resource_id=body.resourceId,
            reason=body.reason,
            replace_region_id=body.replaceRegionId,
            dirty_region_ids=set(body.dirtyRegionIds),
            force_new_slot=body.forceNewSlot,
            actor_id=user_id,
            request_id=body.requestId or getattr(request.state, "request_id", None),
            run_id=body.runId,
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        ValidationError,
        AdaptiveSlotsFullError,
        DirtyRegionConflictError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "adaptive placement") from exc
    return {
        "ok": True,
        "outcome": outcome.outcome,
        "placedRegion": (
            outcome.placed_region.model_dump(mode="json")
            if outcome.placed_region is not None
            else None
        ),
        "replacedRegion": (
            outcome.replaced_region.model_dump(mode="json")
            if outcome.replaced_region is not None
            else None
        ),
        "matchedRegionId": outcome.matched_region_id,
        "reason": outcome.reason,
        "provenance": outcome.provenance,
        "undo": outcome.undo,
        **_layout_dict(outcome.record),
    }


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/focus")
async def focus_project_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: FocusBody,
    request: Request,
) -> dict[str, Any]:
    """Agent-composed Focus for the Research Lab (#3098).

    Resolves the exchange to the first compatible hosted widget the user has
    not dismissed and places it in this view's adaptive rail through the same
    governed door as `adaptive/place`; when nothing compatible is hosted,
    Focus falls back to the existing chat (`outcome: "chat"`) and writes
    nothing. Locked/fixed panels are refused (403), a panel with unsaved
    edits is never displaced (409 `dirty_region_conflict`), and a full rail
    answers 409 `adaptive_slots_full` with the switch choices — nothing is
    discarded. Presentation only: no Run is created, the scope is the
    path's, and no external effect is triggered.
    """
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        outcome = research_focus.compose_focus(
            scope,
            body.intent,
            preferences=project_composition.module_preferences(workspace_id, project_id),
            replace_region_id=body.replaceRegionId,
            dirty_region_ids=set(body.dirtyRegionIds),
            force_new_slot=body.forceNewSlot,
            actor_id=user_id,
            request_id=body.requestId or getattr(request.state, "request_id", None),
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        ValidationError,
        research_focus.FocusIntentError,
        AdaptiveSlotsFullError,
        DirtyRegionConflictError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "Focus") from exc
    return {"ok": True, **research_focus.focus_dict(outcome), **_layout_dict(outcome.record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/adaptive/undo")
async def undo_project_view_adaptive(
    workspace_id: str,
    project_id: str,
    view_id: str,
    body: UndoAdaptiveBody,
    request: Request,
) -> dict[str, Any]:
    """Surgically undo a still-matching adaptive placement without reverting external work (#2809)."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        scope = worksurface_views.view_layout_scope_for_write(
            workspace_id, project_id, view_id, owner_id=user_id
        )
        outcome = home_layouts.undo_adaptive_placement_scope(
            scope,
            undo_token=body.undoToken,
            dirty_region_ids=set(body.dirtyRegionIds),
            expected_revision=body.expectedRevision,
            idempotency_key=body.idempotencyKey,
        )
    except (
        ViewNotFoundError,
        PlacementUndoConflictError,
        DirtyRegionConflictError,
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _view_refuse(exc, "layout undo") from exc
    return {
        "ok": True,
        "undoToken": outcome.undo_token,
        "removedRegionId": outcome.removed_region_id,
        "restoredRegion": (
            outcome.restored_region.model_dump(mode="json")
            if outcome.restored_region is not None
            else None
        ),
        **_layout_dict(outcome.record),
    }


@router.get(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/widget-data/{instance_id}"
)
async def project_view_widget_data(
    workspace_id: str,
    project_id: str,
    view_id: str,
    instance_id: str,
    request: Request,
) -> dict[str, Any]:
    """Read one bound widget instance's canonical data inside a worksurface view."""
    user_id = await _require_member(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        _meta, _scope, record = worksurface_views.ensure_view_exists(
            workspace_id, project_id, view_id, owner_id=user_id
        )
    except ViewNotFoundError as exc:
        raise _view_refuse(exc, "worksurface view") from exc
    region = next((r for r in record.layout.regions if r.id == instance_id), None)
    if region is None:
        raise HTTPException(status_code=404, detail="no such widget instance")
    if region.module in github_worksurface.GITHUB_WIDGET_MODULES:
        req_id = getattr(request.state, "request_id", None)
        gh_result = await github_worksurface.project_widget_data(
            user_id,
            workspace_id,
            project_id,
            region,
            correlation_id=str(req_id) if req_id else None,
        )
        return {"view_id": view_id, **gh_result}
    if region.resource_type in ("none", None) or region.resource_id is None:
        return {
            "workspace_id": workspace_id,
            "project_id": project_id,
            "view_id": view_id,
            "instance_id": instance_id,
            "status": "unsupported",
            "reason": "this instance does not bind a canonical resource",
            "data": None,
        }
    result = await home_projections.widget_data(
        user_id,
        workspace_id,
        resource_type=region.resource_type,
        resource_id=region.resource_id,
    )
    return {"instance_id": instance_id, "view_id": view_id, **result}
