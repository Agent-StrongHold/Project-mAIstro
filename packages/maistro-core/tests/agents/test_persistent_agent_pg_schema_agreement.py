"""Migration 083 and the runtime ``ensure_*_schema`` DDL must describe the same
table.

The persistent-agent table ships twice, the same dual-ship the users table
carries (``test_user_pg_schema_agreement.py``):

- ``persistent_agents`` — Alembic revision 083 for managed deployments;
  ``maistro.agents.persistent.pg_store.ensure_persistent_agent_schema`` for
  tests and single-command dev runs.

The DDL is written out twice on purpose — a migration has to keep creating
what it created on the day it ran, so it cannot import live application code —
and duplicated DDL drifts. Drift here is not cosmetic: the partial UNIQUE
index on ``owner_id`` where ``owner_type = 'user'`` *is* the
exactly-one-personal-agent-per-user contract (§3.1) and the whole
``ensure_personal_agent`` race story; if either side ever dropped it, every
conformance test would pass against the store's own schema and a managed
deployment would let a restart storm mint identities per racer.

So this compares the two against a real server's catalogue — columns, types,
nullability, defaults, primary keys, and indexes (the exactly-one invariant
is an index here, not a table constraint, because it is partial on
``owner_type``) — rather than diffing texts, which would agree on formatting
and miss the semantics. Both sides render into throwaway schemas of their own
(the migration offline via ``alembic --sql``, which does not connect), so
neither a migrated database nor its rows are touched.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
DATABASE_URL = os.environ.get("MAISTRO_TEST_DATABASE_URL", "")

#: The table migration 083 creates. Spelled out rather than derived from the
#: catalogue: a comparison of "the tables that exist" passes vacuously when
#: neither side creates anything.
TABLES = ("persistent_agents",)

#: Rendered strictly between 082 and 083 so no later revision drags into the
#: comparison — and there must not be one that recreates this table.
REVISION_RANGE = "082:083"


def _require_postgres() -> str:
    """The URL, or a skip — unless the caller declared a server is guaranteed.

    ``MAISTRO_REQUIRE_PG_LEGS`` is set by the CI jobs that own a PostgreSQL
    service. There, "no URL" means the job is misconfigured, and skipping would
    leave the job green with the comparison never made.
    """
    if DATABASE_URL:
        return DATABASE_URL
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        msg = (
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_DATABASE_URL is empty: "
            "the persistent-agent schema comparison cannot run and must not be "
            "silently skipped"
        )
        raise RuntimeError(msg)
    pytest.skip("MAISTRO_TEST_DATABASE_URL is unset; comparing catalogues needs a real server")


def _migration_ddl() -> str:
    """Render revision 083 with ``alembic --sql``, which does not connect.

    Offline mode still builds a URL through ``DatabaseSettings``, so the DB_*
    vars below only have to parse — nothing dials them. Rendering the real
    migration rather than re-typing its DDL is the point: a change to
    ``alembic/versions/083_persistent_agents.py`` reaches this test.
    """
    env = {
        **os.environ,
        "DB_HOST": "offline.invalid",
        "DB_PORT": "5432",
        "DB_NAME": "offline",
        "DB_USER": "offline",
        "DB_PASSWORD": "offline",
    }
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", REVISION_RANGE, "--sql"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return result.stdout


def _executable_statements(ddl: str) -> list[str]:
    """Strip comments and transaction/bookkeeping noise from rendered DDL."""
    without_comments = re.sub(r"^--.*$", "", ddl, flags=re.MULTILINE)
    statements = []
    for raw in without_comments.split(";"):
        statement = raw.strip()
        if not statement:
            continue
        if re.match(r"^(BEGIN|COMMIT)\b", statement, re.IGNORECASE):
            continue
        if "alembic_version" in statement:
            continue
        statements.append(statement)
    if not statements:  # pragma: no cover - a silent empty render would pass everything
        msg = "alembic rendered no DDL for revision 083; the comparison would be vacuous"
        raise AssertionError(msg)
    return statements


async def _catalogue(conn, schema: str) -> dict[str, object]:
    """Columns, keys and indexes for the tables in one schema."""
    columns = await conn.fetch(
        """SELECT table_name, column_name, data_type, is_nullable, column_default
           FROM information_schema.columns
           WHERE table_schema = $1 AND table_name = ANY($2::text[])
           ORDER BY table_name, column_name""",
        schema,
        list(TABLES),
    )
    primary_keys = await conn.fetch(
        """SELECT c.relname AS table_name,
                  array_agg(a.attname ORDER BY k.ord) AS columns
           FROM pg_constraint con
           JOIN pg_class c ON c.oid = con.conrelid
           JOIN pg_namespace n ON n.oid = c.relnamespace
           JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord) ON TRUE
           JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
           WHERE con.contype = 'p' AND n.nspname = $1 AND c.relname = ANY($2::text[])
           GROUP BY c.relname
           ORDER BY c.relname""",
        schema,
        list(TABLES),
    )
    indexes = await conn.fetch(
        """SELECT tablename, indexname, indexdef FROM pg_indexes
           WHERE schemaname = $1 AND tablename = ANY($2::text[])
           ORDER BY tablename, indexname""",
        schema,
        list(TABLES),
    )
    return {
        "columns": [tuple(row) for row in columns],
        "primary_keys": [(row["table_name"], list(row["columns"])) for row in primary_keys],
        # indexdef embeds the schema name, which differs by construction.
        "indexes": [
            (row["tablename"], row["indexname"], row["indexdef"].replace(f"{schema}.", ""))
            for row in indexes
        ],
    }


@pytest.fixture
async def built_schemas():
    """Build both schemas side by side and hand back their catalogues."""
    import asyncpg

    from maistro.agents.persistent.pg_store import _PG_SCHEMA as _AGENTS_DDL

    conn = await asyncpg.connect(_require_postgres())
    try:
        for schema in ("pag_agree_migration", "pag_agree_ensure"):
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            await conn.execute(f'CREATE SCHEMA "{schema}"')

        await conn.execute("SET search_path TO pag_agree_migration")
        for statement in _executable_statements(_migration_ddl()):
            await conn.execute(
                statement
            )  # pi-lens-ignore: python-sql-injection -- statements are the alembic offline render of this repo's own migration files; static DDL, no external input

        await conn.execute("SET search_path TO pag_agree_ensure")
        await conn.execute(
            _AGENTS_DDL
        )  # pi-lens-ignore: python-sql-injection -- static schema constant imported from the store; no interpolation

        await conn.execute("SET search_path TO public")
        yield (
            await _catalogue(conn, "pag_agree_migration"),
            await _catalogue(conn, "pag_agree_ensure"),
        )
    finally:
        await conn.execute("SET search_path TO public")
        for schema in ("pag_agree_migration", "pag_agree_ensure"):
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await conn.close()


class TestMigration083MatchesEnsureSchema:
    def test_both_sides_create_the_table(self, built_schemas):
        """Guards the comparison itself: equal-and-empty is not agreement."""
        migration, ensure = built_schemas
        for catalogue in (migration, ensure):
            created = {table for table, *_ in catalogue["columns"]}
            assert created == set(TABLES), created

    def test_columns_types_nullability_and_defaults_agree(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["columns"] == ensure["columns"]

    def test_primary_keys_agree_including_column_order(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["primary_keys"] == ensure["primary_keys"]
        assert dict(migration["primary_keys"])["persistent_agents"] == ["agent_id"]

    def test_indexes_agree(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["indexes"] == ensure["indexes"]

    def test_one_personal_agent_per_user_is_a_database_index(self, built_schemas):
        """Named separately from the generic comparison because this is the
        §3.1 exactly-one invariant, not an implementation detail: one
        personal PersistentAgent per canonical user, held under the
        backend's own atomicity so concurrent ``ensure`` callers produce
        one winner. Both DDL sources must carry it as the partial unique
        index on ``owner_id`` where ``owner_type = 'user'`` — partial so
        the schema stays team-compatible (AC-56) without a second
        architecture."""
        for catalogue in built_schemas:
            by_name = {name: definition for _table, name, definition in catalogue["indexes"]}
            definition = by_name.get("uq_persistent_agents_personal_owner", "")
            assert definition, catalogue["indexes"]
            assert "UNIQUE" in definition
            assert "owner_id" in definition
            assert "owner_type = 'user'" in definition
