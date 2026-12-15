"""The invitee's own door onto one external interaction invitation (#2713).

An invitation is a one-time credential to *reach* a waiting interaction — it
is not an identity proof and it decides nothing. This module is therefore
deliberately small and deliberately choice-free:

* **Preview is read-only.** It never spends, approves, revokes or regenerates.
  Whatever fetches it — a browser, a link preview, a mail scanner, or the same
  person ten times — leaves the invitation exactly as redeemable as it was.
* **Redemption requires an already-verified identity.** The caller's session is
  authenticated by `AuthMiddleware` and its *stable* federated identity keys
  come from the canonical OIDC identity links (`services/oauth_login`). Email
  is a delivery contact; it carries no authority here.
* **Redemption grants no platform permission.** It returns the canonical
  interaction reference and a receipt; settling the NodeRun still goes through
  `routes/hitl.py`'s answer door with whatever interaction-scoped authority
  epic A2/A6 provides. The token cannot become a role, a membership or an
  approval by itself.
* **Tokens never appear in a URL.** They travel in the
  ``X-Interaction-Invitation`` header (or an optional body field for clients
  that cannot set headers), so neither access logs nor ``Referer`` headers can
  capture them; responses are `no-store`/`no-referrer` as a second layer.

The router mounts under the already-reviewed ``/v1/auth`` identity surface
(``/v1/auth/interaction-access``) rather than minting its own top-level
prefix: the route-permission ratchet (#53 AC-P2) requires a brand-new
authenticated-only ``/v1/{segment}`` prefix to carry an exemption whose
authorization has to land before the prefix ships, and this door is exactly
the verified-identity, no-elevation class ``/v1/auth`` already records —
an invitee is an authenticated principal holding no platform permission,
which a permission-classified prefix cannot express without inventing a
capability every invitee would silently hold.

`POST` under this router is named by its own entry in
`scripts/check_enumerations.ROUTE_EXEMPT`:
authentication is still required by the middleware, and the mutation is the
invitee spending *their own* one-time credential — the same classification as
the unauthenticated-by-scope auth routes, not a bypass of Project authority.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict
from services import dag_agents
from services import interaction_invitations as invitations
from services.oauth_login import verified_identity_links
from services.request_principal import require_principal

router = APIRouter(tags=["interaction-access"])

#: The invitation credential's carrier. Never a path segment or query
#: parameter, so no access log or outbound referrer can contain it.
INVITATION_HEADER = "X-Interaction-Invitation"

_REDEEM_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
}


class RedemptionRequest(BaseModel):
    """Body for a redemption; the header wins when both are present."""

    model_config = ConfigDict(extra="forbid")

    token: str | None = None


def _canonical_run_store() -> Any:
    """The canonical graph store, or an unavailable-capability refusal.

    A degraded spine is not an empty invitation: the same rule the HITL door
    applies, because this door also has to read a live pause to be honest
    about whether an interaction is still reachable.
    """
    try:
        return dag_agents.get_canonical_run_store()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="canonical execution spine is required for human work",
        ) from exc


def _token(request: Request, body: RedemptionRequest | None = None) -> str | None:
    header = request.headers.get(INVITATION_HEADER)
    if header:
        return header.strip()
    return body.token if body is not None else None


def _verified_recipients(request: Request) -> tuple[invitations.RecipientIdentity, ...]:
    """The caller's verified stable identities, as invitation bindings.

    No link ⇒ no binding ⇒ every redemption refuses (fail closed). The
    identity keys come from the deployed OIDC link store, so an email address
    or a display name can never stand in for them. The link store's own
    validation (a provider slug of at most 32 characters, a subject of at most
    512) is strictly narrower than `RecipientIdentity`'s bounds, so a link that
    reached here is always a binding this module can represent — there is no
    half-represented identity to guess a policy for.
    """
    principal = require_principal(request)
    return tuple(
        invitations.RecipientIdentity(provider=provider, subject=subject)
        for provider, subject in verified_identity_links(principal.actor_id())
    )


@router.get("/preview")
async def preview_invitation(request: Request, response: Response) -> dict[str, Any]:
    """Non-consuming inspection of the invitation named by the header.

    Returns `pending`, `redeemed` (only to the identity that spent it), or
    `unavailable` for everything else — expired, revoked, superseded, answered,
    unknown, or bound to someone else. No tenant, recipient, contact or paused
    payload is disclosed.
    """
    recipients = _verified_recipients(request)
    preview = await invitations.inspect_invitation(
        _canonical_run_store(),
        _token(request),
        recipient_bindings=recipients,
    )
    response.headers.update(_REDEEM_HEADERS)
    return {
        "status": preview.status,
        "invitation_id": preview.invitation_id,
        "expires_at": preview.expires_at.isoformat() if preview.expires_at else None,
    }


@router.post("/redeem")
async def redeem_invitation(
    request: Request,
    response: Response,
    body: RedemptionRequest | None = None,
) -> dict[str, Any]:
    """Spend the presented invitation for this session's verified identity.

    Atomic (one conflict-safe insert decides the winner), idempotent for the
    same recipient (a retried redemption returns the same receipt), refused
    for a different recipient, and refused without spending anything when the
    identity does not match — so a forwarded link cannot use or burn the
    invitation it does not own.
    """
    recipients = _verified_recipients(request)
    if not recipients:
        raise HTTPException(
            status_code=403,
            detail="a verified federated identity is required to redeem an invitation",
        )
    try:
        result = await invitations.redeem_invitation(
            _canonical_run_store(),
            token=_token(request, body),
            recipient_bindings=recipients,
        )
    except invitations.InvitationBindingMismatch as exc:
        raise HTTPException(
            status_code=403,
            detail="verified identity does not match the invitation recipient",
        ) from exc
    except invitations.InvitationReplayRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except invitations.InvitationUnavailable as exc:
        raise HTTPException(status_code=404, detail="invitation not found") from exc
    except invitations.InvitationStateConflict as exc:
        raise HTTPException(status_code=503, detail="invitation could not be persisted") from exc

    from routes.audit import log_audit

    # Names the invitation and its interaction, never the token or digest.
    log_audit(
        "interaction_invitation_redeemed",
        require_principal(request).audit_label(),
        target=result.run_id,
        detail={
            "node_id": result.node_id,
            "invitation_id": result.invitation_id,
            "replayed": result.replayed,
        },
    )
    response.headers.update(_REDEEM_HEADERS)
    return {
        "invitation_id": result.invitation_id,
        "receipt_id": result.receipt_id,
        "run_id": result.run_id,
        "node_id": result.node_id,
        "request_version": result.request_version,
        "redeemed_at": result.redeemed_at.isoformat(),
        "replayed": result.replayed,
    }
