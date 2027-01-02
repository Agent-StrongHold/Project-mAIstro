"""Agent session, action, and run-ledger tables (W1 #3231).

Revision ID: 084
Revises: 083

Three tables that give an Agent session its durable loop state, separate from
the persistent Agent identity in ``persistent_agents``. ``agent_sessions`` is
the conversation/loop record, ``agent_actions`` is the append-only audit of
what the Agent did, and ``agent_run_ledger`` records which graph candidate a
session promoted or discarded.

The DDL matches ``maistro.agent_session.pg_store._PG_SCHEMA`` table for table.
``ensure_agent_session_schema`` still creates the same tables for tests and
single-command runs that never applied the chain.
"""

from __future__ import annotations

from alembic import op

revision = "084"
down_revision = "083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_sessions (
            session_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_agent_sessions_user ON agent_sessions (user_id)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_sessions_workspace ON agent_sessions (workspace_id)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_actions (
            action_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            outcome TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_agent_actions_session ON agent_actions (session_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_agent_actions_user ON agent_actions (user_id)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_run_ledger (
            entry_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            goal_id TEXT,
            baseline_graph_hash TEXT NOT NULL,
            candidate_graph_hash TEXT NOT NULL,
            verdict TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_run_ledger_session ON agent_run_ledger (session_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_agent_run_ledger_session")
    op.execute("DROP TABLE IF EXISTS agent_run_ledger")
    op.execute("DROP INDEX IF EXISTS idx_agent_actions_user")
    op.execute("DROP INDEX IF EXISTS idx_agent_actions_session")
    op.execute("DROP TABLE IF EXISTS agent_actions")
    op.execute("DROP INDEX IF EXISTS idx_agent_sessions_workspace")
    op.execute("DROP INDEX IF EXISTS idx_agent_sessions_user")
    op.execute("DROP TABLE IF EXISTS agent_sessions")
