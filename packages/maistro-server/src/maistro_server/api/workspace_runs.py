"""Workspace Run inspection over the canonical Run store.

A member can list the Workspace Runs, open one Run, and read its NodeRuns.
The response is execution state. It does not start, cancel, or retry work.
A caller outside the Workspace gets the same 404 a missing Workspace gets.
A Run from another Workspace, or a missing id, gets one Run-not-found answer.
"""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from maistro.runs.chat_execution import ATTEMPT_AGENT_KEY, CHAT_EXECUTOR_ID
from maistro.runs.model import Attempt, NodeRun, Run
from maistro.runs.scoped_reads import RunNotVisible, ScopedRunReader
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.schemas import AttemptSummary, NodeRunSummary, RunSummary
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/runs", tags=["runs"])

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


def get_run_reader(request: Request) -> ScopedRunReader:
    """The principal-carrying Run seam the process Container selected."""
    try:
        reader = request.app.state.container.run_reader
    except AttributeError:
        reader = None
    if reader is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    return cast(ScopedRunReader, reader)


Runs = Annotated[ScopedRunReader, Depends(get_run_reader)]


def _run_view(run: Run) -> dict[str, Any]:
    return RunSummary(
        run_id=run.run_id,
        status=run.status.value,
        workspace_id=run.workspace_id,
        project_id=run.project_id,
        graph_id=run.graph.graph_id,
        provenance=dict(run.provenance),
        created_at=run.created_at,
        finished_at=run.finished_at,
        result=run.result,
        error=run.error,
    ).model_dump(mode="json")


def _attempt_view(attempt: Attempt) -> AttemptSummary:
    agent = (
        attempt.result.get(ATTEMPT_AGENT_KEY)
        if attempt.executor_id == CHAT_EXECUTOR_ID and isinstance(attempt.result, dict)
        else None
    )
    return AttemptSummary(
        attempt_id=attempt.attempt_id,
        ordinal=attempt.ordinal,
        status=attempt.status.value,
        executor_id=attempt.executor_id,
        created_at=attempt.created_at,
        started_at=attempt.started_at,
        finished_at=attempt.finished_at,
        agent=agent if isinstance(agent, str) and agent else None,
    )


async def _node_view(
    reader: ScopedRunReader, run_id: str, node_run: NodeRun, principal_id: str
) -> dict[str, Any]:
    try:
        attempts = await reader.list_attempts(
            run_id, node_run.node_run_id, principal_id=principal_id
        )
    except RunNotVisible as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from exc
    return NodeRunSummary(
        node_run_id=node_run.node_run_id,
        node_id=node_run.node_id,
        status=node_run.status.value,
        created_at=node_run.created_at,
        finished_at=node_run.finished_at,
        attempts=[_attempt_view(attempt) for attempt in attempts],
    ).model_dump(mode="json")


async def _visible_in_workspace(
    reader: ScopedRunReader,
    *,
    workspace_id: str,
    run_id: str,
    principal_id: str,
) -> Run:
    try:
        run = await reader.get_run(run_id, principal_id=principal_id)
    except RunNotVisible as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from exc
    if run.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return run


@router.get("", response_model=list[RunSummary])  # noqa: V103
async def list_runs(
    workspace_id: str,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dict[str, Any]]:
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    try:
        runs = await reader.list_recent_runs(
            workspace_id, principal_id=principal, limit=limit, offset=offset
        )
    except RunNotVisible as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        ) from exc
    return [_run_view(run) for run in runs]


@router.get("/{run_id}", response_model=RunSummary)  # noqa: V103
async def get_run(
    workspace_id: str,
    run_id: str,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> dict[str, Any]:
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    run = await _visible_in_workspace(
        reader, workspace_id=workspace_id, run_id=run_id, principal_id=principal
    )
    return _run_view(run)


@router.get("/{run_id}/node-runs", response_model=list[NodeRunSummary])  # noqa: V103
async def list_node_runs(
    workspace_id: str,
    run_id: str,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> list[dict[str, Any]]:
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    await _visible_in_workspace(
        reader, workspace_id=workspace_id, run_id=run_id, principal_id=principal
    )
    try:
        node_runs = await reader.list_node_runs(run_id, principal_id=principal)
    except RunNotVisible as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from exc
    return [await _node_view(reader, run_id, node_run, principal) for node_run in node_runs]
