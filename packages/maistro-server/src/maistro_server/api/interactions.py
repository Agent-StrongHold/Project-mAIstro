"""External interaction gateway HTTP API.

Two route groups, each with its own authentication model:

**Member routes** (``/v1/workspaces/{workspace_id}/invites``):
    Protected by the canonical ``RequireAuth`` dependency and workspace
    membership checks. Create, list, and revoke invites for a workspace.

**External routes** (``/v1/interactions/external/``):
    No workspace membership required. Authenticate by opaque invite token
    plus ``X-External-Identity`` header. The token is the only proof of
    authorization; there is no session, no workspace grant, and no global
    listing.

Security properties at the HTTP layer:
    * Tokens appear only in URL path/query parameters; never in response
      bodies (the invite token is returned to the member who created it,
      once, on creation).
    * External routes enforce CSRF via ``X-External-Request`` header on
      mutating operations (settle). The token itself is not a cookie, so
      cross-site scripting cannot read it; the custom header proves
      intentional invocation.
    * Rate limiting is applied per-token via the canonical middleware.
    * Error responses are uniform: "Interaction invite not found or not
      accessible" for every failure mode (no existence oracle).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.interactions import (
    ExternalInteractionGateway,
    InteractionGatewayError,
    InteractionInvite,
    InteractionPayload,
)
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
)

logger = logging.getLogger(__name__)

#: Custom header for CSRF defense on external state-changing operations.
#: Presence — not a secret value — is the contract: a cross-site form
#: cannot attach a custom header without surviving CORS preflight.
EXTERNAL_CSRF_HEADER = "X-External-Request"

#: Header carrying the external identity claim.
EXTERNAL_IDENTITY_HEADER = "X-External-Identity"

# ---------------------------------------------------------------------------
# Module-level gateway wiring (configured at startup)
# ---------------------------------------------------------------------------

_gateway: ExternalInteractionGateway | None = None


def configure_gateway(gateway: ExternalInteractionGateway | None) -> None:
    """Install the interaction gateway for the server process."""
    global _gateway
    _gateway = gateway


def get_gateway() -> ExternalInteractionGateway:
    if _gateway is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Interaction gateway is not configured",
        )
    return _gateway


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class CreateInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interaction_id: str = Field(..., min_length=1)
    external_identity: str = Field(..., min_length=1)
    expires_at: datetime
    max_uses: int = Field(default=1, ge=1, le=100)
    metadata: dict[str, object] = Field(default_factory=dict)


class InviteResponse(BaseModel):
    """Returned to the member who created the invite.

    Carries the token exactly once — the member is responsible for
    delivering it to the external party through a trusted channel.
    Subsequent reads (list) omit the token.
    """

    model_config = ConfigDict(extra="forbid")

    invite_id: str
    workspace_id: str
    interaction_id: str
    external_identity: str
    token: str
    expires_at: datetime
    status: str
    max_uses: int
    uses: int
    created_at: datetime


class InviteSummary(BaseModel):
    """Returned in workspace-scoped listings. Omits the token."""

    model_config = ConfigDict(extra="forbid")

    invite_id: str
    workspace_id: str
    interaction_id: str
    external_identity: str
    expires_at: datetime
    status: str
    max_uses: int
    uses: int
    created_at: datetime


class ExternalInteractionView(BaseModel):
    """The scoped interaction detail visible to an authorized external party."""

    model_config = ConfigDict(extra="forbid")

    interaction_id: str
    workspace_id: str
    metadata: dict[str, object] = Field(default_factory=dict)


class SettleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: dict[str, object] = Field(default_factory=dict)


class SettleResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settlement_id: str
    interaction_id: str
    settled_at: datetime


# ---------------------------------------------------------------------------
# Helper: uniform error translation
# ---------------------------------------------------------------------------


def _gateway_error_to_http(exc: InteractionGatewayError) -> HTTPException:
    """Every gateway refusal becomes a 404 — no existence oracle."""
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Interaction invite not found or not accessible",
    )


def _require_external_csrf(request: Request) -> None:
    """Reject a state-changing external request without the CSRF header.

    The interaction token is in the URL, not a cookie, so a cross-site
    form cannot read it. But a link to the settle endpoint could be
    embedded on a hostile page; the custom header proves intentional
    API invocation rather than link-following.
    """
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.headers.get(EXTERNAL_CSRF_HEADER.lower()) is None
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing required header: {EXTERNAL_CSRF_HEADER}",
        )


# ---------------------------------------------------------------------------
# Member routes
# ---------------------------------------------------------------------------

router = APIRouter(tags=["interactions"])


@router.post(
    "/workspaces/{workspace_id}/invites",
    response_model=InviteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an external interaction invite (member only)",
)
async def create_invite(
    workspace_id: str,
    body: CreateInviteRequest,
    auth: Annotated[Principal, Depends(RequireAuth)],
) -> InviteResponse:
    """Create a scoped invite for one external identity.

    The caller must be a workspace member. The response carries the
    opaque token exactly once — deliver it to the external party
    through a trusted channel.
    """
    gateway = get_gateway()
    store = get_workspace_store()

    # Verify membership (no existence oracle for non-members)
    await require_workspace_membership(store, workspace_id, auth.user_id)

    invite = InteractionInvite(
        workspace_id=workspace_id,
        interaction_id=body.interaction_id,
        external_identity=body.external_identity,
        expires_at=body.expires_at,
        created_by=auth.user_id,
        max_uses=body.max_uses,
        metadata=body.metadata,
    )

    try:
        invite = await gateway._store.create(invite)
    except Exception as exc:
        logger.warning("Failed to create invite: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invite could not be created",
        ) from exc

    return InviteResponse(
        invite_id=invite.invite_id,
        workspace_id=invite.workspace_id,
        interaction_id=invite.interaction_id,
        external_identity=invite.external_identity,
        token=invite.token,
        expires_at=invite.expires_at,
        status=invite.status.value,
        max_uses=invite.max_uses,
        uses=invite.uses,
        created_at=invite.created_at,
    )


@router.get(
    "/workspaces/{workspace_id}/invites",
    response_model=list[InviteSummary],
    summary="List invites for a workspace (member only)",
)
async def list_invites(
    workspace_id: str,
    auth: Annotated[Principal, Depends(RequireAuth)],
) -> list[InviteSummary]:
    """List all invites for a workspace. Omits tokens."""
    gateway = get_gateway()
    store = get_workspace_store()

    await require_workspace_membership(store, workspace_id, auth.user_id)

    invites = await gateway.list_workspace_invites(workspace_id, auth.user_id)
    return [
        InviteSummary(
            invite_id=inv.invite_id,
            workspace_id=inv.workspace_id,
            interaction_id=inv.interaction_id,
            external_identity=inv.external_identity,
            expires_at=inv.expires_at,
            status=inv.status.value,
            max_uses=inv.max_uses,
            uses=inv.uses,
            created_at=inv.created_at,
        )
        for inv in invites
    ]


@router.delete(
    "/workspaces/{workspace_id}/invites/{invite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an invite (member only)",
)
async def revoke_invite(
    workspace_id: str,
    invite_id: str,
    auth: Annotated[Principal, Depends(RequireAuth)],
) -> None:
    """Revoke an invite. Idempotent. The token is no longer usable."""
    gateway = get_gateway()
    store = get_workspace_store()

    await require_workspace_membership(store, workspace_id, auth.user_id)

    try:
        invite = await gateway._store.get_by_id(invite_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invite not found",
        ) from None

    # Cross-tenant guard: the invite must belong to this workspace
    if invite.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invite not found",
        )

    await gateway._store.revoke(invite_id)


# ---------------------------------------------------------------------------
# External routes
# ---------------------------------------------------------------------------


@router.get(
    "/interactions/external/view",
    response_model=ExternalInteractionView,
    summary="View assigned interaction details (external, token-gated)",
)
async def external_view(
    token: str,
    x_external_identity: Annotated[str, Header()] = "",
) -> ExternalInteractionView:
    """Resolve an invite token and return the scoped interaction.

    Requires the ``X-External-Identity`` header to match the invite's
    external_identity. No workspace membership or session required.
    """
    gateway = get_gateway()
    identity = x_external_identity

    if not identity:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Missing required header: {EXTERNAL_IDENTITY_HEADER}",
        )

    try:
        resolved = await gateway.resolve(token, identity)
    except InteractionGatewayError as exc:
        raise _gateway_error_to_http(exc) from exc

    return ExternalInteractionView(
        interaction_id=resolved.interaction_id,
        workspace_id=resolved.workspace_id,
        metadata=resolved.metadata,
    )


@router.post(
    "/interactions/external/settle",
    response_model=SettleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a payload against an assigned interaction (external, token-gated)",
)
async def external_settle(
    request: Request,
    token: str,
    body: SettleRequest,
    x_external_identity: Annotated[str, Header()] = "",
    x_external_request: Annotated[str | None, Header()] = None,
) -> SettleResponse:
    """Validate the token, check the CSRF header, and record settlement.

    The payload's ``interaction_id`` is derived from the invite, not
    from the body — the body carries only the data payload.
    """
    gateway = get_gateway()

    # CSRF defense for external state-changing operations
    _require_external_csrf(request)

    identity = x_external_identity
    if not identity:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Missing required header: {EXTERNAL_IDENTITY_HEADER}",
        )

    # Resolve the token first to get the interaction_id
    try:
        resolved = await gateway.resolve(token, identity)
    except InteractionGatewayError as exc:
        raise _gateway_error_to_http(exc) from exc

    # Build the payload with the invite's interaction_id
    payload = InteractionPayload(
        interaction_id=resolved.interaction_id,
        data=body.data,
    )

    try:
        settlement = await gateway.settle(token, identity, payload)
    except InteractionGatewayError as exc:
        raise _gateway_error_to_http(exc) from exc

    return SettleResponse(
        settlement_id=settlement.settlement_id,
        interaction_id=settlement.interaction_id,
        settled_at=settlement.settled_at,
    )


__all__ = [
    "EXTERNAL_CSRF_HEADER",
    "EXTERNAL_IDENTITY_HEADER",
    "configure_gateway",
    "get_gateway",
    "router",
]
