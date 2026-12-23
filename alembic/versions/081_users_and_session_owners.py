"""Canonical Users and session ownership (2026-12-20).

Revision ID: 081
Revises: 080

Two tables that give per-person data something to point at.

``canonical_users`` is the human principal every per-person fact hangs off of
— Workspace memberships, chat sessions, decision preferences, user-model
memories, Goals authored, Runs admitted. Until this table existed each of
those carried an opaque ``user_id: str`` that nothing owned (a foreign key
with no referenced table; ``docs/architecture/DATA-OWNERSHIP-AND-LINKAGE.md``
§2 tallies 22 such store groups and exactly one FK on a user-shaped key, and
that one points at the strikes table). Layout follows the other canonical
stores: real columns for what reads filter or constrain on (``id``,
``username_key``, ``status``, ``created_at``), whole record in ``payload``
JSONB so a new field is a model change, not a migration. ``username_key`` is
UNIQUE because uniqueness is case-insensitive — two accounts differing only
in case are indistinguishable at the login door, which is an account-takeover
shape, not a convenience.

``session_owners`` closes the conversation IDOR (same doc, §3). ``sessions``
rows carried no owner and ``SessionStore.get_history(session_id)`` took no
caller, so a client-supplied id read anyone's retained conversation. One row
per session, written under the session lock on its first append and never
rewritten; reads ``EXISTS`` against it. It is a separate table rather than a
column on ``sessions`` so the existing ``(session_id, seq)`` rows are touched
not at all and the binding is one row to reason about.

Both DDL blocks are byte-identical to the ``ensure_*_schema`` in
``maistro/users/pg_store.py`` and ``maistro/persistence/pg_sessions.py`` so a
database that already carries the runtime bootstrap is adopted untouched and
a fresh one is built to exactly the definition the stores read. Guarded
``IF NOT EXISTS`` for the same reason.

Pre-existing rows: nothing is backfilled. Sessions written before this
migration have no binding row and therefore read as unowned — which, now that
every read is owner-scoped, means they are invisible until they expire by
TTL. That is the safe direction: an unowned session was exactly the exposure
being closed, and inventing an owner for it would be guessing. Users are
created through the store, not migrated: the ``"dev"`` principal (owner
decision 1A) is seeded as an account by bootstrap, and API-key principals
(2A) become service-account rows when the key registry wires them — neither
belongs in a schema migration.

Both tables are new and additive, so the downgrade drops them.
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
        CREATE TABLE IF NOT EXISTS canonical_users (
            id TEXT PRIMARY KEY,
            username_key TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_canonical_users_status
        ON canonical_users (status)
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS session_owners (
            session_id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            bound_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS session_owners")
    op.execute("DROP INDEX IF EXISTS idx_canonical_users_status")
    op.execute("DROP TABLE IF EXISTS canonical_users")
