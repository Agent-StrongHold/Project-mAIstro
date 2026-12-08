"""Durable SQLite twin for referral attribution (#2717)."""

from __future__ import annotations

from datetime import UTC, datetime

import aiosqlite
import pytest

from maistro.workspaces.referral_attribution import (
    AttributionNotFound,
    AttributionStatus,
    ReferralAttributionService,
)
from maistro.workspaces.referral_attribution.sqlite_store import (
    SqliteReferralAttributionStore,
)


@pytest.fixture
async def sqlite_service(tmp_path):
    path = tmp_path / "referral.db"
    conn = await aiosqlite.connect(path)
    store = SqliteReferralAttributionStore(conn)
    await store.ensure_schema()
    try:
        yield ReferralAttributionService(store)
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_sqlite_store_round_trips_provenance_and_attribution(sqlite_service) -> None:
    service = sqlite_service
    provenance = await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-sqlite",
        interacted_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    assert provenance.status is AttributionStatus.PROVENANCE

    attributed = await service.record_acquisition(
        tenant_id="tenant-1",
        customer_id="customer-a",
        acquired_at=datetime(2026, 6, 5, tzinfo=UTC),
    )
    assert attributed.status is AttributionStatus.ATTRIBUTED
    assert attributed.referrer_id == "referrer-1"
    assert attributed.referral_token == "token-sqlite"


@pytest.mark.asyncio
async def test_sqlite_store_survives_connection_restart(tmp_path) -> None:
    path = tmp_path / "referral.db"

    async with aiosqlite.connect(path) as conn:
        store = SqliteReferralAttributionStore(conn)
        await store.ensure_schema()
        service = ReferralAttributionService(store)
        await service.record_interaction(
            tenant_id="tenant-1",
            customer_id="customer-a",
            customer_owner_id="owner-a",
            referrer_id="referrer-1",
            referral_token="token-survive",
        )
        await service.record_acquisition(tenant_id="tenant-1", customer_id="customer-a")

    async with aiosqlite.connect(path) as conn:
        store = SqliteReferralAttributionStore(conn)
        await store.ensure_schema()
        service = ReferralAttributionService(store)
        fetched = await service._store.get_attribution("tenant-1", "customer-a")
        assert fetched is not None
        assert fetched.status is AttributionStatus.ATTRIBUTED
        assert fetched.referrer_id == "referrer-1"


@pytest.mark.asyncio
async def test_sqlite_record_provenance_replay_returns_the_existing_row(tmp_path) -> None:
    """Degenerate half of the idempotency contract on the durable twin: a
    repeated invite over the same database returns the row already recorded,
    not a second one.
    """
    async with aiosqlite.connect(tmp_path / "replay.db") as conn:
        store = SqliteReferralAttributionStore(conn)
        await store.ensure_schema()
        moment = datetime(2026, 6, 1, tzinfo=UTC)
        first = await store.record_provenance(
            tenant_id="tenant-1",
            customer_id="customer-a",
            referrer_id="referrer-1",
            referral_token="token-first",
            provenance_at=moment,
        )
        replay = await store.record_provenance(
            tenant_id="tenant-1",
            customer_id="customer-a",
            referrer_id="referrer-2",
            referral_token="token-second",
            provenance_at=moment,
        )
        assert replay.attribution_id == first.attribution_id
        assert replay.referrer_id == "referrer-1"


@pytest.mark.asyncio
async def test_sqlite_set_attributed_without_provenance_is_refused(tmp_path) -> None:
    async with aiosqlite.connect(tmp_path / "missing.db") as conn:
        store = SqliteReferralAttributionStore(conn)
        await store.ensure_schema()
        with pytest.raises(AttributionNotFound):
            await store.set_attributed("tenant-1", "customer-a")


@pytest.mark.asyncio
async def test_sqlite_set_attributed_is_idempotent_at_the_store(tmp_path) -> None:
    """A repeated promotion over SQLite returns the winning row unchanged,
    the store-level twin of the in-memory contract.
    """
    async with aiosqlite.connect(tmp_path / "twice.db") as conn:
        store = SqliteReferralAttributionStore(conn)
        await store.ensure_schema()
        moment = datetime(2026, 6, 1, tzinfo=UTC)
        await store.record_provenance(
            tenant_id="tenant-1",
            customer_id="customer-a",
            referrer_id="referrer-1",
            referral_token="token-twice",
            provenance_at=moment,
        )
        first = await store.set_attributed("tenant-1", "customer-a", attributed_at=moment)
        second = await store.set_attributed("tenant-1", "customer-a", attributed_at=moment)
        assert second.attribution_id == first.attribution_id
        assert second.attributed_at == first.attributed_at
        assert second.status is AttributionStatus.ATTRIBUTED


@pytest.mark.asyncio
async def test_a_second_connection_returns_the_first_writers_provenance(tmp_path) -> None:
    """Two stores over two connections to one file: one provenance survives.

    The instance lock cannot serialise a second connection, so the unique
    ``(tenant_id, customer_id)`` index has to. The interleaving is injected
    rather than raced — `gather` over two connections would only sometimes
    land both reads before either write — by making the loser's second store
    commit the winner's row between the loser's read and its insert. Before
    `INSERT OR IGNORE` the loser raised `IntegrityError` here instead of
    returning the row already recorded (PR #2732 review).
    """
    path = tmp_path / "shared-provenance.db"
    moment = datetime(2026, 6, 1, tzinfo=UTC)
    conn_loser = await aiosqlite.connect(path)
    conn_winner = await aiosqlite.connect(path)
    try:
        loser = SqliteReferralAttributionStore(conn_loser)
        winner = SqliteReferralAttributionStore(conn_winner)
        await loser.ensure_schema()
        await winner.ensure_schema()

        kwargs = {
            "tenant_id": "tenant-1",
            "customer_id": "customer-a",
            "provenance_at": moment,
        }
        read = loser._get_attribution
        winner_writes_next = True

        async def read_then_let_the_other_connection_win(tenant_id, customer_id):
            nonlocal winner_writes_next
            row = await read(tenant_id, customer_id)
            if winner_writes_next:
                winner_writes_next = False
                await winner.record_provenance(
                    **kwargs, referrer_id="referrer-winner", referral_token="token-winner"
                )
            return row

        loser._get_attribution = read_then_let_the_other_connection_win  # type: ignore[method-assign]
        returned = await loser.record_provenance(
            **kwargs, referrer_id="referrer-loser", referral_token="token-loser"
        )

        persisted = await winner.get_attribution("tenant-1", "customer-a")
        assert persisted is not None
        assert returned.attribution_id == persisted.attribution_id
        assert returned.referral_token == "token-winner", (
            "the loser must return the persisted winner, not the row it built"
        )
        rows = await conn_winner.execute("SELECT COUNT(*) FROM referral_attribution")
        assert (await rows.fetchone())[0] == 1
    finally:
        await conn_loser.close()
        await conn_winner.close()


@pytest.mark.asyncio
async def test_a_second_connection_cannot_overwrite_the_first_attribution(tmp_path) -> None:
    """Concurrent acquisitions over two connections agree on one moment.

    The same read/write race in `set_attributed` used to let the second
    promoter overwrite the first attribution timestamp and return a different
    result. The conditional promotion makes the first writer's row the answer
    both callers get.
    """
    path = tmp_path / "shared-attribution.db"
    provenance_at = datetime(2026, 6, 1, tzinfo=UTC)
    first_acquisition = datetime(2026, 6, 5, tzinfo=UTC)
    second_acquisition = datetime(2026, 6, 9, tzinfo=UTC)
    conn_late = await aiosqlite.connect(path)
    conn_early = await aiosqlite.connect(path)
    try:
        late = SqliteReferralAttributionStore(conn_late)
        early = SqliteReferralAttributionStore(conn_early)
        await late.ensure_schema()
        await early.record_provenance(
            tenant_id="tenant-1",
            customer_id="customer-a",
            referrer_id="referrer-1",
            referral_token="token-race",
            provenance_at=provenance_at,
        )

        read = late._get_attribution
        early_promotes_next = True

        async def read_then_let_the_other_connection_promote(tenant_id, customer_id):
            nonlocal early_promotes_next
            row = await read(tenant_id, customer_id)
            if early_promotes_next:
                early_promotes_next = False
                await early.set_attributed(
                    "tenant-1", "customer-a", attributed_at=first_acquisition
                )
            return row

        late._get_attribution = read_then_let_the_other_connection_promote  # type: ignore[method-assign]
        returned = await late.set_attributed(
            "tenant-1", "customer-a", attributed_at=second_acquisition
        )

        assert returned.status is AttributionStatus.ATTRIBUTED
        assert returned.attributed_at == first_acquisition, (
            "the first acquisition moment is the one that survives"
        )
        persisted = await early.get_attribution("tenant-1", "customer-a")
        assert persisted is not None
        assert persisted.attributed_at == first_acquisition
    finally:
        await conn_late.close()
        await conn_early.close()
