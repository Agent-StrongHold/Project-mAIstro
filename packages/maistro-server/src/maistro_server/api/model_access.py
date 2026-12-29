"""Workspace model access API (ADR-122926-d90d, #3332).

A grant spends either the deployment's gateway credential or a provider key
the Workspace connected itself. Only a deployment administrator grants the
deployment credential. A Workspace owner may connect a provider and grant
access that spends that Workspace's own key. Members can read grants and the
discovered model list. Secrets are accepted on write and never returned.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.capabilities.binding_store import BindingNotFound
from maistro.capabilities.model_access import (
    ModelAccessGrant,
    ModelAccessTerms,
    WorkspaceModelAccess,
)
from maistro.capabilities.provider_connection import (
    ProviderConnectionError,
    ProviderConnectionView,
    WorkspaceProviderConnections,
)
from maistro.capabilities.providers.llm_gateway import ModelDiscovery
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
__all__ = [
    "connect_provider",
    "disconnect_provider",
    "grant_model_access",
    "list_discovered_models",
    "list_model_access",
    "read_provider",
    "revoke_model_access",
    "router",
    "test_provider",
]


class ProviderConnectBody(BaseModel):
    """A provider address and key. The key is write-only."""

    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(min_length=1, max_length=2048)
    api_key: str = Field(min_length=1, max_length=4096)
    organization: str = Field(default="", max_length=256)
    project: str = Field(default="", max_length=256)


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


async def _require_reader(store: WorkspaceStore, workspace_id: str, auth: Principal | None) -> None:
    if _is_admin(auth):
        await _require_exists(store, workspace_id)
    else:
        await require_workspace_membership(store, workspace_id, user_id(auth))


async def _require_connector(
    store: WorkspaceStore, workspace_id: str, auth: Principal | None
) -> None:
    if _is_admin(auth):
        await _require_exists(store, workspace_id)
    else:
        await require_workspace_owner(store, workspace_id, user_id(auth))


def _connections(access: WorkspaceModelAccess) -> WorkspaceProviderConnections:
    if access.connections is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Provider connections are not configured"
        )
    return access.connections


def _connection_error(exc: ProviderConnectionError) -> HTTPException:
    return HTTPException(exc.status_code, str(exc))


@router.get("/provider")
async def read_provider(
    workspace_id: str, auth: RequireAuth, store: Workspaces, access: Access
) -> ProviderConnectionView:
    """Whether this Workspace has connected its own provider. Never returns the key."""
    await _require_reader(store, workspace_id, auth)
    view = _connections(access).public(workspace_id)
    return view or ProviderConnectionView(connected=False)


@router.post("/provider/test")
async def test_provider(
    workspace_id: str,
    body: ProviderConnectBody,
    auth: RequireAuth,
    store: Workspaces,
    access: Access,
) -> ModelDiscovery:
    """Probe a provider without storing the key."""
    await _require_connector(store, workspace_id, auth)
    try:
        result = await _connections(access).probe(
            base_url=body.base_url,
            api_key=body.api_key,
            organization=body.organization,
            project=body.project,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if not result.discovered:
        failure = result.error
        kind = failure.kind if failure is not None else "malformed"
        message = failure.message if failure is not None else "The provider could not be verified."
        raise _connection_error(ProviderConnectionError(kind, message))
    return result


@router.put("/provider")
async def connect_provider(
    workspace_id: str,
    body: ProviderConnectBody,
    auth: RequireAuth,
    store: Workspaces,
    access: Access,
) -> ProviderConnectionView:
    """Verify a provider key, then store it for this Workspace."""
    await _require_connector(store, workspace_id, auth)
    try:
        return await _connections(access).connect(
            workspace_id,
            base_url=body.base_url,
            api_key=body.api_key,
            connected_by=user_id(auth),
            organization=body.organization,
            project=body.project,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except ProviderConnectionError as exc:
        raise _connection_error(exc) from None


@router.delete("/provider", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect_provider(
    workspace_id: str, auth: RequireAuth, store: Workspaces, access: Access
) -> None:
    """Forget this Workspace's provider key."""
    await _require_connector(store, workspace_id, auth)
    if not _connections(access).forget(workspace_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No provider is connected")


@router.get("/models")
async def list_discovered_models(
    workspace_id: str, auth: RequireAuth, store: Workspaces, access: Access
) -> ModelDiscovery:
    """Live models from the connected provider, or from the deployment gateway."""
    await _require_reader(store, workspace_id, auth)
    return await access.discover_models(workspace_id)


@router.post("", status_code=status.HTTP_201_CREATED)
async def grant_model_access(
    workspace_id: str,
    body: ModelAccessTerms,
    auth: RequireAuth,
    store: Workspaces,
    access: Access,
) -> ModelAccessGrant:
    """Allow a Workspace, or some of its Projects, to use models."""
    if _is_admin(auth):
        await _require_exists(store, workspace_id)
    else:
        await require_workspace_owner(store, workspace_id, user_id(auth))
        if not access.workspace_has_provider(workspace_id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Deployment administrator required")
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
