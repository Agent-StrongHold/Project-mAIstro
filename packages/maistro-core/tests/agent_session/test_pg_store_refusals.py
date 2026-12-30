"""PostgreSQL agent-session refusals that the happy-path suite does not take."""

from __future__ import annotations

from typing import Any

import pytest
from asyncpg.exceptions import UniqueViolationError

from maistro.agent_session.model import (
    ActionOutcome,
    AgentSession,
    AgentSessionError,
    AgentSessionStatus,
    InvalidTransition,
    LedgerVerdict,
    SessionNotFound,
)
from maistro.agent_session.pg_store import PgAgentSessionStore
from maistro.runs.evidence_json import json_of

pytestmark = [pytest.mark.contract("behavioral")]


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
        self.raise_constraint: str | None = None
        self.row: dict[str, Any] | None = None
        self.rowcount = "UPDATE 1"

    def transaction(self) -> _Txn:
        return _Txn()

    async def execute(self, query: str, *args: Any) -> str:
        if self.raise_constraint is not None and "INSERT" in query:
            error = UniqueViolationError("duplicate")
            error.constraint_name = self.raise_constraint
            raise error
        return self.rowcount

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        return self.row


class _Pool:
    def __init__(self, conn: _Conn) -> None:
        self._conn = conn

    def acquire(self) -> _Acquire:
        return _Acquire(self._conn)


def _store(conn: _Conn) -> PgAgentSessionStore:
    return PgAgentSessionStore(_Pool(conn))  # type: ignore[arg-type]


async def test_a_non_primary_key_collision_is_not_translated() -> None:
    conn = _Conn()
    conn.raise_constraint = "agent_sessions_user_workspace_key"
    store = _store(conn)
    with pytest.raises(UniqueViolationError):
        await store.create_session(user_id="u1", workspace_id="w1", session_id="s1")

    session = AgentSession(session_id="s1", user_id="u1", workspace_id="w1")
    conn.row = {"payload": json_of(session)}
    with pytest.raises(UniqueViolationError):
        await store.record_action(
            session_id="s1",
            user_id="u1",
            kind="goal.create",
            outcome=ActionOutcome.SUCCEEDED,
            action_id="a1",
        )
    with pytest.raises(UniqueViolationError):
        await store.record_ledger_entry(
            session_id="s1",
            baseline_graph_hash="",
            candidate_graph_hash="hash-1",
            verdict=LedgerVerdict.DISCARDED,
            entry_id="e1",
        )


async def test_primary_key_collisions_become_session_errors() -> None:
    conn = _Conn()
    store = _store(conn)
    conn.raise_constraint = "agent_sessions_pkey"
    with pytest.raises(AgentSessionError, match="already exists"):
        await store.create_session(user_id="u1", workspace_id="w1", session_id="s1")

    session = AgentSession(session_id="s1", user_id="u1", workspace_id="w1")
    conn.row = {"payload": json_of(session)}
    conn.raise_constraint = "agent_actions_pkey"
    with pytest.raises(AgentSessionError, match="already exists"):
        await store.record_action(
            session_id="s1",
            user_id="u1",
            kind="goal.create",
            outcome=ActionOutcome.SUCCEEDED,
            action_id="a1",
        )
    conn.raise_constraint = "agent_run_ledger_pkey"
    with pytest.raises(AgentSessionError, match="already exists"):
        await store.record_ledger_entry(
            session_id="s1",
            baseline_graph_hash="",
            candidate_graph_hash="hash-1",
            verdict=LedgerVerdict.DISCARDED,
            entry_id="e1",
        )


async def test_focus_write_refuses_a_row_that_vanished_or_closed() -> None:
    conn = _Conn()
    store = _store(conn)
    session = AgentSession(session_id="s1", user_id="u1", workspace_id="w1")

    async def still_open(session_id: str) -> AgentSession:
        return session

    store._require_mutable = still_open  # type: ignore[method-assign]
    conn.row = None
    with pytest.raises(SessionNotFound):
        await store.update_focus("s1", {"goal": "x"})

    closed = session.model_copy(update={"status": AgentSessionStatus.CLOSED})
    conn.row = {"payload": json_of(closed)}
    with pytest.raises(InvalidTransition):
        await store.update_focus("s1", {"goal": "x"})


async def test_status_write_refuses_a_zero_rowcount() -> None:
    conn = _Conn()
    store = _store(conn)
    session = AgentSession(session_id="s1", user_id="u1", workspace_id="w1")
    conn.row = {"payload": json_of(session)}
    conn.rowcount = "UPDATE 0"
    with pytest.raises(InvalidTransition):
        await store.set_status("s1", AgentSessionStatus.PAUSED)
