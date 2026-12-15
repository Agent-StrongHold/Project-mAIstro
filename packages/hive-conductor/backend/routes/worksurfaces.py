"""Named worksurface views (#2806 AC1) with personal layouts (D1) — HTTP surface.

A thin adapter over `services.worksurfaces`, for both composition hosts:

- `/{workspace_id}/home/views...` — Workspace Home;
- `/{workspace_id}/projects/{project_id}/composition/views...` — one Project.

Authorization is the composition routes' own, fail closed: anonymous 401,
non-member 404, viewer 403 on writes, a Project not visible in this Workspace
404. Every write lands in the caller's personal layer except
`POST .../views/publish`, which replaces the host's shared baseline: that path
is *not* covered by the per-member presentation carve-out
(`services.authorization`), so the middleware requires an elevated
`workspaces.write` on top of the in-route writer check.

The legacy flat endpoints (`/home/layout`, `/home/regions...`,
`/projects/{id}/composition`) are unchanged and keep addressing the host's
default view in the shared baseline.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from services import home_projections, worksurfaces
from services.home_layouts import (
    CompositionScope,
    LayoutConflictError,
    LayoutError,
    LayoutPersistenceError,
    PinnedRegionWriteError,
)

from routes.composition import (
    _authorize_project_host,
    _require_member,
    _require_writer,
    _write_refuse,
)
from routes.home import AdaptiveComposeBody, HomeLayoutBody, _regions_from

router = APIRouter(tags=["worksurfaces"])


class AddViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=worksurfaces.MAX_TITLE)
    expectedRevision: int | None = None


class RenameViewBody(AddViewBody):
    pass


class ReorderViewsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    viewIds: list[str] = Field(max_length=worksurfaces.MAX_VIEWS)
    expectedRevision: int | None = None


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRevision: int | None = None


class AddViewRegionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    module: str = Field(min_length=1, max_length=64)
    representation: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    resourceType: str = "none"
    resourceId: str | None = None
    pinned: bool = False
    position: int | None = None
    reason: str | None = None
    expectedRevision: int | None = None


class RegionControlBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pinned: bool | None = None
    config: dict[str, Any] | None = None
    position: int | None = Field(default=None, ge=0)
    size: str | None = Field(default=None, max_length=8)
    expectedRevision: int | None = None


def _view_dict(view: worksurfaces.MergedView) -> dict[str, Any]:
    return {
        "id": view.id,
        "title": view.title,
        "order": view.order,
        "preset": view.preset,
        "isDefault": view.is_default,
        "revision": view.revision,
        "layer": view.layer,
        "personalOnly": view.personal_only,
        "personalized": view.personalized,
        "regions": [r.model_dump(mode="json") for r in view.regions],
    }


def _snapshot_dict(
    snapshot: worksurfaces.ViewsSnapshot, view_id: str | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": True,
        "revision": snapshot.revision,
        "baselineRevision": snapshot.baseline_revision,
        "views": [_view_dict(v) for v in snapshot.views],
        "hiddenViewIds": snapshot.hidden_view_ids,
    }
    if view_id is not None:
        out["view"] = next((_view_dict(v) for v in snapshot.views if v.id == view_id), None)
    return out


async def _scope(
    request: Request, workspace_id: str, project_id: str | None, *, write: bool
) -> tuple[str, CompositionScope]:
    gate = _require_writer if write else _require_member
    user_id = await gate(request, workspace_id)
    if project_id is None:
        return user_id, CompositionScope(host="home", workspace_id=workspace_id)
    await _authorize_project_host(user_id, workspace_id, project_id)
    return user_id, CompositionScope(
        host="project", workspace_id=workspace_id, project_id=project_id
    )


def _run(
    call: Callable[[], worksurfaces.ViewsSnapshot], view_id: str | None = None
) -> dict[str, Any]:
    try:
        snapshot = call()
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _write_refuse(exc, "worksurface") from exc
    return _snapshot_dict(snapshot, view_id)


# --- shared implementations (one per operation, both hosts) ----------------


async def _list(request: Request, ws: str, pid: str | None) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=False)
    return _run(lambda: worksurfaces.list_views(scope, user_id))


async def _add(request: Request, ws: str, pid: str | None, body: AddViewBody) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.add_view(
            scope, user_id, title=body.title, expected_revision=body.expectedRevision
        )
    )


async def _reorder(
    request: Request, ws: str, pid: str | None, body: ReorderViewsBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.reorder_views(
            scope, user_id, body.viewIds, expected_revision=body.expectedRevision
        )
    )


async def _publish(
    request: Request, ws: str, pid: str | None, body: RevisionBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.publish_views(scope, user_id, expected_revision=body.expectedRevision)
    )


async def _rename(
    request: Request, ws: str, pid: str | None, view_id: str, body: RenameViewBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.rename_view(
            scope, user_id, view_id, title=body.title, expected_revision=body.expectedRevision
        ),
        view_id,
    )


async def _delete(
    request: Request, ws: str, pid: str | None, view_id: str, body: RevisionBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.delete_view(
            scope, user_id, view_id, expected_revision=body.expectedRevision
        )
    )


async def _reset(
    request: Request, ws: str, pid: str | None, view_id: str, body: RevisionBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.reset_view(
            scope, user_id, view_id, expected_revision=body.expectedRevision
        ),
        view_id,
    )


async def _save_regions(
    request: Request, ws: str, pid: str | None, view_id: str, body: HomeLayoutBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    try:
        regions = _regions_from(body.regions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _run(
        lambda: worksurfaces.save_view_regions(
            scope, user_id, view_id, regions, expected_revision=body.expectedRevision
        ),
        view_id,
    )


async def _add_region(
    request: Request, ws: str, pid: str | None, view_id: str, body: AddViewRegionBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.add_view_region(
            scope,
            user_id,
            view_id,
            module=body.module,
            representation=body.representation,
            config=body.config,
            resource_type=body.resourceType,
            resource_id=body.resourceId,
            pinned=body.pinned,
            position=body.position,
            reason=body.reason,
            expected_revision=body.expectedRevision,
        ),
        view_id,
    )


async def _control(
    request: Request,
    ws: str,
    pid: str | None,
    view_id: str,
    region_id: str,
    control: str,
    body: RegionControlBody,
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    return _run(
        lambda: worksurfaces.region_control(
            scope,
            user_id,
            view_id,
            region_id,
            control,
            pinned=body.pinned,
            config=body.config,
            position=body.position,
            size=body.size,
            expected_revision=body.expectedRevision,
        ),
        view_id,
    )


async def _compose(
    request: Request, ws: str, pid: str | None, view_id: str, body: AdaptiveComposeBody
) -> dict[str, Any]:
    user_id, scope = await _scope(request, ws, pid, write=True)
    try:
        regions = _regions_from(body.regions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _run(
        lambda: worksurfaces.compose_adaptive_view(
            scope, user_id, view_id, regions, expected_revision=body.expectedRevision
        ),
        view_id,
    )


async def _widget_data(
    request: Request, ws: str, pid: str | None, view_id: str, instance_id: str
) -> dict[str, Any]:
    """One instance's bound data, for an instance in the caller's merged view.

    The binding comes from the caller's own view, never the request: an id
    that is not a region of that view is 404, exactly like the flat route."""
    user_id, scope = await _scope(request, ws, pid, write=False)
    try:
        snapshot = worksurfaces.list_views(scope, user_id)
    except (LayoutPersistenceError, LayoutError) as exc:
        raise _write_refuse(exc, "worksurface") from exc
    view = next((v for v in snapshot.views if v.id == view_id), None)
    region = next((r for r in view.regions if r.id == instance_id), None) if view else None
    if region is None:
        raise HTTPException(status_code=404, detail="no such widget instance")
    if region.resource_type in ("none", None) or region.resource_id is None:
        return {
            "workspace_id": ws,
            "instance_id": instance_id,
            "status": "unsupported",
            "reason": "this instance does not bind a canonical resource",
            "data": None,
        }
    result = await home_projections.widget_data(
        user_id, ws, resource_type=region.resource_type, resource_id=region.resource_id
    )
    return {"instance_id": instance_id, **result}


# --- Home host ---------------------------------------------------------------


@router.get("/{workspace_id}/home/views")
async def list_home_views(workspace_id: str, request: Request) -> dict[str, Any]:
    """The caller's Home views: the shared baseline merged with their layer."""
    return await _list(request, workspace_id, None)


@router.post("/{workspace_id}/home/views")
async def add_home_view(workspace_id: str, body: AddViewBody, request: Request) -> dict[str, Any]:
    return await _add(request, workspace_id, None, body)


@router.post("/{workspace_id}/home/views/order")
async def reorder_home_views(
    workspace_id: str, body: ReorderViewsBody, request: Request
) -> dict[str, Any]:
    return await _reorder(request, workspace_id, None, body)


@router.post("/{workspace_id}/home/views/publish")
async def publish_home_views(
    workspace_id: str, body: RevisionBody, request: Request
) -> dict[str, Any]:
    """Replace the shared Home baseline with the caller's views (gated)."""
    return await _publish(request, workspace_id, None, body)


@router.post("/{workspace_id}/home/views/{view_id}/rename")
async def rename_home_view(
    workspace_id: str, view_id: str, body: RenameViewBody, request: Request
) -> dict[str, Any]:
    return await _rename(request, workspace_id, None, view_id, body)


@router.post("/{workspace_id}/home/views/{view_id}/delete")
async def delete_home_view(
    workspace_id: str, view_id: str, body: RevisionBody, request: Request
) -> dict[str, Any]:
    return await _delete(request, workspace_id, None, view_id, body)


@router.post("/{workspace_id}/home/views/{view_id}/reset")
async def reset_home_view(
    workspace_id: str, view_id: str, body: RevisionBody, request: Request
) -> dict[str, Any]:
    return await _reset(request, workspace_id, None, view_id, body)


@router.put("/{workspace_id}/home/views/{view_id}/regions")
async def save_home_view_regions(
    workspace_id: str, view_id: str, body: HomeLayoutBody, request: Request
) -> dict[str, Any]:
    return await _save_regions(request, workspace_id, None, view_id, body)


@router.post("/{workspace_id}/home/views/{view_id}/regions")
async def add_home_view_region(
    workspace_id: str, view_id: str, body: AddViewRegionBody, request: Request
) -> dict[str, Any]:
    return await _add_region(request, workspace_id, None, view_id, body)


@router.post("/{workspace_id}/home/views/{view_id}/regions/{region_id}/{control}")
async def control_home_view_region(
    workspace_id: str,
    view_id: str,
    region_id: str,
    control: str,
    body: RegionControlBody,
    request: Request,
) -> dict[str, Any]:
    return await _control(request, workspace_id, None, view_id, region_id, control, body)


@router.post("/{workspace_id}/home/views/{view_id}/adaptive/compose")
async def compose_home_view_adaptive(
    workspace_id: str, view_id: str, body: AdaptiveComposeBody, request: Request
) -> dict[str, Any]:
    """The Agent's adaptive write into the requesting user's personal layer."""
    return await _compose(request, workspace_id, None, view_id, body)


@router.get("/{workspace_id}/home/views/{view_id}/widget-data/{instance_id}")
async def home_view_widget_data(
    workspace_id: str, view_id: str, instance_id: str, request: Request
) -> dict[str, Any]:
    return await _widget_data(request, workspace_id, None, view_id, instance_id)


# --- Project host ------------------------------------------------------------


@router.get("/{workspace_id}/projects/{project_id}/composition/views")
async def list_project_views(
    workspace_id: str, project_id: str, request: Request
) -> dict[str, Any]:
    return await _list(request, workspace_id, project_id)


@router.post("/{workspace_id}/projects/{project_id}/composition/views")
async def add_project_view(
    workspace_id: str, project_id: str, body: AddViewBody, request: Request
) -> dict[str, Any]:
    return await _add(request, workspace_id, project_id, body)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/order")
async def reorder_project_views(
    workspace_id: str, project_id: str, body: ReorderViewsBody, request: Request
) -> dict[str, Any]:
    return await _reorder(request, workspace_id, project_id, body)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/publish")
async def publish_project_views(
    workspace_id: str, project_id: str, body: RevisionBody, request: Request
) -> dict[str, Any]:
    """Replace the Project's published baseline with the caller's views (gated)."""
    return await _publish(request, workspace_id, project_id, body)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/rename")
async def rename_project_view(
    workspace_id: str, project_id: str, view_id: str, body: RenameViewBody, request: Request
) -> dict[str, Any]:
    return await _rename(request, workspace_id, project_id, view_id, body)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/delete")
async def delete_project_view(
    workspace_id: str, project_id: str, view_id: str, body: RevisionBody, request: Request
) -> dict[str, Any]:
    return await _delete(request, workspace_id, project_id, view_id, body)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/reset")
async def reset_project_view(
    workspace_id: str, project_id: str, view_id: str, body: RevisionBody, request: Request
) -> dict[str, Any]:
    return await _reset(request, workspace_id, project_id, view_id, body)


@router.put("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions")
async def save_project_view_regions(
    workspace_id: str, project_id: str, view_id: str, body: HomeLayoutBody, request: Request
) -> dict[str, Any]:
    return await _save_regions(request, workspace_id, project_id, view_id, body)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions")
async def add_project_view_region(
    workspace_id: str, project_id: str, view_id: str, body: AddViewRegionBody, request: Request
) -> dict[str, Any]:
    return await _add_region(request, workspace_id, project_id, view_id, body)


@router.post(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/regions/{region_id}/{control}"
)
async def control_project_view_region(
    workspace_id: str,
    project_id: str,
    view_id: str,
    region_id: str,
    control: str,
    body: RegionControlBody,
    request: Request,
) -> dict[str, Any]:
    return await _control(request, workspace_id, project_id, view_id, region_id, control, body)


@router.post("/{workspace_id}/projects/{project_id}/composition/views/{view_id}/adaptive/compose")
async def compose_project_view_adaptive(
    workspace_id: str, project_id: str, view_id: str, body: AdaptiveComposeBody, request: Request
) -> dict[str, Any]:
    return await _compose(request, workspace_id, project_id, view_id, body)


@router.get(
    "/{workspace_id}/projects/{project_id}/composition/views/{view_id}/widget-data/{instance_id}"
)
async def project_view_widget_data(
    workspace_id: str, project_id: str, view_id: str, instance_id: str, request: Request
) -> dict[str, Any]:
    return await _widget_data(request, workspace_id, project_id, view_id, instance_id)
