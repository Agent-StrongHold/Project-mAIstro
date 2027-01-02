"""One contract for a product operation: validation, authorization, idempotency, version."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from maistro.projects.scope import ProjectNotFound, ProjectScopeDenied
from maistro.projects.scope_store import ProjectScopeStore
from maistro.workspaces import WorkspaceAction, WorkspaceAuthorizationDenied, WorkspaceAuthorizer
from maistro.workspaces.store import WorkspaceStore

_PROJECTS_GET = ("projects.get", "1")
_PROJECTS_CHILDREN = ("projects.children", "1")
_PROJECTS_ROOT = ("projects.root", "1")
_PROJECTS_MEMBERSHIPS = ("projects.memberships", "1")
_WORKSPACES_GET = ("workspaces.get", "1")
_WORKSPACES_LIST = ("workspaces.list", "1")
_WORKSPACES_MEMBERS = ("workspaces.members", "1")
_OPERATIONS = {
    _PROJECTS_GET,
    _PROJECTS_CHILDREN,
    _PROJECTS_ROOT,
    _PROJECTS_MEMBERSHIPS,
    _WORKSPACES_GET,
    _WORKSPACES_LIST,
    _WORKSPACES_MEMBERS,
}
IDEMPOTENCY_LIMIT = 1024
_idempotency: dict[tuple[str, str, str], tuple[str, OperationResult]] = {}


def _remember(key: tuple[str, str, str], fingerprint: str, result: OperationResult) -> None:
    _idempotency[key] = (fingerprint, result)
    while len(_idempotency) > IDEMPOTENCY_LIMIT:
        _idempotency.pop(next(iter(_idempotency)))


@dataclass(frozen=True)
class OperationCall:
    """One invocation of a named operation."""

    name: str
    version: str
    principal_id: str | None
    payload: Mapping[str, Any]
    idempotency_key: str | None = None


@dataclass(frozen=True)
class OperationResult:
    """The status and body every transport returns for one operation call."""

    status: int
    body: dict[str, Any]


def reset_idempotency() -> None:
    """Drop recorded operation results. Tests use this between cases."""
    _idempotency.clear()


def _fingerprint(call: OperationCall) -> str:
    return json.dumps(
        {"name": call.name, "version": call.version, "payload": dict(call.payload)},
        sort_keys=True,
        separators=(",", ":"),
    )


def _text(payload: Mapping[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        return None
    return value


async def _projects_get(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None,
) -> OperationResult:
    if project_store is None:
        return OperationResult(503, {"detail": "No Project scope store is configured"})
    workspace_id = _text(call.payload, "workspace_id")
    project_id = _text(call.payload, "project_id")
    if workspace_id is None or project_id is None:
        return OperationResult(422, {"detail": "workspace_id and project_id are required"})
    principal_id = call.principal_id
    if principal_id is None or not principal_id.strip():
        return OperationResult(401, {"detail": "Not authenticated"})
    try:
        await WorkspaceAuthorizer(workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.VIEW
        )
    except WorkspaceAuthorizationDenied:
        return OperationResult(404, {"detail": "Workspace not found"})
    try:
        project = await project_store.get(project_id, principal_id=principal_id)
    except ProjectScopeDenied:
        return OperationResult(404, {"detail": "Project not found"})
    if project is None or project.workspace_id != workspace_id:
        return OperationResult(404, {"detail": "Project not found"})
    return OperationResult(200, project.model_dump(mode="json"))


async def _projects_children(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None,
) -> OperationResult:
    if project_store is None:
        return OperationResult(503, {"detail": "No Project scope store is configured"})
    parent = await _projects_get(call, workspace_store=workspace_store, project_store=project_store)
    if parent.status != 200:
        return parent
    try:
        children = await project_store.list_children(
            parent.body["project_id"], principal_id=call.principal_id
        )
    except ProjectScopeDenied:
        return OperationResult(404, {"detail": "Project not found"})
    return OperationResult(200, {"children": [child.model_dump(mode="json") for child in children]})


async def _require_workspace_view(
    call: OperationCall, workspace_store: WorkspaceStore
) -> tuple[str, str] | OperationResult:
    workspace_id = _text(call.payload, "workspace_id")
    if workspace_id is None:
        return OperationResult(422, {"detail": "workspace_id is required"})
    principal_id = call.principal_id
    if principal_id is None or not principal_id.strip():
        return OperationResult(401, {"detail": "Not authenticated"})
    try:
        await WorkspaceAuthorizer(workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.VIEW
        )
    except WorkspaceAuthorizationDenied:
        return OperationResult(404, {"detail": "Workspace not found"})
    return workspace_id, principal_id


async def _projects_root(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None,
) -> OperationResult:
    admitted = await _require_workspace_view(call, workspace_store)
    if isinstance(admitted, OperationResult):
        return admitted
    workspace_id, principal_id = admitted
    if project_store is None:
        return OperationResult(503, {"detail": "No Project scope store is configured"})
    try:
        project = await project_store.root_for_workspace(workspace_id, principal_id=principal_id)
    except (ProjectNotFound, ProjectScopeDenied):
        return OperationResult(404, {"detail": "Project not found"})
    return OperationResult(200, project.model_dump(mode="json"))


async def _require_workspace_owner(
    call: OperationCall, workspace_store: WorkspaceStore
) -> tuple[str, str, str] | OperationResult:
    workspace_id = _text(call.payload, "workspace_id")
    project_id = _text(call.payload, "project_id")
    if workspace_id is None or project_id is None:
        return OperationResult(422, {"detail": "workspace_id and project_id are required"})
    principal_id = call.principal_id
    if principal_id is None or not principal_id.strip():
        return OperationResult(401, {"detail": "Not authenticated"})
    try:
        await WorkspaceAuthorizer(workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.ADMINISTER
        )
    except WorkspaceAuthorizationDenied as exc:
        if exc.membership is not None:
            return OperationResult(403, {"detail": "Workspace owner permission required"})
        return OperationResult(404, {"detail": "Workspace not found"})
    return workspace_id, project_id, principal_id


async def _visible_project(
    project_store: ProjectScopeStore,
    *,
    workspace_id: str,
    project_id: str,
    principal_id: str,
) -> OperationResult | None:
    try:
        project = await project_store.get(project_id, principal_id=principal_id)
    except ProjectScopeDenied:
        return OperationResult(404, {"detail": "Project not found"})
    if project is None or project.workspace_id != workspace_id:
        return OperationResult(404, {"detail": "Project not found"})
    return None


async def _projects_memberships(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None,
) -> OperationResult:
    admitted = await _require_workspace_owner(call, workspace_store)
    if isinstance(admitted, OperationResult):
        return admitted
    workspace_id, project_id, principal_id = admitted
    if project_store is None:
        return OperationResult(503, {"detail": "No Project scope store is configured"})
    hidden = await _visible_project(
        project_store,
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=principal_id,
    )
    if hidden is not None:
        return hidden
    try:
        memberships = await project_store.memberships_for(
            project_id, acting_principal_id=principal_id
        )
    except ProjectScopeDenied:
        return OperationResult(404, {"detail": "Project not found"})
    return OperationResult(
        200, {"memberships": [item.model_dump(mode="json") for item in memberships]}
    )


async def _workspaces_get(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None,
) -> OperationResult:
    del project_store
    admitted = await _require_workspace_view(call, workspace_store)
    if isinstance(admitted, OperationResult):
        return admitted
    workspace_id, principal_id = admitted
    try:
        workspace = await workspace_store.get(workspace_id, principal_id=principal_id)
    except WorkspaceAuthorizationDenied:
        return OperationResult(404, {"detail": "Workspace not found"})
    if workspace is None:
        return OperationResult(404, {"detail": "Workspace not found"})
    return OperationResult(200, workspace.model_dump(mode="json"))


async def _workspaces_list(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None,
) -> OperationResult:
    del project_store
    principal_id = call.principal_id
    if principal_id is None or not principal_id.strip():
        return OperationResult(401, {"detail": "Not authenticated"})
    workspaces = await workspace_store.list_for_user(principal_id)
    return OperationResult(
        200, {"workspaces": [item.model_dump(mode="json") for item in workspaces]}
    )


async def _workspaces_members(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None,
) -> OperationResult:
    del project_store
    admitted = await _require_workspace_view(call, workspace_store)
    if isinstance(admitted, OperationResult):
        return admitted
    workspace_id, principal_id = admitted
    try:
        members = await workspace_store.list_memberships(workspace_id, principal_id=principal_id)
    except WorkspaceAuthorizationDenied:
        return OperationResult(404, {"detail": "Workspace not found"})
    return OperationResult(200, {"members": [item.model_dump(mode="json") for item in members]})


_HANDLERS = {
    "projects.get": _projects_get,
    "projects.children": _projects_children,
    "projects.root": _projects_root,
    "projects.memberships": _projects_memberships,
    "workspaces.get": _workspaces_get,
    "workspaces.list": _workspaces_list,
    "workspaces.members": _workspaces_members,
}


async def execute_operation(
    call: OperationCall,
    *,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore | None = None,
) -> OperationResult:
    """Run one operation. Transports translate the result; they do not re-decide it."""
    if (call.name, call.version) not in _OPERATIONS:
        return OperationResult(422, {"detail": "Unknown operation version"})
    fingerprint = _fingerprint(call)
    recorded: tuple[str, str, str] | None = None
    if call.idempotency_key:
        principal = call.principal_id or ""
        recorded = (principal, call.name, call.idempotency_key)
        prior = _idempotency.get(recorded)
        if prior is not None and prior[0] != fingerprint:
            return OperationResult(
                409, {"detail": "Idempotency key reused with a different request"}
            )
    handler = _HANDLERS[call.name]
    result = await handler(call, workspace_store=workspace_store, project_store=project_store)
    if recorded is not None:
        prior = _idempotency.get(recorded)
        if prior is not None and prior[0] == fingerprint and result.status == 200:
            return prior[1]
        _remember(recorded, fingerprint, result)
    return result
