"""PersistentAgent identity — the durable intelligence identity (2026-12-21).

Revision ID: 083
Revises: 082

One table, ``persistent_agents``, that gives the persistent agent its
durable identity (``docs/architecture/persistent-agent.md`` §3.1, W1
#3231). Until it existed there was no row the spec's identity table could
point at: AgentSession is the interaction context (conversation lifetime),
and the runtime agents in ``maistro/agents`` are workers — temporary
compute with no durable identity. This is the row that survives model
changes, server restarts and hibernation while both of those come and go.

Layout follows the other canonical stores: real columns for what reads
filter or constrain on (``agent_id`` PK, ``org_id``, ``owner_type``,
``owner_id``, ``status``, ``created_at``), whole record in ``payload``
JSONB so a new field is a model change, not a migration.

The exactly-one invariant is the database's: a partial UNIQUE index on
``owner_id`` where ``owner_type = 'user'`` — one personal PersistentAgent
per canonical user (§3.1), enforced under the backend's own atomicity so
concurrent ``ensure_personal_agent`` callers produce one winner and the
losers re-read (§3.3: restarting the server never creates a new identity).
It is partial on purpose: the schema is team-compatible — a post-v1 team
row is representable without a second architecture — but no v1 store door
accepts a team owner, so no row can exist to collide.

The DDL is byte-identical to the ``_PG_SCHEMA`` in
``maistro/agents/persistent/pg_store.py`` so a database that already
carries the runtime bootstrap is adopted untouched and a fresh one is
built to exactly the definition the store reads;
``tests/agents/test_persistent_agent_pg_schema_agreement.py`` holds the
two descriptions to one catalogue. Guarded ``IF NOT EXISTS`` for the same
reason.

Pre-existing rows: nothing to backfill — this table is new, and every
agent is created through the store with an owner validated against
``canonical_users``; inventing rows for users who never had an agent would
be guessing an identity into existence, which is the one direction this
table refuses.

The table is new and additive, so the downgrade drops it.
"""

from __future__ import annotations

from alembic import op

revision = "083"
down_revision = "082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS persistent_agents (
            agent_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            owner_type TEXT NOT NULL,
            owner_id TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_persistent_agents_personal_owner
        ON persistent_agents (owner_id) WHERE owner_type = 'user'
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_persistent_agents_status
        ON persistent_agents (status)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_persistent_agents_status")
    op.execute("DROP INDEX IF EXISTS uq_persistent_agents_personal_owner")
    op.execute("DROP TABLE IF EXISTS persistent_agents")
