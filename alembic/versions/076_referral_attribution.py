"""Durable privacy-safe referral attribution (M7-B5, #2717).

Revision ID: 076
Revises: 075

Adds ``referral_attribution`` to PostgreSQL deployments. SQLite deployments
get the same table from
``maistro.workspaces.referral_attribution.sqlite_store.SqliteReferralAttributionStore.ensure_schema``,
so the two backends stay in sync. Numbered 076 because 074 and 075 were
already landed on develop.

The table stores only opaque identifiers (``customer_id``, ``referrer_id``,
``referral_token``) and policy metadata; no PII or protected customer payload
is copied here. A unique index on ``(tenant_id, customer_id)`` enforces one
eligible attribution per customer and makes concurrent attribution attempts
idempotent.
"""

from __future__ import annotations

from alembic import op

revision = "076"
down_revision = "075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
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
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_referral_attribution_customer_unique
        ON referral_attribution (tenant_id, customer_id)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_referral_attribution_referrer
        ON referral_attribution (tenant_id, referrer_id)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_referral_attribution_token
        ON referral_attribution (tenant_id, referral_token)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_referral_attribution_token")
    op.execute("DROP INDEX IF EXISTS idx_referral_attribution_referrer")
    op.execute("DROP INDEX IF EXISTS idx_referral_attribution_customer_unique")
    op.execute("DROP TABLE IF EXISTS referral_attribution")
