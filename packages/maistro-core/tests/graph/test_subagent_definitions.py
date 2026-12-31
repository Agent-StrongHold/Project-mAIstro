"""Durable Subagent definition stores (#3382)."""

from __future__ import annotations

import os
from typing import Any

import aiosqlite
import pytest

from maistro.graph.subagents import (
    InMemorySubagentDefinitions,
    PostgresSubagentDefinitions,
    SqliteSubagentDefinitions,
    SubagentDefinition,
    wire_subagent_definitions,
)


def _definition(**changes: Any) -> SubagentDefinition:
    base: dict[str, Any] = {
        "definition_id": "researcher",
        "workspace_id": "ws-1",
        "instructions": "Answer from the topic.",
        "allowed_tools": ("lookup",),
        "model": "gemini-3.1-flash-lite",
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object"},
    }
    return SubagentDefinition(**{**base, **changes})


def _dsn() -> str:
    dsn = os.environ.get("MAISTRO_TEST_PG_DSN", "").strip()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty")
        pytest.skip("set MAISTRO_TEST_PG_DSN to a PostgreSQL database")
    return dsn


@pytest.mark.asyncio
async def test_memory_store_lists_and_deletes_one_workspace() -> None:
    store = InMemorySubagentDefinitions()
    await store.put(_definition())
    await store.put(_definition(definition_id="writer", workspace_id="ws-2"))
    listed = await store.list_workspace("ws-1")
    assert [row.definition_id for row in listed] == ["researcher"]
    assert await store.delete("ws-1", "missing") is False
    assert await store.delete("ws-1", "researcher") is True
    assert await store.get("ws-1", "researcher") is None


@pytest.mark.asyncio
async def test_sqlite_store_refuses_a_missing_path_and_survives_reopen(tmp_path: Any) -> None:
    bare = SqliteSubagentDefinitions()
    with pytest.raises(RuntimeError, match="SQLite path"):
        await bare.get("ws-1", "researcher")

    path = tmp_path / "defs.db"
    conn = await aiosqlite.connect(path)
    shared = SqliteSubagentDefinitions(conn=conn)
    await shared.ensure()
    await shared.put(_definition())
    await shared.close()
    assert await conn.execute("SELECT 1")

    writer = SqliteSubagentDefinitions(path)
    assert await writer.get("ws-1", "missing") is None
    await writer.put(_definition(instructions="Updated."))
    await writer.put(_definition(definition_id="writer"))
    listed = await writer.list_workspace("ws-1")
    assert [row.definition_id for row in listed] == ["researcher", "writer"]
    assert await writer.delete("ws-1", "missing") is False
    assert await writer.delete("ws-1", "writer") is True
    await writer.close()
    await writer.close()

    reader = SqliteSubagentDefinitions(path)
    loaded = await reader.get("ws-1", "researcher")
    await reader.close()
    await conn.close()
    assert loaded is not None
    assert loaded.instructions == "Updated."


@pytest.mark.asyncio
async def test_postgres_store_round_trips_a_definition() -> None:
    import asyncpg

    pool = await asyncpg.create_pool(_dsn(), min_size=1, max_size=2)
    try:
        store = PostgresSubagentDefinitions(pool)
        await store.ensure()
        await store.ensure()
        await store.put(_definition(workspace_id="ws-pg"))
        await store.put(_definition(workspace_id="ws-pg", instructions="Updated."))
        loaded = await store.get("ws-pg", "researcher")
        assert loaded is not None
        assert loaded.instructions == "Updated."
        assert await store.get("ws-pg", "missing") is None
        listed = await store.list_workspace("ws-pg")
        assert [row.definition_id for row in listed] == ["researcher"]
        assert await store.delete("ws-pg", "missing") is False
        assert await store.delete("ws-pg", "researcher") is True
        wired = await wire_subagent_definitions(None, pg_pool=pool)
        assert isinstance(wired, PostgresSubagentDefinitions)
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_wire_selects_sqlite_then_memory(tmp_path: Any) -> None:
    conn = await aiosqlite.connect(tmp_path / "wire.db")
    try:
        sqlite_store = await wire_subagent_definitions(conn)
        assert isinstance(sqlite_store, SqliteSubagentDefinitions)
        memory = await wire_subagent_definitions(None)
        assert isinstance(memory, InMemorySubagentDefinitions)
    finally:
        await conn.close()
