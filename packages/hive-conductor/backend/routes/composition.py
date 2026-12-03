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

Authorization, fail closed like every Workspace surface: anonymous 401,
non-member 404 (no existence oracle), viewer member 403 on writes, and a
project that does not exist *in this Workspace, for this caller* is the same
404 a foreign project gets.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from services import composition_modules, home_layouts, home_projections
from services.home_layouts import (
    CompositionScope,
    HomeLayout,
    LayoutConflictError,
    LayoutError,
    LayoutPersistenceError,
    PinnedRegionWriteError,
)
from services.maistro_projects_scope import project_scope_store_or_unavailable
from services.request_principal import require_actor_id
from services.workspace_authority import member_role, visible_view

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
    expectedRevision: int | None = None


class ConfigureRegionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any]
    expectedRevision: int | None = None


class MoveRegionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: int = Field(ge=0)
    expectedRevision: int | None = None


class ResizeRegionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: str = Field(min_length=1, max_length=8)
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
            expected_revision=body.expectedRevision,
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


@router.get("/{workspace_id}/projects/{project_id}/composition")
async def get_project_composition(
    workspace_id: str, project_id: str, request: Request
) -> dict[str, Any]:
    """One Project's composition: the stored record, else the default."""
    user_id = await _require_member(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    return _layout_dict(home_layouts.effective_scope(_project_scope(workspace_id, project_id)))


@router.put("/{workspace_id}/projects/{project_id}/composition")
async def save_project_composition(
    workspace_id: str, project_id: str, body: HomeLayoutBody, request: Request
) -> dict[str, Any]:
    """Store the user's full Project composition, or say it was not stored."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    layout = HomeLayout(regions=_regions_from(body.regions))
    try:
        record = home_layouts.save_composition(
            _project_scope(workspace_id, project_id),
            layout,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _refuse(exc, "composition") from exc
    return {
        "ok": True,
        "revision": record.revision,
        "updatedAt": record.updated_at.isoformat(),
    }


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
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "resize") from exc
    return {"ok": True, **_layout_dict(record)}


@router.post("/{workspace_id}/projects/{project_id}/composition/regions/{region_id}/pin")
async def pin_project_region(
    workspace_id: str, project_id: str, region_id: str, body: RegionPinBody, request: Request
) -> dict[str, Any]:
    """Pin or unpin one Project instance. Presentation only: the referenced
    resource is neither copied nor forked."""
    user_id = await _require_writer(request, workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    try:
        record = home_layouts.set_region_pinned_scope(
            _project_scope(workspace_id, project_id),
            region_id,
            pinned=body.pinned,
            expected_revision=body.expectedRevision,
        )
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "layout") from exc
    return {
        "ok": True,
        "revision": record.revision,
        "region": next(
            (r.model_dump(mode="json") for r in record.layout.regions if r.id == region_id),
            None,
        ),
    }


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
