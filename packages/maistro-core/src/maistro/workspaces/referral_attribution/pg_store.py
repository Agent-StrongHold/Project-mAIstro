"""PostgreSQL persistence for referral attribution (#2717).

Alembic migration ``076_referral_attribution`` owns the table's DDL for
managed deployments; ``ensure_referral_attribution_schema`` mirrors that DDL
so wiring can bring a database that has not run ``alembic upgrade head`` yet
up to the schema the store needs — the same "wiring creates the schema it
needs" contract the Goal (#1572) and event stores ship. The agreement between
the two is compared against a real server's catalogue by
``tests/workspaces/referral_attribution/test_referral_pg_schema_agreement.py``,
so the duplicated DDL cannot drift silently.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from maistro.runs.evidence_json import json_of, model_of
from maistro.workspaces.referral_attribution.model import (
    AttributionStatus,
    ReferralAttribution,
)
from maistro.workspaces.referral_attribution.store import AttributionNotFound

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

#: Tables the PostgreSQL referral-attribution store needs before it may be
#: selected. Migration ``076_referral_attribution`` owns them for managed
#: deployments; ``ensure_referral_attribution_schema`` creates the same set
#: at wiring time for databases that have not run the chain yet.
REFERRAL_ATTRIBUTION_PG_TABLES: Final = ("referral_attribution",)

#: The referral_attribution DDL, mirroring
#: ``alembic/versions/076_referral_attribution.py`` statement for statement.
#: Written out rather than imported on purpose — a migration must keep
#: creating what it created on the day it ran, so it cannot import live
#: application code (see ``ensure_goal_schema`` for the same reasoning).
_PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS referral_attribution (
    attribution_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    referrer_id TEXT NOT NULL,
    referral_token TEXT NOT NULL,
    status TEXT NOT NULL,
    provenance_at TIMESTAMPTZ NOT NULL,
    attributed_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    policy_version TEXT NOT NULL,
    payload JSONB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_referral_attribution_customer_unique
    ON referral_attribution (tenant_id, customer_id);
CREATE INDEX IF NOT EXISTS idx_referral_attribution_referrer
    ON referral_attribution (tenant_id, referrer_id);
CREATE INDEX IF NOT EXISTS idx_referral_attribution_token
    ON referral_attribution (tenant_id, referral_token);
"""

#: Namespace for the referral-attribution bootstrap advisory lock. Arbitrary
#: but fixed, and distinct from the event stores' ``0x6D61_6973``, Goals'
#: ``0x676F_616C``, the working log's ``0x776F_726B`` and the audit store's
#: ``0x6D61_6175``: any two processes running
#: ``ensure_referral_attribution_schema`` must pick the same number, and no
#: unrelated advisory lock in this database should pick it either.
_SCHEMA_LOCK_KEY = 0x7265_6665  # "refe"


async def ensure_referral_attribution_schema(pool: asyncpg.Pool) -> None:
    """Create the referral_attribution table when the database lacks it.

    Idempotent, and safe to call concurrently: the DDL runs inside a
    transaction holding a fixed advisory lock, so two replicas bootstrapping
    the same database serialise instead of racing on ``CREATE TABLE``.
    """
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_KEY)
        await conn.execute(_PG_SCHEMA)


class PgReferralAttributionStore:
    """Durable twin of :class:`InMemoryReferralAttributionStore` over PostgreSQL."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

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
        async with self._pool.acquire() as conn, conn.transaction():
            # The unique index on (tenant_id, customer_id) makes the insert
            # the serialization point: concurrent callers with the same
            # customer cannot both win, and the returned row is the winner.
            existing_payload = await conn.fetchval(
                """INSERT INTO referral_attribution
                    (attribution_id, tenant_id, customer_id, referrer_id, referral_token,
                     status, provenance_at, attributed_at, expires_at, policy_version, payload)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::jsonb)
                   ON CONFLICT (tenant_id, customer_id) DO UPDATE SET tenant_id = EXCLUDED.tenant_id
                   RETURNING payload""",
                record.attribution_id,
                record.tenant_id,
                record.customer_id,
                record.referrer_id,
                record.referral_token,
                record.status.value,
                record.provenance_at,
                record.attributed_at,
                record.expires_at,
                record.policy_version,
                json_of(record),
            )
        return model_of(ReferralAttribution, existing_payload)

    async def get_attribution(self, tenant_id: str, customer_id: str) -> ReferralAttribution | None:
        async with self._pool.acquire() as conn:
            payload = await conn.fetchval(
                "SELECT payload FROM referral_attribution WHERE tenant_id = $1 AND customer_id = $2",
                tenant_id,
                customer_id,
            )
        return model_of(ReferralAttribution, payload) if payload is not None else None

    async def set_attributed(
        self,
        tenant_id: str,
        customer_id: str,
        *,
        attributed_at: datetime | None = None,
    ) -> ReferralAttribution:
        attributed_at = attributed_at or datetime.now(UTC)
        async with self._pool.acquire() as conn, conn.transaction():
            payload = await conn.fetchval(
                "SELECT payload FROM referral_attribution WHERE tenant_id = $1 AND customer_id = $2 FOR UPDATE",
                tenant_id,
                customer_id,
            )
            if payload is None:
                raise AttributionNotFound(f"{tenant_id}/{customer_id}")
            record = model_of(ReferralAttribution, payload)
            if record.status is AttributionStatus.ATTRIBUTED:
                return record
            updated = record.model_copy(
                update={
                    "status": AttributionStatus.ATTRIBUTED,
                    "attributed_at": attributed_at,
                }
            )
            await conn.execute(
                """UPDATE referral_attribution
                      SET status = $1, attributed_at = $2, payload = $3::text::jsonb
                    WHERE tenant_id = $4 AND customer_id = $5""",
                updated.status.value,
                updated.attributed_at,
                json_of(updated),
                tenant_id,
                customer_id,
            )
        return updated
