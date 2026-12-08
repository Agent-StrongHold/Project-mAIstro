"""Durable SQLite twin for referral attribution (#2717)."""

from __future__ import annotations

from datetime import UTC, datetime

import aiosqlite
import pytest

from maistro.workspaces.referral_attribution import (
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
