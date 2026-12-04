"""Project composition routes (#2556) — one authorized service behind UI and Agent.

A Project tab's widgets are composed through the same durable,
revision-checked, authority-split service whether the caller is the SPA, a
direct API client, or the persistent Workspace Agent's chat tool. There is no
second write path for the Agent and no browser automation anywhere in its
path: `POST …/adaptive` and the chat tool land on the same
`services.project_composition.compose_adaptive`, which refuses pinned space to
both.

Authorization is fail closed and re-resolved from canonical persistence on
every request: a non-member, a missing Project, and a Project belonging to a
different Workspace are the same 404 (no existence oracle), and a viewer
member reads but cannot write — the Workspace's own rule, unchanged for
Projects, so composition widens no permission.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from services import project_composition
from services.home_layouts import (
    HomeRegion,
    LayoutConflictError,
    LayoutError,
    LayoutPersistenceError,
    PinnedRegionWriteError,
)
from services.request_principal import require_actor_id
from services.workspace_authority import visible_view

router = APIRouter(tags=["project-composition"])
logger = logging.getLogger("hive.project_composition")

_PROJECT_NOT_FOUND = "project not found"


class ProjectRegionBody(BaseModel):
    """One Project widget instance on the wire. Mirrors `HomeRegion`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    module: str | None = None
    pinned: bool = False
    resource_type: str = "none"
    resource_id: str | None = None
    position: int = 0
    size: str = "1"
    reason: str | None = None


class ProjectLayoutBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    regions: list[ProjectRegionBody] = Field(default_factory=list)
    expectedRevision: int | None = None


class ProjectAdaptiveComposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    regions: list[ProjectRegionBody] = Field(default_factory=list)
    expectedRevision: int | None = None


class ProjectRegionPinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pinned: bool
    expectedRevision: int | None = None


class ProjectModulePreferenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    module: str
    preference: str
    reason: str | None = None


def _actor(request: Request) -> str:
    return require_actor_id(request)


async def _authorize(
    request: Request,
    workspace_id: str,
    project_id: str,
    *,
    write: bool,
) -> tuple[str, Any]:
    """The actor and the Project row, after the fail-closed check."""
    user_id = _actor(request)
    if await visible_view(user_id, workspace_id) is None:
        # Not a member and not a Workspace look identical: no existence oracle.
        raise HTTPException(status_code=404, detail=_PROJECT_NOT_FOUND)
    try:
        project, can_write = await project_composition.authorize_composition(
            user_id, workspace_id, project_id
        )
    except project_composition.ProjectCompositionDenied:
        # Missing or cross-Workspace Project: same refusal for every member.
        raise HTTPException(status_code=404, detail=_PROJECT_NOT_FOUND) from None
    if write and not can_write:
        raise HTTPException(
            status_code=403, detail="read-only Workspace members cannot change Project composition"
        )
    return user_id, project


def _regions(regions: list[ProjectRegionBody]) -> list[HomeRegion]:
    return [HomeRegion.model_validate(r.model_dump()) for r in regions]


def _refuse(exc: Exception, what: str) -> HTTPException:
    """Map the service's refusals onto honest HTTP, without leaking internals."""
    if isinstance(exc, LayoutConflictError):
        return HTTPException(
            status_code=409,
            detail={
                "error": f"the {what} moved while you were editing",
                "expectedRevision": exc.expected,
                "revision": exc.stored.revision,
                "regions": [r.model_dump(mode="json") for r in exc.stored.layout.regions],
            },
        )
    if isinstance(exc, PinnedRegionWriteError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, LayoutPersistenceError):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, LayoutError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _422(exc: ValidationError) -> HTTPException:
    """The body described an impossible layout: the caller's error, honestly.

    `ProjectRegionBody` mirrors `HomeRegion`'s fields as plain strings so the
    wire model stays permissive; the shape constraints (region id, kind,
    module id, resource type, duplicate ids, bounded layout) live only in
    `HomeRegion`/`HomeLayout`. Conversion therefore raises Pydantic's
    `ValidationError` here, inside the handler — translated to 422 so a
    malformed composition is a client-validation response, never a 500.
    """
    return HTTPException(
        status_code=422,
        detail=exc.errors(include_url=False, include_context=False, include_input=False),
    )


def _layout_dict(record: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "revision": record.revision,
        "updatedAt": record.updated_at.isoformat(),
        "regions": [r.model_dump(mode="json") for r in record.layout.regions],
    }


@router.get("/{workspace_id}/projects/{project_id}/composition")
async def get_project_composition(workspace_id: str, project_id: str, request: Request) -> dict:
    """This Project's durable composition plus the module manifest."""
    await _authorize(request, workspace_id, project_id, write=False)
    record = project_composition.effective(workspace_id, project_id)
    return {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "revision": record.revision,
        "updatedAt": record.updated_at.isoformat(),
        "regions": [r.model_dump(mode="json") for r in record.layout.regions],
        "modules": [dict(module) for module in project_composition.PROJECT_MODULES.values()],
        "preferences": project_composition.module_preferences(workspace_id, project_id),
    }


@router.get("/{workspace_id}/projects/{project_id}/composition/context")
async def get_project_composition_context(
    workspace_id: str, project_id: str, request: Request
) -> dict:
    """The Agent's composition context: authorized Project state and nothing else."""
    user_id, _project = await _authorize(request, workspace_id, project_id, write=False)
    context = await project_composition.composition_context(user_id, workspace_id, project_id)
    payload = context.model_dump(mode="json")
    payload["can_write"] = await _can_write(user_id, workspace_id)
    return payload


async def _can_write(user_id: str, workspace_id: str) -> bool:
    from services.workspace_authority import member_role

    role = await member_role(user_id, workspace_id)
    return role is not None and role != "viewer"


@router.put("/{workspace_id}/projects/{project_id}/composition")
async def put_project_composition(
    workspace_id: str, project_id: str, body: ProjectLayoutBody, request: Request
) -> dict:
    """The user's write: pin anything, move anything, replace the composition."""
    await _authorize(request, workspace_id, project_id, write=True)
    try:
        record = project_composition.save_layout(
            workspace_id,
            project_id,
            _compose_layout(body.regions),
            expected_revision=body.expectedRevision,
        )
    except ValidationError as exc:
        raise _422(exc) from exc
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _refuse(exc, "Project composition") from exc
    return _layout_dict(record)


def _compose_layout(regions: list[ProjectRegionBody]):
    from services.home_layouts import HomeLayout

    return HomeLayout(regions=_regions(regions))


@router.post("/{workspace_id}/projects/{project_id}/composition/adaptive")
async def compose_project_adaptive(
    workspace_id: str, project_id: str, body: ProjectAdaptiveComposeBody, request: Request
) -> dict:
    """The Agent's write path for this Project — unpinned space only.

    The same service function the Workspace Agent's chat tool calls, so a
    composition made in chat and one made over the API land in the same
    durable row under the same authority rule.
    """
    await _authorize(request, workspace_id, project_id, write=True)
    try:
        record = project_composition.compose_adaptive(
            workspace_id,
            project_id,
            _regions(body.regions),
            expected_revision=body.expectedRevision,
        )
    except ValidationError as exc:
        raise _422(exc) from exc
    except (
        LayoutConflictError,
        PinnedRegionWriteError,
        LayoutPersistenceError,
        LayoutError,
    ) as exc:
        raise _refuse(exc, "adaptive composition") from exc
    return _layout_dict(record)


@router.post("/{workspace_id}/projects/{project_id}/composition/regions/{region_id}/pin")
async def pin_project_region(
    workspace_id: str,
    project_id: str,
    region_id: str,
    body: ProjectRegionPinBody,
    request: Request,
) -> dict:
    """Pin or unpin one region. Presentation only: no resource is copied."""
    await _authorize(request, workspace_id, project_id, write=True)
    try:
        record = project_composition.set_region_pinned(
            workspace_id,
            project_id,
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
        raise _refuse(exc, "Project composition") from exc
    return {
        "ok": True,
        "revision": record.revision,
        "region": next(
            (r.model_dump(mode="json") for r in record.layout.regions if r.id == region_id),
            None,
        ),
    }


@router.post("/{workspace_id}/projects/{project_id}/composition/preferences")
async def record_project_module_preference(
    workspace_id: str, project_id: str, body: ProjectModulePreferenceBody, request: Request
) -> dict:
    """Record a module preference — the shared door for UI and Agent."""
    user_id = await _authorize(request, workspace_id, project_id, write=True)
    try:
        record = project_composition.record_module_preference(
            workspace_id,
            project_id,
            body.module,
            body.preference,
            actor=user_id,
            reason=body.reason,
        )
    except project_composition.ModulePreferenceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "ok": True,
        "module": record["module_id"],
        "preference": record["preference"],
        "count": record["count"],
    }
