"""Graph Proposals: the persistent Agent's optimization history as data.

Revision ID: 082
Revises: 081

``canonical_graph_proposals`` is the durable record of what the persistent
Agent offered to ``maistro.graph.editing``: the candidate definition, the
evidence for it, the authority it rested on, the base revision it targeted,
and the resolution the editor produced. Before this table the history lived
only in the retiring hive app's ``optimizer_proposals`` JSON blob, which could
not be audited, replayed, superseded, or asked why a Graph changed.

Layout follows the other canonical stores: real columns for the fields reads
filter or order on (``graph_id``, ``workspace_id``, ``status``, ``created_at``),
and the whole record in ``payload`` JSONB so a new Proposal field is a model
change, not a migration. The partial ``idx_graph_proposals_open`` index serves
the Attention surface's open-proposal walk.

The DDL is guarded and byte-identical to ``_PG_SCHEMA`` in
``maistro.graph.pg_proposals`` so a database that already carries the runtime
bootstrap is adopted untouched and a fresh one is built to exactly the
definition the store reads. Nothing is backfilled: existing hive proposals
are retired with that backend, not guessed into canonical identities.

The table is new and additive, so the downgrade drops it and its indexes.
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
        CREATE TABLE IF NOT EXISTS canonical_graph_proposals (
            proposal_id TEXT PRIMARY KEY,
            graph_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_graph_proposals_graph
        ON canonical_graph_proposals (workspace_id, graph_id, created_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_graph_proposals_open
        ON canonical_graph_proposals (workspace_id, status)
        WHERE status IN ('proposed', 'approved')
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_graph_proposals_open")
    op.execute("DROP INDEX IF EXISTS idx_graph_proposals_graph")
    op.execute("DROP TABLE IF EXISTS canonical_graph_proposals")
