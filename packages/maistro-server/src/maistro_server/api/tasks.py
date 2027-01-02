"""Task API endpoints — CRUD for engineering tasks."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from maistro.config.settings import get_settings
from maistro.runs.chat_refusal import CHAT_TURN_RETRY_AFTER_S
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.security.task_policy import TaskPolicyDenied
from maistro.tasks.http_contract import (
    DELEGATION_HEADER,
    IDEMPOTENCY_KEY_HEADER,
    WORKSPACE_ID_HEADER,
)
from maistro.tasks.idempotency import IdempotencyKeyMismatch, InvalidIdempotencyKey
from maistro.tasks.models import TaskCreate, TaskResponse, TaskResult
from maistro.tasks.queue import TaskQueue, get_task_queue
from maistro.tools.sandbox.workspace import validate_workspace_path
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro.workspaces.model import WorkspaceNotFound
from maistro_server.api.auth import RequireAuth
from maistro_server.api.delegation import resolve_delegated_identity
from maistro_server.api.principal import Principal
from maistro_server.api.schemas import PaginatedTasks, TaskCancelledResponse, TaskCreatedResponse
from maistro_server.api.workspace_access import get_workspace_store, workspace_denial

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _owner_id(auth: Principal | None) -> str:
    """Compatibility view of the non-delegated effective owner."""
    return "dev" if auth is None else auth.user_id


def _validate_task_workspace(workspace: str) -> None:
    try:
        validate_workspace_path(workspace)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Workspace path is not allowed",
        ) from exc


async def _authorize_workspace_membership(
    workspace_id: str, principal_id: str, *, required: bool
) -> None:
    """Refuse admission unless the authenticated principal is a current member."""
    try:
        store = get_workspace_store()
    except HTTPException as exc:
        if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            if required:
                raise workspace_denial(WorkspaceAuthorizationDenied()) from exc
            return
        raise
    try:
        membership = await store.get_membership(workspace_id, user_id=principal_id)
    except WorkspaceNotFound:
        membership = None
    if membership is None:
        raise workspace_denial(WorkspaceAuthorizationDenied())


async def _admit_named_workspace(
    queue: TaskQueue, workspace_id: str | None, principal_id: str
) -> None:
    """Check membership on the Workspace this submission will admit into.

    A named Workspace is checked before the admitter tries to mint a Root for
    an id nothing owns. An unnamed submission still resolves the queue's
    configured Workspace, which is the one a default install admits into.
    """
    effective_workspace = workspace_id
    if workspace_id is None:
        resolve_workspace = getattr(queue, "effective_admission_workspace", None)
        if resolve_workspace is not None:
            effective_workspace = await resolve_workspace(None)
    await _authorize_workspace_membership(
        (effective_workspace or get_settings().workspace_id),
        principal_id,
        required=workspace_id is not None,
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_task(
    request: TaskCreate,
    response: Response,
    auth: RequireAuth,
    queue: Annotated[TaskQueue, Depends(get_task_queue)],
    delegation: Annotated[str | None, Header(alias=DELEGATION_HEADER)] = None,
    workspace_id: Annotated[str | None, Header(alias=WORKSPACE_ID_HEADER)] = None,
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_KEY_HEADER)] = None,
) -> TaskCreatedResponse:
    _validate_task_workspace(request.workspace)
    if workspace_id is not None and not workspace_id.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Workspace id must be a non-empty string",
        )
    uid, service_principal, delegation_id, actor_kind = resolve_delegated_identity(auth, delegation)
    await _admit_named_workspace(queue, workspace_id, uid)
    try:
        # The queue owns key validation and reconciliation (#1176); this layer
        # only translates the refusal shapes into their status codes — 422 for
        # a key the request itself makes ambiguous, 409 for a reused key that
        # admitted a different payload, 429 for a canonical ceiling that is
        # full (#1182).
        task = await queue.submit(
            request,
            user_id=uid,
            workspace_id=workspace_id,
            service_principal_id=service_principal,
            delegation_id=delegation_id,
            actor_kind=actor_kind,
            idempotency_key=idempotency_key,
        )
    except InvalidIdempotencyKey as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (WorkspaceAuthorizationDenied, WorkspaceNotFound) as exc:
        raise workspace_denial(
            exc if isinstance(exc, WorkspaceAuthorizationDenied) else WorkspaceAuthorizationDenied()
        ) from exc
    except TaskPolicyDenied as exc:
        # Admission refused by the task acceptance policy (#2315): the queue
        # raised before any claim, receipt or Run existed, so 403 says who was
        # refused and by what — there is no task id to return.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except IdempotencyKeyMismatch as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except RunConcurrencyExceeded as exc:
        # Backpressure, not an admission outage (#1182): the Run store's
        # governed ceiling is full and the same request admits once a slot
        # frees. Nothing was admitted, so a 202 receipt here would invent an
        # execution identity the canonical store refused — and a 500 would
        # read as an outage. Same answer chat turns get, `Retry-After`
        # included.
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"too many active runs for this {exc.scope}; retry shortly",
            headers={"Retry-After": str(CHAT_TURN_RETRY_AFTER_S)},
        ) from exc
    response.headers["Location"] = f"/tasks/{task.task_id}"
    return TaskCreatedResponse(
        task_id=task.task_id,
        status=task.status.value,
        run_id=task.run_id,
        task=task,
    )


@router.get("/{task_id}")
async def get_task(
    task_id: str,
    auth: RequireAuth,
    queue: Annotated[TaskQueue, Depends(get_task_queue)],
    delegation: Annotated[str | None, Header(alias=DELEGATION_HEADER)] = None,
) -> TaskResponse:
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    # Shared read (#1690): the receipt is answerable from the durable tier this
    # replica shares with its peers, not only from the process memory of
    # whichever replica accepted the POST — with the originating principal
    # scoping the durable lookup exactly as it scopes the live one.
    task = await queue.get_shared(task_id, user_id=owner)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.get("/{task_id}/result")
async def get_task_result(
    task_id: str,
    auth: RequireAuth,
    queue: Annotated[TaskQueue, Depends(get_task_queue)],
    delegation: Annotated[str | None, Header(alias=DELEGATION_HEADER)] = None,
) -> TaskResult:
    """Return only the result portion of a task. 404 if no result yet."""
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    # Shared read (#1690): a completed task's result is durable Run truth, so
    # any replica can serve it — including one the accepting replica's result
    # write never reached.
    task = await queue.get_shared(task_id, user_id=owner)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.result is None:
        raise HTTPException(status_code=404, detail="Task has no result yet")
    return task.result


@router.delete("/{task_id}")
async def cancel_task(
    task_id: str,
    auth: RequireAuth,
    queue: Annotated[TaskQueue, Depends(get_task_queue)],
    delegation: Annotated[str | None, Header(alias=DELEGATION_HEADER)] = None,
) -> TaskCancelledResponse:
    """Cancel a task and report what the cancellation actually proved.

    ``cancelled`` keeps its meaning — the request was accepted and the canonical
    Run is durably fenced. ``disposition``/``stop_confirmed`` are the separate
    physical fact (#1242), in the same vocabulary the Run and Conductor
    cancellation receipts use, so a caller cannot read acceptance as a stop
    nobody observed.
    """
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    # Shared cancel (#1690): None — unknown to this process and to the shared
    # durable tier — is the 404; a task known only through the durable tier is
    # cancelled through the same canonical Run authority the owning replica's
    # own cancel drives, so the request need not land on the accepting replica
    # to reach the work.
    outcome = await queue.cancel_receipt(task_id, user_id=owner)
    if outcome is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if not outcome.cancelled:
        raise HTTPException(status_code=400, detail="Cannot cancel task in current state")
    return TaskCancelledResponse(
        cancelled=True,
        disposition=outcome.disposition.value,
        stop_confirmed=outcome.stop_confirmed,
        diagnosis=outcome.diagnosis,
        run_id=outcome.run_id,
    )


@router.get("")
async def list_tasks(
    auth: RequireAuth,
    queue: Annotated[TaskQueue, Depends(get_task_queue)],
    delegation: Annotated[str | None, Header(alias=DELEGATION_HEADER)] = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None,
) -> PaginatedTasks:
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    items, next_cursor = queue.list_tasks(limit=limit, cursor=cursor, user_id=owner)
    return PaginatedTasks(
        items=items,
        next_cursor=next_cursor,
        count=len(items),
    )
