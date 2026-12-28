"""Migration 082 and ``pg_proposals._PG_SCHEMA`` must describe the same table.

The Proposal table ships twice: Alembic revision 082 for managed deployments,
and ``ensure_proposal_schema`` for tests and single-command dev runs. The DDL
is written out twice on purpose — a migration must keep creating what it
created on the day it ran — so this compares both sides against a real
PostgreSQL catalogue rather than trusting the text to stay identical.

The contracts named separately are the ones that matter: ``proposal_id`` is
the sole primary key (one identity, never rewritten), and the partial
``idx_graph_proposals_open`` index is what makes the Attention surface's
open-proposal walk cheap. Both sides render into throwaway schemas; no
migrated database or row is touched.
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
TABLES = ("canonical_graph_proposals",)
REVISION_RANGE = "081:082"


def _require_postgres() -> str:
    if DATABASE_URL:
        return DATABASE_URL
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        raise RuntimeError(
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_DATABASE_URL is empty: "
            "the Proposal schema comparison cannot run and must not be silently skipped"
        )
    pytest.skip("MAISTRO_TEST_DATABASE_URL is unset; comparing catalogues needs a real server")


def _migration_ddl() -> str:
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
    without_comments = re.sub(r"^--.*$", "", ddl, flags=re.MULTILINE)
    statements = []
    for raw in without_comments.split(";"):
        statement = raw.strip()
        if not statement or re.match(r"^(BEGIN|COMMIT)\b", statement, re.IGNORECASE):
            continue
        if "alembic_version" in statement:
            continue
        statements.append(statement)
    if not statements:  # pragma: no cover - a silent empty render would pass everything
        raise AssertionError("alembic rendered no DDL for revision 082")
    return statements


async def _catalogue(conn, schema: str) -> dict[str, object]:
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
        "indexes": [
            (row["tablename"], row["indexname"], row["indexdef"].replace(f"{schema}.", ""))
            for row in indexes
        ],
    }


@pytest.fixture
async def built_schemas():
    import asyncpg

    from maistro.graph.pg_proposals import _PG_SCHEMA

    conn = await asyncpg.connect(_require_postgres())
    try:
        for schema in ("prop_agree_migration", "prop_agree_ensure"):
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            await conn.execute(f'CREATE SCHEMA "{schema}"')

        await conn.execute("SET search_path TO prop_agree_migration")
        for statement in _executable_statements(_migration_ddl()):
            await conn.execute(statement)

        await conn.execute("SET search_path TO prop_agree_ensure")
        await conn.execute(_PG_SCHEMA)

        await conn.execute("SET search_path TO public")
        yield (
            await _catalogue(conn, "prop_agree_migration"),
            await _catalogue(conn, "prop_agree_ensure"),
        )
    finally:
        await conn.execute("SET search_path TO public")
        for schema in ("prop_agree_migration", "prop_agree_ensure"):
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await conn.close()


class TestMigration082MatchesEnsureSchema:
    def test_both_sides_create_the_table(self, built_schemas):
        for catalogue in built_schemas:
            created = {table for table, *_ in catalogue["columns"]}
            assert created == set(TABLES)

    def test_columns_types_nullability_and_defaults_agree(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["columns"] == ensure["columns"]

    def test_primary_key_is_proposal_id_alone(self, built_schemas):
        for catalogue in built_schemas:
            assert dict(catalogue["primary_keys"])["canonical_graph_proposals"] == ["proposal_id"]

    def test_partial_open_index_exists_on_both_sides(self, built_schemas):
        for catalogue in built_schemas:
            indexes = {name: definition for _, name, definition in catalogue["indexes"]}
            assert "idx_graph_proposals_open" in indexes
            assert "WHERE" in indexes["idx_graph_proposals_open"].upper()

    def test_indexes_agree(self, built_schemas):
        migration, ensure = built_schemas
        assert migration["indexes"] == ensure["indexes"]
