"""Domain models for the external interaction gateway.

Tokens are opaque, high-entropy, URL-safe values minted by
``InteractionInvite.mint_token()``. They are never self-describing (no JWT
claims), so revocation, expiry and identity binding are checked server-side
on every access.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def _utcnow() -> datetime:
    return datetime.now(UTC)


class InteractionInviteStatus(StrEnum):
    """Lifecycle states for an interaction invite.

    ACTIVE: open for resolution and settlement.
    REVOKED: cancelled by the workspace owner before settlement.
    SETTLED: payload accepted and recorded; token no longer usable.
    EXPIRED: ``expires_at`` has passed without settlement.
    """

    ACTIVE = "active"
    REVOKED = "revoked"
    SETTLED = "settled"
    EXPIRED = "expired"


class InteractionInvite(BaseModel):
    """One scoped invitation granting a specific external identity access to
    exactly one interaction inside a workspace.

    The invite is the only path for a non-member to see interaction details
    or submit a payload. There is no global listing, no general workspace
    authorization, and no broad session or membership implied.
    """

    model_config = ConfigDict(extra="forbid")

    invite_id: str = Field(default_factory=lambda: secrets.token_hex(8))
    workspace_id: str
    interaction_id: str
    external_identity: str
    token: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    created_at: datetime = Field(default_factory=_utcnow)
    expires_at: datetime
    status: InteractionInviteStatus = InteractionInviteStatus.ACTIVE
    created_by: str = ""
    max_uses: int = 1
    uses: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def is_active(self) -> bool:
        return self.status == InteractionInviteStatus.ACTIVE

    def is_expired(self, now: datetime | None = None) -> bool:
        """Whether the invite has passed its expiry time."""
        at = now or _utcnow()
        return at >= self.expires_at

    def uses_remaining(self) -> int:
        """How many settlements are still permitted. Zero or negative means
        the invite is exhausted even if ``status`` is still ACTIVE."""
        return max(self.max_uses - self.uses, 0)

    @staticmethod
    def mint_token(n_bytes: int = 32) -> str:
        """Generate a URL-safe high-entropy token for a new invite."""
        return secrets.token_urlsafe(n_bytes)


class InteractionPayload(BaseModel):
    """The data an external party submits against an assigned interaction.

    The gateway validates the payload shape and size before forwarding it
    to the workspace's settlement logic. ``extra="forbid"`` prevents
    unexpected fields from reaching downstream processing.
    """

    model_config = ConfigDict(extra="forbid")

    interaction_id: str
    data: dict[str, Any] = Field(default_factory=dict)


class InteractionSettlement(BaseModel):
    """Record of an accepted interaction payload.

    One settlement per successful submission. The ``token_hash`` is stored
    for audit without retaining the raw token (token leakage prevention).
    """

    model_config = ConfigDict(extra="forbid")

    settlement_id: str = Field(default_factory=lambda: secrets.token_hex(8))
    invite_id: str
    interaction_id: str
    external_identity: str
    workspace_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    settled_at: datetime = Field(default_factory=_utcnow)
    token_hash: str = ""


__all__ = [
    "InteractionInvite",
    "InteractionInviteStatus",
    "InteractionPayload",
    "InteractionSettlement",
]
