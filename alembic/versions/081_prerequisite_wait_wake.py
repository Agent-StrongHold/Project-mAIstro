"""Persist the prerequisite wait/wake registry (#3104).

Revision ID: 081
Revises: 080

Adds ``prerequisite_waits`` to PostgreSQL deployments. SQLite deployments
create the identical table via
``maistro.backlog.prereq_gate_sqlite.SqlitePrereqGate.ensure_schema``.

The registry is the durable half of deduplicated shared prerequisites: when
several workers need the same scoped prerequisite, one claim and one canonical
admission happen on the generic backlog, and every requester's wait is woken
with evidence recorded exactly once. The partial unique index on
``(item_id, waiter) WHERE status = 'open'`` enforces at the database level
that a waiter cannot fork its open wait into two; fenced and consumed waits
remain durable rows so a superseded-Goal fence is auditable after the fact.
"""

from __future__ import annotations

from alembic import op

revision = "081"
down_revision = "080"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS prerequisite_waits (
            wait_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            waiter TEXT NOT NULL,
            goal_id TEXT NOT NULL,
            goal_revision INTEGER NOT NULL,
            subject TEXT NOT NULL,
            status TEXT NOT NULL,
            evidence_refs TEXT NOT NULL,
            declared_at TIMESTAMPTZ NOT NULL,
            woken_at TIMESTAMPTZ,
            consumed_at TIMESTAMPTZ,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_prereq_waits_open
            ON prerequisite_waits (item_id, waiter) WHERE status = 'open'
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_prereq_waits_item
            ON prerequisite_waits (item_id, status)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_prereq_waits_item")
    op.execute("DROP INDEX IF EXISTS uq_prereq_waits_open")
    op.execute("DROP TABLE IF EXISTS prerequisite_waits")
