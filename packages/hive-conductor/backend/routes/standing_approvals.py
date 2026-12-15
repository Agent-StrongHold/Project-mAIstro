"""Standing-approval routes (D5 earned trust; see ``services.standing_approvals``).

- ``GET  /v1/standing-approvals?workspace_id=`` — the caller's own grants.
- ``GET  /v1/standing-approvals/offers?workspace_id=`` — offers the caller has
  earned, projected from canonical ApprovalStore history on every read.
- ``POST /v1/standing-approvals/grants`` — opt in to one current offer. Gated by
  ``dags.write`` in ``services.permission_policy`` (the authority that answers
  the approvals being delegated) and re-checked here.
- ``POST /v1/standing-approvals/offers/decline`` — "Not now" for 30 days.
- ``POST /v1/standing-approvals/{grant_id}/revoke`` — withdraw your own grant.
  Reducing authority is never elevation-gated.

Every route is the caller's own data inside a Workspace they belong to; a
non-member gets 404, and another principal's grant is indistinguishable from a
missing one.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from services.request_principal import require_principal
from services.standing_approvals import (
    DECLINE_QUIET,
    OFFER_STREAK_MIN,
    StandingApprovalError,
    StandingApprovalNotFound,
    decline_offer,
    enforcement_enabled,
    grant_standing_approval,
    list_grants,
    list_offers,
    live_capability_effects,
    revoke_standing_approval,
)
from services.workspace_authority import is_member

router = APIRouter(tags=["standing-approvals"])

#: Opting in delegates the caller's approval answers, so it takes the same
#: scope that answers them (``/v1/hitl``).
GRANT_PERMISSION = "dags.write"


class OfferRef(BaseModel):
    workspace_id: str = Field(min_length=1)
    action_kind: str = Field(min_length=1)
    tool_digest: str = Field(min_length=64, max_length=64)


class StandingApprovalPolicy(BaseModel):
    offer_streak_min: int
    decline_quiet_days: int
    enforcement_enabled: bool


class StandingApprovalOffer(BaseModel):
    workspace_id: str
    action_kind: str
    tool_digest: str
    capability: str
    consecutive_approvals: int
    evidence_request_ids: list[str]
    last_approved_at: str | None = None


class StandingApprovalGrant(BaseModel):
    id: str
    workspace_id: str
    principal: str
    action_kind: str
    capability: str = ""
    tool_digest: str
    evidence_request_ids: list[str] = Field(default_factory=list)
    granted_at: str
    revoked_at: str | None = None
    revoked_by: str | None = None


class StandingApprovalOffersResponse(StandingApprovalPolicy):
    offers: list[StandingApprovalOffer]


class StandingApprovalGrantsResponse(StandingApprovalPolicy):
    items: list[StandingApprovalGrant]


class StandingApprovalGrantResponse(BaseModel):
    grant: StandingApprovalGrant


class StandingApprovalDecline(BaseModel):
    workspace_id: str
    principal: str
    action_kind: str
    tool_digest: str
    declined_at: str
    quiet_until: str


class StandingApprovalDeclineResponse(BaseModel):
    declined: StandingApprovalDecline


async def _member(request: Request, workspace_id: str) -> str:
    principal = require_principal(request).actor_id()
    if not workspace_id.strip() or not await is_member(principal, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    return principal


def _history_sources() -> tuple[Any, Any]:
    effects = live_capability_effects()
    approvals = getattr(effects, "approval_store", None) if effects is not None else None
    bindings = getattr(effects, "bindings", None) if effects is not None else None
    if approvals is None or bindings is None:
        raise HTTPException(
            status_code=503,
            detail="durable ApprovalStore is required to compute standing-approval offers",
        )
    return approvals, bindings


def _policy() -> dict[str, Any]:
    return {
        "offer_streak_min": OFFER_STREAK_MIN,
        "decline_quiet_days": DECLINE_QUIET.days,
        "enforcement_enabled": enforcement_enabled(),
    }


async def _offers_for(workspace_id: str, principal: str) -> list[dict[str, Any]]:
    approvals, bindings = _history_sources()
    return await list_offers(approvals, bindings, workspace_id=workspace_id, principal=principal)


@router.get("", response_model=StandingApprovalGrantsResponse)
async def get_standing_approvals(
    request: Request, workspace_id: str, include_revoked: bool = False
) -> dict[str, Any]:
    principal = await _member(request, workspace_id)
    return {
        "items": list_grants(workspace_id, principal, include_revoked=include_revoked),
        **_policy(),
    }


@router.get("/offers", response_model=StandingApprovalOffersResponse)
async def get_standing_approval_offers(request: Request, workspace_id: str) -> dict[str, Any]:
    principal = await _member(request, workspace_id)
    return {"offers": await _offers_for(workspace_id, principal), **_policy()}


@router.post("/grants", response_model=StandingApprovalGrantResponse)
async def post_standing_approval_grant(body: OfferRef, request: Request) -> dict[str, Any]:
    if not require_principal(request).has_permission(GRANT_PERMISSION):
        raise HTTPException(
            status_code=403,
            detail=f"Permission '{GRANT_PERMISSION}' required. Elevate to proceed.",
        )
    principal = await _member(request, body.workspace_id)
    offers = await _offers_for(body.workspace_id, principal)
    try:
        grant = grant_standing_approval(
            offers,
            workspace_id=body.workspace_id,
            principal=principal,
            action_kind=body.action_kind,
            digest=body.tool_digest,
        )
    except StandingApprovalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"grant": grant}


@router.post("/offers/decline", response_model=StandingApprovalDeclineResponse)
async def post_standing_approval_decline(body: OfferRef, request: Request) -> dict[str, Any]:
    principal = await _member(request, body.workspace_id)
    record = decline_offer(
        workspace_id=body.workspace_id,
        principal=principal,
        action_kind=body.action_kind,
        digest=body.tool_digest,
    )
    return {"declined": record}


@router.post("/{grant_id}/revoke", response_model=StandingApprovalGrantResponse)
async def post_standing_approval_revoke(grant_id: str, request: Request) -> dict[str, Any]:
    principal = require_principal(request).actor_id()
    try:
        grant = revoke_standing_approval(grant_id, principal=principal)
    except StandingApprovalNotFound as exc:
        raise HTTPException(status_code=404, detail="standing approval not found") from exc
    return {"grant": grant}
