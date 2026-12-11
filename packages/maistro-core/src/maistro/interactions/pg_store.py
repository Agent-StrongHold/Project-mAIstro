"""PostgreSQL-backed invite store: durable settlement state for #2724/#2721.

``InteractionInviteStore`` (``store.py``) is the seam a persistence backend
plugs into without touching a single route, and ``main.py`` composed only the
process-local reference implementation, so an outstanding invite token lived
in exactly one process: a restart or a second replica answered it with the
same uniform 404 a forgery gets. That is fail-closed, but it is also the
reconstruction loss and the cross-replica race the A10 certification vectors
record (``TestInviteReconstructionBoundary``; the cross-replica half of
``TestAC1RaceRequirement``). This store closes that half: invite and
settlement state live in PostgreSQL, shared by every replica and every
restart of the same deployment.

Concurrency is enforced by PostgreSQL, not by process-local locks, which
replicas share neither of:

* ``record_use`` is one conditional ``UPDATE ... WHERE status = 'active'
  AND uses < max_uses`` — exactly the "conditional update or row lock" the
  protocol prescribes, because a gateway resolve is not a reservation and
  two replicas racing a one-use invite must produce one winner;
* ``mark_settled`` only transitions an ``active`` row, so a revocation that
  lands between the use consumption and the exhaustion transition is never
  overwritten (the same "never overwrite a closed status" rule the
  reference implements);
* ``create`` relies on the primary key and the unique token-digest index to
  turn a duplicate id or a token collision into ``InteractionInviteStoreError``.

The raw token is never persisted. The row stores only the one-way SHA-256
digest (``token_digest``) and resolves lookups against it, so a database
leak — backup, replica, log — exposes no usable bearer credential. The
credential exists exactly once, in the minting response the member
delivers through a trusted channel; a read-back row therefore carries an
empty ``token`` and no caller can reconstruct it from committed state.

The row shape is the model: every invite column is read back into
``InteractionInvite``, so no caller can tell which store answered. Settlement
audit rows are write-only from this store's perspective — they are the
committed evidence a restarted process or peer replica reads back from
PostgreSQL directly (see the store's durability tests). JSON columns follow the repository convention
(``maistro.runs.evidence_json``): bind ``json.dumps`` text with
``$n::text::jsonb`` and decode defensively on read, so correctness does not
depend on how somebody else built the pool.

Expiry is deliberately *not* re-checked at this write boundary. The gateway
owns the expiry gate in exactly one place (``ExternalInteractionGateway.resolve``),
and the store protocol scopes ``record_use`` to the use budget: adding a
second expiry authority here would make the reference and this backend
disagree about an invite whose deadline passed between resolve and settle.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import asyncpg

from maistro.interactions.model import (
    InteractionInvite,
    InteractionInviteStatus,
    InteractionSettlement,
)
from maistro.interactions.store import (
    InteractionInviteNotFound,
    InteractionInviteStoreError,
    token_digest,
)
from maistro.runs.evidence_json import decode_payload

_INVITE_COLUMNS = (
    "invite_id",
    "workspace_id",
    "interaction_id",
    "external_identity",
    "token_hash",
    "created_at",
    "expires_at",
    "status",
    "created_by",
    "max_uses",
    "uses",
    "metadata",
)


def _invite_from_row(row: asyncpg.Record) -> InteractionInvite:
    return InteractionInvite(
        invite_id=row["invite_id"],
        workspace_id=row["workspace_id"],
        interaction_id=row["interaction_id"],
        external_identity=row["external_identity"],
        # The raw credential was never persisted, so a read-back row cannot
        # carry it: ``token`` is meaningful only at the minting boundary,
        # which returns the object the member route received, never a row.
        token="",
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        status=InteractionInviteStatus(row["status"]),
        created_by=row["created_by"],
        max_uses=row["max_uses"],
        uses=row["uses"],
        metadata=dict(decode_payload(row["metadata"])),
    )


class PgInteractionInviteStore:
    """Durable ``InteractionInviteStore`` over the canonical spine's pool.

    Takes the same asyncpg pool the container already opened for the
    canonical Run spine — one database, one schema authority (Alembic
    revision ``077``), no second connection path. Settlement audit rows and
    invite rows survive restarts and are visible to every replica, so a
    restarted process reconstructs its outstanding tokens from committed
    rows instead of answering them with a forgery's uniform 404.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create(self, invite: InteractionInvite) -> InteractionInvite:
        try:
            async with self._pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO interaction_invites
                        (invite_id, workspace_id, interaction_id, external_identity,
                         token_hash, created_at, expires_at, status, created_by,
                         max_uses, uses, metadata)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::jsonb)
                    """,
                    invite.invite_id,
                    invite.workspace_id,
                    invite.interaction_id,
                    invite.external_identity,
                    token_digest(invite.token),
                    invite.created_at,
                    invite.expires_at,
                    invite.status.value,
                    invite.created_by,
                    invite.max_uses,
                    invite.uses,
                    json.dumps(invite.metadata),
                )
        except asyncpg.UniqueViolationError as exc:
            constraint = getattr(exc, "constraint_name", "") or ""
            if "token" in constraint:
                # The unique index lives on ``token_hash`` but keeps ``token``
                # in its name, so a digest collision and a raw-token collision
                # refuse with the same error either schema would raise.
                raise InteractionInviteStoreError("invite token collision") from exc
            raise InteractionInviteStoreError(
                f"invite {invite.invite_id!r} already exists"
            ) from exc
        return invite

    async def get_by_token(self, token: str) -> InteractionInvite:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {', '.join(_INVITE_COLUMNS)} FROM interaction_invites "
                "WHERE token_hash = $1",
                token_digest(token),
            )
        if row is None:
            raise InteractionInviteNotFound(token)
        return _invite_from_row(row)

    async def get_by_id(self, invite_id: str) -> InteractionInvite:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {', '.join(_INVITE_COLUMNS)} FROM interaction_invites "
                "WHERE invite_id = $1",
                invite_id,
            )
        if row is None:
            raise InteractionInviteNotFound(invite_id)
        return _invite_from_row(row)

    async def revoke(self, invite_id: str) -> InteractionInvite:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE interaction_invites SET status = 'revoked' "
                "WHERE invite_id = $1 "
                f"RETURNING {', '.join(_INVITE_COLUMNS)}",
                invite_id,
            )
        if row is None:
            raise InteractionInviteNotFound(invite_id)
        return _invite_from_row(row)

    async def record_use(self, invite_id: str) -> InteractionInvite:
        # The protocol's conditional update: recheck status and the use budget
        # at the write boundary. A row that no longer satisfies either loses
        # the race and is answered with the same not-found the reference
        # raises, so callers cannot distinguish exhaustion from absence.
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE interaction_invites SET uses = uses + 1 "
                "WHERE invite_id = $1 AND status = 'active' AND uses < max_uses "
                f"RETURNING {', '.join(_INVITE_COLUMNS)}",
                invite_id,
            )
        if row is None:
            raise InteractionInviteNotFound(invite_id)
        return _invite_from_row(row)

    async def mark_settled(self, invite_id: str) -> InteractionInvite:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE interaction_invites SET status = 'settled' "
                "WHERE invite_id = $1 AND status = 'active' "
                f"RETURNING {', '.join(_INVITE_COLUMNS)}",
                invite_id,
            )
            if row is None:
                # Another replica closed it first (or revoked it between the
                # use consumption and this transition). Never overwrite a
                # closed status: re-read and return the stored state.
                row = await conn.fetchrow(
                    f"SELECT {', '.join(_INVITE_COLUMNS)} FROM interaction_invites "
                    "WHERE invite_id = $1",
                    invite_id,
                )
        if row is None:
            raise InteractionInviteNotFound(invite_id)
        return _invite_from_row(row)

    async def record_settlement(self, settlement: InteractionSettlement) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO interaction_settlements
                    (settlement_id, invite_id, interaction_id, external_identity,
                     workspace_id, payload, settled_at, token_hash)
                VALUES ($1, $2, $3, $4, $5, $6::text::jsonb, $7, $8)
                """,
                settlement.settlement_id,
                settlement.invite_id,
                settlement.interaction_id,
                settlement.external_identity,
                settlement.workspace_id,
                json.dumps(settlement.payload),
                settlement.settled_at,
                settlement.token_hash,
            )

    async def list_invites_for_workspace(self, workspace_id: str) -> Sequence[InteractionInvite]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {', '.join(_INVITE_COLUMNS)} FROM interaction_invites "
                "WHERE workspace_id = $1 ORDER BY created_at, invite_id",
                workspace_id,
            )
        return [_invite_from_row(row) for row in rows]


__all__ = ["PgInteractionInviteStore"]
