"""Durable per-stream high-water marks for the canonical Event log (#2506).

Revision ID: 075
Revises: 074
Create Date: 2026-11-28

``canonical_event_stream_watermarks`` is the allocation floor and projection
registration mark for canonical streams. Retention deletes ``canonical_event_log``
rows — possibly the highest sequence first — so ``MAX(sequence)`` over surviving
rows would rewind a stream; the mark survives in its own table. ``append``
allocates ``GREATEST(rows, mark) + 1`` and advances the mark in the same
transaction, and the #2506 replay projector registers new streams at the mark so
retained pre-projection history is never rescanned.
"""

from __future__ import annotations

from alembic import op

revision = "075"
down_revision = "074"
branch_labels = None
depends_on = None

#: Statement-for-statement twin of `pg_stores._SCHEMA`; the schema-agreement
#: test holds the two catalogues equal. `IF NOT EXISTS` form, because the chain
#: is re-applied over already-migrated schemas (stamp-back, #286) and a bare
#: CREATE fails that re-application.
_STATEMENT = """CREATE TABLE IF NOT EXISTS canonical_event_stream_watermarks (
    stream_id TEXT PRIMARY KEY,
    last_sequence BIGINT NOT NULL
)"""


def upgrade() -> None:
    op.execute(_STATEMENT)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS canonical_event_stream_watermarks")
