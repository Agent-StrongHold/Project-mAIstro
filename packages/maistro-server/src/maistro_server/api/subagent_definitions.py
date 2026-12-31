"""Workspace Subagent definitions (#3382).

A definition outlives the Run that uses it. Reads need membership. Writes
need the Workspace owner. A foreign Workspace answers like a missing one.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status

from maistro.graph.subagents import SubagentDefinition, SubagentDefinitionStore
from maistro.workspaces.store import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/subagent-definitions", tags=["subagents"])

_store: SubagentDefinitionStore | None = None


def configure_subagent_definitions(store: SubagentDefinitionStore | None) -> None:
    """Install the definition store served by the Subagent routes."""
    global _store
    _store = store


def get_subagent_definitions() -> SubagentDefinitionStore:
    if _store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Subagent definition store is configured",
        )
    return _store


_Definitions = Annotated[SubagentDefinitionStore, Depends(get_subagent_definitions)]
_Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


@router.get("", response_model=list[SubagentDefinition])
async def list_subagent_definitions(
    workspace_id: str,
    auth: RequireAuth,
    definitions: _Definitions,
    workspaces: _Workspaces,
) -> Any:
    await require_workspace_membership(workspaces, workspace_id, user_id(auth))
    return await definitions.list_workspace(workspace_id)


@router.put("/{definition_id}", response_model=SubagentDefinition)
async def put_subagent_definition(
    workspace_id: str,
    definition_id: str,
    body: SubagentDefinition,
    auth: RequireAuth,
    definitions: _Definitions,
    workspaces: _Workspaces,
) -> Any:
    await require_workspace_owner(workspaces, workspace_id, user_id(auth))
    if body.workspace_id != workspace_id or body.definition_id != definition_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Definition identity does not match the path"
        )
    return await definitions.put(body)


@router.get("/{definition_id}", response_model=SubagentDefinition)
async def get_subagent_definition(
    workspace_id: str,
    definition_id: str,
    auth: RequireAuth,
    definitions: _Definitions,
    workspaces: _Workspaces,
) -> Any:
    await require_workspace_membership(workspaces, workspace_id, user_id(auth))
    found = await definitions.get(workspace_id, definition_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Subagent definition not found")
    return found


@router.delete("/{definition_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_subagent_definition(
    workspace_id: str,
    definition_id: str,
    auth: RequireAuth,
    definitions: _Definitions,
    workspaces: _Workspaces,
) -> None:
    await require_workspace_owner(workspaces, workspace_id, user_id(auth))
    deleted = await definitions.delete(workspace_id, definition_id)
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Subagent definition not found")
