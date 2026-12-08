"""PostgreSQL persistence for referral attribution (#2717)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from maistro.runs.evidence_json import json_of, model_of
from maistro.workspaces.referral_attribution.model import (
    AttributionStatus,
    ReferralAttribution,
)
from maistro.workspaces.referral_attribution.store import AttributionNotFound

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg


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
