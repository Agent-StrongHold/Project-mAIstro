"""Reading the canonical Run a task was admitted as (#41).

`POST /tasks` returns a `run_id` and calls it the identity to follow. Without
somewhere to follow it to, that is an advertised handle with nothing behind it —
worse than not returning one, because a client can build on it.

Lifecycle mutation stays on the execution spine. Cancel and an explicit retry
of an interrupted Run are the two seams a caller may request; neither edits
Run rows directly. A `PATCH /runs/{id}` would be a second way to move
canonical state and put us back where #41 started.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, status

from maistro.runs.chat_execution import ATTEMPT_AGENT_KEY, CHAT_EXECUTOR_ID
from maistro.runs.model import Attempt
from maistro.runs.scoped_reads import RunNotVisible
from maistro.runs.service import RunExecutionService
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.runs.store import RunStore
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.runtime import PythonExecutionRuntime
from maistro.tasks.admission import TASK_ID_KEY, TASK_QUEUE_SOURCE
from maistro.tasks.http_contract import DELEGATION_HEADER
from maistro.tasks.models import TaskStatus
from maistro.tasks.queue import get_task_queue
from maistro_server.api.auth import RequireAuth
from maistro_server.api.delegation import resolve_delegated_identity
from maistro_server.api.schemas import (
    AttemptCancellationSummary,
    AttemptSummary,
    NodeRunSummary,
    RunCancellationResponse,
    RunSummary,
)

router = APIRouter(prefix="/runs", tags=["runs"])

_run_store: RunStore | None = None
_run_boundary: RunStoreBoundary | None = None
_retry_container: Any = None


def configure_run_store(store: RunStore | None) -> None:
    """Install the store the routes read, from the app lifespan."""
    global _run_store
    _run_store = store


def configure_run_retry(container: Any) -> None:
    """Install the Container that retries an interrupted Run on request."""
    global _retry_container
    _retry_container = container


def configure_run_boundary(boundary: RunStoreBoundary | None) -> None:
    """Install the Workspace-membership boundary the routes authorize through.

    Owner decision 2026-09-23 (#1152): canonical Run visibility is Workspace
    membership. The routes answer through the one seam that carries that
    authorization intrinsically; the raw store stays configured only for the
    lifecycle seams (cancellation) that hold the run id already.
    """
    global _run_boundary
    _run_boundary = boundary


def get_run_store() -> RunStore:
    if _run_store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    return _run_store


def get_run_boundary() -> RunStoreBoundary:
    if _run_boundary is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run authorization boundary is configured",
        )
    return _run_boundary


async def _require_visible_run(run_id: str, owner: str) -> Any:
    """Fetch a Run the caller may see under Workspace membership, or 404.

    404 rather than 403 on a scope mismatch, deliberately: a 403 confirms the
    run_id exists, which is exactly what an enumeration attempt is asking. The
    boundary refuses a missing id and a foreign id with the same answer, so
    this route leaks nothing about existence either way (owner decision
    2026-09-23, #1152: visibility is Workspace membership -- any member
    authorized for the Run's Project may read it, whoever initiated it).
    """
    try:
        return await get_run_boundary().require_run(run_id, principal_id=owner)
    except RunNotVisible:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from None


@router.get("/{run_id}")
async def get_run(
    run_id: str,
    auth: RequireAuth,
    store: Annotated[RunStore, Depends(get_run_store)],
    delegation: str | None = Header(default=None, alias=DELEGATION_HEADER),
) -> RunSummary:
    """The canonical execution state behind a submitted task."""
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    run = await _require_visible_run(run_id, owner)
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
    )


@router.post("/{run_id}/retry")
async def retry_run(
    run_id: str,
    auth: RequireAuth,
    store: Annotated[RunStore, Depends(get_run_store)],
    delegation: str | None = Header(default=None, alias=DELEGATION_HEADER),
) -> RunSummary:
    """Retry an interrupted Run as a new Attempt on the same Run.

    The caller is asking to repeat work recovery parked. The Container decides
    whether that repeat is still allowed; an unclear outside effect refuses it.
    """
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    try:
        await get_run_boundary().require_run_mutation(run_id, principal_id=owner)
    except RunNotVisible:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from None
    if _retry_container is None or await store.get_run(run_id) is None:
        if _retry_container is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Run retry is not configured",
            )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    try:
        run = await _retry_container.retry_interrupted_run(run_id)
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from None
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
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
    )


@router.post("/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    auth: RequireAuth,
    store: Annotated[RunStore, Depends(get_run_store)],
    delegation: str | None = Header(default=None, alias=DELEGATION_HEADER),
) -> RunCancellationResponse:
    """Request cancellation through the canonical physical execution seam.

    The response carries the durable fence *and* the physical evidence
    separately (#1242): ``status``/``fenced`` say the canonical Run is
    CANCELLED, which is the authority that refuses a late provider success,
    while ``stop_confirmed`` says whether every physical try was demonstrably
    stopped. When another replica owns the Attempt, this one writes the fence
    and reports ``stop_pending`` — it cannot and does not claim a remote stop
    it never observed.
    """
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    # View-level membership admits reads, never lifecycle mutation: only the
    # initiating principal or a Workspace administrator may cancel (#1152
    # review). The refusal is the seam's one 404, so nothing about existence
    # or authority is disclosed to a peer member.
    try:
        await get_run_boundary().require_run_mutation(run_id, principal_id=owner)
    except RunNotVisible:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from None
    cancellation = await RunExecutionService(
        store=store,
        runtime=PythonExecutionRuntime(),
    ).cancel_run_receipt(run_id)
    run = await store.get_run(run_id)
    if run is None:  # pragma: no cover - store contract violation
        raise ValueError(f"Run {run_id!r} disappeared during cancellation")
    if run.provenance.get(ADMISSION_SOURCE) == TASK_QUEUE_SOURCE:
        task_id = run.provenance.get(TASK_ID_KEY)
        if isinstance(task_id, str) and task_id:
            # If cancellation won, the Run is already CANCELLED: the admitter
            # accepts that redundant transition and update_status terminalizes
            # the live receipt through its ordinary path (metrics, persistence).
            # If completion won first, refusal reconciliation projects that
            # canonical winner instead. The
            # wall-clock stamps that path writes are then overwritten with the
            # canonical Run's own truth — the receipt is a projection, so it
            # carries the Run's finish time and outcome, not the clock.
            queue = get_task_queue()
            receipt = queue.get(task_id)
            # Provenance alone is not reciprocal identity. An inconsistent
            # task_id must never transition a different canonical Run through
            # its local receipt, even when the source marker is task_queue.
            if receipt is not None and receipt.run_id == run.run_id:
                await queue.update_status(task_id, TaskStatus.CANCELLED)
                queue.settle_terminal_receipt(task_id, run=run)
    return RunCancellationResponse(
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
        disposition=cancellation.disposition.value,
        fenced=cancellation.fenced,
        stop_confirmed=cancellation.stop_confirmed,
        cause=cancellation.cause.value,
        diagnosis=cancellation.diagnosis,
        attempts=[
            AttemptCancellationSummary(
                attempt_id=row.attempt_id,
                node_run_id=row.node_run_id,
                status=row.status.value,
                disposition=row.disposition.value,
                owner=row.owner,
                runtime_id=row.runtime_id,
                diagnosis=row.diagnosis,
            )
            for row in cancellation.attempts
        ],
    )


@router.get("/{run_id}/node-runs")
async def list_node_runs(
    run_id: str,
    auth: RequireAuth,
    store: Annotated[RunStore, Depends(get_run_store)],
    delegation: str | None = Header(default=None, alias=DELEGATION_HEADER),
) -> list[NodeRunSummary]:
    """Per-node execution state under a Run.

    Empty until the Run's work actually executes, and populated once it does
    (#143): a task's execution now goes through the canonical Attempt seam, so
    the node it was admitted over has a real NodeRun and at least one Attempt.
    Still empty for a Run whose work has not been picked up, which is the true
    answer rather than an advertised gap.
    """
    owner, _, _, _ = resolve_delegated_identity(auth, delegation)
    await _require_visible_run(run_id, owner)
    return [
        NodeRunSummary(
            node_run_id=node_run.node_run_id,
            node_id=node_run.node_id,
            status=node_run.status.value,
            created_at=node_run.created_at,
            finished_at=node_run.finished_at,
            attempts=[
                _attempt_summary(attempt)
                for attempt in await store.list_attempts(node_run.node_run_id)
            ],
        )
        for node_run in await store.list_node_runs(run_id)
    ]


def _attempt_summary(attempt: Attempt) -> AttemptSummary:
    # Only a chat Attempt's result is dispatch evidence; elsewhere it is a node's
    # own output, whose "agent" key would say nothing about who ran it.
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
