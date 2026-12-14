"""Scope migration preserves logical claims and refuses fabricated provenance."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.exc import IntegrityError


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_invocation_scope_migration(backend: str, monkeypatch: pytest.MonkeyPatch) -> None:
    url = "sqlite://" if backend == "sqlite" else os.getenv("MAISTRO_TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("MAISTRO_TEST_DATABASE_URL is unset")
    if backend == "postgresql":
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    path = Path(__file__).resolve().parents[2] / "alembic/versions/077_invocation_scope.py"
    spec = importlib.util.spec_from_file_location("invocation_scope_migration", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            if backend == "postgresql":
                conn.exec_driver_sql("CREATE TEMPORARY TABLE scope_migration_marker (id INTEGER)")
                conn.exec_driver_sql("SET LOCAL search_path TO pg_temp")
            conn.exec_driver_sql(
                "CREATE TABLE capability_invocations ("
                "invocation_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, "
                "node_run_id TEXT NOT NULL, attempt_id TEXT NOT NULL, "
                "binding_id TEXT NOT NULL, effect_key TEXT NOT NULL, "
                "effect_scope TEXT NOT NULL, status TEXT NOT NULL)"
            )
            conn.exec_driver_sql(
                "CREATE UNIQUE INDEX uq_capability_invocation_active_effect "
                "ON capability_invocations (run_id, effect_scope, binding_id, effect_key) "
                "WHERE status IN ('created', 'running', 'completed', 'unknown')"
            )
            conn.exec_driver_sql(
                "INSERT INTO capability_invocations VALUES "
                "('old', 'r', 'n', 'a', 'b', 'e', 'n', 'completed')"
            )
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(conn)))
            migration.upgrade()
            assert (
                conn.exec_driver_sql(
                    "SELECT scope_kind FROM capability_invocations WHERE invocation_id='old'"
                ).scalar_one()
                == "node"
            )
            conn.exec_driver_sql(
                "INSERT INTO capability_invocations VALUES "
                "('new', 'r', NULL, NULL, 'b', 'e', 'run:r:e', 'completed', 'run')"
            )
            for values in (
                "('bad1', 'r', NULL, 'a', 'b', 'x', 'x', 'completed', 'node')",
                "('bad2', 'r', 'n', 'a', 'b', 'x', 'x', 'completed', 'run')",
                "('bad3', 'r', NULL, NULL, 'b', 'e', 'run:r:e', 'completed', 'run')",
            ):
                with pytest.raises(IntegrityError), conn.begin_nested():
                    conn.exec_driver_sql(f"INSERT INTO capability_invocations VALUES {values}")
            conn.exec_driver_sql("DELETE FROM capability_invocations WHERE invocation_id='new'")
            migration.downgrade()
            assert (
                conn.exec_driver_sql(
                    "SELECT node_run_id FROM capability_invocations WHERE invocation_id='old'"
                ).scalar_one()
                == "n"
            )
    finally:
        engine.dispose()
