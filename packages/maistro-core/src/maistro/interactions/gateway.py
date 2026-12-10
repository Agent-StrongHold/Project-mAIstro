"""External interaction gateway: the single authority for non-member access.

Resolves an opaque invite token through the full validation chain —
existence, revocation, expiry, use exhaustion, external-identity binding,
and interaction scoping — before revealing any interaction detail or
accepting a payload.

Security properties enforced here:
    * Forged tokens → not found (fail closed, no existence oracle).
    * Forwarded / cross-tenant tokens → a token only ever names its own
      workspace, and ``revoke_invite`` refuses an id bound elsewhere with the
      same answer an unknown id gets.
    * Revoked or expired tokens → rejected with specific reason.
    * Use-exhausted tokens → rejected.
    * External identity mismatch → rejected without revealing the
      expected identity.
    * Payload interaction_id mismatch → rejected.

The gateway never mints sessions, grants workspace membership, or
creates a second authorization path. It is the narrow gate for one
external party to see and settle one assigned interaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from maistro.interactions.model import (
    InteractionInvite,
    InteractionInviteStatus,
    InteractionPayload,
    InteractionSettlement,
)
from maistro.interactions.store import (
    InteractionInviteNotFound,
    InteractionInviteStore,
    token_digest,
)


class CanonicalSettlementContinuation(Protocol):
    """The canonical continuation a composed gateway forwards settlements to.

    The concrete adapter (:class:`maistro.interactions.canonical_settlement.
    ExternalCanonicalSettlement`) hands a validated settlement to the canonical
    durable store. The gateway depends on this shape only, so the interactions
    package keeps its one import edge into ``maistro.graph.durable_runs`` on
    the adapter side and the gateway stays store-agnostic.
    """

    async def continue_settlement(
        self,
        settlement: InteractionSettlement,
        *,
        at: datetime | None = None,
    ) -> object | None: ...


def _utcnow() -> datetime:
    return datetime.now(UTC)


class InteractionGatewayError(Exception):
    """Any refusal from the external interaction gateway.

    Carries a machine-readable ``reason`` and a human-readable
    ``message``. The message is safe to return to the caller: it never
    reveals whether the invite exists, what identity it targets, or
    which workspace it belongs to.
    """

    def __init__(self, reason: str, message: str = "") -> None:
        super().__init__(message or reason)
        self.reason = reason
        self.message = message or reason


@dataclass(frozen=True)
class ResolvedInvite:
    """An invite that passed the full validation chain.

    The gateway returns this only to callers that may see the
    interaction detail. It carries the invite and the interaction
    payload metadata, never the raw token.
    """

    invite_id: str
    workspace_id: str
    interaction_id: str
    external_identity: str
    metadata: dict[str, Any]


class ExternalInteractionGateway:
    """The single authority for scoped non-member interaction access.

    All non-member access to interaction details and payload settlement
    flows through ``resolve`` and ``settle``. There is no global listing,
    no broad session, and no membership implied by a successful resolve.
    """

    def __init__(
        self,
        store: InteractionInviteStore,
        *,
        canonical: CanonicalSettlementContinuation | None = None,
    ) -> None:
        self._store = store
        # The canonical continuation (#2724) forwards a validated settlement
        # to the durable store's ``submit_hitl_answer`` so the waiting NodeRun
        # the invite was minted for actually resumes. Uncomposed, the gateway
        # keeps the #2719 contract: settlement is recorded and nothing else
        # moves — which is exactly why a host that composes a principal
        # verifier (the door becomes settle-able) must compose this too, or
        # every settlement is a parallel record the graph never reads.
        self._canonical = canonical

    async def resolve(
        self,
        token: str,
        external_identity: str,
        *,
        now: datetime | None = None,
    ) -> ResolvedInvite:
        """Validate an invite token and return the scoped interaction.

        Raises InteractionGatewayError for every failure mode. The
        caller should translate the error into an HTTP response.

        The error messages are intentionally uniform for the
        not-found / forbidden cases: an attacker cannot distinguish
        "token does not exist" from "token exists but wrong identity".
        """
        at = now or _utcnow()

        try:
            invite = await self._store.get_by_token(token)
        except InteractionInviteNotFound:
            raise InteractionGatewayError(
                "not_found",
                "Interaction invite not found or not accessible",
            ) from None

        # Revocation check
        if invite.status == InteractionInviteStatus.REVOKED:
            raise InteractionGatewayError(
                "revoked",
                "Interaction invite not found or not accessible",
            )

        # Already settled — no further access
        if invite.status == InteractionInviteStatus.SETTLED:
            raise InteractionGatewayError(
                "settled",
                "Interaction invite not found or not accessible",
            )

        # Expiry check
        if invite.is_expired(now=at):
            raise InteractionGatewayError(
                "expired",
                "Interaction invite not found or not accessible",
            )

        # Use exhaustion
        if invite.uses_remaining() <= 0:
            raise InteractionGatewayError(
                "exhausted",
                "Interaction invite not found or not accessible",
            )

        # External identity binding — constant-time-safe by design:
        # we do not leak whether the identity matched if the rest is valid.
        if invite.external_identity != external_identity:
            raise InteractionGatewayError(
                "identity_mismatch",
                "Interaction invite not found or not accessible",
            )

        return ResolvedInvite(
            invite_id=invite.invite_id,
            workspace_id=invite.workspace_id,
            interaction_id=invite.interaction_id,
            external_identity=invite.external_identity,
            metadata=dict(invite.metadata),
        )

    async def settle(
        self,
        token: str,
        external_identity: str,
        payload: InteractionPayload,
        *,
        now: datetime | None = None,
    ) -> InteractionSettlement:
        """Validate the token and payload, then record a settlement.

        The payload's ``interaction_id`` must match the invite's. On
        success the invite's use count is incremented. If the invite
        has reached ``max_uses`` after this settlement, its status is
        set to SETTLED and the token is no longer usable.

        Returns the recorded settlement (which carries a token hash,
        never the raw token).
        """
        at = now or _utcnow()

        # Full resolve first — same validation chain
        resolved = await self.resolve(token, external_identity, now=at)

        # Payload interaction binding
        if payload.interaction_id != resolved.interaction_id:
            raise InteractionGatewayError(
                "interaction_mismatch",
                "Payload does not match the assigned interaction",
            )

        # Resolve is not a reservation. Another settlement or revocation may
        # win while the store suspends, so consumption must recheck live state.
        try:
            updated = await self._store.record_use(resolved.invite_id)
        except InteractionInviteNotFound:
            raise InteractionGatewayError(
                "not_found",
                "Interaction invite not found or not accessible",
            ) from None

        # If uses are now exhausted, transition to SETTLED
        if updated.uses >= updated.max_uses:
            await self._store.mark_settled(resolved.invite_id)

        settlement = InteractionSettlement(
            invite_id=resolved.invite_id,
            interaction_id=resolved.interaction_id,
            external_identity=resolved.external_identity,
            workspace_id=resolved.workspace_id,
            payload=dict(payload.data),
            settled_at=at,
            token_hash=token_digest(token),
        )
        # Canonical continuation BEFORE the audit row: the durable store is
        # the single lifecycle authority, and a settlement row must never
        # claim an answer the waiting NodeRun refused (elapsed deadline,
        # already settled, foreign Workspace, schema mismatch). A refusal
        # here propagates with the use already consumed — an attempt costs
        # one use, the same settlement-consumption contract the durable
        # race tests pin — and writes no phantom row.
        if self._canonical is not None:
            await self._canonical.continue_settlement(settlement, at=at)
        await self._store.record_settlement(settlement)
        return settlement

    async def issue_invite(self, invite: InteractionInvite) -> InteractionInvite:
        """Persist a member-minted invite.

        Membership is the caller's boundary (``require_workspace_membership``);
        this mints nothing and authorizes nothing. It exists so the HTTP layer
        does not reach through ``gateway._store`` into the gateway's private
        state, which would make "the gateway is the single authority for
        non-member access" true for reads and false for writes.
        """
        return await self._store.create(invite)

    async def revoke_invite(self, invite_id: str, workspace_id: str) -> InteractionInvite:
        """Revoke one of this workspace's invites.

        An id belonging to a different workspace is answered exactly like an
        unknown id, so the refusal never becomes an existence oracle for ids
        the caller cannot touch. Keeping the workspace binding here rather than
        in the route means every caller inherits it instead of remembering it.
        """
        try:
            invite = await self._store.get_by_id(invite_id)
        except InteractionInviteNotFound:
            raise InteractionGatewayError("not_found", "Invite not found") from None
        if invite.workspace_id != workspace_id:
            raise InteractionGatewayError("not_found", "Invite not found")
        return await self._store.revoke(invite_id)

    async def list_workspace_invites(
        self,
        workspace_id: str,
    ) -> list[InteractionInvite]:
        """List invites for one workspace.

        This is the only listing primitive and it is workspace-scoped; there
        is no global listing. It takes no requester argument on purpose: the
        canonical Workspace membership boundary
        (``maistro_server.api.workspace_access.require_workspace_membership``)
        owns "may this principal see this workspace", and a parameter that
        looked like an authorization input but was discarded would read as
        enforcement while doing nothing. Callers must pass membership through
        that boundary before calling this.
        """
        invites = await self._store.list_invites_for_workspace(workspace_id)
        return list(invites)


__all__ = [
    "ExternalInteractionGateway",
    "InteractionGatewayError",
    "ResolvedInvite",
]
