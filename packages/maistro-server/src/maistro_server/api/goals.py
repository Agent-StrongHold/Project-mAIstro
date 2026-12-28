"""Workspace Goal API over the canonical authorized Goal seam.

Every route resolves through ``ScopedGoalStore`` (maistro.goals.authorization),
which makes the Workspace-membership decision itself on every call, so this
module carries no authorization logic of its own: a missing Goal, a foreign
Goal, and a non-member all answer the same 404 (``GoalNotVisible``), and the
route never becomes an existence oracle.

Compare-and-set is the mutation contract: clients send the ``current_revision``
they read, and a stale one gets 409 with the Goal as it now stands, so the UI
rebases instead of overwriting. Terminal Goals are immutable and refuse with
409 as well (``GoalTransitionError`` / ``require_active``).

Mounted under ``/v1/workspaces``; the router declares the rest of the path so
the ``/v1/workspaces`` route-permissions entry stays authoritative.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from maistro.goals.authorization import GoalNotVisible, ScopedGoalStore
from maistro.goals.model import (
    Goal,
    GoalRevision,
    GoalRevisionConflict,
    GoalRevisionDraft,
    GoalTransitionError,
)
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import get_workspace_store, user_id

router = APIRouter(prefix="/{workspace_id}/goals", tags=["goals"])

_goal_store: ScopedGoalStore | None = None


def configure_goal_store(goal_store: ScopedGoalStore | None) -> None:
    """Install the authorized Goal seam from the lifespan.

    Derived from the Container's ``goal_reader`` so the route and every other
    caller in the process agree on one store and one authorizer.
    """
    global _goal_store
    _goal_store = goal_store


def get_goal_store() -> ScopedGoalStore:
    if _goal_store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Goal store is configured",
        )
    return _goal_store


GoalStoreDep = Annotated[ScopedGoalStore, Depends(get_goal_store)]
WorkspaceStoreDep = Annotated[WorkspaceStore, Depends(get_workspace_store)]


# ---------------------------------------------------------------------------
# Request / response bodies
# ---------------------------------------------------------------------------


class RevisionDraftBody(BaseModel):
    """What a proposer appends. ``author`` is required by the domain model; the
    route fills it from the authenticated principal when omitted so a UI
    client never has to trust its own claim about who is acting."""

    model_config = ConfigDict(extra="forbid")

    desired_state: str = Field(min_length=1)
    success_conditions: tuple[str, ...] = ()
    stop_conditions: tuple[str, ...] = ()
    author: str | None = None


class CreateGoalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    parent_goal_id: str | None = None
    draft: RevisionDraftBody


class AppendRevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    draft: RevisionDraftBody


class TransitionGoalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_status: str = Field(min_length=1)
    expected_revision: int = Field(ge=1)


class ReassignAgentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=1)


class GoalResponse(BaseModel):
    """Wire shape of a Goal. Mirrors ``maistro.goals.model.Goal`` so the
    generated client types track the domain model, not a hand-copy."""

    goal_id: str
    workspace_id: str
    project_id: str
    agent_id: str
    parent_goal_id: str | None
    status: str
    current_revision: int
    created_at: str
    updated_at: str


class GoalRevisionResponse(BaseModel):
    revision: int
    desired_state: str
    success_conditions: tuple[str, ...]
    stop_conditions: tuple[str, ...]
    author: str
    created_at: str


class GoalTransitionResponse(BaseModel):
    """One recorded mutation. Fields a kind does not use are ``None`` rather
    than omitted, mirroring ``GoalTransitionRecord`` — one read path for every
    kind (status move, revision, reassign)."""

    goal_id: str
    kind: str
    at: str
    actor: str
    revision: int
    from_status: str | None
    to_status: str | None
    from_agent_id: str | None
    to_agent_id: str | None


def _goal_response(goal: Goal) -> GoalResponse:
    return GoalResponse(
        goal_id=goal.goal_id,
        workspace_id=goal.workspace_id,
        project_id=goal.project_id,
        agent_id=goal.agent_id,
        parent_goal_id=goal.parent_goal_id,
        status=goal.status,
        current_revision=goal.current_revision,
        created_at=goal.created_at.isoformat(),
        updated_at=goal.updated_at.isoformat(),
    )


def _revision_response(rev: GoalRevision) -> GoalRevisionResponse:
    return GoalRevisionResponse(
        revision=rev.revision,
        desired_state=rev.desired_state,
        success_conditions=tuple(rev.success_conditions),
        stop_conditions=tuple(rev.stop_conditions),
        author=rev.author,
        created_at=rev.created_at.isoformat(),
    )


def _draft(body: RevisionDraftBody, principal: str) -> GoalRevisionDraft:
    return GoalRevisionDraft(
        desired_state=body.desired_state,
        success_conditions=tuple(body.success_conditions),
        stop_conditions=tuple(body.stop_conditions),
        author=body.author or principal,
    )


def _not_visible(exc: GoalNotVisible) -> HTTPException:
    # One answer for missing / foreign / non-member: the route is never an
    # existence oracle (same discipline as workspace_denial in workspace_access).
    return _not_visible_exc()


def _not_visible_exc() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found")


def _conflict(current: Goal, exc: Exception) -> JSONResponse:
    # A JSONResponse rather than an HTTPException with a dict detail: the app's
    # global HTTPException handler renders `detail` through str(), which would
    # ship a Python repr instead of JSON. Same shape backlog's 409 uses —
    # the client needs the Goal as it now stands to rebase.
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "detail": "Goal revision conflict",
            "reason": str(exc),
            "current": _goal_response(current).model_dump(),
        },
    )


async def _conflict_for(
    store: ScopedGoalStore, goal_id: str, principal: str, exc: Exception
) -> JSONResponse:
    """The 409 for a failed compare-and-set, carrying the Goal as it stands."""
    try:
        current = await store.get_goal(goal_id, principal_id=principal)
    except GoalNotVisible:
        raise _not_visible_exc() from exc
    return _conflict(current, exc)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("", response_model=GoalResponse, status_code=status.HTTP_201_CREATED)
async def create_goal(
    workspace_id: str,
    body: CreateGoalBody,
    auth: RequireAuth,
    store: GoalStoreDep,
) -> GoalResponse:
    principal = user_id(auth)
    try:
        goal = await store.create_goal(
            principal_id=principal,
            workspace_id=workspace_id,
            project_id=body.project_id,
            agent_id=body.agent_id,
            draft=_draft(body.draft, principal),
            parent_goal_id=body.parent_goal_id,
        )
    except GoalNotVisible as exc:
        raise _not_visible(exc) from exc
    except GoalTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _goal_response(goal)


@router.get("", response_model=list[GoalResponse])
async def list_goals(
    workspace_id: str,
    auth: RequireAuth,
    store: GoalStoreDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[GoalResponse]:
    try:
        goals = await store.list_goals(
            workspace_id, principal_id=user_id(auth), limit=limit, offset=offset
        )
    except GoalNotVisible as exc:
        raise _not_visible(exc) from exc
    return [_goal_response(g) for g in goals]


@router.get("/{goal_id}", response_model=GoalResponse)
async def get_goal(
    workspace_id: str,
    goal_id: str,
    auth: RequireAuth,
    store: GoalStoreDep,
) -> GoalResponse:
    try:
        goal = await store.get_goal(goal_id, principal_id=user_id(auth))
    except GoalNotVisible as exc:
        raise _not_visible(exc) from exc
    if goal.workspace_id != workspace_id:
        # The Goal is visible to this principal but lives in another Workspace:
        # answering it under this path would let one Workspace's URL name
        # another's Goal. Same 404 as a foreign id.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found")
    return _goal_response(goal)


@router.get("/{goal_id}/revisions", response_model=list[GoalRevisionResponse])
async def list_revisions(
    workspace_id: str,
    goal_id: str,
    auth: RequireAuth,
    store: GoalStoreDep,
) -> list[GoalRevisionResponse]:
    await _require_visible_in_workspace(store, goal_id, workspace_id, user_id(auth))
    return [
        _revision_response(r)
        for r in await store.list_goal_revisions(goal_id, principal_id=user_id(auth))
    ]


@router.get("/{goal_id}/transitions", response_model=list[GoalTransitionResponse])
async def list_transitions(
    workspace_id: str,
    goal_id: str,
    auth: RequireAuth,
    store: GoalStoreDep,
) -> list[GoalTransitionResponse]:
    await _require_visible_in_workspace(store, goal_id, workspace_id, user_id(auth))
    return [
        GoalTransitionResponse(
            goal_id=t.goal_id,
            kind=str(t.kind),
            at=t.at.isoformat(),
            actor=t.actor,
            revision=t.revision,
            from_status=t.from_status,
            to_status=t.to_status,
            from_agent_id=t.from_agent_id,
            to_agent_id=t.to_agent_id,
        )
        for t in await store.list_goal_transitions(goal_id, principal_id=user_id(auth))
    ]


@router.post("/{goal_id}/revisions", response_model=GoalResponse)
async def append_revision(
    workspace_id: str,
    goal_id: str,
    body: AppendRevisionBody,
    auth: RequireAuth,
    store: GoalStoreDep,
) -> GoalResponse | JSONResponse:
    principal = user_id(auth)
    await _require_visible_in_workspace(store, goal_id, workspace_id, principal)
    try:
        goal = await store.append_revision(
            goal_id,
            _draft(body.draft, principal),
            principal_id=principal,
            expected_revision=body.expected_revision,
        )
    except GoalNotVisible as exc:
        raise _not_visible(exc) from exc
    except (GoalRevisionConflict, GoalTransitionError) as exc:
        return await _conflict_for(store, goal_id, principal, exc)
    return _goal_response(goal)


@router.post("/{goal_id}/transitions", response_model=GoalResponse)
async def transition_goal(
    workspace_id: str,
    goal_id: str,
    body: TransitionGoalBody,
    auth: RequireAuth,
    store: GoalStoreDep,
) -> GoalResponse | JSONResponse:
    principal = user_id(auth)
    await _require_visible_in_workspace(store, goal_id, workspace_id, principal)
    try:
        goal = await store.transition_goal(
            goal_id,
            body.to_status,
            principal_id=principal,
            expected_revision=body.expected_revision,
            actor=principal,
        )
    except GoalNotVisible as exc:
        raise _not_visible(exc) from exc
    except (GoalRevisionConflict, GoalTransitionError) as exc:
        return await _conflict_for(store, goal_id, principal, exc)
    return _goal_response(goal)


@router.post("/{goal_id}/agent", response_model=GoalResponse)
async def reassign_agent(
    workspace_id: str,
    goal_id: str,
    body: ReassignAgentBody,
    auth: RequireAuth,
    store: GoalStoreDep,
) -> GoalResponse | JSONResponse:
    principal = user_id(auth)
    await _require_visible_in_workspace(store, goal_id, workspace_id, principal)
    try:
        goal = await store.reassign_agent(
            goal_id,
            body.agent_id,
            principal_id=principal,
            expected_revision=body.expected_revision,
            actor=principal,
        )
    except GoalNotVisible as exc:
        raise _not_visible(exc) from exc
    except (GoalRevisionConflict, GoalTransitionError) as exc:
        return await _conflict_for(store, goal_id, principal, exc)
    return _goal_response(goal)


async def _require_visible_in_workspace(
    store: ScopedGoalStore, goal_id: str, workspace_id: str, principal: str
) -> Goal:
    """Resolve the Goal through the authorized seam and pin it to this path's
    Workspace, so the ``{workspace_id}`` segment is a real bound and not a
    decoration. Raises the uniform 404 otherwise."""
    try:
        goal = await store.get_goal(goal_id, principal_id=principal)
    except GoalNotVisible as exc:
        raise _not_visible(exc) from exc
    if goal.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found")
    return goal


__all__ = ["configure_goal_store", "get_goal_store", "router"]
