"""Persist Workspace-scoped Workshop Agent delegation grants (#2882).

Revision ID: 078
Revises: 077

Adds ``canonical_workshop_agent_grants`` to PostgreSQL deployments. SQLite
deployments create the identical table via
``maistro.workspaces.agent_delegation.sqlite_store.SqliteWorkshopAgentGrantStore.ensure_schema``,
and ``test_sqlite_alembic_schema_parity`` holds both dialects to one schema
spec.

The partial unique index on ``(agent_principal_id) WHERE revoked_at IS NULL``
enforces at the database level that a Workshop Agent principal can hold at
most one active grant at a time, scoped to exactly one Workspace. Historical
revoked grants remain durable audit rows; a revoked grant can never be
reactivated.
"""

from __future__ import annotations

from alembic import op

revision = "078"
down_revision = "077"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS canonical_workshop_agent_grants (
            grant_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL
                REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE,
            agent_principal_id TEXT NOT NULL,
            granted_by TEXT NOT NULL,
            scope TEXT NOT NULL,
            granted_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            revoked_by TEXT,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_workshop_agent_grants_active_agent
            ON canonical_workshop_agent_grants (agent_principal_id)
            WHERE revoked_at IS NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_workshop_agent_grants_workspace
            ON canonical_workshop_agent_grants (workspace_id, granted_at)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_workshop_agent_grants_workspace")
    op.execute("DROP INDEX IF EXISTS uq_workshop_agent_grants_active_agent")
    op.execute("DROP TABLE IF EXISTS canonical_workshop_agent_grants")
