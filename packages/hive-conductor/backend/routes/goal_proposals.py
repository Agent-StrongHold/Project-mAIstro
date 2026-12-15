"""Goal proposals — list, accept, reject (D3; ``services.goal_proposals``).

Mounted under the declared ``/v1/workspaces`` prefix beside the Goal
inspection routes. There is deliberately no create route: proposals come
only from the Workspace Agent's ``propose_goal`` tool, which stamps the agent
origin on the server, so no client can mint an "agent" proposal.

Accept and reject are POSTs under ``/v1/workspaces`` and therefore carry the
``workspaces.write`` elevation the permission policy declares for them; the
service then applies the administer decision the brief commit boundary uses.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from services import goal_proposals as proposals_svc
from services.request_principal import require_actor_id

from routes.audit import log_audit

router = APIRouter(tags=["goal-proposals"])


class ProposalReject(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reason: str | None = Field(default=None, max_length=2000)


def _http_error(exc: proposals_svc.ProposalError) -> HTTPException:
    if isinstance(exc, proposals_svc.ProposalNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, proposals_svc.ProposalNotAuthorized):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, proposals_svc.ProposalConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/{workspace_id}/goal-proposals")
async def list_goal_proposals(
    workspace_id: str, request: Request, status: str = "pending"
) -> dict[str, Any]:
    user_id = require_actor_id(request)
    try:
        rows = await proposals_svc.list_proposals(
            user_id, workspace_id, status=None if status == "all" else status
        )
    except proposals_svc.ProposalError as exc:
        raise _http_error(exc) from exc
    return {"proposals": rows, "daily_cap": proposals_svc.DAILY_PROPOSAL_CAP}


@router.post("/{workspace_id}/goal-proposals/{proposal_id}/accept")
async def accept_goal_proposal(
    workspace_id: str, proposal_id: str, request: Request
) -> dict[str, Any]:
    user_id = require_actor_id(request)
    try:
        record = await proposals_svc.accept(user_id, workspace_id, proposal_id)
    except proposals_svc.ProposalError as exc:
        raise _http_error(exc) from exc
    log_audit(
        "goal_proposal.accepted",
        user_id,
        target=proposal_id,
        detail={"workspace_id": workspace_id, "next_step": record.get("next_step")},
    )
    return {"proposal": record}


@router.post("/{workspace_id}/goal-proposals/{proposal_id}/reject")
async def reject_goal_proposal(
    workspace_id: str, proposal_id: str, body: ProposalReject, request: Request
) -> dict[str, Any]:
    user_id = require_actor_id(request)
    try:
        record = await proposals_svc.reject(user_id, workspace_id, proposal_id, reason=body.reason)
    except proposals_svc.ProposalError as exc:
        raise _http_error(exc) from exc
    log_audit(
        "goal_proposal.rejected",
        user_id,
        target=proposal_id,
        detail={"workspace_id": workspace_id},
    )
    return {"proposal": record}
