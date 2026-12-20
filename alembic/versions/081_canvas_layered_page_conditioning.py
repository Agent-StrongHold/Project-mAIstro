"""Canvas layered-page / character-rig conditioning columns (#2865).

Revision ID: 081
Revises: 080

Per ADR-121326-2865 the layered-page and rig protocols ride the canonical
asset tables — no new table, only columns:

- ``asset_definitions.rig`` (JSONB) — the asset's ``CharacterRig``
  (bind pose, pose library, head region + identity face mask).
- ``asset_instances.ip_adapter_refs`` (JSONB array of strings) — the
  layer's IP-adapter conditioning references.
- ``asset_instances.lora_stack`` (JSONB array of ``{"name", "weight"}``)
  — the layer's ordered LoRA stack.
- ``asset_instances.rig_binding`` (JSONB) — the per-instance skeleton
  binding (rig id, library pose name, bone overrides).

Every column is nullable / server-defaulted so pre-081 rows read back as
"no conditioning, no rig" without a backfill: an absent value means the
layer renders with its prompt and sheet conditioning alone, exactly as
before this change.

Like 071, every ADD COLUMN is guarded by a catalog probe: stamp-back and
re-upgrade is a live repair path (tests/migrations/test_migration_chain.py
drives it at the chain level), and re-walking this revision over a schema
that already carries the columns is adoption, not an error.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "081"
down_revision = "080"
branch_labels = None
depends_on = None

_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("asset_definitions", "rig", "JSONB"),
    ("asset_instances", "ip_adapter_refs", "JSONB NOT NULL DEFAULT '[]'"),
    ("asset_instances", "lora_stack", "JSONB NOT NULL DEFAULT '[]'"),
    ("asset_instances", "rig_binding", "JSONB"),
)


def _existing_columns(table: str) -> set[str]:
    rows = op.get_bind().execute(
        sa.text(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = :table"
        ),
        {"table": table},
    )
    return {str(row[0]) for row in rows}


def upgrade() -> None:
    for table, column, spec in _COLUMNS:
        if column in _existing_columns(table):
            continue
        op.execute(f"ALTER TABLE {table} ADD COLUMN {column} {spec}")


def downgrade() -> None:
    for table, column, _spec in reversed(_COLUMNS):
        if column not in _existing_columns(table):
            continue
        op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
