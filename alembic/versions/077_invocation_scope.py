"""Discriminate node-scoped and run-scoped capability Invocations.

Revision ID: 077
Revises: 076

The partial unique index is intentionally unchanged: it keys on logical
``effect_scope``, not physical NodeRun. Run-scoped effects use a nonempty
``run:<run_id>:<effect_key>`` scope and therefore retain the same claim guard.
Downgrade refuses while run-scoped records exist; their provenance cannot be
converted to a NodeRun and Attempt without fabrication.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "077"
down_revision = "076"
branch_labels = None
depends_on = None

_CHECK = (
    "(scope_kind = 'node' AND node_run_id IS NOT NULL AND attempt_id IS NOT NULL) "
    "OR (scope_kind = 'run' AND node_run_id IS NULL AND attempt_id IS NULL)"
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {col["name"] for col in inspector.get_columns("capability_invocations")}
    checks = {
        chk["name"]
        for chk in inspector.get_check_constraints("capability_invocations")
        if chk.get("name")
    }
    with op.batch_alter_table("capability_invocations") as batch:
        if "scope_kind" not in columns:
            batch.add_column(
                sa.Column("scope_kind", sa.Text(), nullable=False, server_default="node")
            )
        batch.alter_column("node_run_id", existing_type=sa.Text(), nullable=True)
        batch.alter_column("attempt_id", existing_type=sa.Text(), nullable=True)
        if "ck_capability_invocation_scope" not in checks:
            batch.create_check_constraint("ck_capability_invocation_scope", _CHECK)


def downgrade() -> None:
    with op.batch_alter_table("capability_invocations") as batch:
        batch.drop_constraint("ck_capability_invocation_scope", type_="check")
        batch.alter_column("node_run_id", existing_type=sa.Text(), nullable=False)
        batch.alter_column("attempt_id", existing_type=sa.Text(), nullable=False)
        batch.drop_column("scope_kind")
