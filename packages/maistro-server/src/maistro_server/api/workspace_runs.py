"""Workspace Run inspection over the canonical Run store.

A member can list the Workspace Runs, open one Run, and read its NodeRuns,
durable events, evidence, retention bounds, and time-travel history. A fork
from a recorded sequence admits a queued child Run and starts no work.
Reads do not start, cancel, or retry. A caller outside the Workspace gets
the same 404 a missing Workspace gets. A Run from another Workspace, or a
missing id, gets one Run-not-found answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.graph.durable_runs.stores import fence_decisions_of
from maistro.graph.durable_runs.time_travel import (
    SequenceOutOfRangeError,
    StateHistoryIntegrityError,
    UnknownGraphRunError,
)
from maistro.graph.execution_state import thaw_json_value
from maistro.runs.chat_execution import ATTEMPT_AGENT_KEY, CHAT_EXECUTOR_ID
from maistro.runs.goal_context import goal_context_of
from maistro.runs.lineage import export_run_evidence_bundle
from maistro.runs.model import DURABLE_GRAPH_FORK_PROVENANCE, Attempt, NodeRun, Run
from maistro.runs.retention import DEFAULT_CHAT_RETENTION_SECONDS
from maistro.runs.scoped_reads import RunNotVisible, ScopedRunReader
from maistro.runs.store import MAX_IN_MEMORY_RUNS, InMemoryRunStore, RunNotFound, RunStore
from maistro.runs.store_boundary import RunStoreBoundary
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

_ARTIFACT_REF_PREFIX = "artifact::"
_LIST_LIMIT = 100


class ForkBody(BaseModel):
    """The reason a fork exists. It is durable on the child Run."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1)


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


def _container(request: Request) -> Any:
    try:
        return request.app.state.container
    except AttributeError:
        return None


def _run_store(reader: ScopedRunReader) -> RunStore:
    store = getattr(reader, "run_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    return cast(RunStore, store)


def _graph_store(request: Request) -> Any:
    store = getattr(_container(request), "graph_run_store", None)
    if store is None or not hasattr(store, "state_timeline"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No durable Graph store is configured",
        )
    return store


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


def _epoch_row(epoch: Any) -> dict[str, Any]:
    recorded = epoch.recorded_at.isoformat() if epoch.recorded_at else None
    return {
        "sequence": epoch.sequence,
        "state_hash": epoch.state_hash,
        "graph_snapshot_hash": epoch.graph_snapshot_hash,
        "recorded_at": recorded,
        "commit_sequence": epoch.commit_sequence,
        "checkpoint_sequence": epoch.checkpoint_sequence,
    }


def _fork_fact(provenance: Any) -> dict[str, Any] | None:
    if not isinstance(provenance, Mapping):
        return None
    fact = provenance.get(DURABLE_GRAPH_FORK_PROVENANCE)
    return dict(fact) if isinstance(fact, Mapping) else None


def _fence_rows(record: Any) -> list[dict[str, Any]]:
    if record is None:
        return []
    return [
        {
            "fence_decision_id": decision.fence_decision_id,
            "node_id": decision.node_id,
            "decision": decision.decision.value,
            "redirect_target": decision.redirect_target.value if decision.redirect_target else None,
            "answered_at": decision.decided_at.isoformat(),
            "rubric_id": decision.rubric_id,
            "rubric_revision": decision.rubric_revision,
            "reason": decision.rationale,
            "decided_by": decision.decided_by,
        }
        for decision in fence_decisions_of(record)
    ]


def _artifact_refs(blackboard: Any) -> list[dict[str, Any]]:
    if not isinstance(blackboard, Mapping):
        return []
    refs: list[dict[str, Any]] = []
    for key in sorted(blackboard):
        if not isinstance(key, str) or not key.startswith(_ARTIFACT_REF_PREFIX):
            continue
        record = blackboard[key]
        refs.append(
            {
                "key": key,
                "artifact_id": record.get("artifact_id") if isinstance(record, Mapping) else None,
                "record": thaw_json_value(record),
            }
        )
    return refs


def _goal_binding(run: Run) -> dict[str, Any] | None:
    context = goal_context_of(run.provenance)
    if context is None:
        return None
    return {"goal_id": context.goal_id, "goal_revision": context.goal_revision}


def _score_row(score: Any) -> dict[str, Any]:
    return {
        "eval_id": score.eval_id,
        "node_run_id": score.node_run_id,
        "attempt_id": score.attempt_id,
        "goal_id": score.goal_id,
        "goal_revision": score.goal_revision,
        "rubric_id": score.rubric_id,
        "rubric_revision": score.rubric_revision,
        "dimension_id": score.dimension_id,
        "raw_score": score.raw_score,
        "passed": score.passed,
        "method": score.method.value,
        "evidence_pointers": list(score.evidence_pointers),
        "scored_at": score.scored_at.isoformat(),
    }


def _history_error(exc: Exception) -> HTTPException:
    if isinstance(exc, UnknownGraphRunError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="no durable Graph timeline for run",
        )
    if isinstance(exc, SequenceOutOfRangeError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, StateHistoryIntegrityError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    raise exc


async def _timeline_or_empty(store: Any, run_id: str) -> tuple[Any, ...]:
    try:
        return cast(tuple[Any, ...], await store.state_timeline(run_id))
    except UnknownGraphRunError:
        return ()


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


@router.get("/retention")  # noqa: V103
async def retention(
    workspace_id: str,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> dict[str, Any]:
    """What this deployment keeps, and whether a restart keeps it."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    run_store = _run_store(reader)
    durable = not isinstance(run_store, InMemoryRunStore)
    return {
        "durable": durable,
        "survives_restart": durable,
        "list_limit": _LIST_LIMIT,
        "chat_retention_seconds": DEFAULT_CHAT_RETENTION_SECONDS,
        "undated_runs_kept": True,
        "in_memory_run_limit": None if durable else MAX_IN_MEMORY_RUNS,
    }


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


@router.get("/{run_id}/events")  # noqa: V103
async def list_run_events(
    workspace_id: str,
    run_id: str,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> dict[str, Any]:
    """The Run's durable Graph event sequence. Observation only."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    await _visible_in_workspace(
        reader, workspace_id=workspace_id, run_id=run_id, principal_id=principal
    )
    timeline = await _timeline_or_empty(_graph_store(request), run_id)
    body: dict[str, Any] = {
        "run_id": run_id,
        "events": [_epoch_row(epoch) for epoch in timeline],
        "latest_sequence": timeline[-1].sequence if timeline else 0,
    }
    if not timeline:
        body["cause"] = "no durable Graph continuation recorded for this Run"
    return body


@router.get("/{run_id}/evidence")  # noqa: V103
async def get_run_evidence(
    workspace_id: str,
    run_id: str,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> dict[str, Any]:
    """A lock-free evidence bundle for one visible Run."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    run = await _visible_in_workspace(
        reader, workspace_id=workspace_id, run_id=run_id, principal_id=principal
    )
    try:
        bundle = await export_run_evidence_bundle(_run_store(reader), run.run_id)
    except RunNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from exc
    if bundle.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return bundle.as_dict()


@router.get("/{run_id}/time-travel")  # noqa: V103
async def get_time_travel_timeline(
    workspace_id: str,
    run_id: str,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> dict[str, Any]:
    """The durable Graph timeline keyed by event sequence."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    run = await _visible_in_workspace(
        reader, workspace_id=workspace_id, run_id=run_id, principal_id=principal
    )
    graph_store = _graph_store(request)
    timeline = await _timeline_or_empty(graph_store, run.run_id)
    record = await graph_store.get(run.run_id) if timeline else None
    body: dict[str, Any] = {
        "run_id": run.run_id,
        "sequences": [_epoch_row(epoch) for epoch in timeline],
        "latest_sequence": timeline[-1].sequence if timeline else 0,
        "fence_decisions": _fence_rows(record),
        "fork": _fork_fact(run.provenance),
    }
    if not timeline:
        body["cause"] = "no durable Graph continuation recorded for this Run"
    return body


@router.get("/{run_id}/time-travel/{sequence}")  # noqa: V103
async def get_time_travel_inspection(
    workspace_id: str,
    run_id: str,
    sequence: int,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> dict[str, Any]:
    """Inspect the durable Graph state at one event position. Writes nothing."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    run = await _visible_in_workspace(
        reader, workspace_id=workspace_id, run_id=run_id, principal_id=principal
    )
    graph_store = _graph_store(request)
    try:
        load = await graph_store.load_state(run.run_id, sequence)
    except (UnknownGraphRunError, SequenceOutOfRangeError, StateHistoryIntegrityError) as exc:
        raise _history_error(exc) from exc
    epoch = load.events[-1]
    scores = await _run_store(reader).list_eval_scores(run.run_id)
    as_of = [score for score in scores if score.scored_at <= epoch.recorded_at]
    latest = max(as_of, key=lambda item: (item.scored_at, item.eval_id)) if as_of else None
    record = await graph_store.get(run.run_id)
    return {
        "run_id": run.run_id,
        "sequence": load.sequence,
        "state_hash": load.state_hash,
        "graph_snapshot_hash": load.graph_snapshot_hash,
        "recorded_at": epoch.recorded_at.isoformat() if epoch.recorded_at else None,
        "event_count": len(load.events),
        "goal_context": _goal_binding(run),
        "eval_identity": (
            {
                "goal_id": latest.goal_id,
                "goal_revision": latest.goal_revision,
                "rubric_id": latest.rubric_id,
                "rubric_revision": latest.rubric_revision,
            }
            if latest is not None
            else None
        ),
        "scores": [_score_row(score) for score in as_of],
        "artifact_refs": _artifact_refs(load.graph_state.blackboard_snapshot),
        "fence_decisions": _fence_rows(record),
        "traversal_commit_sequences": [commit.commit_sequence for commit in load.traversal_commits],
        "traversal_checkpoint_sequences": [
            checkpoint.checkpoint_sequence for checkpoint in load.traversal_checkpoints
        ],
        "fork": _fork_fact(run.provenance),
    }


@router.post("/{run_id}/time-travel/{sequence}/fork")  # noqa: V103
async def fork_time_travel(
    workspace_id: str,
    run_id: str,
    sequence: int,
    payload: ForkBody,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
    reader: Runs,
) -> dict[str, Any]:
    """Fork a queued child Run at one sequence. The source Run is not written."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    run = await _visible_in_workspace(
        reader, workspace_id=workspace_id, run_id=run_id, principal_id=principal
    )
    boundary = RunStoreBoundary(_run_store(reader), reader.workspace_store, reader.project_store)
    try:
        await boundary.require_run_mutation(run.run_id, principal_id=principal)
    except RunNotVisible as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from exc
    graph_store = _graph_store(request)
    try:
        child = await graph_store.fork_from_state(
            run.run_id, sequence, payload.reason, actor_principal_id=principal
        )
    except (UnknownGraphRunError, SequenceOutOfRangeError, StateHistoryIntegrityError) as exc:
        raise _history_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    fact = _fork_fact(child.run.provenance) or {}
    return {
        "child_run_id": child.run.run_id,
        "parent_run_id": run.run_id,
        "status": child.run.status.value,
        "source_event_sequence": fact.get("source_event_sequence", sequence),
        "source_state_hash": fact.get("source_state_hash"),
        "reason": payload.reason,
        "fork_provenance": fact,
    }
