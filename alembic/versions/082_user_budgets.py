"""User-managed budget settings and model prices (#3339).

Revision ID: 082
Revises: 081

Adds ``user_budgets`` and ``user_model_prices`` for
``maistro.quota.budgets.PgBudgetStore``. Enforcement still uses the existing
Invocation quota tables; these rows are the settings those reservations read.
"""

from __future__ import annotations

from alembic import op

revision = "082"
down_revision = "081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS user_budgets (
            budget_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            definition JSONB NOT NULL,
            deleted BOOLEAN NOT NULL DEFAULT FALSE
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_user_budgets_workspace
        ON user_budgets (workspace_id)
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS user_model_prices (
            workspace_id TEXT NOT NULL,
            model TEXT NOT NULL,
            micro_usd_per_token BIGINT NOT NULL,
            PRIMARY KEY (workspace_id, model)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_model_prices")
    op.execute("DROP INDEX IF EXISTS ix_user_budgets_workspace")
    op.execute("DROP TABLE IF EXISTS user_budgets")
