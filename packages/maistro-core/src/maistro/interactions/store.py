"""Invite storage: protocol and in-memory reference implementation.

The protocol is intentionally narrow: create, look up by token, look up by
id, revoke, and record a use. Persistence backends (Postgres, SQLite) are
expected to implement this protocol; the in-memory store is the reference
implementation for tests and single-process deployments.

Tokens are looked up by the raw value the caller holds, resolved against a
one-way SHA-256 digest (``token_digest``). Durable backends must persist
only that digest — the raw credential is minted once, delivered once, and
never stored at rest, the same posture the sibling A4 invitation door
defines. The in-memory reference keeps the raw value in process memory
only, which is not a durable surface; the gateway records the digest in
every settlement audit row.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from maistro.interactions.model import (
    InteractionInvite,
    InteractionInviteStatus,
    InteractionSettlement,
)


class InteractionInviteNotFound(KeyError):
    """No invite exists, or no usable invite remains for consumption."""


class InteractionInviteStoreError(RuntimeError):
    """Store-level failure that is not a not-found."""


def token_digest(token: str) -> str:
    """The one-way SHA-256 hex digest of an invite token.

    One definition, shared by every writer of a persisted token value: the
    durable invite store resolves lookups against it and the gateway stamps
    settlement audit rows with it. A second hashing convention here would let
    a writer and a reader disagree about which rows exist, so nobody gets to
    re-implement it locally.
    """
    return hashlib.sha256(token.encode()).hexdigest()


@runtime_checkable
class InteractionInviteStore(Protocol):
    """The contract every invite store implements.

    Lookups are by **exact** token or id. There is no cross-tenant listing,
    no search by external identity alone, and no global enumeration.
    """

    async def create(self, invite: InteractionInvite) -> InteractionInvite:
        """Persist a new invite. Raises if the invite_id already exists."""
        ...

    async def get_by_token(self, token: str) -> InteractionInvite:
        """Look up an invite by its opaque token.

        The argument is always the raw token the caller holds; a durable
        backend resolves it against the persisted ``token_digest`` value.
        Raises InteractionInviteNotFound if no active or settled invite
        carries this token. A revoked or expired invite still resolves (so
        the gateway can return the correct fail-closed reason) but is not
        usable for settlement.
        """
        ...

    async def get_by_id(self, invite_id: str) -> InteractionInvite:
        """Look up an invite by its id.

        Raises InteractionInviteNotFound if no invite has this id.
        """
        ...

    async def revoke(self, invite_id: str) -> InteractionInvite:
        """Mark an invite as REVOKED. Idempotent.

        Returns the updated invite. Raises InteractionInviteNotFound if
        no invite has this id.
        """
        ...

    async def record_use(self, invite_id: str) -> InteractionInvite:
        """Atomically consume one use of an ACTIVE, unexhausted invite.

        Recheck status and ``uses < max_uses`` at the write boundary, not
        against a prior lookup. Raise InteractionInviteNotFound without
        mutation if either condition fails or the id does not exist.
        Database backends must use a conditional update or row lock: a
        gateway resolve is not a reservation. Returns the updated invite.
        This guards the use budget, not settlement/audit transactionality.
        """
        ...

    async def mark_settled(self, invite_id: str) -> InteractionInvite:
        """Transition an invite to SETTLED.

        The token is no longer usable for resolution or settlement after
        this call. Idempotent; never overwrite a closed status (in particular
        a concurrent revocation). Returns the updated invite.
        """
        ...

    async def record_settlement(self, settlement: InteractionSettlement) -> None:
        """Append a settlement record for audit."""
        ...

    async def list_invites_for_workspace(self, workspace_id: str) -> Sequence[InteractionInvite]:
        """Return invites belonging to one workspace.

        This is the only listing primitive and it is workspace-scoped; there
        is no global listing across workspaces.

        The name is deliberate. Vulture treats an attribute as used if that
        *name* is read anywhere in the scanned tree, so borrowing the
        graph-template stores' ``list_for_workspace`` would have marked their
        eight never-called methods live and silently retired banked
        ``core-public-api-surface`` debt this change did not fix. A distinct
        name keeps that debt visible and keeps this one honest.
        """
        ...


class InMemoryInteractionInviteStore:
    """Reference in-memory implementation.

    State is process-local and does not survive restarts. Suitable for
    tests and single-process deployments where durability is not required.
    """

    def __init__(self) -> None:
        self._invites: dict[str, InteractionInvite] = {}
        self._by_token: dict[str, str] = {}  # token -> invite_id
        self._settlements: list[InteractionSettlement] = []

    async def create(self, invite: InteractionInvite) -> InteractionInvite:
        if invite.invite_id in self._invites:
            raise InteractionInviteStoreError(f"invite {invite.invite_id!r} already exists")
        if invite.token in self._by_token:
            raise InteractionInviteStoreError("invite token collision")
        self._invites[invite.invite_id] = invite
        self._by_token[invite.token] = invite.invite_id
        return invite

    async def get_by_token(self, token: str) -> InteractionInvite:
        invite_id = self._by_token.get(token)
        if invite_id is None:
            raise InteractionInviteNotFound(token)
        return self._invites[invite_id]

    async def get_by_id(self, invite_id: str) -> InteractionInvite:
        invite = self._invites.get(invite_id)
        if invite is None:
            raise InteractionInviteNotFound(invite_id)
        return invite

    async def revoke(self, invite_id: str) -> InteractionInvite:
        invite = self._invites.get(invite_id)
        if invite is None:
            raise InteractionInviteNotFound(invite_id)
        updated = invite.model_copy(update={"status": InteractionInviteStatus.REVOKED})
        self._invites[invite_id] = updated
        return updated

    async def record_use(self, invite_id: str) -> InteractionInvite:
        invite = self._invites.get(invite_id)
        if invite is None or not invite.is_active or invite.uses_remaining() <= 0:
            raise InteractionInviteNotFound(invite_id)
        # No suspension between checking current state and consuming a use.
        updated = invite.model_copy(update={"uses": invite.uses + 1})
        self._invites[invite_id] = updated
        return updated

    async def mark_settled(self, invite_id: str) -> InteractionInvite:
        invite = self._invites.get(invite_id)
        if invite is None:
            raise InteractionInviteNotFound(invite_id)
        if not invite.is_active:
            return invite
        updated = invite.model_copy(update={"status": InteractionInviteStatus.SETTLED})
        self._invites[invite_id] = updated
        return updated

    async def record_settlement(self, settlement: InteractionSettlement) -> None:
        self._settlements.append(settlement)

    async def list_invites_for_workspace(self, workspace_id: str) -> Sequence[InteractionInvite]:
        return [inv for inv in self._invites.values() if inv.workspace_id == workspace_id]

    @property
    def settlements(self) -> Sequence[InteractionSettlement]:
        """Read-only access to recorded settlements (for tests)."""
        return list(self._settlements)


__all__ = [
    "InMemoryInteractionInviteStore",
    "InteractionInviteNotFound",
    "InteractionInviteStore",
    "InteractionInviteStoreError",
    "token_digest",
]
