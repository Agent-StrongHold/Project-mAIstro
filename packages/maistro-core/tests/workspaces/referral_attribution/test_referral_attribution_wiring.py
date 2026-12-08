"""The referral-attribution store is wired, selected by backend, and exposed
by the shipped Container (#2717).

"Composed in production rather than only in tests" is the acceptance criterion
the store cannot prove about itself: a durable referral ledger nothing
constructs is a library, not composition. So this file proves three claims:

* **Backend selection** — `wire_referral_attribution_store` picks the durable
  twin over the SQLite pool the deployment already has, and the PostgreSQL
  store over a pool whose database has not run `alembic upgrade head` yet:
  the missing migration-076 table is created at wiring
  (`ensure_referral_attribution_schema`, the event stores' "wiring creates
  the schema it needs" contract). No database at all means the in-memory
  reference — loudly, since referral provenance that dies with the process
  is not the durable attribution the M7 epic asks for.
* **Container exposure** — `create_container` (the one composition Hive's
  adapter and maistro-server's main() both call) exposes
  `referral_attribution_store` on the container's own backend, not a private
  instance.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import UTC, datetime

import pytest

from maistro.container import create_container
from maistro.testing.postgres import postgres_dsn
from maistro.types.config import AgentConfig
from maistro.workspaces.referral_attribution import (
    AttributionStatus,
    InMemoryReferralAttributionStore,
    ReferralAttributionService,
)
from maistro.workspaces.referral_attribution.pg_store import (
    REFERRAL_ATTRIBUTION_PG_TABLES,
)
from maistro.workspaces.referral_attribution.wiring import wire_referral_attribution_store


async def test_container_exposes_the_referral_attribution_store() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    assert container.referral_attribution_store is not None, (
        "container.referral_attribution_store is not wired"
    )


async def test_wire_referral_attribution_selects_sqlite_over_a_sqlite_pool(
    tmp_path,
) -> None:
    import aiosqlite

    from maistro.workspaces.referral_attribution.sqlite_store import (
        SqliteReferralAttributionStore,
    )

    conn = await aiosqlite.connect(tmp_path / "referral.db")
    try:
        store = await wire_referral_attribution_store(conn)
        assert isinstance(store, SqliteReferralAttributionStore)
        # ensure_schema ran: the store works immediately after wiring.
        service = ReferralAttributionService(store)
        await service.record_interaction(
            tenant_id="tenant-1",
            customer_id="customer-a",
            customer_owner_id="owner-a",
            referrer_id="referrer-1",
            referral_token="token-wired",
        )
        attributed = await service.record_acquisition(
            tenant_id="tenant-1", customer_id="customer-a"
        )
        assert attributed.status is AttributionStatus.ATTRIBUTED
    finally:
        await conn.close()


async def test_wire_referral_attribution_falls_back_to_memory_loudly(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        store = await wire_referral_attribution_store(None)
    assert isinstance(store, InMemoryReferralAttributionStore)
    assert any("#2717" in record.message for record in caplog.records), (
        "an in-process referral ledger must name the durability cost"
    )


class _RecordingPool:
    """Answer only the PostgreSQL bootstrap path; never substitute storage.

    `ensure_referral_attribution_schema` acquires a connection, opens a
    transaction, takes the advisory lock and executes the DDL — this double
    records exactly those statements and nothing else, so the test can pin
    what wiring ran without a live server.
    """

    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, sql: str, *args: object) -> None:
        self.statements.append(sql)

    def acquire(self):
        @contextlib.asynccontextmanager
        async def _conn():
            yield self

        return _conn()

    def transaction(self):
        @contextlib.asynccontextmanager
        async def _tx():
            yield

        return _tx()


@pytest.fixture(params=[False, True], ids=["no-sqlite", "sqlite-available"])
async def optional_sqlite(request, tmp_path):
    if not request.param:
        yield None
        return
    import aiosqlite

    async with aiosqlite.connect(tmp_path / "fallback.db") as conn:
        yield conn


async def test_wire_referral_attribution_creates_the_schema_an_unmigrated_pg_pool_needs(
    optional_sqlite,
) -> None:
    """A pool that never ran `alembic upgrade head` gets its table here.

    The Container must come up on a database without the migration-076 table —
    the durable-events contract — and referral attribution must stay on the
    durable PostgreSQL the deployment selected, never fall back to SQLite or
    memory. So wiring creates the schema (advisory-locked, like every
    concurrent bootstrap path) and selects the durable store.
    """
    from maistro.workspaces.referral_attribution.pg_store import (
        PgReferralAttributionStore,
    )

    pool = _RecordingPool()
    store = await wire_referral_attribution_store(optional_sqlite, pg_pool=pool)

    assert isinstance(store, PgReferralAttributionStore)
    assert any("pg_advisory_xact_lock" in sql for sql in pool.statements), (
        "concurrent bootstrap must serialise on the advisory lock"
    )
    ddl = "\n".join(pool.statements)
    for table in REFERRAL_ATTRIBUTION_PG_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in ddl
    if optional_sqlite is not None:
        async with optional_sqlite.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ) as cursor:
            assert await cursor.fetchall() == [], (
                "a PostgreSQL pool must not initialize a SQLite fallback store"
            )


@pytest.mark.skipif(
    not postgres_dsn(),
    reason="MAISTRO_TEST_PG_DSN is unset; bringing a bare database up needs a real server",
)
async def test_wiring_brings_a_bare_database_up_with_the_referral_schema() -> None:
    """Against a real server: a database that never ran the chain comes up.

    Same shape as the Goal wiring test: wire on a throwaway database of its
    own so no migrated database is touched, then record and attribute a
    referral through the store wiring answered with — durable table, not a
    refusal, not a second backend.
    """
    import uuid

    asyncpg = pytest.importorskip("asyncpg")
    psycopg = pytest.importorskip("psycopg")

    from maistro.workspaces.referral_attribution.pg_store import (
        PgReferralAttributionStore,
    )

    dsn = postgres_dsn()
    base = dsn.rsplit("/", 1)[0]
    name = f"referral_wiring_{uuid.uuid4().hex[:12]}"
    bare = f"{base}/{name}"
    # Admin over the existing test database (a URL without one would connect
    # to a database named after the user): CREATE DATABASE needs autocommit.
    with psycopg.connect(dsn, autocommit=True) as admin:  # type: ignore[arg-type]
        admin.execute(f'CREATE DATABASE "{name}"')  # type: ignore[union-attr]
    try:
        pool = await asyncpg.create_pool(bare, min_size=1, max_size=2)
        try:
            store = await wire_referral_attribution_store(None, pg_pool=pool)
            assert isinstance(store, PgReferralAttributionStore)
            service = ReferralAttributionService(store)
            await service.record_interaction(
                tenant_id="tenant-1",
                customer_id="customer-a",
                customer_owner_id="owner-a",
                referrer_id="referrer-1",
                referral_token="token-ddl",
                interacted_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
            attributed = await service.record_acquisition(
                tenant_id="tenant-1",
                customer_id="customer-a",
                acquired_at=datetime(2026, 1, 5, tzinfo=UTC),
            )
            assert attributed.status is AttributionStatus.ATTRIBUTED
            # Durable: the row is in the table wiring created, not in memory.
            rows = await pool.fetch(
                "SELECT status FROM referral_attribution WHERE tenant_id = 'tenant-1'"
            )
            assert [row["status"] for row in rows] == [AttributionStatus.ATTRIBUTED.value]
        finally:
            await pool.close()
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:  # type: ignore[arg-type]
            admin.execute(f'DROP DATABASE "{name}"')  # type: ignore[union-attr]


@pytest.mark.skipif(
    not postgres_dsn(),
    reason="MAISTRO_TEST_PG_DSN is unset; the PostgreSQL degenerate paths need a real server",
)
async def test_pg_set_attributed_without_provenance_is_refused() -> None:
    """Degenerate half of the PostgreSQL store contract: promoting a customer
    that never recorded provenance is a refusal, not a silent create."""
    asyncpg = pytest.importorskip("asyncpg")
    from maistro.workspaces.referral_attribution.pg_store import (
        PgReferralAttributionStore,
    )
    from maistro.workspaces.referral_attribution.store import AttributionNotFound

    pool = await asyncpg.create_pool(postgres_dsn(), min_size=1, max_size=2)
    try:
        store = PgReferralAttributionStore(pool)
        with pytest.raises(AttributionNotFound):
            await store.set_attributed("tenant-pg", "customer-missing")
    finally:
        await pool.close()


@pytest.mark.skipif(
    not postgres_dsn(),
    reason="MAISTRO_TEST_PG_DSN is unset; the PostgreSQL degenerate paths need a real server",
)
async def test_pg_set_attributed_is_idempotent_at_the_store() -> None:
    """A repeated promotion over PostgreSQL returns the winning row unchanged:
    the service shields its own second acquisition, so the store-level twin of
    the idempotency contract is pinned directly, against a real server."""
    import uuid

    asyncpg = pytest.importorskip("asyncpg")
    from datetime import UTC, datetime

    from maistro.workspaces.referral_attribution.pg_store import (
        PgReferralAttributionStore,
    )

    pool = await asyncpg.create_pool(postgres_dsn(), min_size=1, max_size=2)
    try:
        store = PgReferralAttributionStore(pool)
        tenant = f"tenant-pg-{uuid.uuid4().hex[:8]}"
        moment = datetime(2026, 6, 1, tzinfo=UTC)
        await store.record_provenance(
            tenant_id=tenant,
            customer_id="customer-a",
            referrer_id="referrer-1",
            referral_token="token-twice",
            provenance_at=moment,
        )
        first = await store.set_attributed(tenant, "customer-a", attributed_at=moment)
        second = await store.set_attributed(tenant, "customer-a", attributed_at=moment)
        assert second.attribution_id == first.attribution_id
        assert second.attributed_at == first.attributed_at
        assert second.status is AttributionStatus.ATTRIBUTED
    finally:
        await pool.close()


async def test_container_reads_its_wired_store_back_through_the_service_seam() -> None:
    """The container's own seam is the acceptance authority over the store it wired.

    A field nobody reads is wiring that does nothing — the defect
    `scripts/check-wiring-reads.py` exists to keep visible — so this pins the
    reader side too: `container.referral_attribution` is a
    `ReferralAttributionService` over `container.referral_attribution_store`,
    and a promotion through the seam is visible to the store the container
    holds, not to a private instance built beside it.
    """
    container = await create_container(AgentConfig(router_api_key="test-key"))

    service = container.referral_attribution
    assert isinstance(service, ReferralAttributionService)

    await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-seam",
        interacted_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    attributed = await service.record_acquisition(
        tenant_id="tenant-1",
        customer_id="customer-a",
        acquired_at=datetime(2026, 6, 5, tzinfo=UTC),
    )
    assert attributed.status is AttributionStatus.ATTRIBUTED

    persisted = await container.referral_attribution_store.get_attribution("tenant-1", "customer-a")
    assert persisted is not None
    assert persisted.attribution_id == attributed.attribution_id
    assert persisted.status is AttributionStatus.ATTRIBUTED
