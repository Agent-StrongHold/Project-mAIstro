"""The scope rule means the same thing in Python and in SQL (#710).

`matches_scope` decides in Python, `access_predicate` returns the same
decision as SQL. A durable store that re-typed the clauses would be a second
spelling of a visibility rule, so `access_predicate` is compiled from the
same rule and these tests drive both over one corpus.

The predicate is executed, not inspected: a test that asserted on the SQL
string would pass for a predicate no database accepts, and #328 is the record
of what that costs. SQLite is the engine here because it is enough to *run*
the expression; the PostgreSQL side is exercised against a real server in
`tests/persistence/test_episodic_store_conformance.py`.
"""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from typing import Any

import pytest

from maistro.memory.scopes import MemoryAccess, access_predicate, matches_scope
from maistro.types.memory import EpisodicMemory, MemoryScope, MemoryScopeRef

pytest.importorskip("aiosqlite")
import aiosqlite

pytestmark = [pytest.mark.contract("behavioral")]


def _memory(memory_id: str, **fields: Any) -> EpisodicMemory:
    return EpisodicMemory(memory_id=memory_id, content=memory_id, **fields)


#: Corpus for the ownership scope model (W1 §4.2/§4.3). Only the three
#: expressible scope types appear here: global, project, and system.
CORPUS: list[EpisodicMemory] = [
    _memory("global-owner-a", scope=MemoryScopeRef(type=MemoryScope.GLOBAL), agent_id="agent-a"),
    _memory("global-owner-b", scope=MemoryScopeRef(type=MemoryScope.GLOBAL), agent_id="agent-b"),
    _memory(
        "proj-a-agent-a",
        scope=MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-a"),
        agent_id="agent-a",
    ),
    _memory(
        "proj-a-agent-b",
        scope=MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-a"),
        agent_id="agent-b",
    ),
    _memory(
        "proj-b-agent-a",
        scope=MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-b"),
        agent_id="agent-a",
    ),
    _memory("system", scope=MemoryScopeRef(type=MemoryScope.SYSTEM), agent_id="agent-a"),
]

#: Access contexts exercised by both spellings. Each entry is a resolved
#: MemoryAccess or an explicitly unresolved one.
CALLERS: list[MemoryAccess | None] = [
    MemoryAccess(agent_id="agent-a", principal_id="agent-a"),  # global scope, no project
    MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-a"),  # project proj-a
    MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-b"),  # project proj-b
    MemoryAccess(agent_id="agent-b", principal_id="agent-b"),  # different agent
    None,  # unresolved → no rows
]


@pytest.fixture
async def corpus_db() -> AsyncIterator[Any]:
    """A SQLite table holding `CORPUS`, with the columns the predicate names."""
    conn = await aiosqlite.connect(":memory:")
    await conn.execute(
        "CREATE TABLE episodic_memories ("
        " memory_id TEXT, scope TEXT, project_id TEXT, agent_id TEXT)"
    )
    await conn.executemany(
        "INSERT INTO episodic_memories VALUES (?, ?, ?, ?)",
        [
            (
                m.memory_id,
                m.scope.type.value if isinstance(m.scope, MemoryScopeRef) else str(m.scope),
                (m.scope.project_id or "") if isinstance(m.scope, MemoryScopeRef) else "",
                m.agent_id or "",
            )
            for m in CORPUS
        ],
    )
    await conn.commit()
    try:
        yield conn
    finally:
        await conn.close()


def _python_visible(access: MemoryAccess | None) -> set[str]:
    return {m.memory_id for m in CORPUS if matches_scope(m, access)}


async def _sql_visible(conn: Any, access: MemoryAccess | None) -> set[str]:
    predicate, params = access_predicate(access, itertools.repeat("?"))
    cursor = await conn.execute(
        f"SELECT memory_id FROM episodic_memories WHERE {predicate}", tuple(params)
    )
    return {row[0] for row in await cursor.fetchall()}


class TestBothSpellingsAgree:
    @pytest.mark.ac("SPEC-083026-ba26/AC-3")
    @pytest.mark.parametrize("access", CALLERS, ids=lambda a: str(a) if a else "unresolved")
    async def test_the_same_memories_are_visible(
        self, corpus_db: Any, access: MemoryAccess | None
    ) -> None:
        assert await _sql_visible(corpus_db, access) == _python_visible(access)

    @pytest.mark.ac("SPEC-083026-ba26/AC-3")
    async def test_cross_agent_rows_are_invisible(self, corpus_db: Any) -> None:
        """An agent must never see another agent's records, even on matching scope."""
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a")
        assert "global-owner-b" not in _python_visible(access)
        assert "global-owner-b" not in await _sql_visible(corpus_db, access)
        assert "proj-a-agent-b" not in _python_visible(access)
        assert "proj-a-agent-b" not in await _sql_visible(corpus_db, access)

    @pytest.mark.ac("SPEC-083026-ba26/AC-3")
    async def test_cross_project_rows_are_invisible(self, corpus_db: Any) -> None:
        """A project-scoped row is invisible outside its own project."""
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-b")
        assert "proj-a-agent-a" not in _python_visible(access)
        assert "proj-a-agent-a" not in await _sql_visible(corpus_db, access)

    @pytest.mark.ac("SPEC-083026-ba26/AC-3")
    async def test_unresolved_access_returns_no_rows(self, corpus_db: Any) -> None:
        """Unresolved access → no rows, never a widened query."""
        assert _python_visible(None) == set()
        assert await _sql_visible(corpus_db, None) == set()

    @pytest.mark.ac("SPEC-083026-ba26/AC-3")
    async def test_global_memory_visible_across_projects_for_same_agent(
        self, corpus_db: Any
    ) -> None:
        """Global scope is not project-bound: same agent, any project."""
        for proj in (None, "proj-a", "proj-b"):
            access = MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id=proj)
            assert "global-owner-a" in _python_visible(access)
            assert "global-owner-a" in await _sql_visible(corpus_db, access)

    async def test_project_memory_visible_only_in_own_project(self, corpus_db: Any) -> None:
        """proj-a-agent-a is visible in proj-a context only."""
        in_a = MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-a")
        in_b = MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-b")
        assert "proj-a-agent-a" in _python_visible(in_a)
        assert "proj-a-agent-a" in await _sql_visible(corpus_db, in_a)
        assert "proj-a-agent-a" not in _python_visible(in_b)
        assert "proj-a-agent-a" not in await _sql_visible(corpus_db, in_b)


class TestThePredicateIsParameterised:
    async def test_no_caller_value_reaches_the_sql_text(self) -> None:
        """Every value is bound, so a scope id is data and never statement text."""
        predicate, params = access_predicate(
            MemoryAccess(agent_id="o'; DROP TABLE episodic_memories; --", principal_id="p"),
            itertools.repeat("?"),
        )
        assert "DROP TABLE" not in predicate
        assert "o'; DROP TABLE episodic_memories; --" in params

    async def test_a_bound_value_is_matched_literally(self, corpus_db: Any) -> None:
        """And the binding is real: a value that would be SQL if interpolated
        selects nothing rather than executing."""
        access = MemoryAccess(agent_id="agent-a' OR '1'='1", principal_id="p")
        assert await _sql_visible(corpus_db, access) == set()

    async def test_the_placeholders_are_drawn_in_parameter_order(self) -> None:
        """The numeric markers asyncpg needs are positional, so a predicate that
        drew them out of step with `params` would bind the project id to the
        agent clause. Asserted on the compiled text because the mismatch is
        invisible in SQLite, where every marker is `?`."""
        predicate, params = access_predicate(
            MemoryAccess(agent_id="agent-a", principal_id="p", project_id="proj-a"),
            (f"${index}" for index in itertools.count(1)),
        )
        assert params == ["agent-a", "proj-a"]
        assert "agent_id = $1" in predicate
        assert "project_id = $2" in predicate

    async def test_unresolved_produces_false_not_an_error(self) -> None:
        """`access_predicate(None, ...)` returns `FALSE`, not a raise."""
        predicate, params = access_predicate(None, itertools.repeat("?"))
        assert predicate.strip().upper() == "FALSE"
        assert params == []
