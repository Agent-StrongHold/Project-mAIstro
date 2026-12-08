"""SQLite persistence for referral attribution (#2717)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.runs.evidence_json import json_of, model_of
from maistro.sqlite_schema import serialized_schema_upgrade
from maistro.workspaces.referral_attribution.model import (
    AttributionStatus,
    ReferralAttribution,
)
from maistro.workspaces.referral_attribution.store import AttributionNotFound

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS referral_attribution (
    attribution_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    referrer_id TEXT NOT NULL,
    referral_token TEXT NOT NULL,
    status TEXT NOT NULL,
    provenance_at TEXT NOT NULL,
    attributed_at TEXT,
    expires_at TEXT,
    policy_version TEXT NOT NULL,
    payload TEXT NOT NULL
)
"""

_INDEXES = [
    # Exactly one eligible attribution per customer per tenant.
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_referral_attribution_customer_unique"
    " ON referral_attribution (tenant_id, customer_id)",
    "CREATE INDEX IF NOT EXISTS idx_referral_attribution_referrer"
    " ON referral_attribution (tenant_id, referrer_id)",
    "CREATE INDEX IF NOT EXISTS idx_referral_attribution_token"
    " ON referral_attribution (tenant_id, referral_token)",
]


def _iso(moment: datetime) -> str:
    value = moment if moment.utcoffset() is not None else moment.replace(tzinfo=UTC)
    return value.isoformat()


class SqliteReferralAttributionStore:
    """Durable twin of :class:`InMemoryReferralAttributionStore`."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._operation_lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        async with self._operation_lock, serialized_schema_upgrade(self._conn):
            await self._conn.execute(_SCHEMA)
            for index in _INDEXES:
                await self._conn.execute(index)

    async def record_provenance(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        referrer_id: str,
        referral_token: str,
        provenance_at: datetime | None = None,
        expires_at: datetime | None = None,
        policy_version: str | None = None,
    ) -> ReferralAttribution:
        async with self._operation_lock:
            existing = await self._get_attribution(tenant_id, customer_id)
            if existing is not None:
                return existing

            provenance_at = provenance_at or datetime.now(UTC)
            record = ReferralAttribution(
                tenant_id=tenant_id,
                customer_id=customer_id,
                referrer_id=referrer_id,
                referral_token=referral_token,
                status=AttributionStatus.PROVENANCE,
                provenance_at=provenance_at,
                attributed_at=None,
                expires_at=expires_at,
                policy_version=policy_version
                or ReferralAttribution.model_fields["policy_version"].default,
            )
            await self._insert(record)
            await self._conn.commit()
            return record

    async def get_attribution(self, tenant_id: str, customer_id: str) -> ReferralAttribution | None:
        async with self._operation_lock:
            return await self._get_attribution(tenant_id, customer_id)

    async def set_attributed(
        self,
        tenant_id: str,
        customer_id: str,
        *,
        attributed_at: datetime | None = None,
    ) -> ReferralAttribution:
        async with self._operation_lock:
            record = await self._get_attribution(tenant_id, customer_id)
            if record is None:
                raise AttributionNotFound(f"{tenant_id}/{customer_id}")
            if record.status is AttributionStatus.ATTRIBUTED:
                return record

            updated = record.model_copy(
                update={
                    "status": AttributionStatus.ATTRIBUTED,
                    "attributed_at": attributed_at or datetime.now(UTC),
                }
            )
            await self._update(updated)
            await self._conn.commit()
            return updated

    async def _get_attribution(
        self, tenant_id: str, customer_id: str
    ) -> ReferralAttribution | None:
        cursor = await self._conn.execute(
            "SELECT payload FROM referral_attribution WHERE tenant_id = ? AND customer_id = ?",
            (tenant_id, customer_id),
        )
        row = await cursor.fetchone()
        await cursor.close()
        # aiosqlite returns tuples by default; the single selected column is
        # ``payload`` at index 0. We avoid setting ``row_factory`` on the
        # shared connection (see sqlite_learnings.py / sqlite_episodic.py).
        return model_of(ReferralAttribution, row[0]) if row is not None else None

    async def _insert(self, record: ReferralAttribution) -> None:
        await self._conn.execute(
            """INSERT INTO referral_attribution
                (attribution_id, tenant_id, customer_id, referrer_id, referral_token,
                 status, provenance_at, attributed_at, expires_at, policy_version, payload)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            self._row_values(record),
        )

    async def _update(self, record: ReferralAttribution) -> None:
        await self._conn.execute(
            """UPDATE referral_attribution
                  SET status = ?, attributed_at = ?, expires_at = ?, payload = ?
                WHERE attribution_id = ?""",
            (
                record.status.value,
                _iso(record.attributed_at) if record.attributed_at is not None else None,
                _iso(record.expires_at) if record.expires_at is not None else None,
                json_of(record),
                record.attribution_id,
            ),
        )

    def _row_values(self, record: ReferralAttribution) -> tuple[Any, ...]:
        return (
            record.attribution_id,
            record.tenant_id,
            record.customer_id,
            record.referrer_id,
            record.referral_token,
            record.status.value,
            _iso(record.provenance_at),
            _iso(record.attributed_at) if record.attributed_at is not None else None,
            _iso(record.expires_at) if record.expires_at is not None else None,
            record.policy_version,
            json_of(record),
        )
