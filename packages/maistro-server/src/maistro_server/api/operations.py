"""WebSocket RPC adapter for the shared operation contract (#3378)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status

from maistro.config.settings import Settings, get_settings
from maistro.operations import OperationCall, OperationResult, execute_operation
from maistro.projects.scope_store import ProjectScopeStore
from maistro.security._types import RateLimitConfig
from maistro.security.rate_limiter import InMemoryRateLimiter
from maistro.workspaces import WorkspaceStore
from maistro_server.api.principal import Principal
from maistro_server.api.ws import _authorize_ws

router = APIRouter(tags=["operations"])

_workspace_store: WorkspaceStore | None = None
_project_store: ProjectScopeStore | None = None
_principal_override: Callable[[], Principal | None] | None = None
_cursor_lock = asyncio.Lock()
_next_cursor: dict[str, int] = {}
_log: dict[str, list[_LoggedReply]] = {}
_REPLY_LIMIT = 256
_limiter: InMemoryRateLimiter | None = None


@dataclass(frozen=True)
class _LoggedReply:
    cursor: int
    message_id: Any
    call: OperationCall | None
    status: int
    body: dict[str, Any]


def configure_operation_stores(
    workspace_store: WorkspaceStore | None,
    project_store: ProjectScopeStore | None,
) -> None:
    """Install the stores the operation contract reads."""
    global _workspace_store, _project_store, _limiter
    _workspace_store = workspace_store
    _project_store = project_store
    if workspace_store is None or project_store is None:
        _next_cursor.clear()
        _log.clear()
        _limiter = None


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
    cursor: int | None = Query(None),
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
    if cursor is not None:
        await _replay(websocket, principal_id, cursor, workspace_store, project_store)
    while True:
        try:
            message = await websocket.receive_json()
        except WebSocketDisconnect:
            return
        if not await _within_budget(principal_id):
            await _send_logged(
                websocket,
                principal_id,
                _message_id(message),
                None,
                429,
                {"detail": "Too many requests"},
            )
            continue
        call = _call_from_message(message, principal_id)
        if isinstance(call, OperationResult):
            await _send_logged(
                websocket,
                principal_id,
                _message_id(message),
                None,
                call.status,
                call.body,
            )
            continue
        result = await execute_operation(
            call,
            workspace_store=workspace_store,
            project_store=project_store,
        )
        await _send_logged(
            websocket,
            principal_id,
            _message_id(message),
            call,
            result.status,
            result.body,
        )


async def _replay(
    websocket: WebSocket,
    principal_id: str,
    cursor: int,
    workspace_store: WorkspaceStore,
    project_store: ProjectScopeStore,
) -> None:
    for entry in list(_log.get(principal_id, ())):
        if entry.cursor <= cursor:
            continue
        status_code = entry.status
        body = entry.body
        if entry.call is not None:
            fresh = await execute_operation(
                entry.call,
                workspace_store=workspace_store,
                project_store=project_store,
            )
            status_code = fresh.status
            body = fresh.body
        await websocket.send_json(
            {
                "id": entry.message_id,
                "cursor": entry.cursor,
                "status": status_code,
                "body": body,
            }
        )


async def _send_logged(
    websocket: WebSocket,
    principal_id: str,
    message_id: Any,
    call: OperationCall | None,
    status_code: int,
    body: dict[str, Any],
) -> None:
    async with _cursor_lock:
        cursor = _next_cursor.get(principal_id, 0) + 1
        _next_cursor[principal_id] = cursor
        replies = _log.setdefault(principal_id, [])
        replies.append(_LoggedReply(cursor, message_id, call, status_code, body))
        del replies[:-_REPLY_LIMIT]
    await websocket.send_json(
        {"id": message_id, "cursor": cursor, "status": status_code, "body": body}
    )


async def _within_budget(principal_id: str) -> bool:
    global _limiter
    if _limiter is None:
        settings = get_settings()
        _limiter = InMemoryRateLimiter(
            RateLimitConfig(
                requests_per_minute=settings.rate_limit_per_minute,
                burst_limit=settings.rate_limit_burst,
            )
        )
    key = ":".join(("principal", principal_id))
    allowed, _headers = await _limiter.check(key)
    if allowed:
        await _limiter.record(key)
    return allowed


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
