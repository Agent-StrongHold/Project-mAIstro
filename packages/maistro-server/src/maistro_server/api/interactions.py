"""External interaction gateway HTTP API.

Two route groups, each with its own authentication model:

**Member routes** (``/v1/workspaces/{workspace_id}/invites``):
    Protected by the canonical ``RequireAuth`` dependency and workspace
    membership checks. Create, list, and revoke invites for a workspace.

**External routes** (``/v1/interactions/external/``):
    No workspace membership required. Authenticate by opaque invite token
    plus a *verified external principal*: the ``X-External-Proof`` header
    carries a credential the host-composed verifier vouches
    (:mod:`maistro.interactions.principal`), and the invite resolves against
    the principal's canonical binding — never against a contact string the
    caller typed. A forwarded link plus a copied contact header therefore
    cannot impersonate the recipient: without a credential the host's
    verifier vouches, the door answers the uniform unverified refusal, and
    with one, only the principal the invite was minted for matches.

Security properties at the HTTP layer:
    * Tokens appear only in URL path/query parameters; never in response
      bodies (the invite token is returned to the member who created it,
      once, on creation).
    * Member routes reach the gateway and never its store, so the workspace
      binding on an invite id lives in exactly one place.
    * External routes enforce CSRF via ``X-External-Request`` header on
      mutating operations (settle). The token itself is not a cookie, so
      cross-site scripting cannot read it; the custom header proves
      intentional invocation.
    * Identity is verified, not asserted: an absent, malformed or untrusted
      proof credential answers 401 with the same uniform detail a forged
      token gets (no existence oracle), and the door never reads an identity
      from a request header.
    * No response on this surface sets a cookie: the invite token plus the
      verified-principal credential are the only credentials, so there is no
      ambient state to fix or plant.
    * Rate limiting is applied via the canonical middleware, keyed on the
      pre-auth client identity for callers that present no principal.
    * Error responses are uniform: "Interaction invite not found or not
      accessible" for every failure mode (no existence oracle).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.graph.durable_runs.interaction import InteractionAssuranceFloor
from maistro.interactions import (
    ExternalInteractionGateway,
    ExternalPrincipalUnverified,
    ExternalPrincipalVerifier,
    InteractionGatewayError,
    InteractionInvite,
    InteractionPayload,
    is_canonical_binding,
)
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

logger = logging.getLogger(__name__)

#: Custom header for CSRF defense on external state-changing operations.
#: Presence — not a secret value — is the contract: a cross-site form
#: cannot attach a custom header without surviving CORS preflight.
EXTERNAL_CSRF_HEADER = "X-External-Request"

#: Header carrying the verified-principal credential. The credential's
#: dialect is the composed verifier's own; the door only requires that the
#: verifier either vouches a principal or refuses. This header replaced the
#: retired self-asserted ``X-External-Identity`` claim (#2724): a forwarded
#: link plus a copied contact string must never impersonate a recipient.
EXTERNAL_PROOF_HEADER = "X-External-Proof"

#: The uniform refusal the external door answers every unverified claim with:
#: the same detail a forged token gets, so verification failures stay
#: indistinguishable from nonexistent invites.
_UNVERIFIED_DETAIL = "Interaction invite not found or not accessible"

# ---------------------------------------------------------------------------
# Module-level gateway and verifier wiring (configured at startup)
# ---------------------------------------------------------------------------

_gateway: ExternalInteractionGateway | None = None
_principal_verifier: ExternalPrincipalVerifier | None = None


def configure_gateway(gateway: ExternalInteractionGateway | None) -> None:
    """Install the interaction gateway for the server process."""
    global _gateway
    _gateway = gateway


def configure_principal_verifier(verifier: ExternalPrincipalVerifier | None) -> None:
    """Install the external identity verifier for the server process.

    A host composes its OIDC-backed verifier here at startup (the product's
    ``OAuthLoginService.authenticate_external_principal`` is one reviewed
    producer). ``None`` takes the door offline: with no verifier composed the
    external routes answer 503 rather than falling back to any request-carried
    identity claim.
    """
    global _principal_verifier
    _principal_verifier = verifier


def get_gateway() -> ExternalInteractionGateway:
    if _gateway is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Interaction gateway is not configured",
        )
    return _gateway


def get_principal_verifier() -> ExternalPrincipalVerifier:
    if _principal_verifier is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="External principal verifier is not configured",
        )
    return _principal_verifier


#: Module-level deployment policy: the minimum assurance floor every external
#: claim must carry, composed at startup. ``None`` (the shipped default) demands
#: no floor beyond verification itself: the door never resolves an invite with an
#: unverified claim at all. A deployment that requires stronger evidence (step-up
#: authentication, signed assertions) composes the floor here and the door
#: refuses weaker factors with the uniform unverified refusal.
_assurance_floor: InteractionAssuranceFloor | None = None


def configure_assurance_floor(minimum: InteractionAssuranceFloor | None) -> None:
    """Set the deployment's minimum assurance floor for external claims.

    A2's verifier vouches the evidence level it actually checked; this policy
    names the level the deployment requires. Enforcement is the door's (the
    gateway stays identity-only), so one composition covers reveal and settle
    and a weaker factor can never ride a valid invite through either.
    """
    global _assurance_floor
    _assurance_floor = minimum


async def _verified_binding(x_external_proof: str | None) -> str:
    """Resolve the request's proof credential to a canonical binding.

    Every failure mode — absent credential, uncomposed verifier, refused
    verification, assurance below the composed floor — answers the same 401
    with the uniform detail, so an attacker can neither distinguish a real
    invite from a forged one nor probe which credentials the deployment
    accepts. The binding this returns is the ONLY identity the external
    routes authorize with.
    """
    try:
        principal = await get_principal_verifier().verify_external_principal(x_external_proof)
    except ExternalPrincipalUnverified:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_UNVERIFIED_DETAIL,
        ) from None
    if not principal.satisfies(_assurance_floor):
        # A weak factor under the composed policy is the same refusal as an
        # unverified claim: it names nothing about the invite, and it must not
        # ride a valid token through the door (A3's weak-factor vector).
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_UNVERIFIED_DETAIL,
        )
    return principal.binding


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


def _require_external_csrf(request: Request, csrf_header: str | None) -> None:
    """Reject a state-changing external request without the CSRF header.

    The interaction token is in the URL, not a cookie, so a cross-site
    form cannot read it. But a link to the settle endpoint could be
    embedded on a hostile page; the custom header proves intentional
    API invocation rather than link-following.

    The decision reads the handler's declared ``Header()`` argument instead
    of reaching into ``request.headers`` a second time: FastAPI's header
    mapping is the single definition of the contract, and a parameter the
    route parses but discards is a header the OpenAPI schema advertises and
    the code never checks.

    The parameter is named for this contract rather than generically:
    vulture resolves an attribute or argument name as used *anywhere* in the
    scanned tree, so a borrowed name like ``header_value`` would silently
    retire the banked dead ``header_value`` property in
    ``maistro.security.content_security_policy`` — debt this change did not
    remove.
    """
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and csrf_header is None:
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
    auth: RequireAuth,
) -> InviteResponse:
    """Create a scoped invite for one external identity.

    The caller must be a workspace member. The response carries the
    opaque token exactly once — deliver it to the external party
    through a trusted channel.

    ``RequireAuth`` is the annotation, not ``Depends(RequireAuth)``: it is
    already an ``Annotated`` alias carrying its own dependency, and wrapping it
    again makes FastAPI treat the alias as a callable and demand ``args`` and
    ``kwargs`` as *required query parameters* — every call to this route then
    answers 422 before authentication, the store or the gateway are ever
    reached. Pinned by test_member_routes_take_the_canonical_auth_dependency.
    """
    gateway = get_gateway()
    store = get_workspace_store()
    caller = user_id(auth)

    # Verify membership (no existence oracle for non-members)
    await require_workspace_membership(store, workspace_id, caller)

    # The invite's identity is the canonical binding the external door will
    # resolve against: the verified principal's (provider, subject) key. A
    # contact string (an email) is delivery metadata, not an authorization
    # key — minting one would create an invite no verified principal can ever
    # resolve, so the member route refuses it instead of minting a credential
    # that silently cannot work.
    if not is_canonical_binding(body.external_identity):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "external_identity must be a canonical verified-identity binding "
                "(length-prefixed provider:subject), not a contact string"
            ),
        )

    invite = InteractionInvite(
        workspace_id=workspace_id,
        interaction_id=body.interaction_id,
        external_identity=body.external_identity,
        expires_at=body.expires_at,
        created_by=caller,
        max_uses=body.max_uses,
        metadata=body.metadata,
    )

    try:
        invite = await gateway.issue_invite(invite)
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
        # Derived, not stored: an invite minted past its own deadline is
        # reported as closed by the same rule the gateway refuses on.
        status=invite.effective_status().value,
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
    auth: RequireAuth,
) -> list[InviteSummary]:
    """List all invites for a workspace. Omits tokens."""
    gateway = get_gateway()
    store = get_workspace_store()

    await require_workspace_membership(store, workspace_id, user_id(auth))

    invites = await gateway.list_workspace_invites(workspace_id)
    return [
        InviteSummary(
            invite_id=inv.invite_id,
            workspace_id=inv.workspace_id,
            interaction_id=inv.interaction_id,
            external_identity=inv.external_identity,
            expires_at=inv.expires_at,
            # The derived status, not the stored one: an invite past its
            # deadline reads as closed here exactly as the gateway refuses it.
            status=inv.effective_status().value,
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
    auth: RequireAuth,
) -> None:
    """Revoke an invite. Idempotent. The token is no longer usable."""
    gateway = get_gateway()
    store = get_workspace_store()

    await require_workspace_membership(store, workspace_id, user_id(auth))

    # The gateway owns the workspace binding, so an id belonging to another
    # tenant is refused with the same answer an unknown id gets. Reaching past
    # the gateway into its store here would put a second copy of that rule in
    # the HTTP layer, where the next caller could forget it.
    try:
        await gateway.revoke_invite(invite_id, workspace_id)
    except InteractionGatewayError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invite not found",
        ) from exc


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
    x_external_proof: Annotated[str | None, Header()] = None,
) -> ExternalInteractionView:
    """Resolve an invite token and return the scoped interaction.

    Requires the ``X-External-Proof`` credential to resolve to a verified
    principal whose canonical binding matches the invite's. No workspace
    membership or session required.
    """
    gateway = get_gateway()
    identity = await _verified_binding(x_external_proof)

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
    x_external_proof: Annotated[str | None, Header()] = None,
    x_external_request: Annotated[str | None, Header()] = None,
) -> SettleResponse:
    """Validate the token and principal, check the CSRF header, record settlement.

    The payload's ``interaction_id`` is derived from the invite, not
    from the body — the body carries only the data payload. The principal
    comes from the ``X-External-Proof`` credential the composed verifier
    vouches, never from a request header.
    """
    gateway = get_gateway()

    # CSRF defense for external state-changing operations
    _require_external_csrf(request, x_external_request)

    identity = await _verified_binding(x_external_proof)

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

    # The one external write on this surface gets an audit line, and the
    # credential it names is the token's digest rather than the token: a log
    # that reproduced the query-string value would move it out of the request
    # and into every shipper the deployment runs. Pinned by
    # test_settlement_audit_log_names_hash_not_token.
    # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure -- the format string names the field `token_hash`, never a credential: the value logged is `sha256(token).hexdigest()` (maistro.interactions.store.token_digest), which is one-way and is the same digest the settlement record stores. Same reviewed-sink convention as `maistro/credentials/store.py:199`
    logger.info(
        "interaction settled invite_id=%s settlement_id=%s token_hash=%s",
        settlement.invite_id,
        settlement.settlement_id,
        settlement.token_hash,
    )

    return SettleResponse(
        settlement_id=settlement.settlement_id,
        interaction_id=settlement.interaction_id,
        settled_at=settlement.settled_at,
    )


__all__ = [
    "EXTERNAL_CSRF_HEADER",
    "EXTERNAL_PROOF_HEADER",
    "configure_assurance_floor",
    "configure_gateway",
    "configure_principal_verifier",
    # FastAPI registers these from the decorators, which static import
    # scanning cannot see (the same statement a2a.py and catalog.py make).
    # They are this module's public surface, and naming them here is what
    # keeps live route handlers out of the fastapi-route-handler Vulture
    # ledger: a new handler joins this list (pinned by
    # test_all_covers_every_route_handler) rather than silently re-entering
    # the dead-code ratchet as unbanked debt no candidate can authorize.
    "create_invite",
    "external_settle",
    "external_view",
    "get_gateway",
    "get_principal_verifier",
    "list_invites",
    "revoke_invite",
    "router",
]
