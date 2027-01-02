"""Project-only recall must not republish org-bound globals (#1247).

`list_by_scope` skips the scope hierarchy when the caller names no agent, user,
team, or org — SPEC-244 project changelog recall. That skip used to return
every row, so a `global` memory bound to an organization was visible to a
caller with no org context. `matches_scope` / `scope_predicate` already refuse
that wildcard; these stores have to apply the same clause on the skip path.
"""

from __future__ import annotations

from typing import Any

import pytest

from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.scopes import MemoryAccess
from maistro.persistence.pg_episodic import _scoped_list_query
from maistro.types.memory import EpisodicMemory, MemoryScope

pytest.importorskip("aiosqlite")
import aiosqlite

pytestmark = [pytest.mark.contract("behavioral")]


def _memory(memory_id: str, **fields: Any) -> EpisodicMemory:
    fields.setdefault("content", memory_id)
    fields.setdefault("agent_id", "agent-1")
    fields.setdefault("weight", 0.9)
    # A named project id re-keys a legacy scope onto project scope. Globals
    # stay global; the project row is the one that carries a project id.
    if fields.get("scope") is MemoryScope.GLOBAL or fields.get("scope") == "global":
        fields.pop("project_id", None)
    else:
        fields.setdefault("project_id", "proj-1")
    return EpisodicMemory(memory_id=memory_id, **fields)


def _corpus() -> list[EpisodicMemory]:
    return [
        _memory("bound", scope=MemoryScope.GLOBAL, org_id="org-a"),
        _memory("open", scope=MemoryScope.GLOBAL, org_id=""),
        _memory("changelog", scope=MemoryScope.ORGANIZATION, org_id="org-a"),
        _memory("other", scope=MemoryScope.GLOBAL, org_id="org-b"),
    ]


async def test_unscoped_recall_hides_org_bound_globals() -> None:
    """An episodic read answers one owning agent. Org id does not widen it,
    and a missing access context returns nothing."""
    volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    for memory in _corpus():
        await volatile.store(memory)

    access = MemoryAccess(agent_id="agent-1", principal_id="agent-1", project_id="proj-1")
    visible = {memory.memory_id for memory in await volatile.list_by_scope(access=access)}
    assert visible == {"bound", "open", "changelog", "other"}
    assert await volatile.list_by_scope() == []
    foreign = MemoryAccess(agent_id="agent-2", principal_id="agent-2", project_id="proj-1")
    assert await volatile.list_by_scope(access=foreign) == []

    conn = await aiosqlite.connect(":memory:")
    try:
        from maistro.persistence.sqlite_episodic import SqliteEpisodicStore

        durable = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await durable.ensure_schema()
        for memory in _corpus():
            await durable.store(memory)
        durable_ids = {memory.memory_id for memory in await durable.list_by_scope(access=access)}
        assert durable_ids == {"bound", "open", "changelog", "other"}
        assert await durable.list_by_scope() == []
    finally:
        await conn.close()

    sql, params = _scoped_list_query(access=access, min_weight=0.0, limit=50)
    assert "agent_id" in sql
    assert "deleted = FALSE" in sql
    assert params[0] == "agent-1"
    assert "proj-1" in params

    closed_sql, closed_params = _scoped_list_query(access=None, min_weight=0.0, limit=50)
    assert "FALSE" in closed_sql
    assert "agent-1" not in closed_params
