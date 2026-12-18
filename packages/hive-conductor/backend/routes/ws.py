"""WebSocket routes for real-time task/mission/DAG streaming."""

from __future__ import annotations

import contextlib
import logging

import stores
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from middleware.auth import (
    origin_allowed,
    principal_has_permission,
    resolve_principal,
    resolve_principal_async,
)
from services.dag_execution_scope import (
    DagExecutionScope,
    DagWorkspaceSelectionError,
    authorize_hive_dag_scope,
)

router = APIRouter(tags=["websocket"])

logger = logging.getLogger("hive.routes.ws")

# Starlette's BaseHTTPMiddleware — which AuthMiddleware subclasses — only sees
# scope["type"] == "http". WebSocket handshakes bypass it entirely, so every
# route here has to authenticate for itself; there is no middleware behind us.
# 1008 is the RFC 6455 "policy violation" close code.
_POLICY_VIOLATION = 1008


async def _resolve_user(websocket: WebSocket, *, refresh_activity: bool = False) -> dict | None:
    """Resolve the socket's caller the way the HTTP middleware does.

    On the PostgreSQL tier session lookups are awaited (the synchronous
    resolver refuses to run on the event loop and would answer "no session" for
    a live one); elsewhere the synchronous resolver is used as it always was.
    """
    cookies = websocket.cookies
    authorization = websocket.headers.get("authorization")
    if getattr(stores.persistence_backend(), "bypass_local_cache", False):
        return await resolve_principal_async(
            cookies, authorization, refresh_activity=refresh_activity
        )
    return resolve_principal(cookies, authorization, refresh_activity=refresh_activity)


async def _authenticate(websocket: WebSocket, permission: str | None = None) -> dict | None:
    """Resolve the caller before `accept()`, or close the handshake.

    Closing *before* accepting makes Starlette answer the handshake with an
    HTTP 403 rather than completing the upgrade and then hanging up, so an
    unauthenticated client never gets a socket at all.
    """
    # CORS never applies to a WebSocket handshake — the browser sends it with
    # cookies attached and no preflight — so the Origin check that CORSMiddleware
    # performs for HTTP has to be repeated here or any page the user visits can
    # open an authenticated socket against this server (cross-site WebSocket
    # hijacking). Non-browser callers send no Origin and are unaffected.
    if not origin_allowed(websocket.headers.get("origin"), websocket.headers.get("host")):
        await websocket.close(code=_POLICY_VIOLATION, reason="Origin not allowed")
        return None
    # Resolve identity before touching activity. A denied handshake is not
    # eligible activity: otherwise an unauthorized polling client can slide
    # the session's idle window indefinitely.
    user = await _resolve_user(websocket)
    if user is None:
        await websocket.close(code=_POLICY_VIOLATION, reason="Authentication required")
        return None
    if permission is not None and not principal_has_permission(user, permission):
        await websocket.close(code=_POLICY_VIOLATION, reason=f"Permission '{permission}' required")
        return None
    return user


async def _refresh_authenticated_activity(
    websocket: WebSocket, permission: str | None = None
) -> dict | None:
    """Touch activity only after the complete handshake authorization path passes."""
    # Resolve and authorize WITHOUT touching first: a denied handshake is not
    # eligible activity — including one denied by a `dags.write` elevation
    # withdrawn between the admission check above and this re-check. Touching
    # on the denial path would let rejected (even mid-handshake-revoked)
    # callers slide the idle window, diverging from the HTTP middleware's
    # resolve -> authorize -> touch ordering.
    user = await _resolve_user(websocket)
    if user is None:
        await websocket.close(code=_POLICY_VIOLATION, reason="Authentication required")
        return None
    if permission is not None and not principal_has_permission(user, permission):
        await websocket.close(code=_POLICY_VIOLATION, reason=f"Permission '{permission}' required")
        return None
    # Authorization passed: the serialized touch re-validates the record under
    # the session lock, so expiry or revocation winning between the check and
    # this touch fails closed rather than accepting stale authorization.
    user = await _resolve_user(websocket, refresh_activity=True)
    if user is None:
        await websocket.close(code=_POLICY_VIOLATION, reason="Authentication required")
        return None
    return user


@router.websocket("/tasks/{task_id}")
async def stream_task(websocket: WebSocket, task_id: str) -> None:
    user = await _authenticate(websocket)
    if user is None:
        return
    user = await _refresh_authenticated_activity(websocket)
    if user is None:
        return
    await websocket.accept()
    try:
        from services.engine import get_engine

        engine = get_engine()
        async for event in engine.iter_task_events(task_id, user_id=str(user["id"])):
            await websocket.send_json(event)
            if event["status"] in ("completed", "failed"):
                break
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        try:
            await websocket.close()
        except Exception as _exc:
            logger.warning(
                "error_swallowed file=%s line=%d: %s",
                "packages/hive-conductor/backend/routes/ws.py",
                30,
                _exc,
            )


@router.websocket("/dags/{dag_id}/run")
async def stream_dag_run(websocket: WebSocket, dag_id: str) -> None:
    """Run a DAG and stream canonical Run/NodeRun progress over WebSocket.

    Gated on `dags.write`, matching `POST /v1/dags` in the HTTP middleware's
    `_PROTECTED_OPS`: this endpoint *executes* the graph, and its nodes include
    harness and synth-DAG kinds. Leaving it ungated made the socket a bypass of
    the elevation the equivalent HTTP route requires.

    The request's explicit ``workspace_id`` is selection only. It is resolved
    through the canonical Workspace/Project authority before ``accept()``;
    omission and unauthorized selections therefore never reach execution.
    """
    user = await _authenticate(websocket, permission="dags.write")
    if user is None:
        return

    workspace_id = (websocket.query_params.get("workspace_id") or "").strip()
    project_id = (websocket.query_params.get("project_id") or "").strip() or None
    try:
        scope = await authorize_hive_dag_scope(
            workspace_id=workspace_id,
            user_id=str(user["id"]),
            project_id=project_id,
        )
    except DagWorkspaceSelectionError:
        await websocket.close(code=_POLICY_VIOLATION, reason="Workspace not found")
        return

    user = await _refresh_authenticated_activity(websocket, permission="dags.write")
    if user is None:
        return
    await _stream_dag_run(websocket, dag_id, user, scope=scope)


async def _stream_dag_run(
    websocket: WebSocket, dag_id: str, user: dict, *, scope: DagExecutionScope
) -> None:
    await websocket.accept()
    try:
        dag = await stores.run_blocking_store_call(lambda: stores.dags.get(dag_id))
    except Exception as exc:
        # The lookup is real database work on the PostgreSQL tier; a store that
        # is slow or down answers the way the rest of this handler does rather
        # than dropping an accepted socket with no frame.
        from services.graph_runner import public_failure

        logger.warning("dag_lookup_failed dag_id=%s", dag_id, exc_info=exc)
        with contextlib.suppress(Exception):
            await websocket.send_json({"status": "failed", "error": public_failure(exc)})
            await websocket.close()
        return
    if dag is None:
        await websocket.send_json({"error": "dag not found"})
        await websocket.close()
        return

    try:
        await _stream_canonical_run(websocket, dag_id=dag_id, dag=dag, scope=scope)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        from services.graph_runner import public_failure

        logger.warning("dag_stream_failed dag_id=%s", dag_id, exc_info=exc)
        with contextlib.suppress(Exception):
            await websocket.send_json({"status": "failed", "error": public_failure(exc)})
    finally:
        try:
            await websocket.close()
        except Exception as exc:
            logger.debug("ws_close_failed (already closed): %s", exc)


async def _stream_canonical_run(
    websocket: WebSocket, *, dag_id: str, dag: dict, scope: DagExecutionScope
) -> None:
    """Stream one canonical Run live and record the projection POST /v1/dags/{id}/run records.

    The projection is recorded incrementally (#1183): every node transition is
    appended to the run store (with its sequence number) before its frame is
    sent, so a client that disappears mid-Run leaves durable progress behind,
    and the SSE stream over the same run id delivers the same events live.
    """
    from services.dag_run_live import LiveRunProjection
    from services.graph_runner import execute_dag_streaming

    from routes.audit import log_audit

    log_audit("dag_run", scope.user_id, target=dag_id)

    recorder = LiveRunProjection(dag_id=dag_id, scope=scope)
    async for event in execute_dag_streaming(
        dag,
        scope=scope,
        execution_mode="interactive",
        on_event=recorder.record_event,
        on_result=recorder.record_result,
    ):
        await websocket.send_json(event)
        if event.get("status") in ("completed", "failed"):
            break
