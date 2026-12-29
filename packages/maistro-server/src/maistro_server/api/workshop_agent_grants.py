"""Workspace Workshop Agent delegation grants over HTTP (#2882).

The routes write the **same durable records** the core contract defines:
delegating the Workspace's own Workshop Agent principal and revoking that
delegation. The server resolves the caller's own persistent agent in that
Workspace (#3372), so a caller cannot claim anyone else's agent. Nothing here admits a Run and nothing here impersonates an agent —
granting is a Workspace ADMINISTER action by the **authenticated** principal,
admission under a grant is the canonical Run admission seam
(``maistro.runs.store_boundary.RunStoreBoundary.create_run``), which re-decides
against the durable grant, and no HTTP caller can supply a principal to act as.

Authorization stays with its existing owners: the store re-decides Workspace
ADMINISTER on every grant and revoke (the route's own check is the same seam
twice, matching campaigns), a refused task-service principal raises the store's
own validation, and refusals are no-disclosure — a revoked grant, an unknown
Workspace and a non-member all answer so no caller can distinguish them. The
audit envelopes (grant, revoke) are appended by the store to the canonical
EventStore the process publishes through.

This is groundwork for #2882: a delegated admission still requires the signed
capability-chain verification before any unattended execution, which no route
here asserts.
"""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from maistro.workspaces import WorkspaceStore
from maistro.workspaces.agent_delegation import (
    AgentAuthorityRefused,
    WorkshopAgentAlreadyDelegated,
    WorkshopAgentGrant,
    WorkshopAgentGrantStore,
)
from maistro.workspaces.agent_delegation.custody import CustodyError
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
    workspace_denial,
)

# FastAPI registers handlers from their decorators, which static import
# scanning cannot see; naming them here keeps them out of dead-code debt.
__all__ = [
    "grant_workshop_agent",
    "list_workshop_agent_grants",
    "revoke_workshop_agent",
    "router",
]

router = APIRouter(prefix="/{workspace_id}/workshop-agent-grants", tags=["workshop-agent-grants"])


def get_workshop_agent_grant_store(request: Request) -> WorkshopAgentGrantStore:
    """Return the exact grant store selected by the process Container."""
    container = getattr(request.app.state, "container", None)
    store = None
    if container is not None and hasattr(container, "workshop_agent_grant_store"):
        store = container.workshop_agent_grant_store
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Workshop Agent grant store is configured",
        )
    return cast(WorkshopAgentGrantStore, store)


class GrantAgentBody(BaseModel):
    """Empty on purpose: the server resolves the caller's agent in the Workspace."""

    model_config = ConfigDict(extra="forbid")


@router.post("", response_model=WorkshopAgentGrant, status_code=status.HTTP_201_CREATED)
async def grant_workshop_agent(
    workspace_id: str,
    request: Request,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    store: Annotated[WorkshopAgentGrantStore, Depends(get_workshop_agent_grant_store)],
    body: GrantAgentBody | None = None,
) -> WorkshopAgentGrant:
    actor = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, actor)
    custody = getattr(getattr(request.app.state, "container", None), "delegation_custody", None)
    if custody is not None and await custody.opted_out(actor, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="access is turned off for this Workspace",
        )
    try:
        agent = await store.agents.ensure_persistent(actor, workspace_id)
        grant = await store.grant(
            workspace_id=workspace_id,
            agent_principal_id=agent.agent_id,
            principal_id=actor,
            # Route-stamped provenance only: the caller cannot author its own
            # provenance, and the envelope payload already carries who,
            # what and when.
            provenance={"granted_via": "maistro-server/api/workshop_agent_grants"},
        )
        if custody is not None:
            try:
                await custody.issue_chain(grant)
            except CustodyError as exc:
                if "turned off" in str(exc):
                    await store.revoke(
                        workspace_id=workspace_id,
                        agent_principal_id=agent.agent_id,
                        principal_id=actor,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=str(exc),
                    ) from exc
                raise
        return grant
    except WorkspaceAuthorizationDenied as exc:
        # The store re-decided ADMINISTER and refused (e.g. a demotion landed
        # between the route's check and the store's own): render it the same
        # way the pre-check would, never as a 500.
        raise workspace_denial(exc) from exc
    except WorkshopAgentAlreadyDelegated as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc) or "agent already holds an active grant",
        ) from exc
    except ValueError as exc:
        # The grant model's own validation, e.g. a principal delegating to
        # itself.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get("", response_model=list[WorkshopAgentGrant])
async def list_workshop_agent_grants(
    workspace_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    store: Annotated[WorkshopAgentGrantStore, Depends(get_workshop_agent_grant_store)],
    include_revoked: Annotated[bool, Query()] = False,
) -> list[WorkshopAgentGrant]:
    actor = user_id(auth)
    await require_workspace_membership(workspace_store, workspace_id, actor)
    try:
        return await store.list(
            workspace_id,
            principal_id=actor,
            include_revoked=include_revoked,
        )
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc


@router.delete("/{agent_principal_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_workshop_agent(
    workspace_id: str,
    agent_principal_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    store: Annotated[WorkshopAgentGrantStore, Depends(get_workshop_agent_grant_store)],
) -> None:
    actor = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, actor)
    try:
        await store.revoke(
            workspace_id=workspace_id,
            agent_principal_id=agent_principal_id,
            principal_id=actor,
        )
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    except AgentAuthorityRefused as exc:
        # No-disclosure: a revoked grant, a never-granted agent and an
        # unknown Workspace are one uniform 404, so the refusal cannot be an
        # existence oracle (#2882).
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active Workshop Agent grant",
        ) from exc
