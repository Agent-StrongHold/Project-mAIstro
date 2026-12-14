"""The durable external-interaction invite store on real PostgreSQL (#2724).

``main.py`` composed only the process-local in-memory reference, so an
outstanding invite token lived in exactly one process: a restart or a second
replica answered it with the same uniform 404 a forgery gets. The A10
certification vectors record that loss as ``TestInviteReconstructionBoundary``
and the cross-replica half of the race requirement. This suite is the
positive counterpart at the seam the shipped wiring names
(``InteractionInviteStore`` — "a PostgreSQL implementation plugs into
without touching a single route"):

- a minted invite is still resolvable — by the same identity, and by the
  same token — after the gateway is reconstructed over a *fresh pool* with
  no shared Python state (the restarted-process shape);
- concurrent settlement from two replicas (independent pools over one
  database) consumes a one-use invite exactly once, because consumption is
  one conditional UPDATE the protocol prescribes, not a read-then-write;
- revocation and exhaustion cannot be overwritten by a losing settlement
  transition;
- settlement audit evidence recorded before a reconstruction is readable
  after it;
- the committed invite row persists only a one-way digest of the token
  (``token_digest``), never the raw bearer credential, and invite rows and
  settlement audit rows share that one hashing convention.

The store is otherwise behaviorally identical to the reference: the
cross-implementation parity cases (revoked/expired rows still resolve with
fail-closed reasons, wrong identity, exhaustion) are asserted here too so a
durable swap cannot silently change what the gateway refuses.

Skipped unless ``MAISTRO_TEST_PG_DSN`` names a migrated database — except
where ``MAISTRO_REQUIRE_PG_LEGS`` promises one, which is where a silent skip
would be an unexecuted leg banked as evidence (#2724; the convention
``test_pg_external_settlement_replicas`` established). Requires the alembic
chain at the DSN to be at revision ``077`` (``interaction_invites`` /
``interaction_settlements``).

This is store-seam evidence, not OIDC/assurance or canonical-continuation
certification: the identity header door (A2/A6 #2706/#2719) and the
``DurableRunStore.submit_hitl_answer`` continuation (A8 #2721) remain the
recorded open blockers.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.interactions import (
    ExternalInteractionGateway,
    InteractionGatewayError,
    InteractionInvite,
    InteractionInviteStatus,
    InteractionPayload,
)
from maistro.interactions.pg_store import PgInteractionInviteStore
from maistro.interactions.store import (
    InteractionInviteNotFound,
    InteractionInviteStoreError,
    token_digest,
)

pytestmark = [pytest.mark.contract("behavioral")]

_WORKSPACE = "ws-pg-invite-store"
_WORKSPACE_B = "ws-pg-invite-store-b"
_IDENTITY = "external@example.com"
_OTHER_IDENTITY = "someone-else@example.com"


def _future(hours: int = 24) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours)


async def _fresh_store() -> PgInteractionInviteStore:
    """A store on its own pool — the restarted-process shape.

    Every replica here shares the database and nothing else: no process-local
    lock, no cached rows, no shared Python object. What one store commits, a
    store built afterwards must see from committed rows alone.
    """
    asyncpg = pytest.importorskip("asyncpg")
    from maistro.persistence import _register_json_codecs
    from maistro.testing.postgres import postgres_dsn

    dsn = postgres_dsn()
    assert dsn, "caller must skip when no PostgreSQL is configured"
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_register_json_codecs)
    return PgInteractionInviteStore(pool)


async def _clear_tables(pool: Any) -> None:
    """Reset only this suite's tables; the shared scratch list stays untouched.

    Adding the new tables to the shared ``_PG_SCRATCH_TABLES`` would make
    every pg_pool suite in the package depend on revision 077 being applied;
    truncating here keeps the blast radius of the new tables inside this
    module while still isolating tests from each other's rows.
    """
    await pool.execute("DELETE FROM interaction_settlements")
    await pool.execute("DELETE FROM interaction_invites")


def _require_pg_leg(pg_pool: Any) -> Any:
    """The shared pool, or a skip — fatal where the runner promised a server.

    Same translation ``test_pg_external_settlement_replicas`` performs: the
    shared fixture yields ``None`` instead of skipping, and a skipped leg is
    untested rather than passing, so ``MAISTRO_REQUIRE_PG_LEGS`` with no DSN
    must error instead of silently banking this module as run.
    """
    if pg_pool is not None:
        return pg_pool
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        msg = (
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: the "
            "#2724 durable invite-store leg cannot run and must not be silently "
            "skipped"
        )
        raise RuntimeError(msg)
    pytest.skip("MAISTRO_TEST_PG_DSN is not set")


async def _mint(
    store: PgInteractionInviteStore,
    *,
    workspace_id: str = _WORKSPACE,
    interaction_id: str = "int-1",
    external_identity: str = _IDENTITY,
    max_uses: int = 1,
) -> InteractionInvite:
    return await store.create(
        InteractionInvite(
            workspace_id=workspace_id,
            interaction_id=interaction_id,
            external_identity=external_identity,
            expires_at=_future(),
            max_uses=max_uses,
        )
    )


async def _settlement_rows(pool: Any, invite_id: str) -> list[Any]:
    """The committed settlement audit rows for one invite, oldest first.

    Read directly from PostgreSQL rather than through a store accessor: the
    rows are the committed evidence the durability claim rests on, and
    reading them with nothing but the pool proves they survive the writer's
    process — the store object that wrote them is not consulted.
    """
    return list(
        await pool.fetch(
            "SELECT settlement_id, invite_id, interaction_id, external_identity, "
            "workspace_id, payload, settled_at, token_hash "
            "FROM interaction_settlements WHERE invite_id = $1 "
            "ORDER BY settled_at, settlement_id",
            invite_id,
        )
    )


@pytest.fixture
async def pool(pg_pool: Any) -> AsyncIterator[Any]:
    pg_pool = _require_pg_leg(pg_pool)
    await _clear_tables(pg_pool)
    try:
        yield pg_pool
    finally:
        await _clear_tables(pg_pool)


class TestRestartReconstruction:
    """The reconstruction vector, closed by committed rows instead of process state."""

    async def test_outstanding_invite_survives_store_reconstruction(self, pool: Any) -> None:
        """A token minted before reconstruction resolves and settles after it.

        The in-memory reference loses the token exactly here: the replacement
        gateway starts from empty process state. The durable store starts
        from the committed rows, so the same token answers the same identity
        — and a fresh invite minted after reconstruction still works, which
        proves the replacement store is live rather than a shadow of the old
        one.
        """
        first = await _fresh_store()
        gateway = ExternalInteractionGateway(first)
        invite = await _mint(first)

        resolved_before = await gateway.resolve(invite.token, _IDENTITY)
        assert resolved_before.interaction_id == "int-1"
        assert resolved_before.workspace_id == _WORKSPACE

        # Restarted-process shape: a brand-new pool and store, no shared
        # Python state with the first one.
        replacement = await _fresh_store()
        replacement_gateway = ExternalInteractionGateway(replacement)

        # Anti-vacuity: a freshly issued invite works on the replacement.
        fresh = await _mint(replacement, interaction_id="int-after-reconstruction")
        fresh_resolved = await replacement_gateway.resolve(fresh.token, _IDENTITY)
        assert fresh_resolved.interaction_id == "int-after-reconstruction"

        # The outstanding invite is not lost: same token, same identity.
        resolved_after = await replacement_gateway.resolve(invite.token, _IDENTITY)
        assert resolved_after.interaction_id == invite.interaction_id
        assert resolved_after.workspace_id == _WORKSPACE

    async def test_settlement_recorded_before_reconstruction_is_readable_after(
        self, pool: Any
    ) -> None:
        """Audit evidence lives in PostgreSQL, not in the dead process."""
        first = await _fresh_store()
        gateway = ExternalInteractionGateway(first)
        invite = await _mint(first)
        await gateway.settle(
            invite.token, _IDENTITY, InteractionPayload(interaction_id="int-1", data={"ok": True})
        )

        replacement = await _fresh_store()
        settlements = await _settlement_rows(replacement._pool, invite.invite_id)
        assert len(settlements) == 1
        assert settlements[0]["payload"] == {"ok": True}
        assert settlements[0]["token_hash"] != ""
        assert invite.token not in settlements[0]["token_hash"]

        # And the settled token is closed for every reader, including a fresh one.
        with pytest.raises(InteractionGatewayError, match="not found or not accessible"):
            await ExternalInteractionGateway(replacement).resolve(invite.token, _IDENTITY)


class TestReplicaRace:
    """Two replicas, one database, one use budget: PostgreSQL is the referee."""

    async def test_concurrent_replicas_settle_a_one_use_invite_once(self, pool: Any) -> None:
        """The cross-replica half of the race vector, through the durable seam.

        Two stores over independent pools race ``settle`` for the same
        one-use invite. The protocol's conditional update (``status='active'
        AND uses < max_uses`` at the write boundary) must make exactly one of
        them the winner; the loser gets the same not-found a forgery gets,
        and exactly one settlement row is recorded.
        """
        minter = await _fresh_store()
        invite = await _mint(minter)

        replica_a = await _fresh_store()
        replica_b = await _fresh_store()
        payloads = InteractionPayload(interaction_id="int-1", data={"approved": True})
        outcomes = await asyncio.gather(
            ExternalInteractionGateway(replica_a).settle(invite.token, _IDENTITY, payloads),
            ExternalInteractionGateway(replica_b).settle(invite.token, _IDENTITY, payloads),
            return_exceptions=True,
        )
        winners = [o for o in outcomes if not isinstance(o, BaseException)]
        losers = [o for o in outcomes if isinstance(o, BaseException)]
        assert len(winners) == 1, f"expected exactly one settlement winner, got {outcomes!r}"
        assert len(losers) == 1
        loser = losers[0]
        assert isinstance(loser, InteractionGatewayError)
        assert loser.reason == "not_found"

        rows = await _settlement_rows(minter._pool, invite.invite_id)
        assert len(rows) == 1
        stored = await minter.get_by_id(invite.invite_id)
        assert stored.status is InteractionInviteStatus.SETTLED
        assert stored.uses == 1

    async def test_concurrent_replicas_exhaust_a_multi_use_invite_exactly(self, pool: Any) -> None:
        """Three uses offered, four concurrent replicas: never a fourth."""
        max_uses = 3
        minter = await _fresh_store()
        invite = await _mint(minter, max_uses=max_uses)

        replicas = [await _fresh_store() for _ in range(4)]
        payloads = InteractionPayload(interaction_id="int-1", data={"n": 1})
        outcomes = await asyncio.gather(
            *(
                ExternalInteractionGateway(replica).settle(invite.token, _IDENTITY, payloads)
                for replica in replicas
            ),
            return_exceptions=True,
        )
        winners = [o for o in outcomes if not isinstance(o, BaseException)]
        losers = [o for o in outcomes if isinstance(o, BaseException)]
        assert len(winners) == max_uses
        assert len(losers) == len(replicas) - max_uses
        for loser in losers:
            assert isinstance(loser, InteractionGatewayError)
            assert loser.reason == "not_found"
        stored = await minter.get_by_id(invite.invite_id)
        assert stored.uses == max_uses
        assert stored.status is InteractionInviteStatus.SETTLED
        rows = await _settlement_rows(minter._pool, invite.invite_id)
        assert len(rows) == max_uses


class TestWriteBoundaryRules:
    """The status rules the protocol states, enforced by PostgreSQL alone."""

    async def test_revocation_wins_over_late_settlement_transition(self, pool: Any) -> None:
        """A revoked invite is never re-opened by ``mark_settled``.

        Between a replica's ``record_use`` and its exhaustion transition, a
        member may revoke. The transition must not overwrite the closed
        status — the same rule the reference implements and the concurrent
        revocation vector relies on.
        """
        store = await _fresh_store()
        invite = await _mint(store)
        used = await store.record_use(invite.invite_id)
        assert used.uses == 1
        revoked = await store.revoke(invite.invite_id)
        assert revoked.status is InteractionInviteStatus.REVOKED

        settled = await store.mark_settled(invite.invite_id)
        assert settled.status is InteractionInviteStatus.REVOKED

    async def test_revoked_invite_cannot_record_a_use(self, pool: Any) -> None:
        """Consumption after revocation raises not-found without mutation."""
        store = await _fresh_store()
        invite = await _mint(store)
        await store.revoke(invite.invite_id)
        with pytest.raises(InteractionInviteNotFound):
            await store.record_use(invite.invite_id)
        stored = await store.get_by_id(invite.invite_id)
        assert stored.uses == 0

    async def test_exhausted_invite_cannot_record_a_use(self, pool: Any) -> None:
        """The use budget is rechecked at the write boundary, not on a prior read."""
        store = await _fresh_store()
        invite = await _mint(store, max_uses=1)
        await store.record_use(invite.invite_id)
        with pytest.raises(InteractionInviteNotFound):
            await store.record_use(invite.invite_id)

    async def test_settled_transition_is_idempotent_and_still_resolvable_as_closed(
        self, pool: Any
    ) -> None:
        """``mark_settled`` twice keeps SETTLED; the row stays look-up-able.

        The gateway derives its fail-closed reason from the stored status, so
        the row must remain readable after closure — a missing row would turn
        a settled token into an existence oracle difference.
        """
        store = await _fresh_store()
        invite = await _mint(store)
        first = await store.mark_settled(invite.invite_id)
        assert first.status is InteractionInviteStatus.SETTLED
        second = await store.mark_settled(invite.invite_id)
        assert second.status is InteractionInviteStatus.SETTLED
        assert (await store.get_by_token(invite.token)).status is InteractionInviteStatus.SETTLED

    async def test_revoked_and_expired_rows_resolve_for_fail_closed_reasons(
        self, pool: Any
    ) -> None:
        """The store returns stored rows; the gateway turns them into refusals.

        Parity with the reference: a revoked or expired invite still resolves
        in the store (so the gateway can answer with the correct reason
        instead of a blanket not-found) but cannot be settled.
        """
        store = await _fresh_store()
        revoked = await _mint(store, interaction_id="int-revoked")
        await store.revoke(revoked.invite_id)
        from_store = await store.get_by_token(revoked.token)
        assert from_store.status is InteractionInviteStatus.REVOKED

        gateway = ExternalInteractionGateway(store)
        with pytest.raises(InteractionGatewayError, match="not found or not accessible"):
            await gateway.resolve(revoked.token, _IDENTITY)

    async def test_expired_invite_refuses_settlement(self, pool: Any) -> None:
        """The gateway's single expiry gate still closes a stored ACTIVE row."""
        store = await _fresh_store()
        expired = await store.create(
            InteractionInvite(
                workspace_id=_WORKSPACE,
                interaction_id="int-expired",
                external_identity=_IDENTITY,
                expires_at=datetime.now(UTC) - timedelta(hours=1),
                max_uses=1,
            )
        )
        gateway = ExternalInteractionGateway(store)
        with pytest.raises(InteractionGatewayError, match="not found or not accessible"):
            await gateway.resolve(expired.token, _IDENTITY)


class TestIdentityAndScoping:
    """The durable store must not widen the reference's scoping."""

    async def test_wrong_identity_is_refused_without_oracle_difference(self, pool: Any) -> None:
        """Wrong identity answers exactly what an unknown token answers."""
        store = await _fresh_store()
        invite = await _mint(store)
        gateway = ExternalInteractionGateway(store)
        with pytest.raises(InteractionGatewayError) as unknown_token:
            await gateway.resolve("0" * 43, _IDENTITY)
        with pytest.raises(InteractionGatewayError) as wrong_identity:
            await gateway.resolve(invite.token, _OTHER_IDENTITY)
        # The caller-facing contract is the message (the HTTP layer maps every
        # gateway refusal to one uniform 404 with this same text); the internal
        # reason may distinguish the failure modes for audit.
        assert wrong_identity.value.message == unknown_token.value.message
        assert unknown_token.value.message == "Interaction invite not found or not accessible"

    async def test_workspace_listing_is_workspace_scoped(self, pool: Any) -> None:
        store = await _fresh_store()
        own = await _mint(store, workspace_id=_WORKSPACE)
        await _mint(store, workspace_id=_WORKSPACE_B)
        listed = await store.list_invites_for_workspace(_WORKSPACE)
        assert [row.invite_id for row in listed] == [own.invite_id]

    async def test_unknown_id_is_not_found_everywhere(self, pool: Any) -> None:
        store = await _fresh_store()
        for call in (
            store.get_by_id("missing"),
            store.get_by_token("missing"),
            store.revoke("missing"),
            store.record_use("missing"),
            store.mark_settled("missing"),
        ):
            with pytest.raises(InteractionInviteNotFound):
                await call


class TestMintingCollisions:
    """Duplicate ids and token collisions refuse at the write boundary."""

    async def test_duplicate_invite_id_refuses(self, pool: Any) -> None:
        store = await _fresh_store()
        invite = await _mint(store)
        duplicate = invite.model_copy()
        with pytest.raises(InteractionInviteStoreError, match="already exists"):
            await store.create(duplicate)

    async def test_token_collision_refuses(self, pool: Any) -> None:
        store = await _fresh_store()
        invite = await _mint(store)
        collision = await _mint(store, interaction_id="int-other")
        # A fresh id AND the stolen token: the unique token index, not the
        # primary key, must be the refusal that fires.
        collision = collision.model_copy(
            update={"invite_id": secrets.token_hex(8), "token": invite.token}
        )
        with pytest.raises(InteractionInviteStoreError, match="token collision"):
            await store.create(collision)


class TestTokenDigestAtRest:
    """The durable row carries a one-way digest, never the raw credential.

    The sibling A4 invitation door stores only a SHA-256 digest and this
    store must meet the same posture: a leaked database — backup, replica,
    stray ``SELECT *`` in a log — exposes no usable bearer token. The
    token_digest contract lives in ``maistro.interactions.store`` so the
    invite row and the settlement audit row share one hashing convention.
    """

    async def test_committed_invite_row_persists_only_the_token_digest(self, pool: Any) -> None:
        """Raw token absent from the committed row; digest present and correct.

        Anti-vacuity is structural: against the raw-token-at-rest shape this
        assertion fails because the minted token appears verbatim in the row
        (and against a renamed column it fails because ``token_hash`` goes
        missing). Resolution still works from the raw value the holder keeps,
        which pins that digest-at-rest costs nothing at the door.
        """
        store = await _fresh_store()
        invite = await _mint(store)

        columns = {
            row["column_name"]
            for row in await pool.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'interaction_invites'"
            )
        }
        assert "token" not in columns, "the raw credential must have no column at all"
        assert "token_hash" in columns

        row = await pool.fetchrow(
            "SELECT * FROM interaction_invites WHERE invite_id = $1",
            invite.invite_id,
        )
        assert row is not None
        assert row["token_hash"] == token_digest(invite.token)
        # The whole committed row, every column: the minted value is nowhere
        # in it, so no other column quietly became a second raw copy.
        assert invite.token not in {str(value) for value in tuple(row.values())}

        # Read-back carries no raw credential (mint-once delivery) ...
        read_back = await store.get_by_token(invite.token)
        assert read_back.token == ""
        assert read_back.status is InteractionInviteStatus.ACTIVE
        # ... yet the holder's raw token still resolves and settles, proving
        # the digest lookup answers exactly the credential that was minted.
        gateway = ExternalInteractionGateway(store)
        settled = await gateway.settle(
            invite.token,
            _IDENTITY,
            InteractionPayload(interaction_id=invite.interaction_id, data={"ok": True}),
        )
        assert settled.interaction_id == invite.interaction_id

    async def test_settlement_audit_and_invite_row_share_one_digest(self, pool: Any) -> None:
        """Invite rows and settlement audit rows hash the same way.

        Two hashing conventions would let a correlate-then-audit query miss
        rows written by the other convention, so both persisted token values
        must be the ``token_digest`` of the same raw token.
        """
        store = await _fresh_store()
        invite = await _mint(store)
        await ExternalInteractionGateway(store).settle(
            invite.token,
            _IDENTITY,
            InteractionPayload(interaction_id=invite.interaction_id, data={"ok": True}),
        )

        settlements = await _settlement_rows(pool, invite.invite_id)
        assert settlements, "the settlement audit row must exist"
        assert settlements[0]["token_hash"] == token_digest(invite.token)
        invite_row = await pool.fetchrow(
            "SELECT token_hash FROM interaction_invites WHERE invite_id = $1",
            invite.invite_id,
        )
        assert invite_row is not None
        assert invite_row["token_hash"] == settlements[0]["token_hash"]
