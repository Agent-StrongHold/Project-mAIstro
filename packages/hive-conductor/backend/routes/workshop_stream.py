"""Workshop Stream, Event Bus Auto-Actions & Library Governance Routes.

Mounted under the already-declared ``/v1/workspaces`` prefix (matching Home,
Attention, and Goals), requiring strict canonical Workspace membership:

- Non-members and missing Workspaces both receive 404 (no existence oracle).
- Viewer-role members receive 403 on write operations (`PUT`/`POST`).
- Read paths perform ZERO outbound network or GitHub API calls.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from services.request_principal import require_actor_id
from services.workshop_events import (
    WorkshopAutoAction,
    WorkshopEventTrigger,
    default_workshop_event_bus,
    get_workspace_library_status,
)
from services.workshop_stream import stream_workspace_events
from services.workspace_authority import is_member, member_role

from routes.audit import log_audit

router = APIRouter(tags=["workshop-stream"])


class PutAutoActionsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_actions: list[WorkshopAutoAction] = Field(default_factory=list)


class EmitWorkshopEventBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trigger: WorkshopEventTrigger
    item_id: str | None = None
    source_column: str | None = None
    target_column: str | None = None
    run_id: str | None = None
    issue_number: int | None = None
    declared_dependencies: list[int] = Field(default_factory=list)
    closed_issue_numbers: list[int] = Field(default_factory=list)
    declared_surfaces: list[str] = Field(default_factory=list)
    open_prs: list[dict[str, Any]] = Field(default_factory=list)
    autonomy_mode: str = "human-review-required"
    effect_class: str | None = None
    approval_record: dict[str, Any] | None = None
    grant_digest: str | None = None
    branch: str | None = None


async def _require_workspace_writer(user_id: str, workspace_id: str) -> str:
    # SECURITY-REVIEW: Fail-closed canonical Workspace authorization. Missing
    # workspace and non-membership both return 404; viewers receive 403 on write.
    role = await member_role(user_id, workspace_id)
    if role is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    if role == "viewer":
        raise HTTPException(
            status_code=403,
            detail="viewers can inspect Workspace workshop settings but not modify them",
        )
    return str(role)


@router.get("/{workspace_id}/stream")
async def subscribe_workspace_runs(
    workspace_id: str,
    request: Request,
    once: Annotated[
        bool,
        Query(description="Emit initial snapshot + events and close"),
    ] = False,
    poll_interval_ms: Annotated[
        int,
        Query(
            ge=100,
            le=15000,
            description="Poll interval in milliseconds for live stream updates",
        ),
    ] = 1000,
) -> StreamingResponse:
    """Unified CodeSaber-class SSE stream of canonical Workshop run/gate events."""
    # SECURITY-REVIEW: Fail-closed canonical Workspace membership check before
    # opening any SSE generator; non-members and absent workspaces both receive
    # 404 to prevent workspace existence enumeration.
    user_id = require_actor_id(request)
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")

    return StreamingResponse(
        stream_workspace_events(
            user_id=user_id,
            workspace_id=workspace_id,
            is_disconnected=request.is_disconnected,
            once=once,
            poll_interval_s=poll_interval_ms / 1000.0,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{workspace_id}/workshop/auto-actions")
async def get_workshop_auto_actions(
    workspace_id: str,
    request: Request,
) -> dict[str, Any]:
    """List opt-in Workshop automatic action rules and recent bounded receipts."""
    # SECURITY-REVIEW: Fail-closed Workspace membership check (404 outside membership).
    user_id = require_actor_id(request)
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    rules = default_workshop_event_bus.list_auto_actions(workspace_id)
    receipts = default_workshop_event_bus.list_receipts(workspace_id, limit=50)
    return {
        "workspace_id": workspace_id,
        "auto_actions": [rule.model_dump(mode="json") for rule in rules],
        "recent_receipts": [receipt.model_dump(mode="json") for receipt in receipts],
    }


@router.put("/{workspace_id}/workshop/auto-actions")
async def put_workshop_auto_actions(
    workspace_id: str,
    body: PutAutoActionsBody,
    request: Request,
) -> dict[str, Any]:
    """Configure opt-in board automatic actions for one Workspace."""
    user_id = require_actor_id(request)
    await _require_workspace_writer(user_id, workspace_id)
    try:
        saved = default_workshop_event_bus.set_auto_actions(workspace_id, body.auto_actions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log_audit(
        "workshop.auto_actions.updated",
        user_id,
        target=workspace_id,
        detail={"rule_ids": [r.rule_id for r in saved]},
    )
    return {
        "workspace_id": workspace_id,
        "auto_actions": [rule.model_dump(mode="json") for rule in saved],
    }


@router.post("/{workspace_id}/workshop/events")
async def post_workshop_event(
    workspace_id: str,
    body: EmitWorkshopEventBody,
    request: Request,
) -> dict[str, Any]:
    """Emit a Workshop Event Bus trigger (checking Sentinel gates & admission holds first)."""
    user_id = require_actor_id(request)
    await _require_workspace_writer(user_id, workspace_id)
    receipt = await default_workshop_event_bus.emit(
        workspace_id,
        trigger=body.trigger,
        actor=user_id,
        item_id=body.item_id,
        source_column=body.source_column,
        target_column=body.target_column,
        run_id=body.run_id,
        issue_number=body.issue_number,
        declared_dependencies=body.declared_dependencies,
        closed_issue_numbers=body.closed_issue_numbers,
        declared_surfaces=body.declared_surfaces,
        open_prs=body.open_prs,
        autonomy_mode=body.autonomy_mode,
        effect_class=body.effect_class,
        approval_record=body.approval_record,
        grant_digest=body.grant_digest,
        branch=body.branch,
    )
    return {
        "action_taken": receipt.action_taken,
        "holds": receipt.holds,
        "run_id": receipt.run_id,
        "wake_agent": receipt.wake_agent,
        "gate_event": receipt.gate_event,
        "salvage_artifact": receipt.salvage_artifact,
        "receipt": receipt.model_dump(mode="json"),
    }


@router.get("/{workspace_id}/workshop/library-status")
async def get_workshop_library_status(
    workspace_id: str,
    request: Request,
) -> dict[str, Any]:
    """Read-only ModelPack trust tiers, PackRefinery shadow agreement, and activation proof."""
    # SECURITY-REVIEW: Fail-closed Workspace membership check; zero outbound network calls.
    user_id = require_actor_id(request)
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    return get_workspace_library_status(workspace_id)
