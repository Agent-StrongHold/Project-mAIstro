"""Workspace model access API (ADR-122926-d90d, #3332).

A grant spends the deployment's gateway credential, so only a deployment
administrator can create one. Members can read grants, and a Workspace owner
or an administrator can revoke them.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from maistro.capabilities.binding_store import BindingNotFound
from maistro.capabilities.model_access import (
    ModelAccessGrant,
    ModelAccessTerms,
    WorkspaceModelAccess,
)
from maistro.credentials.router import CredentialScopeError
from maistro.identity import Principal
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/model-access", tags=["model-access"])
__all__ = ["grant_model_access", "list_model_access", "revoke_model_access", "router"]

_access: WorkspaceModelAccess | None = None


def configure_model_access(access: WorkspaceModelAccess | None) -> None:
    """Bind the process's model access service; ``None`` takes routes offline."""
    global _access
    _access = access


def get_model_access() -> WorkspaceModelAccess:
    """The bound service."""
    if _access is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Model access is not configured")
    return _access


Access = Annotated[WorkspaceModelAccess, Depends(get_model_access)]
Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


def _is_admin(auth: Principal | None) -> bool:
    # ``None`` is the auth-disabled development identity.
    return auth is None or auth.is_admin


async def _require_exists(store: WorkspaceStore, workspace_id: str) -> None:
    if await store.get(workspace_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")


@router.get("")
async def list_model_access(
    workspace_id: str, auth: RequireAuth, store: Workspaces, access: Access
) -> list[ModelAccessGrant]:
    """Live model access grants of a Workspace."""
    if _is_admin(auth):
        await _require_exists(store, workspace_id)
    else:
        await require_workspace_membership(store, workspace_id, user_id(auth))
    return await access.grants(workspace_id)


@router.post("", status_code=status.HTTP_201_CREATED)
async def grant_model_access(
    workspace_id: str,
    body: ModelAccessTerms,
    auth: RequireAuth,
    store: Workspaces,
    access: Access,
) -> ModelAccessGrant:
    """Allow a Workspace, or some of its Projects, to use models."""
    if not _is_admin(auth):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Deployment administrator required")
    await _require_exists(store, workspace_id)
    try:
        return await access.grant(workspace_id, body, granted_by=user_id(auth))
    except CredentialScopeError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "No model gateway credential is configured"
        ) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.delete("/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_model_access(
    workspace_id: str, grant_id: str, auth: RequireAuth, store: Workspaces, access: Access
) -> None:
    """Revoke a grant for every Project it covers."""
    if _is_admin(auth):
        await _require_exists(store, workspace_id)
    else:
        await require_workspace_owner(store, workspace_id, user_id(auth))
    try:
        await access.revoke_grant(workspace_id, grant_id)
    except BindingNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Model access grant not found") from None
