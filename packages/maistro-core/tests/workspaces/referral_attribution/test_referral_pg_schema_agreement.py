"""Migration 076 and `pg_store._PG_SCHEMA` must describe the same table.

The referral-attribution table ships twice, the same dual-ship the Goal
tables carry (compared by `tests/goals/test_goal_pg_schema_agreement.py`): a
managed deployment gets it from Alembic revision 076, while wiring brings a
database that has not run the chain up with `ensure_referral_attribution_schema`.
The DDL is written out twice on purpose — a migration has to keep creating
what it created on the day it ran, so it cannot import live application code —
and duplicated DDL drifts.

Drift here is not cosmetic. The unique index on `(tenant_id, customer_id)`
*is* the acceptance criterion "one eligible attribution per newly acquired
customer" (#2717) on PostgreSQL: it is what makes concurrent and repeated
invites collapse to one row instead of multiplying attribution. If migration
076 ever lost the UNIQUE while `_PG_SCHEMA` kept it, every wiring and store
test would keep passing against the schema wiring creates, and a managed
deployment would attribute the same customer twice. So the two are compared
against a real server's catalogue — columns, types, nullability, defaults,
primary keys and indexes — rather than by diffing two texts, which would agree
on formatting and miss the semantics.

Both sides render into throwaway schemas of their own (the migration offline
via `alembic --sql`, which does not connect), so neither a migrated database
nor its rows are touched.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

#: This file sits one directory deeper than the Goal twin
#: (`tests/goals/`), so the repository root is five parents up, not four:
#: packages/maistro-core/tests/workspaces/referral_attribution/<this file>.
REPO_ROOT = Path(__file__).resolve().parents[5]
DATABASE_URL = os.environ.get("MAISTRO_TEST_DATABASE_URL", "")

#: The table migration 076 creates. Spelled out rather than derived from the
#: catalogue: a comparison of "the tables that exist" passes vacuously when
#: neither side creates anything.
REFERRAL_TABLES = ("referral_attribution",)

#: Each side rendered/applied on its own: `alembic upgrade a:b --sql` renders
#: the revisions strictly between the two, so rendering `076:head` would drag
#: every later revision into the comparison — and there must not be one that
#: recreates this table.
REFERRAL_REVISION_RANGE = "075:076"

_MIGRATION_SCHEMA = "referral_agree_migration"
_ENSURE_SCHEMA = "referral_agree_ensure"


def _require_postgres() -> str:
    """The URL, or a skip — unless the caller declared a server is guaranteed.

    `MAISTRO_REQUIRE_PG_LEGS` is set by the CI jobs that own a PostgreSQL
    service. There, "no URL" means the job is misconfigured, and skipping would
    leave the job green with the comparison never made.
    """
    if DATABASE_URL:
        return DATABASE_URL
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        msg = (
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_DATABASE_URL is empty: "
            "the referral schema comparison cannot run and must not be silently skipped"
        )
        raise RuntimeError(msg)
    pytest.skip("MAISTRO_TEST_DATABASE_URL is unset; comparing catalogues needs a real server")


def _migration_ddl() -> str:
    """Render revision 076 with `alembic --sql`, which does not connect.

    Offline mode still builds a URL through `DatabaseSettings`, so the DB_*
    vars below only have to parse — nothing dials them. Rendering the real
    migration rather than re-typing its DDL is the point: a change to
    `alembic/versions/076_referral_attribution.py` reaches this test.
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
        [sys.executable, "-m", "alembic", "upgrade", REFERRAL_REVISION_RANGE, "--sql"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return result.stdout


def _executable_statements(ddl: str) -> list[str]:
    """Strip comments and transaction/bookkeeping noise from rendered DDL.

    What survives is only the CREATE TABLE / CREATE INDEX revision 076 emits.
    `alembic_version` is dropped because it is alembic's own bookkeeping, not
    part of the schema under comparison.
    """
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
        msg = "alembic rendered no DDL for revision 076; the comparison would be vacuous"
        raise AssertionError(msg)
    return statements


async def _catalogue(conn, schema: str) -> dict[str, object]:
    """Columns, keys and indexes for the referral table in one schema."""
    columns = await conn.fetch(
        """SELECT table_name, column_name, data_type, is_nullable, column_default
           FROM information_schema.columns
           WHERE table_schema = $1 AND table_name = ANY($2::text[])
           ORDER BY table_name, column_name""",
        schema,
        list(REFERRAL_TABLES),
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
        list(REFERRAL_TABLES),
    )
    indexes = await conn.fetch(
        """SELECT tablename, indexname, indexdef
           FROM pg_indexes
           WHERE schemaname = $1 AND tablename = ANY($2::text[])
           ORDER BY tablename, indexname""",
        schema,
        list(REFERRAL_TABLES),
    )
    unique_indexes = await conn.fetch(
        """SELECT c.relname AS table_name, i.indisunique AS is_unique,
                  array_agg(a.attname ORDER BY k.ord) AS columns
           FROM pg_index i
           JOIN pg_class idx ON idx.oid = i.indexrelid
           JOIN pg_class c ON c.oid = i.indrelid
           JOIN pg_namespace n ON n.oid = c.relnamespace
           JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) ON TRUE
           JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
           WHERE n.nspname = $1 AND c.relname = ANY($2::text[])
           GROUP BY c.relname, idx.relname, i.indisunique
           ORDER BY idx.relname""",
        schema,
        list(REFERRAL_TABLES),
    )
    return {
        "columns": [tuple(row) for row in columns],
        "primary_keys": [(row["table_name"], list(row["columns"])) for row in primary_keys],
        # indexdef embeds the schema name, which differs by construction.
        "indexes": [
            (row["tablename"], row["indexname"], row["indexdef"].replace(f"{schema}.", ""))
            for row in indexes
        ],
        "unique_indexes": [
            (row["table_name"], row["is_unique"], list(row["columns"])) for row in unique_indexes
        ],
    }


@pytest.fixture
async def built_schemas():
    """Build both schemas side by side and hand back their catalogues."""
    import asyncpg

    from maistro.workspaces.referral_attribution.pg_store import _PG_SCHEMA

    conn = await asyncpg.connect(_require_postgres())
    try:
        for schema in (_MIGRATION_SCHEMA, _ENSURE_SCHEMA):
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            await conn.execute(f'CREATE SCHEMA "{schema}"')

        await conn.execute(f"SET search_path TO {_MIGRATION_SCHEMA}")
        for statement in _executable_statements(_migration_ddl()):
            await conn.execute(statement)

        await conn.execute(f"SET search_path TO {_ENSURE_SCHEMA}")
        await conn.execute(_PG_SCHEMA)

        await conn.execute("SET search_path TO public")
        yield (
            await _catalogue(conn, _MIGRATION_SCHEMA),
            await _catalogue(conn, _ENSURE_SCHEMA),
        )
    finally:
        await conn.execute("SET search_path TO public")
        for schema in (_MIGRATION_SCHEMA, _ENSURE_SCHEMA):
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await conn.close()


class TestMigration076MatchesEnsureSchema:
    def test_both_sides_create_the_table(self, built_schemas):
        """Guards the comparison itself: equal-and-empty is not agreement."""
        migration, ensure = built_schemas
        for catalogue in (migration, ensure):
            created = {table for table, *_ in catalogue["columns"]}
            assert created == set(REFERRAL_TABLES)

    def test_columns_types_nullability_and_defaults_agree(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["columns"] == ensure["columns"]

    def test_primary_keys_agree_including_column_order(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["primary_keys"] == ensure["primary_keys"]
        assert dict(ensure["primary_keys"])["referral_attribution"] == ["attribution_id"]

    def test_indexes_agree(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["indexes"] == ensure["indexes"]

    def test_one_unique_customer_key_survives_on_both_sides(self, built_schemas):
        """The teeth of "one eligible attribution per customer" (#2717).

        Named separately from the generic index comparison above because this
        is the constraint the acceptance criterion rests on: both DDL sources
        must carry a UNIQUE index over exactly `(tenant_id, customer_id)`, and
        it must be the only unique key besides the primary key.
        """
        for catalogue in built_schemas:
            uniques = {
                tuple(columns) for _, is_unique, columns in catalogue["unique_indexes"] if is_unique
            }
            assert ("tenant_id", "customer_id") in uniques, uniques
            assert uniques == {("attribution_id",), ("tenant_id", "customer_id")}, uniques
