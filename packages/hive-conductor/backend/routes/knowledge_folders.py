"""Knowledge folders HTTP surface (decision D2) — a thin adapter over the service.

Mounted under the already-declared ``/v1/workspaces`` prefix (the Home /
Attention / Goals mount) at ``/v1/workspaces/{workspace_id}/knowledge/...``.
Authorization is the Workspace's own and re-checked in the service on every
call: anonymous 401 (middleware), non-member 404 (no existence oracle),
viewer 403 on writes — the same posture as Home (#1048). Saving a source is a
per-member act like a Home dismissal, not a Workspace settings change, so its
writes are carved out of the app-level ``workspaces.write`` gate in
``services/authorization.py`` exactly like Home's.

Every write is audited. ``saved_by`` / ``saved_by_kind`` are stamped by the
service from the authenticated principal; this door always saves as a human.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from services import knowledge_folders as kf
from services.request_principal import require_actor_id

from routes.audit import log_audit

router = APIRouter(tags=["knowledge"])


def _http(exc: kf.KnowledgeError) -> HTTPException:
    if isinstance(exc, kf.KnowledgeNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, kf.KnowledgeForbidden):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, kf.KnowledgeConflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, kf.KnowledgeUnavailable):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


class FolderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=kf.MAX_NAME * 2)
    project_id: str | None = Field(default=None, max_length=kf.MAX_REF)


class FolderRename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=kf.MAX_NAME * 2)


class GoalLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_id: str = Field(min_length=1, max_length=kf.MAX_REF)


@router.get("/{workspace_id}/knowledge/folders")
async def list_folders(
    workspace_id: str, request: Request, project_id: str | None = None
) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        folders = await kf.list_folders(uid, workspace_id, project_id=project_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    return {"folders": [kf.summary(f) for f in folders]}


@router.post("/{workspace_id}/knowledge/folders", status_code=201)
async def create_folder(workspace_id: str, body: FolderCreate, request: Request) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        folder = await kf.create_folder(
            uid, workspace_id, name=body.name, project_id=body.project_id
        )
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.folder.created",
        uid,
        target=folder.id,
        detail={"workspace_id": workspace_id, "project_id": folder.project_id},
    )
    return folder.model_dump(mode="json")


@router.get("/{workspace_id}/knowledge/folders/{folder_id}")
async def get_folder(workspace_id: str, folder_id: str, request: Request) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        folder = await kf.get_folder(uid, workspace_id, folder_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    return folder.model_dump(mode="json")


@router.patch("/{workspace_id}/knowledge/folders/{folder_id}")
async def rename_folder(
    workspace_id: str, folder_id: str, body: FolderRename, request: Request
) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        folder = await kf.rename_folder(uid, workspace_id, folder_id, name=body.name)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.folder.renamed", uid, target=folder_id, detail={"workspace_id": workspace_id}
    )
    return kf.summary(folder)


@router.delete("/{workspace_id}/knowledge/folders/{folder_id}")
async def delete_folder(workspace_id: str, folder_id: str, request: Request) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        await kf.delete_folder(uid, workspace_id, folder_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.folder.deleted", uid, target=folder_id, detail={"workspace_id": workspace_id}
    )
    return {"deleted": folder_id}


@router.post("/{workspace_id}/knowledge/folders/{folder_id}/items", status_code=201)
async def save_item(
    workspace_id: str, folder_id: str, body: kf.ItemInput, request: Request
) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        item = await kf.save_item(uid, workspace_id, folder_id, body, saved_by_kind="human")
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.item.saved",
        uid,
        target=item.id,
        detail={"workspace_id": workspace_id, "folder_id": folder_id, "kind": item.kind},
    )
    return item.model_dump(mode="json")


@router.delete("/{workspace_id}/knowledge/folders/{folder_id}/items/{item_id}")
async def remove_item(
    workspace_id: str, folder_id: str, item_id: str, request: Request
) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        await kf.remove_item(uid, workspace_id, folder_id, item_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.item.removed",
        uid,
        target=item_id,
        detail={"workspace_id": workspace_id, "folder_id": folder_id},
    )
    return {"removed": item_id}


@router.get("/{workspace_id}/knowledge/folders/{folder_id}/goals")
async def folder_goals(workspace_id: str, folder_id: str, request: Request) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        links = await kf.goals_for_folder(uid, workspace_id, folder_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    return {"links": links}


@router.post("/{workspace_id}/knowledge/folders/{folder_id}/goals", status_code=201)
async def link_goal(
    workspace_id: str, folder_id: str, body: GoalLinkBody, request: Request
) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        record = await kf.link_goal(uid, workspace_id, folder_id, body.goal_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.goal.linked",
        uid,
        target=folder_id,
        detail={"workspace_id": workspace_id, "goal_id": body.goal_id},
    )
    return record


@router.delete("/{workspace_id}/knowledge/folders/{folder_id}/goals/{goal_id}")
async def unlink_goal(
    workspace_id: str, folder_id: str, goal_id: str, request: Request
) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        await kf.unlink_goal(uid, workspace_id, folder_id, goal_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.goal.unlinked",
        uid,
        target=folder_id,
        detail={"workspace_id": workspace_id, "goal_id": goal_id},
    )
    return {"unlinked": goal_id}


@router.get("/{workspace_id}/knowledge/goals/{goal_id}/folders")
async def goal_folders(workspace_id: str, goal_id: str, request: Request) -> dict[str, Any]:
    uid = require_actor_id(request)
    try:
        folders = await kf.folders_for_goal(uid, workspace_id, goal_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    return {"folders": folders}


@router.post("/{workspace_id}/knowledge/folders/{folder_id}/start-goal")
async def start_goal(workspace_id: str, folder_id: str, request: Request) -> dict[str, Any]:
    """Open the brief interview seeded by this folder. Writes no Goal."""
    uid = require_actor_id(request)
    try:
        result = await kf.start_goal_from_folder(uid, workspace_id, folder_id)
    except kf.KnowledgeError as exc:
        raise _http(exc) from exc
    log_audit(
        "knowledge.goal.interview_started",
        uid,
        target=folder_id,
        detail={"workspace_id": workspace_id},
    )
    return result
