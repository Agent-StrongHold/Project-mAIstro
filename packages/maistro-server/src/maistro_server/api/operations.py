"""WebSocket RPC adapter for the shared operation contract (#3378)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status

from maistro.config.settings import Settings, get_settings
from maistro.operations import OperationCall, OperationResult, execute_operation
from maistro.projects.scope_store import ProjectScopeStore
from maistro.workspaces import WorkspaceStore
from maistro_server.api.principal import Principal
from maistro_server.api.ws import _authorize_ws

router = APIRouter(tags=["operations"])

_workspace_store: WorkspaceStore | None = None
_project_store: ProjectScopeStore | None = None
_principal_override: Callable[[], Principal | None] | None = None


def configure_operation_stores(
    workspace_store: WorkspaceStore | None,
    project_store: ProjectScopeStore | None,
) -> None:
    """Install the stores the operation contract reads."""
    global _workspace_store, _project_store
    _workspace_store = workspace_store
    _project_store = project_store


def _stores() -> tuple[WorkspaceStore, ProjectScopeStore] | None:
    if _workspace_store is None or _project_store is None:
        return None
    return _workspace_store, _project_store


async def _principal_id(websocket: WebSocket, token: str | None, settings: Settings) -> str | None:
    if _principal_override is not None:
        principal = _principal_override()
        return None if principal is None else principal.user_id
    return await _authorize_ws(websocket, token, settings)


@router.websocket("/operations")
async def serve_operations(
    websocket: WebSocket,
    settings: Annotated[Settings, Depends(get_settings)],
    token: str | None = Query(None),
) -> None:
    """Serve operation calls on one WebSocket until the client leaves."""
    principal_id = await _principal_id(websocket, token, settings)
    if principal_id is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    stores = _stores()
    if stores is None:
        await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
        return
    await websocket.accept()
    workspace_store, project_store = stores
    while True:
        try:
            message = await websocket.receive_json()
        except WebSocketDisconnect:
            return
        call = _call_from_message(message, principal_id)
        if isinstance(call, OperationResult):
            await websocket.send_json(
                {"id": _message_id(message), "status": call.status, "body": call.body}
            )
            continue
        result = await execute_operation(
            call,
            workspace_store=workspace_store,
            project_store=project_store,
        )
        await websocket.send_json(
            {"id": _message_id(message), "status": result.status, "body": result.body}
        )


def _message_id(message: Any) -> Any:
    if isinstance(message, dict):
        return message.get("id")
    return None


def _call_from_message(message: Any, principal_id: str) -> OperationCall | OperationResult:
    if not isinstance(message, dict):
        return OperationResult(422, {"detail": "Operation call must be an object"})
    payload = message.get("payload")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return OperationResult(422, {"detail": "payload must be an object"})
    return OperationCall(
        name=str(message.get("name", "")),
        version=str(message.get("version", "")),
        principal_id=principal_id,
        payload=payload,
        idempotency_key=_optional_text(message.get("idempotency_key")),
    )


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    return None
