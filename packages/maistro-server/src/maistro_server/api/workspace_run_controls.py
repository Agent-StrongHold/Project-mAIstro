"""Workspace cancel, hunk apply, and run feedback (H-29).

A member records a thumb on a visible Run or on one of its nodes. The Run
initiator or a Workspace administrator cancels through the canonical
cancellation seam. A contributor applies human-confirmed hunks to a worktree
the Run itself authorized. Reads stay on the inspection routes. A caller
outside the Workspace gets the same 404 a missing Workspace gets. A Run from
another Workspace, or a missing id, gets one Run-not-found answer.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maistro.builders.hunk_apply import DiffHunk, HunkDecision, apply_selected_hunks
from maistro.memory.types import Outcome
from maistro.runs.scoped_reads import RunNotVisible
from maistro.runs.service import RunExecutionService
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.runs.store import RunIntegrityError, RunStore
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.runtime import PythonExecutionRuntime
from maistro.tasks.admission import TASK_ID_KEY, TASK_QUEUE_SOURCE
from maistro.tasks.models import TaskStatus
from maistro.tasks.queue import get_task_queue
from maistro.workspaces import WorkspaceMembership, WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.schemas import AttemptCancellationSummary, RunCancellationResponse
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/runs", tags=["run-controls"])

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]

_WORKTREE_FIELDS = ("worktree_root", "worktree", "workspace_path")
_HUNK_DECISIONS: dict[str, HunkDecision] = {
    "accept": HunkDecision.ACCEPT,
    "accepted": HunkDecision.ACCEPT,
    "reject": HunkDecision.REJECT,
    "rejected": HunkDecision.REJECT,
    "edit": HunkDecision.EDIT,
    "edited": HunkDecision.EDIT,
}


class FeedbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thumb: Literal["up", "down"]
    comment: str = Field(default="", max_length=2000)
    project_id: str = ""
    dag_id: str = ""
    task_type: str = ""


class HunkSpecBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    text: str = Field(min_length=1)


class ApplyHunksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_header: str = Field(min_length=1)
    hunks: list[HunkSpecBody] = Field(min_length=1)
    decisions: dict[int, Literal["accept", "accepted", "reject", "rejected", "edit", "edited"]] = (
        Field(default_factory=dict)
    )
    confirmed: bool = False
    worktree_root: str | None = None


def _container(request: Request) -> Any:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No runtime container is configured",
        )
    return container


def _run_store(container: Any) -> RunStore:
    store = getattr(container, "run_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    return cast(RunStore, store)


def _outcome_store(container: Any) -> Any:
    store = getattr(container, "outcome_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No outcome store is configured",
        )
    return store


def _boundary(container: Any) -> RunStoreBoundary:
    if getattr(container, "workspace_store", None) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Workspace store is configured",
        )
    if getattr(container, "project_scope_store", None) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Project store is configured",
        )
    return RunStoreBoundary(
        _run_store(container),
        container.workspace_store,
        container.project_scope_store,
    )


async def _visible_run(
    *,
    workspaces: WorkspaceStore,
    workspace_id: str,
    run_id: str,
    caller: str,
    store: RunStore,
) -> Any:
    await require_workspace_membership(workspaces, workspace_id, caller)
    try:
        run = await store.get_run(run_id)
    except (RunIntegrityError, ValidationError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from None
    if run is None or run.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return run


def _cancellation_response(run: Any, cancellation: Any) -> RunCancellationResponse:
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


async def _settle_task_receipt(run: Any) -> None:
    if run.provenance.get(ADMISSION_SOURCE) != TASK_QUEUE_SOURCE:
        return
    task_id = run.provenance.get(TASK_ID_KEY)
    if not isinstance(task_id, str) or not task_id:
        return
    queue = get_task_queue()
    receipt = queue.get(task_id)
    if receipt is None or receipt.run_id != run.run_id:
        return
    await queue.update_status(task_id, TaskStatus.CANCELLED)
    queue.settle_terminal_receipt(task_id, run=run)


def _header_path_unsafe(token: str) -> bool:
    if token == "/dev/null":
        return False
    cleaned = token[2:] if token.startswith(("a/", "b/")) else token
    parts = cleaned.replace("\\", "/").split("/")
    return cleaned.startswith("/") or ".." in parts


def _validate_file_header_safe(file_header: str) -> None:
    for line in file_header.splitlines():
        stripped = line.strip()
        if not stripped.startswith(("--- ", "+++ ", "diff --git ")):
            continue
        if "\x00" in stripped:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="invalid patch header"
            )
        if any(_header_path_unsafe(token) for token in stripped.split()[1:]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="patch header path must stay relative within the worktree",
            )


def _authorized_worktree_roots(run: Any) -> list[Path]:
    provenance = run.provenance if isinstance(run.provenance, dict) else {}
    roots: list[Path] = []
    seen: set[Path] = set()
    for field_name in _WORKTREE_FIELDS:
        raw = provenance.get(field_name)
        if not isinstance(raw, str) or not raw.strip():
            continue
        resolved = Path(os.path.realpath(raw))
        if resolved.is_dir() and resolved not in seen:
            seen.add(resolved)
            roots.append(resolved)
    return roots


def _diff_hunks(body: ApplyHunksBody) -> list[DiffHunk]:
    return [
        DiffHunk(index=item.index, text=item.text if item.text.endswith("\n") else f"{item.text}\n")
        for item in body.hunks
    ]


def _normalize_hunk_decisions(
    body: ApplyHunksBody, diff_hunks: list[DiffHunk]
) -> dict[int, HunkDecision]:
    valid_indices = {item.index for item in diff_hunks}
    normalized: dict[int, HunkDecision] = {}
    for index, raw_decision in body.decisions.items():
        if index not in valid_indices:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"decision references unknown hunk index {index}",
            )
        normalized[index] = _HUNK_DECISIONS[raw_decision]
    return normalized


def _indices_for(normalized: dict[int, HunkDecision], *wanted: HunkDecision) -> set[int]:
    return {index for index, decision in normalized.items() if decision in wanted}


def _apply_hunks_or_raise(
    repo_root: Path, file_header: str, diff_hunks: list[DiffHunk], accepted: set[int]
) -> None:
    try:
        apply_selected_hunks(
            repo_root,
            file_header=file_header,
            hunks=diff_hunks,
            accepted=accepted,
            confirmed=True,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


def _resolve_worktree(run: Any, requested_root: str | None) -> Path:
    roots = _authorized_worktree_roots(run)
    if requested_root is not None:
        if not requested_root.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="worktree_root must be non-empty",
            )
        requested = os.path.realpath(requested_root)
        for root in roots:
            if requested == str(root):
                return root
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="worktree_root is not authorized for this run",
        )
    if not roots:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="no authorized worktree attached to this run",
        )
    return roots[0]


def _project_id(run: Any, body: FeedbackBody) -> str:
    project_id = str(run.project_id or "")
    if not project_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No project scope resolved for this run",
        )
    if body.project_id and body.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Feedback project does not match the run",
        )
    return project_id


async def _node_identity(store: RunStore, run_id: str, node_id: str) -> tuple[str, str]:
    if not node_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="node_id is required")
    node_runs = await store.list_node_runs(run_id)
    node_run = next((item for item in node_runs if item.node_id == node_id), None)
    if node_run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run node not found")
    attempts = await store.list_attempts(node_run.node_run_id)
    attempt_id = attempts[-1].attempt_id if attempts else ""
    return node_run.node_run_id, attempt_id


async def _record_feedback(
    *,
    request: Request,
    workspaces: WorkspaceStore,
    workspace_id: str,
    run_id: str,
    node_id: str,
    body: FeedbackBody,
    caller: str,
    org_id: str,
) -> dict[str, Any]:
    container = _container(request)
    store = _run_store(container)
    outcomes = _outcome_store(container)
    run = await _visible_run(
        workspaces=workspaces,
        workspace_id=workspace_id,
        run_id=run_id,
        caller=caller,
        store=store,
    )
    project_id = _project_id(run, body)
    node_run_id = ""
    attempt_id = ""
    if node_id:
        node_run_id, attempt_id = await _node_identity(store, run.run_id, node_id)
    outcome_id = await outcomes.record(
        Outcome(
            task_type=body.task_type or "dag_run",
            success=True,
            user_id=caller,
            org_id=org_id,
            project_id=project_id,
            dag_run_id=run.run_id,
            dag_id=body.dag_id,
            node_id=node_id,
            run_id=run.run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            thumb=body.thumb,
            thumb_comment=body.comment,
        )
    )
    return {
        "recorded": True,
        "outcome_id": outcome_id,
        "signal": "user_thumb",
        "run_id": run.run_id,
        "node_id": node_id,
    }


@router.post("/{run_id}/cancel")  # noqa: V103
async def cancel_workspace_run(
    workspace_id: str,
    run_id: str,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
) -> RunCancellationResponse:
    """Cancel one Workspace Run through the canonical cancellation seam."""
    caller = user_id(auth)
    container = _container(request)
    store = _run_store(container)
    await _visible_run(
        workspaces=workspaces,
        workspace_id=workspace_id,
        run_id=run_id,
        caller=caller,
        store=store,
    )
    try:
        await _boundary(container).require_run_mutation(run_id, principal_id=caller)
    except RunNotVisible:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from None
    try:
        cancellation = await RunExecutionService(
            store=store,
            runtime=PythonExecutionRuntime(),
        ).cancel_run_receipt(run_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from None
    run = await store.get_run(run_id)
    if run is None:  # pragma: no cover - store contract violation
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    await _settle_task_receipt(run)
    return _cancellation_response(run, cancellation)


@router.post("/{run_id}/hunks/apply")  # noqa: V103
async def apply_workspace_run_hunks(
    workspace_id: str,
    run_id: str,
    body: ApplyHunksBody,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
) -> dict[str, Any]:
    """Apply human-confirmed hunks to a worktree this Run authorized."""
    caller = user_id(auth)
    membership: WorkspaceMembership = await require_workspace_membership(
        workspaces, workspace_id, caller
    )
    if not membership.can_contribute:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="members can inspect Run diffs but cannot apply hunks",
        )
    container = _container(request)
    store = _run_store(container)
    run = await _visible_run(
        workspaces=workspaces,
        workspace_id=workspace_id,
        run_id=run_id,
        caller=caller,
        store=store,
    )
    if not body.confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="human confirmation is required before applying hunks",
        )
    _validate_file_header_safe(body.file_header)
    repo_root = _resolve_worktree(run, body.worktree_root)
    diff_hunks = _diff_hunks(body)
    normalized = _normalize_hunk_decisions(body, diff_hunks)
    accepted = _indices_for(normalized, HunkDecision.ACCEPT, HunkDecision.EDIT)
    if not accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="no accepted hunks selected",
        )
    await asyncio.to_thread(
        _apply_hunks_or_raise, repo_root, body.file_header, diff_hunks, accepted
    )
    return {
        "run_id": run.run_id,
        "applied": True,
        "applied_indices": sorted(accepted),
        "rejected_indices": sorted(_indices_for(normalized, HunkDecision.REJECT)),
        "edited_indices": sorted(_indices_for(normalized, HunkDecision.EDIT)),
        "decisions": {str(index): decision.value for index, decision in sorted(normalized.items())},
    }


@router.post("/{run_id}/feedback")  # noqa: V103
async def submit_workspace_run_feedback(
    workspace_id: str,
    run_id: str,
    body: FeedbackBody,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
) -> dict[str, Any]:
    """Record a thumb on one visible Workspace Run."""
    return await _record_feedback(
        request=request,
        workspaces=workspaces,
        workspace_id=workspace_id,
        run_id=run_id,
        node_id="",
        body=body,
        caller=user_id(auth),
        org_id="" if auth is None else (auth.org_id or ""),
    )


@router.post("/{run_id}/nodes/{node_id}/feedback")  # noqa: V103
async def submit_workspace_node_feedback(
    workspace_id: str,
    run_id: str,
    node_id: str,
    body: FeedbackBody,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
) -> dict[str, Any]:
    """Record a thumb on one node of a visible Workspace Run."""
    return await _record_feedback(
        request=request,
        workspaces=workspaces,
        workspace_id=workspace_id,
        run_id=run_id,
        node_id=node_id,
        body=body,
        caller=user_id(auth),
        org_id="" if auth is None else (auth.org_id or ""),
    )


__all__ = [
    "ApplyHunksBody",
    "FeedbackBody",
    "apply_workspace_run_hunks",
    "cancel_workspace_run",
    "router",
    "submit_workspace_node_feedback",
    "submit_workspace_run_feedback",
]
