"""Workspace Goal reads over the canonical Goal store.

A member can list the Workspace Goals and open one Goal. The response is
desired state and lifecycle. It does not list, settle, or control Runs.
A caller outside the Workspace gets the same 404 a missing Workspace gets.
A Goal from another Workspace, or a missing id, gets one Goal-not-found
answer.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from maistro.goals.authorization import GoalNotVisible, ScopedGoalStore
from maistro.goals.model import Goal, GoalRevision
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/goals", tags=["goals"])

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


class GoalView(BaseModel):
    """One Goal as a read. Run identity and Run controls stay off this view."""

    model_config = ConfigDict(extra="forbid")

    goal_id: str
    workspace_id: str
    project_id: str
    agent_id: str
    parent_goal_id: str | None
    status: str
    current_revision: int
    created_at: datetime
    updated_at: datetime
    desired_state: str
    success_conditions: tuple[str, ...]
    stop_conditions: tuple[str, ...]


def get_goal_reader(request: Request) -> ScopedGoalStore:
    """The principal-carrying Goal seam the process Container selected."""
    try:
        reader: ScopedGoalStore | None = request.app.state.container.goal_reader
    except AttributeError:
        reader = None
    if reader is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Goal store is configured",
        )
    return reader


Goals = Annotated[ScopedGoalStore, Depends(get_goal_reader)]


def _view(goal: Goal, revision: GoalRevision) -> GoalView:
    return GoalView(
        goal_id=goal.goal_id,
        workspace_id=goal.workspace_id,
        project_id=goal.project_id,
        agent_id=goal.agent_id,
        parent_goal_id=goal.parent_goal_id,
        status=goal.status,
        current_revision=goal.current_revision,
        created_at=goal.created_at,
        updated_at=goal.updated_at,
        desired_state=revision.desired_state,
        success_conditions=revision.success_conditions,
        stop_conditions=revision.stop_conditions,
    )


async def _current_revision(reader: ScopedGoalStore, goal: Goal, principal_id: str) -> GoalRevision:
    try:
        revisions = await reader.list_goal_revisions(goal.goal_id, principal_id=principal_id)
    except GoalNotVisible as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found") from exc
    for revision in revisions:
        if revision.revision == goal.current_revision:
            return revision
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found")


async def _visible_in_workspace(
    reader: ScopedGoalStore,
    *,
    workspace_id: str,
    goal_id: str,
    principal_id: str,
) -> Goal:
    try:
        goal = await reader.get_goal(goal_id, principal_id=principal_id)
    except GoalNotVisible as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found") from exc
    if goal.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found")
    return goal


@router.get("", response_model=list[GoalView])  # noqa: V103
async def list_goals(
    workspace_id: str,
    auth: RequireAuth,
    store: Workspaces,
    reader: Goals,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dict[str, Any]]:
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    try:
        goals = await reader.list_goals(
            workspace_id, principal_id=principal, limit=limit, offset=offset
        )
    except GoalNotVisible as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        ) from exc
    views: list[dict[str, Any]] = []
    for goal in goals:
        revision = await _current_revision(reader, goal, principal)
        views.append(_view(goal, revision).model_dump(mode="json"))
    return views


@router.get("/{goal_id}", response_model=GoalView)  # noqa: V103
async def get_goal(
    workspace_id: str,
    goal_id: str,
    auth: RequireAuth,
    store: Workspaces,
    reader: Goals,
) -> dict[str, Any]:
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    goal = await _visible_in_workspace(
        reader, workspace_id=workspace_id, goal_id=goal_id, principal_id=principal
    )
    revision = await _current_revision(reader, goal, principal)
    return _view(goal, revision).model_dump(mode="json")
