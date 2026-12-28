"""Durable Canvas export history (#94).

Revision ID: 081
Revises: 080

Adds ``canvas_export_contents`` and ``canvas_exports`` for
``maistro_canvas.canvas.pg_export_store.PgExportStore``.

``canvas_export_contents`` holds content-addressed bytes. Invocations and
hook steps keep only the digest that names a row here. ``canvas_exports`` is
the append-only history of exported artifact versions.

Both tables are new and additive, so the downgrade drops them. Export history
does not survive a downgrade.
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
        CREATE TABLE IF NOT EXISTS canvas_export_contents (
            sha256 TEXT PRIMARY KEY,
            data BYTEA NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS canvas_exports (
            export_id TEXT PRIMARY KEY,
            canvas_id TEXT NOT NULL,
            org_id TEXT NOT NULL,
            invocation_id TEXT NOT NULL,
            content_ref TEXT NOT NULL REFERENCES canvas_export_contents(sha256),
            record JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_canvas_exports_canvas_org
        ON canvas_exports (canvas_id, org_id, created_at)
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_canvas_exports_invocation
        ON canvas_exports (invocation_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_canvas_exports_invocation")
    op.execute("DROP INDEX IF EXISTS ix_canvas_exports_canvas_org")
    op.execute("DROP TABLE IF EXISTS canvas_exports")
    op.execute("DROP TABLE IF EXISTS canvas_export_contents")
