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
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    """Force a timestamp to an offset-aware UTC value.

    ``expires_at`` arrives from HTTP JSON, where ``2026-12-31T00:00:00`` (no
    offset) is perfectly valid input and pydantic hands it back naive. The
    expiry gate compares it against ``datetime.now(UTC)``, and that comparison
    is a ``TypeError``: one naive invite would make every external view and
    settle against its token a 500, which is neither fail-closed nor uniform —
    it is an existence oracle dressed as a server error. Naive means UTC here,
    the same reading every other aware-vs-naive boundary in this repository
    uses, and it is applied at validation time so no downstream comparison has
    to know about it.
    """
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class InteractionInviteStatus(StrEnum):
    """Lifecycle states for an interaction invite.

    ACTIVE: open for resolution and settlement.
    REVOKED: cancelled by the workspace owner before settlement.
    SETTLED: payload accepted and recorded; token no longer usable.
    EXPIRED: ``expires_at`` has passed without settlement. Derived rather than
    sweeper-written — see ``effective_status`` — so a stored ACTIVE row whose
    deadline has passed is reported as closed everywhere a caller can see it.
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
    # One minting site for the only credential a non-member ever holds. The
    # default factory calls ``mint_token`` rather than re-deriving it, so the
    # documented generator is the generator that actually runs.
    token: str = Field(default_factory=lambda: InteractionInvite.mint_token())
    # ``created_at``/``expires_at`` arrive from JSON, where
    # ``2026-12-31T00:00:00`` (no offset) is perfectly valid input and pydantic
    # hands it back naive. The expiry gate compares that against an aware
    # ``datetime.now(UTC)``, and that comparison is a ``TypeError``: one naive
    # invite would answer every later external access with a 500, which is
    # neither fail-closed nor uniform — it is an existence oracle where a
    # forgery gets a 404. Naive reads as UTC, the same rule
    # ``maistro.workspaces.backlog.model`` applies to its own lease timestamps,
    # enforced at validation time so no comparison downstream has to remember.
    created_at: Annotated[datetime, AfterValidator(_as_utc)] = Field(default_factory=_utcnow)
    expires_at: Annotated[datetime, AfterValidator(_as_utc)]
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
        at = _as_utc(now or _utcnow())
        return at >= self.expires_at

    def effective_status(self, now: datetime | None = None) -> InteractionInviteStatus:
        """The status as the caller should see it, with expiry projected.

        ``status`` is what the store wrote; an ACTIVE invite past
        ``expires_at`` is expired whether or not a sweeper ever ran. The
        member-facing listing reports this instead of the stored value, so a
        member auditing their invites is not told an invite is open while the
        gateway is refusing it — and ``EXPIRED`` is reached from the same
        derived rule the gateway's own refusal uses, never from a second
        expiry authority.
        """
        if self.status is InteractionInviteStatus.ACTIVE and self.is_expired(now):
            return InteractionInviteStatus.EXPIRED
        return self.status

    def uses_remaining(self) -> int:
        """How many settlements are still permitted. Zero or negative means
        the invite is exhausted even if ``status`` is still ACTIVE."""
        return max(self.max_uses - self.uses, 0)

    @staticmethod
    def mint_token(n_bytes: int = 32) -> str:
        """Generate a URL-safe high-entropy token for a new invite.

        ``n_bytes`` is the entropy, not the string length: 32 bytes renders as
        43 URL-safe characters. Callers that mint outside the model go through
        here so there is exactly one definition of what a token is.
        """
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
