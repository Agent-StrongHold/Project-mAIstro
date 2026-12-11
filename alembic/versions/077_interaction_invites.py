"""Durable external-interaction invite and settlement state (A10, #2724).

Revision ID: 077
Revises: 076

Gives the external interaction gateway a PostgreSQL-backed
``InteractionInviteStore`` (``maistro.interactions.pg_store``). Until this
revision the protocol had exactly one implementation, the process-local
in-memory reference ``main.py`` wires at startup, so an outstanding invite
token lived in one process: a restart or a second replica answered it with
the same uniform 404 a forgery gets — fail-closed, but also the
reconstruction loss and the cross-replica race the A10 certification vectors
record.

Two tables, mirroring the two models the gateway records:

* ``interaction_invites`` — the invite lifecycle. The primary key enforces
  one row per ``invite_id``; the unique index on ``token_hash`` enforces one
  credential per token and turns a minting collision into a store error.
  ``record_use`` consumes a use with a conditional update
  (``status = 'active' AND uses < max_uses``), so replicas share neither a
  lock nor a transaction and still settle a one-use invite exactly once.
  Only the one-way SHA-256 digest of the token is stored (``token_digest``):
  the raw bearer credential is minted once, delivered once through a trusted
  channel, and never persisted, so a leaked database exposes nothing usable.
* ``interaction_settlements`` — the audit record of an accepted payload,
  keyed by ``settlement_id``, indexed by ``invite_id`` so a restarted
  process can still show what was accepted against an invite.

No PII beyond what the invite already carries (the external identity string
the workspace bound, and the caller's payload), and no raw token is stored
in either table — invites persist the SHA-256 digest, and the gateway
records the same digest in settlements.
"""

from __future__ import annotations

from alembic import op

revision = "077"
down_revision = "076"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS interaction_invites (
            invite_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            interaction_id TEXT NOT NULL,
            external_identity TEXT NOT NULL,
            token_hash TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            status TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            max_uses INTEGER NOT NULL,
            uses INTEGER NOT NULL DEFAULT 0,
            metadata JSONB NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_interaction_invites_token
        ON interaction_invites (token_hash)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_interaction_invites_workspace
        ON interaction_invites (workspace_id)
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS interaction_settlements (
            settlement_id TEXT PRIMARY KEY,
            invite_id TEXT NOT NULL,
            interaction_id TEXT NOT NULL,
            external_identity TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            payload JSONB NOT NULL,
            settled_at TIMESTAMPTZ NOT NULL,
            token_hash TEXT NOT NULL DEFAULT ''
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_interaction_settlements_invite
        ON interaction_settlements (invite_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_interaction_settlements_invite")
    op.execute("DROP TABLE IF EXISTS interaction_settlements")
    op.execute("DROP INDEX IF EXISTS idx_interaction_invites_workspace")
    op.execute("DROP INDEX IF EXISTS idx_interaction_invites_token")
    op.execute("DROP TABLE IF EXISTS interaction_invites")
