"""User key rotation and Workspace access opt-out (#3373).

Responses carry public keys only. Private key material never leaves custody.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict

from maistro.workspaces.agent_delegation.custody import CustodyError, DelegationCustody
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import user_id, workspace_denial

__all__ = ["get_agent_access", "list_agent_keys", "rotate_agent_key", "router", "set_agent_access"]

router = APIRouter(tags=["agent-custody"])


def get_delegation_custody(request: Request) -> DelegationCustody:
    container = getattr(request.app.state, "container", None)
    custody = None if container is None else getattr(container, "delegation_custody", None)
    if custody is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Delegation key custody is not configured",
        )
    return custody  # type: ignore[no-any-return]


_Custody = Annotated[DelegationCustody, Depends(get_delegation_custody)]


class AccessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access: Literal["on", "off"]


@router.get("/agent-keys")
async def list_agent_keys(auth: RequireAuth, custody: _Custody) -> list[dict[str, Any]]:
    keys = await custody.public_keys(user_id(auth))
    return [
        {
            "public_key": key.public_key,
            "status": key.status,
            "retire_after": key.retire_after,
        }
        for key in keys
    ]


@router.post("/agent-keys/rotate")
async def rotate_agent_key(auth: RequireAuth, custody: _Custody) -> dict[str, Any]:
    rotated = await custody.rotate_user_key(user_id(auth))
    return {"public_key": rotated.public_key, "status": rotated.status}


@router.get("/workspaces/{workspace_id}/agent-access")
async def get_agent_access(
    workspace_id: str, auth: RequireAuth, custody: _Custody
) -> dict[str, str]:
    actor = user_id(auth)
    try:
        await custody.require_owner(actor, workspace_id)
        await custody.reconcile_user(actor)
        opted = await custody.opted_out(actor, workspace_id)
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    return {"access": "off" if opted else "on"}


@router.put("/workspaces/{workspace_id}/agent-access")
async def set_agent_access(
    workspace_id: str, body: AccessBody, auth: RequireAuth, custody: _Custody
) -> dict[str, str]:
    try:
        await custody.set_access(user_id(auth), workspace_id, enabled=body.access == "on")
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    except CustodyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {"access": body.access}
