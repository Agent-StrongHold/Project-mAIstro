"""Bind durable elevation grants to a task identity (#1239).

Revision ID: 077
Revises: 076

Adds the nullable ``task_id`` column and lookup index to ``elevation_grants``
so task-scoped elevation grants survive restarts without being flattened into
session-wide privilege. SQLite deployments receive the identical column upgrade
via ``SqliteElevationStore.ensure_schema``.
"""

from __future__ import annotations

from alembic import op

revision = "077"
down_revision = "076"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE elevation_grants ADD COLUMN IF NOT EXISTS task_id TEXT")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_elevation_grants_task_lookup "
        "ON elevation_grants (principal_id, action_class, task_id, granted_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_elevation_grants_task_lookup")
    op.execute("ALTER TABLE elevation_grants DROP COLUMN IF EXISTS task_id")
