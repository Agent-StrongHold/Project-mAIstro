"""Durable ownership refusals and the SQLite provenance upgrade."""

from __future__ import annotations

import json
from typing import Any

import aiosqlite
import pytest

from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.scopes import MemoryAccess
from maistro.persistence.pg_episodic import PgEpisodicStore, _ownership_rekey, _require_owner
from maistro.persistence.sqlite_episodic import SqliteEpisodicStore
from maistro.types.memory import (
    EpisodicMemory,
    MemoryOwnerRequired,
    MemoryProvenance,
    MemoryScope,
    MemoryTier,
)

pytestmark = [pytest.mark.contract("behavioral")]
pytest.importorskip("aiosqlite")


def _memory(memory_id: str, **fields: Any) -> EpisodicMemory:
    fields.setdefault("content", memory_id)
    fields.setdefault("tier", MemoryTier.OBSERVATION)
    fields.setdefault("weight", 0.4)
    fields.setdefault("agent_id", "agent-1")
    fields.setdefault("scope", MemoryScope.GLOBAL)
    return EpisodicMemory(memory_id=memory_id, **fields)


async def _sqlite(path: str) -> tuple[SqliteEpisodicStore, aiosqlite.Connection]:
    conn = await aiosqlite.connect(path)
    store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.ensure_schema()
    return store, conn


@pytest.mark.asyncio
async def test_sqlite_reads_refuse_an_unresolved_or_blank_owner(tmp_path: Any) -> None:
    store, conn = await _sqlite(str(tmp_path / "reads.sqlite3"))
    try:
        await store.store(_memory("kept"))
        assert await store.retrieve("kept") == []
        assert await store.retrieve("kept", access=MemoryAccess(agent_id="", principal_id="")) == []
        assert await store.list_owned("  ") == []
        assert [row.memory_id for row in await store.list_owned("agent-1")] == ["kept"]
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_sqlite_schema_upgrade_backfills_legacy_provenance(tmp_path: Any) -> None:
    path = str(tmp_path / "legacy.sqlite3")
    conn = await aiosqlite.connect(path)
    await conn.execute(
        """CREATE TABLE episodic_memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_id TEXT NOT NULL UNIQUE,
            tier TEXT NOT NULL DEFAULT 'observation',
            content TEXT NOT NULL DEFAULT '',
            weight REAL NOT NULL DEFAULT 0.3,
            org_id TEXT NOT NULL DEFAULT '',
            team_id TEXT NOT NULL DEFAULT '',
            agent_id TEXT,
            user_id TEXT,
            scope TEXT NOT NULL DEFAULT 'user',
            source TEXT NOT NULL DEFAULT '',
            context TEXT NOT NULL DEFAULT '{}',
            reinforcement_count INTEGER NOT NULL DEFAULT 0,
            contradiction_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT '',
            last_accessed_at TEXT NOT NULL DEFAULT '',
            deleted INTEGER NOT NULL DEFAULT 0
        )"""
    )
    await conn.execute(
        "INSERT INTO episodic_memories (memory_id, content, user_id, agent_id, scope)"
        " VALUES ('legacy', 'old note', 'u1', NULL, 'user')"
    )
    await conn.commit()
    store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.ensure_schema()
    cursor = await conn.execute(
        "SELECT provenance, scope FROM episodic_memories WHERE memory_id = 'legacy'"
    )
    provenance, scope = await cursor.fetchone()
    assert scope == "global"
    assert json.loads(provenance)["contributors"] == ["u1"]
    await conn.close()


@pytest.mark.asyncio
async def test_sqlite_claim_and_contribution_removal_roll_back(tmp_path: Any) -> None:
    store, conn = await _sqlite(str(tmp_path / "rollback.sqlite3"))
    try:
        await store.store(
            _memory(
                "shared",
                provenance=MemoryProvenance(contributors=["u1", "u2"], evidence_refs=[]),
            )
        )
        await conn.execute(
            "UPDATE episodic_memories SET agent_id = NULL WHERE memory_id = 'shared'"
        )
        await conn.commit()

        original = conn.execute

        async def fail_update(sql: str, *args: Any, **kwargs: Any) -> Any:
            if isinstance(sql, str) and sql.startswith("UPDATE episodic_memories SET agent_id"):
                raise RuntimeError("claim write failed")
            return await original(sql, *args, **kwargs)

        conn.execute = fail_update  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="claim write failed"):
            await store.claim_unowned("agent-1")
        conn.execute = original  # type: ignore[method-assign]
        cursor = await conn.execute(
            "SELECT agent_id FROM episodic_memories WHERE memory_id = 'shared'"
        )
        assert (await cursor.fetchone())[0] is None

        async def fail_upsert(sql: str, *args: Any, **kwargs: Any) -> Any:
            if isinstance(sql, str) and sql.lstrip().startswith("INSERT INTO episodic_memories"):
                raise RuntimeError("contribution write failed")
            return await original(sql, *args, **kwargs)

        conn.execute = fail_upsert  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="contribution write failed"):
            await store.delete_contributions("u1")
        conn.execute = original  # type: ignore[method-assign]
        cursor = await conn.execute(
            "SELECT provenance FROM episodic_memories WHERE memory_id = 'shared'"
        )
        stored = json.loads((await cursor.fetchone())[0])
        assert stored["contributors"] == ["u1", "u2"]
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_sqlite_project_claim_leaves_other_projects_unowned(tmp_path: Any) -> None:
    store, conn = await _sqlite(str(tmp_path / "project.sqlite3"))
    try:
        await store.store(_memory("a", scope=MemoryScope.PROJECT, project_id="proj-a"))
        await store.store(_memory("b", scope=MemoryScope.PROJECT, project_id="proj-b"))
        await conn.execute("UPDATE episodic_memories SET agent_id = NULL")
        await conn.commit()
        assert await store.claim_unowned("agent-1", project_id="proj-a") == 1
        assert [row.memory_id for row in await store.list_owned("agent-1")] == ["a"]
    finally:
        await conn.close()


class _Acquire:
    def __init__(self, conn: _Conn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _Conn:
        return self._conn

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _Txn:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _Conn:
    def __init__(self) -> None:
        self.agents: str | None = None
        self.rows: list[dict[str, Any]] = []
        self.status = "UPDATE 0"
        self.executed: list[str] = []

    def transaction(self) -> _Txn:
        return _Txn()

    async def execute(self, query: str, *args: Any) -> str:
        self.executed.append(query)
        return self.status

    async def fetchval(self, query: str, *args: Any) -> str | None:
        return self.agents

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        return self.rows


class _Pool:
    def __init__(self, conn: _Conn) -> None:
        self._conn = conn

    def acquire(self) -> _Acquire:
        return _Acquire(self._conn)


def test_postgres_owner_gate_refuses_a_blank_owner() -> None:
    with pytest.raises(MemoryOwnerRequired):
        _require_owner(_memory("blank", agent_id="  "))
    assert _require_owner(_memory("owned", agent_id="agent-1")) == "agent-1"


@pytest.mark.asyncio
async def test_postgres_rekey_skips_owner_assignment_without_the_agent_table() -> None:
    conn = _Conn()
    await _ownership_rekey(conn)
    assert not any("FROM persistent_agents" in query for query in conn.executed)

    conn.agents = "persistent_agents"
    await _ownership_rekey(conn)
    assert any("FROM persistent_agents" in query for query in conn.executed)


@pytest.mark.asyncio
async def test_postgres_reads_and_claims_cover_the_refusal_branches() -> None:
    conn = _Conn()
    store = PgEpisodicStore(_Pool(conn))  # type: ignore[arg-type]
    assert await store.retrieve("note") == []
    assert await store.retrieve("note", access=MemoryAccess(agent_id="", principal_id="x")) == []
    assert await store.list_owned("") == []

    row = {
        "memory_id": "orphan",
        "tier": "observation",
        "content": "needs an owner",
        "weight": 0.4,
        "org_id": "",
        "team_id": "",
        "agent_id": None,
        "user_id": "u1",
        "scope": "project",
        "project_id": "proj-a",
        "source": "",
        "context": {},
        "reinforcement_count": 0,
        "contradiction_count": 0,
        "created_at": None,
        "last_accessed_at": None,
        "deleted": False,
        "decay_rate": 0.01,
        "shared": False,
        "flagged_for_review": False,
        "run_id": None,
        "node_run_id": None,
        "attempt_id": None,
        "provenance": {"contributors": ["u2"], "evidence_refs": []},
    }
    conn.rows = [row]
    conn.status = "UPDATE 0"
    assert await store.claim_unowned("agent-1") == 0
    assert await store.claim_unowned("agent-1", project_id="proj-a") == 0
    conn.status = "UPDATE 1"
    assert await store.claim_unowned("agent-1", project_id="proj-a") == 1

    assert await store.delete_contributions("u1") == 0
    assert await store.delete_contributions("u2") == 1
