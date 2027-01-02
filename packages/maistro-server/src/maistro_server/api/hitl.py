"""Human-in-the-loop discovery and settlement on the canonical Graph store.

Hive Conductor already exposes this door. The shipped API is maistro-server,
so a paused Graph on the canonical spine had no production caller that could
list the wait or settle it. This module is that door and nothing else: the
durable store stays the lifecycle authority, and a capability-approval pause
resolves the selected ApprovalStore before the Graph answer is queued
(#55, #1192, #2926).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, StrictBool

from maistro.capabilities.approval_store import ApprovalStatus, DurableApproval
from maistro.graph.durable_runs import (
    HitlAuthorization,
    pending_hitl_node_ids,
    pending_hitl_records,
)
from maistro.graph.durable_runs.hitl import HitlDeadlineElapsed
from maistro.graph.durable_runs.protocol import DurableRunStore
from maistro.graph.durable_runs.stores import require_answerable_fence
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_APPROVAL
from maistro.runs.model import RunStatus
from maistro.security.external_content import detect_injection
from maistro.workspaces import WorkspaceAction, WorkspaceAuthorizationDenied, WorkspaceAuthorizer
from maistro.workspaces.store import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import user_id

router = APIRouter(prefix="/hitl", tags=["hitl"])

_RESERVED_ANSWER_KEY = "_pause"
_APPROVAL_CONTROL_KEYS = frozenset({"approved", "expected_approval_request_id"})
_REVIEWER_KEYS = (
    "reviewer_id",
    "reviewer_principal_id",
    "approver_id",
    "approver_principal_id",
)
_PENDING_LIMIT = 100

_store: DurableRunStore | None = None
_workspaces: WorkspaceStore | None = None
_approvals: Any = None


def configure_hitl(
    store: DurableRunStore | None,
    workspaces: WorkspaceStore | None,
    approvals: Any = None,
) -> None:
    """Install the canonical stores the HITL door settles through."""
    global _store, _workspaces, _approvals
    _store = store
    _workspaces = workspaces
    _approvals = approvals


class HumanAnswer(BaseModel):
    """Answer body for one paused node.

    Ordinary pauses accept free-form fields. A capability-approval pause also
    requires a strict boolean ``approved`` and the pause's approval receipt.
    """

    model_config = ConfigDict(extra="allow")

    approved: StrictBool | None = None
    expected_approval_request_id: str | None = None


def _require_store() -> DurableRunStore:
    """Return the configured run store, or refuse while the door is unwired."""
    if _store is None or _workspaces is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="HITL store is not configured",
        )
    return _store


def _require_workspaces() -> WorkspaceStore:
    """Return the configured Workspace store, or refuse while the door is unwired."""
    if _workspaces is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="HITL store is not configured",
        )
    return _workspaces


async def _is_member(principal_id: str, workspace_id: str) -> bool:
    """Return whether the principal may view the Workspace."""
    try:
        await WorkspaceAuthorizer(_require_workspaces()).require(
            principal_id, workspace_id, WorkspaceAction.VIEW
        )
    except WorkspaceAuthorizationDenied:
        return False
    return True


async def _require_member(principal_id: str, workspace_id: str) -> None:
    """Refuse a non-member with the same not-found response a missing run gets."""
    if not await _is_member(principal_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")


async def _require_owner(principal_id: str, workspace_id: str) -> None:
    """Refuse anyone who cannot administer the Workspace."""
    try:
        await WorkspaceAuthorizer(_require_workspaces()).require(
            principal_id, workspace_id, WorkspaceAction.ADMINISTER
        )
    except WorkspaceAuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found") from None


def _authorization(principal_id: str, workspace_id: str) -> HitlAuthorization:
    """Bind the caller and Workspace for the canonical pending-pause scan."""
    return HitlAuthorization(
        effective_principal=principal_id,
        workspace_ids=frozenset({workspace_id}),
        membership_check=_is_member,
    )


async def _visible_record(run_id: str, principal_id: str) -> DurableRunRecord:
    """Load a run the caller may view, or answer not found."""
    record = await _require_store().get(run_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    await _require_member(principal_id, record.run.workspace_id)
    return record


def _pause_entry(record: DurableRunRecord, node_id: str) -> Mapping[str, Any] | None:
    """Return the stored pause entry for one node, if the record has one."""
    pauses = record.graph_state.metadata.get("pauses")
    if not isinstance(pauses, Mapping):
        return None
    entry = pauses.get(node_id)
    return entry if isinstance(entry, Mapping) else None


def _pause_metadata(record: DurableRunRecord, node_id: str) -> Mapping[str, Any] | None:
    """Return the pause metadata for one node, if it is a mapping."""
    entry = _pause_entry(record, node_id)
    if entry is None:
        return None
    metadata = entry.get("metadata")
    return metadata if isinstance(metadata, Mapping) else None


def _intended_reviewer(record: DurableRunRecord, node_id: str) -> str | None:
    """Return the reviewer named on the pause, or None when any member may answer."""
    metadata = _pause_metadata(record, node_id)
    if metadata is None:
        return None
    for key in _REVIEWER_KEYS:
        if key not in metadata:
            continue
        value = metadata[key]
        return value.strip() if isinstance(value, str) and value.strip() else ""
    return None


def _reviewer_allows(record: DurableRunRecord, node_id: str, principal_id: str) -> bool:
    """Return whether this principal is allowed to see or settle the pause."""
    intended = _intended_reviewer(record, node_id)
    return intended is None or intended == principal_id


def _require_reviewer(record: DurableRunRecord, node_id: str, principal_id: str) -> None:
    """Hide a pause from anyone other than its named reviewer."""
    if not _reviewer_allows(record, node_id, principal_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")


def _is_approval_pause(record: DurableRunRecord, node_id: str) -> bool:
    """Return whether the pause is a capability approval with a receipt."""
    metadata = _pause_metadata(record, node_id)
    if metadata is None:
        return False
    request_id = metadata.get("approval_request_id")
    return (
        metadata.get("paused_reason") == PAUSE_AWAITING_HUMAN_APPROVAL
        and isinstance(request_id, str)
        and bool(request_id.strip())
    )


def _pending_item(record: DurableRunRecord, node_id: str) -> dict[str, Any]:
    """Build the public pending-pause row for one node."""
    metadata = _pause_metadata(record, node_id) or {}
    item = {
        "run_id": record.run_id,
        "node_id": node_id,
        "workspace_id": record.run.workspace_id,
        "project_id": record.run.project_id,
        "paused_reason": metadata.get("paused_reason"),
        "question": metadata.get("question"),
    }
    request_id = metadata.get("approval_request_id")
    if isinstance(request_id, str) and request_id.strip():
        item["approval_request_id"] = request_id.strip()
    return item


def _scan_answer(answer: Mapping[str, Any]) -> None:
    """Refuse an answer whose serialized body matches an injection finding."""
    findings = detect_injection(json.dumps(answer, sort_keys=True, default=str))
    if findings:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error": "answer failed security scan", "finding_count": len(findings)},
        )


def _paused_node_run_id(record: DurableRunRecord, node_id: str) -> str:
    """Return the single paused node-run id, or refuse when the pause is not unique."""
    matches = [
        node_run.node_run_id
        for node_run in record.node_runs
        if node_run.node_id == node_id and node_run.status is RunStatus.PAUSED
    ]
    if len(matches) != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="node is not awaiting a human answer"
        )
    return matches[0]


def _require_approval_matches(
    approval: DurableApproval,
    *,
    record: DurableRunRecord,
    node_id: str,
    expected_request_id: str,
) -> None:
    """Refuse an approval whose receipt, run, or node does not match the pause."""
    metadata = _pause_metadata(record, node_id) or {}
    pause_request_id = str(metadata.get("approval_request_id") or "").strip()
    checks: list[tuple[bool, str]] = [
        (
            expected_request_id == pause_request_id,
            "expected_approval_request_id does not match the current pause receipt",
        ),
        (
            approval.request.request_id == pause_request_id,
            "approval request does not match pause receipt",
        ),
        (approval.run_id == record.run.run_id, "approval run_id does not match paused Run"),
        (
            approval.node_run_id == _paused_node_run_id(record, node_id),
            "approval node_run_id does not match pause",
        ),
    ]
    checks.extend(_optional_approval_checks(approval, metadata))
    for ok, detail in checks:
        if not ok:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _optional_approval_checks(
    approval: DurableApproval, metadata: Mapping[str, Any]
) -> list[tuple[bool, str]]:
    """Return the extra approval checks the pause metadata actually names."""
    checks: list[tuple[bool, str]] = []
    pause_effect_key = str(metadata.get("effect_key") or "").strip()
    if pause_effect_key:
        checks.append(
            (approval.effect_key == pause_effect_key, "approval effect_key does not match pause")
        )
    pause_digest = str(metadata.get("request_digest") or "").strip()
    if pause_digest:
        checks.append(
            (
                approval.request_digest == pause_digest,
                "approval request_digest does not match pause",
            )
        )
    pause_binding = metadata.get("binding_id")
    if isinstance(pause_binding, str) and pause_binding.strip():
        checks.append(
            (
                approval.binding_id == pause_binding.strip(),
                "approval binding_id does not match pause",
            )
        )
    return checks


def _approval_decision(
    body: HumanAnswer, record: DurableRunRecord, node_id: str
) -> tuple[bool, str]:
    """Read the strict approval decision and the receipt the answer names."""
    if body.approved is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="capability-approval answers require a strict boolean 'approved'",
        )
    expected = (body.expected_approval_request_id or "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="capability-approval answers require expected_approval_request_id",
        )
    metadata = _pause_metadata(record, node_id) or {}
    pause_request_id = str(metadata.get("approval_request_id") or "").strip()
    if expected != pause_request_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="expected_approval_request_id does not match the current pause receipt",
        )
    return body.approved, expected


async def _load_approval(request_id: str) -> DurableApproval:
    """Load one durable approval, or refuse when the store cannot answer."""
    if _approvals is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="durable ApprovalStore is required for capability-approval answers",
        )
    try:
        loaded = await _approvals.get(request_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ApprovalStore unavailable",
        ) from exc
    if loaded is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="approval request not found"
        )
    if not isinstance(loaded, DurableApproval):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ApprovalStore unavailable",
        )
    return loaded


def _require_answerable(record: DurableRunRecord, node_id: str) -> None:
    """Refuse a pause whose answer fence has already closed."""
    try:
        require_answerable_fence(record, node_id)
    except HitlDeadlineElapsed as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


async def _settle_approval(request_id: str, *, approved: bool, actor: str) -> None:
    """Resolve the approval, and refuse a contrary decision already stored."""
    try:
        resolved = await _approvals.resolve(request_id, approved=approved, actor=actor)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="approval request not found"
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    wanted = ApprovalStatus.APPROVED if approved else ApprovalStatus.DENIED
    if resolved.status is not wanted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="approval already resolved with a contrary decision",
        )


async def _resolve_approval(
    *,
    record: DurableRunRecord,
    node_id: str,
    body: HumanAnswer,
    principal_id: str,
) -> None:
    """Settle a capability-approval pause before the Graph answer is queued."""
    if not _is_approval_pause(record, node_id):
        return
    approved, expected = _approval_decision(body, record, node_id)
    await _require_owner(principal_id, record.run.workspace_id)
    loaded = await _load_approval(expected)
    _require_approval_matches(loaded, record=record, node_id=node_id, expected_request_id=expected)
    _require_answerable(record, node_id)
    await _settle_approval(expected, approved=approved, actor=principal_id)


@router.get("/pending")
async def list_pending_hitl(
    auth: RequireAuth,
    workspace_id: str = Query(..., min_length=1),
) -> dict[str, Any]:
    """List pending human pauses in one Workspace the caller belongs to."""
    principal = user_id(auth)
    await _require_member(principal, workspace_id)
    scan = await pending_hitl_records(
        _require_store(),
        authorization=_authorization(principal, workspace_id),
        workspace_id=workspace_id,
        project_id=None,
        limit=_PENDING_LIMIT,
    )
    items = [
        _pending_item(record, node_id)
        for record in scan.records
        for node_id in pending_hitl_node_ids(record)
        if _reviewer_allows(record, node_id, principal)
    ]
    return {"items": items, "exhausted": scan.exhausted}


@router.get("/{run_id}/{node_id}")
async def get_pending_hitl(run_id: str, node_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Disclose one pending human pause to a Workspace member."""
    principal = user_id(auth)
    record = await _visible_record(run_id, principal)
    _require_reviewer(record, node_id, principal)
    if node_id not in pending_hitl_node_ids(record):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    return _pending_item(record, node_id)


@router.post("/{run_id}/{node_id}/answer")
async def answer_pending_hitl(
    run_id: str,
    node_id: str,
    body: HumanAnswer,
    auth: RequireAuth,
) -> dict[str, Any]:
    """Settle one human pause. Capability approvals resolve before the Graph answer."""
    principal = user_id(auth)
    record = await _visible_record(run_id, principal)
    _require_reviewer(record, node_id, principal)
    answer = body.model_dump()
    if _RESERVED_ANSWER_KEY in answer:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{_RESERVED_ANSWER_KEY!r} is reserved for execution state",
        )
    if record.run.status is not RunStatus.PAUSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"run is {record.run.status.value}, not paused on human input",
        )
    if node_id not in pending_hitl_node_ids(record):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="node is not awaiting a human answer",
        )
    _scan_answer(answer)
    await _resolve_approval(record=record, node_id=node_id, body=body, principal_id=principal)
    for key in _APPROVAL_CONTROL_KEYS:
        answer.pop(key, None)
    answer.pop("approved", None)
    try:
        updated = await _require_store().submit_hitl_answer(
            run_id,
            node_id,
            answer,
            workspace_id=record.run.workspace_id,
            authorization=_authorization(principal, record.run.workspace_id),
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return {
        "run_id": run_id,
        "node_id": node_id,
        "run_status": updated.run.status.value,
        "still_pending": list(pending_hitl_node_ids(updated)),
    }
