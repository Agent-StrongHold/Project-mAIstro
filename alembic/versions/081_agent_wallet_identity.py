"""Persist the agent wallet identity axes on the ``agents`` row (#2889 slice 2).

``AgentIdentity`` gained two fields in #2889 slice 2 — ``wallet_principal_id``
(the money axis: the principal whose balance a subagent pays from) and
``lightning_key_fingerprint`` (the identity axis: the ADR-021 derivation
position its key hangs from). ``PgAgentRegistry`` writes and reads both, so
that a subagent loaded from the registry is scoped to the principal it names
(``maistro.agents.wallet_spawn.scope_agent_coin_ledger``) exactly as it was
when it was written.

Without the columns the registry cannot write any agent at all: the first
built-in identity seeded on start fails with ``UndefinedColumnError``, and
``factory._persist_agent_record`` logs it as a WARNING — the #297 failure
shape, where the roster silently stops reaching the registry. With the
columns but without the registry writing them, a reloaded subagent comes back
with both fields blank, which is indistinguishable from a roster root, and
the factory hands it the raw shared ledger instead of its principal-scoped
wallet: a restart would switch the child's billing account to its parent's.

Both columns are Text, ``NOT NULL`` with ``server_default=''``: the empty
string is ``AgentIdentity``'s own default for "names no wallet", so every
existing row — all of them roster roots — reads back unchanged, and a row
that names only one axis stays a half grant the factory already refuses.

Stamp-back and re-upgrade is a live repair path (063/064/069/070/071 state,
and ``tests/migrations/test_migration_chain.py`` drives at the chain level):
each ADD COLUMN is guarded by a catalog probe so re-applying this revision
over the schema it already built is adoption, not a ``DuplicateColumn`` error.

Revision ID: 081
Revises: 080
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

#: Written as ``077`` on this branch's previous tip; develop landed its own
#: ``077`` (#1239) first, so under the renumber-past-landed-revisions
#: convention this revision renumbers past develop's ``077``-``080`` run as
#: ``081`` — keeping one linear head.
revision = "081"
down_revision = "080"
branch_labels = None
depends_on = None

_TABLE = "agents"

#: Money axis first, identity axis second: the order ``AgentIdentity`` declares
#: them and the order the registry names them in its column set.
_WALLET_COLUMNS: tuple[tuple[str, str], ...] = (
    ("wallet_principal_id", "principal whose balance this agent pays from"),
    ("lightning_key_fingerprint", "Lightning key derivation position fingerprint"),
)


def _existing_agent_columns() -> set[str]:
    """The ``agents`` columns the live catalog already carries.

    Probed rather than trusted to the revision stamp: the stamp-back repair
    path re-walks this revision over a schema that already has the columns
    (same contract as 071 for ``audit_log``).
    """
    rows = op.get_bind().execute(
        sa.text(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = :table"
        ),
        {"table": _TABLE},
    )
    return {str(row[0]) for row in rows}


def upgrade() -> None:
    present = _existing_agent_columns()
    for name, _meaning in _WALLET_COLUMNS:
        if name in present:
            continue
        op.add_column(
            _TABLE,
            sa.Column(name, sa.Text, nullable=False, server_default=""),
        )


def downgrade() -> None:
    present = _existing_agent_columns()
    # Reverse of the order they were added, so a downgrade interrupted midway
    # leaves a prefix of the upgrade's own order to re-adopt.
    for name, _meaning in reversed(_WALLET_COLUMNS):
        if name in present:
            op.drop_column(_TABLE, name)
