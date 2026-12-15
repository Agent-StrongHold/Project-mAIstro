"""Durable Invocation stores retain the discriminated scope."""

from __future__ import annotations

import json
import os

import aiosqlite
import asyncpg
import pytest

from maistro.capabilities.binding import ResolvedBinding
from maistro.capabilities.invocation import Invocation
from maistro.capabilities.invocation_store import (
    SqliteInvocationStore,
)
from maistro.capabilities.invocation_store import (
    _row_to_invocation as sqlite_row_to_invocation,
)
from maistro.capabilities.pg_invocation_store import (
    PgInvocationStore,
)
from maistro.capabilities.pg_invocation_store import (
    _row_to_invocation as pg_row_to_invocation,
)


def _invocation() -> Invocation:
    return Invocation(
        invocation_id="run-scope-store-test",
        run_id="scope-store-run",
        scope_kind="run",
        workspace_id="scope-store-workspace",
        project_id="scope-store-project",
        binding=ResolvedBinding(
            binding_id="scope-store-binding",
            workspace_id="scope-store-workspace",
            project_id="scope-store-project",
            capability="model.chat",
            provider_name="provider",
            provider_trust_tier="trusted",
        ),
        effect_key="judge",
        effect_scope="run:scope-store-run:judge",
    )


@pytest.mark.asyncio
async def test_sqlite_run_scope_round_trip() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        store = SqliteInvocationStore(conn)
        await store.ensure_schema()
        invocation = _invocation()
        await store.create(invocation)
        assert await store.get(invocation.invocation_id) == invocation
        row = await (
            await conn.execute(
                "SELECT scope_kind, node_run_id, attempt_id FROM capability_invocations"
            )
        ).fetchone()
        assert row == ("run", None, None)
        with pytest.raises(Exception, match="CHECK constraint failed"):
            await conn.execute(
                "UPDATE capability_invocations SET node_run_id = 'fake' WHERE invocation_id = ?",
                (invocation.invocation_id,),
            )


@pytest.mark.asyncio
async def test_postgres_run_scope_round_trip() -> None:
    dsn = os.getenv("MAISTRO_TEST_PG_DSN")
    if not dsn:
        pytest.skip("MAISTRO_TEST_PG_DSN is unset")
    pool = await asyncpg.create_pool(dsn)
    assert pool is not None
    try:
        store = PgInvocationStore(pool)
        invocation = _invocation()
        await store.create(invocation)
        assert await store.get(invocation.invocation_id) == invocation
        row = await pool.fetchrow(
            "SELECT scope_kind, node_run_id, attempt_id FROM capability_invocations "
            "WHERE invocation_id = $1",
            invocation.invocation_id,
        )
        assert row is not None and tuple(row) == ("run", None, None)
        with pytest.raises(asyncpg.CheckViolationError):
            await pool.execute(
                "UPDATE capability_invocations SET node_run_id = 'fake' WHERE invocation_id = $1",
                invocation.invocation_id,
            )
        assert json.loads(invocation.model_dump_json())["scope_kind"] == "run"
    finally:
        await pool.execute(
            "DELETE FROM capability_invocations WHERE invocation_id=$1", _invocation().invocation_id
        )
        await pool.close()


def test_store_row_decoders_refuse_scope_kind_disagreement() -> None:
    payload = _invocation().model_dump_json()
    with pytest.raises(ValueError, match="disagrees with persisted scope_kind"):
        sqlite_row_to_invocation((payload, "node"))
    with pytest.raises(ValueError, match="disagrees with persisted scope_kind"):
        pg_row_to_invocation({"payload": payload, "scope_kind": "node"})
    decoded = pg_row_to_invocation({"payload": payload, "scope_kind": "run"})
    assert decoded.scope_kind == "run"
