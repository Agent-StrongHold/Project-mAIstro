"""Operator reconciliation of ambiguous Invocations (#3341).

A Workspace owner can list the Project's ambiguous Invocations and submit
evidence that settles one. The response omits the stored request, which can
carry credentials. Actor and source are written by the server.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.capabilities.invocation import (
    Invocation,
    InvocationUsage,
    ReconciliationDisposition,
    StaleInvocationUpdate,
    UnsafeEffectRetry,
)
from maistro.capabilities.operator_reconciliation import (
    InvocationNotVisible,
    OperatorInvocationReconciliation,
)
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
)

router = APIRouter(
    prefix="/{workspace_id}/projects/{project_id}/invocations",
    tags=["invocation-reconciliation"],
)

__all__ = [
    "discover_invocations",
    "inspect_invocation",
    "reconcile_invocation",
    "router",
]


class ResolutionBody(BaseModel):
    """Evidence an owner submits to settle one ambiguous Invocation."""

    model_config = ConfigDict(extra="forbid")

    disposition: ReconciliationDisposition
    reason: str = Field(min_length=1, max_length=2000)
    evidence: Any | None = None
    result: Any | None = None
    usage: InvocationUsage | None = None
    stale_before: datetime | None = None


def _service(request: Request) -> OperatorInvocationReconciliation:
    container = getattr(request.app.state, "container", None)
    effects = None if container is None else getattr(container, "capability_effects", None)
    projects = None if container is None else getattr(container, "project_scope_store", None)
    if effects is None or projects is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Invocation reconciliation is not configured",
        )
    return OperatorInvocationReconciliation(effects, get_workspace_store(), projects)


def _view(item: Invocation) -> dict[str, Any]:
    history = item.reconciliation_history
    return {
        "invocation_id": item.invocation_id,
        "status": item.status.value,
        "effect_key": item.effect_key,
        "run_id": item.run_id,
        "workspace_id": item.workspace_id or item.binding.workspace_id,
        "project_id": item.project_id or item.binding.project_id,
        "revision": item.revision,
        "error": item.error,
        "actor": history[-1].actor if history else None,
    }


async def _owner(workspace_id: str, auth: RequireAuth) -> str:
    actor = user_id(auth)
    store = get_workspace_store()
    await require_workspace_membership(store, workspace_id, actor)
    await require_workspace_owner(store, workspace_id, actor)
    return actor


@router.get("")
async def discover_invocations(
    workspace_id: str,
    project_id: str,
    request: Request,
    auth: RequireAuth,
    stale_before: Annotated[datetime, Query()],
) -> dict[str, Any]:
    actor = await _owner(workspace_id, auth)
    try:
        items = await _service(request).list_ambiguous(
            principal_id=actor,
            workspace_id=workspace_id,
            project_id=project_id,
            stale_before=stale_before,
        )
    except InvocationNotVisible as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invocation not found") from exc
    return {"items": [_view(item) for item in items]}


@router.get("/{invocation_id}")
async def inspect_invocation(
    workspace_id: str,
    project_id: str,
    invocation_id: str,
    request: Request,
    auth: RequireAuth,
) -> dict[str, Any]:
    actor = await _owner(workspace_id, auth)
    try:
        item = await _service(request).get(
            invocation_id,
            principal_id=actor,
            workspace_id=workspace_id,
            project_id=project_id,
        )
    except InvocationNotVisible as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invocation not found") from exc
    return _view(item)


@router.post("/{invocation_id}/reconcile")
async def reconcile_invocation(
    workspace_id: str,
    project_id: str,
    invocation_id: str,
    body: ResolutionBody,
    request: Request,
    auth: RequireAuth,
) -> dict[str, Any]:
    actor = await _owner(workspace_id, auth)
    service = _service(request)
    try:
        await service.get(
            invocation_id,
            principal_id=actor,
            workspace_id=workspace_id,
            project_id=project_id,
        )
        settled = await service.resolve(
            invocation_id,
            principal_id=actor,
            workspace_id=workspace_id,
            project_id=project_id,
            disposition=body.disposition,
            reason=body.reason,
            evidence=body.evidence,
            result=body.result,
            usage=body.usage,
            stale_before=body.stale_before or datetime.now(UTC),
        )
    except InvocationNotVisible as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invocation not found") from exc
    except (StaleInvocationUpdate, UnsafeEffectRetry) as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Invocation changed or is still active; inspect before retrying",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _view(settled)
