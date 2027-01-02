"""The agent-session store contract, run identically against every backend.

Same discipline as the User store suite: one parametrized fixture runs the
in-memory reference, the SQLite twin, and the PostgreSQL twin through the
same cases, so "the durable stores behave like the reference" is a
comparison, not a docstring assertion. Running the reference in here is what
makes the cases mean anything: a rule only the durable twins are tested
against is a rule the reference can silently break.

The cases are grouped by the rules the store exists to enforce:

- **the lifecycle is a lifecycle** — sessions start ACTIVE, pause and resume
  are reversible, ``CLOSED`` is reachable only through ``set_status`` and is
  terminal; every mutator except ``set_status`` refuses a CLOSED session
  with ``InvalidTransition``.
- **the audit surfaces are append-only** — actions list newest-first with a
  limit (the UI's "what has the agent been doing" view), the ledger lists in
  chain order (each entry's candidate is the next entry's baseline), and
  neither surface offers an update or a delete.
- **every record hangs off a real session** — audit rows and ledger entries
  against a missing session raise ``SessionNotFound``, the same typed error
  family every refusal in this store speaks.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any
from uuid import uuid4

import pytest

from maistro.agent_session import (
    ActionOutcome,
    AgentAction,
    AgentRunLedgerEntry,
    AgentSession,
    AgentSessionError,
    AgentSessionStatus,
    AgentSessionStore,
    InMemoryAgentSessionStore,
    InvalidTransition,
    LedgerVerdict,
    SessionNotFound,
)
from maistro.testing.postgres import postgres_dsn


class _MemoryBackend:
    """The reference. One store object for the whole leg."""

    durable = False

    def __init__(self) -> None:
        self._store = InMemoryAgentSessionStore()

    async def store(self) -> AgentSessionStore:
        return self._store

    async def close(self) -> None:
        return None


class _SqliteBackend:
    """A file on disk; each ``store()`` reopens the database from scratch, so
    round-trip legs prove durability and not just dictionary behavior."""

    durable = True

    def __init__(self, tmp_path) -> None:
        self._path = tmp_path / "agent_sessions.db"
        self._connections: list = []

    async def store(self) -> AgentSessionStore:
        import aiosqlite

        from maistro.agent_session.sqlite_store import SqliteAgentSessionStore

        conn = await aiosqlite.connect(self._path)
        self._connections.append(conn)
        store = SqliteAgentSessionStore(conn)
        await store.ensure_schema()
        return store

    async def close(self) -> None:
        for conn in self._connections:
            await conn.close()


class _PostgresBackend:
    """A migrated database; every ``store()`` is a fresh object on one pool."""

    durable = True

    def __init__(self, pool) -> None:
        self._pool = pool

    async def store(self) -> AgentSessionStore:
        from maistro.agent_session.pg_store import PgAgentSessionStore, ensure_agent_session_schema

        await ensure_agent_session_schema(self._pool)
        return PgAgentSessionStore(self._pool)

    async def close(self) -> None:
        return None


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def backend(request, tmp_path):
    if request.param == "memory":
        yield _MemoryBackend()
        return
    if request.param == "sqlite":
        made = _SqliteBackend(tmp_path)
        yield made
        await made.close()
        return
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            msg = (
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL agent-session leg cannot run and must not be "
                "silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")
    asyncpg = pytest.importorskip("asyncpg")
    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    try:
        yield _PostgresBackend(pool)
    finally:
        await pool.close()


async def _session(backend, **kwargs: Any) -> AgentSession:
    store = await backend.store()
    defaults: dict[str, Any] = {
        "user_id": f"u-{uuid4().hex[:10]}",
        "workspace_id": f"w-{uuid4().hex[:10]}",
    }
    defaults.update(kwargs)
    return await store.create_session(**defaults)


# ---------------------------------------------------------------------------
# Create / read
# ---------------------------------------------------------------------------


async def test_create_starts_active_and_round_trips_through_a_fresh_store(backend) -> None:
    """A new resident is always ACTIVE — no caller-supplied status, because a
    session that began closed or paused never lived — and the loop state and
    config survive the store boundary whole."""
    store = await backend.store()
    session = await store.create_session(
        user_id="u-1",
        workspace_id="w-1",
        focus={"goal": "g-1", "step": "author"},
        config={"model": "flash", "cadence": "hourly"},
    )
    assert isinstance(store, AgentSessionStore)
    assert session.status is AgentSessionStatus.ACTIVE
    assert session.is_active
    assert not session.is_closed
    # created_at and updated_at are stamped by separate default-factory calls
    # on a fresh record; equality is not a guarantee the model makes.
    assert session.updated_at >= session.created_at

    reopened = await backend.store()
    fetched = await reopened.get_session(session.session_id)
    assert fetched == session
    assert fetched is not None
    assert fetched.focus == {"goal": "g-1", "step": "author"}
    assert fetched.config == {"model": "flash", "cadence": "hourly"}
    assert await reopened.get_session(f"missing-{uuid4().hex}") is None


async def test_missing_session_is_none_or_a_typed_not_found(backend) -> None:
    """Reads answer ``None`` for a missing id; writes refuse with
    :class:`SessionNotFound` — the audit surfaces must not silently record
    rows that point at a ghost session."""
    store = await backend.store()
    missing = f"missing-{uuid4().hex}"
    assert await store.get_session(missing) is None
    with pytest.raises(SessionNotFound):
        await store.update_focus(missing, {"goal": "x"})
    with pytest.raises(SessionNotFound):
        await store.set_status(missing, AgentSessionStatus.PAUSED)
    with pytest.raises(SessionNotFound):
        await store.record_action(
            session_id=missing, user_id="u-1", kind="goal.create", outcome=ActionOutcome.SUCCEEDED
        )
    with pytest.raises(SessionNotFound):
        await store.record_ledger_entry(
            session_id=missing,
            baseline_graph_hash="a",
            candidate_graph_hash="b",
            verdict=LedgerVerdict.PROMOTED,
        )


async def test_list_sessions_by_user_scopes_to_the_user_and_orders_by_creation(backend) -> None:
    store = await backend.store()
    alice, bob = f"alice-{uuid4().hex[:6]}", f"bob-{uuid4().hex[:6]}"
    mine = [
        await store.create_session(user_id=alice, workspace_id=f"w-{uuid4().hex[:6]}")
        for _ in range(3)
    ]
    await store.create_session(user_id=bob, workspace_id="w-other")
    await asyncio.sleep(0.005)
    after = await store.create_session(user_id=alice, workspace_id=f"w-{uuid4().hex[:6]}")

    listed = await store.list_sessions_by_user(alice)
    assert [s.session_id for s in listed] == [s.session_id for s in [*mine, after]]
    assert all(s.user_id == alice for s in listed)
    assert await store.list_sessions_by_user(alice, limit=2) == listed[:2]
    assert await store.list_sessions_by_user(alice, offset=3) == [after]
    assert await store.list_sessions_by_user(alice, limit=0) == []


# ---------------------------------------------------------------------------
# Focus
# ---------------------------------------------------------------------------


async def test_update_focus_replaces_whole_and_round_trips(backend) -> None:
    """Focus is a loop-state document replaced whole — not a patch — and the
    replacement is durable while the config beside it is untouched."""
    session = await _session(backend, focus={"goal": "old"}, config={"cadence": "hourly"})
    store = await backend.store()
    updated = await store.update_focus(
        session.session_id, {"goal": "new", "pending_decision": "confirm-share"}
    )
    assert updated.focus == {"goal": "new", "pending_decision": "confirm-share"}
    assert updated.config == {"cadence": "hourly"}
    assert updated.updated_at >= updated.created_at

    reopened = await backend.store()
    fetched = await reopened.get_session(session.session_id)
    assert fetched is not None
    assert fetched.focus == {"goal": "new", "pending_decision": "confirm-share"}
    assert fetched.config == {"cadence": "hourly"}


async def test_update_focus_keeps_a_pause_that_lands_during_the_write(backend) -> None:
    """Focus replacement must not rewrite a status that changed after the read.

    The durable stores used to persist the status they had read, so a pause
    that landed before the focus write disappeared from the payload while the
    status column stayed paused.
    """
    session = await _session(backend, focus={"goal": "old"})
    first = await backend.store()
    second = await backend.store()
    if not backend.durable:
        await first.update_focus(session.session_id, {"goal": "new"})
        paused = await second.set_status(session.session_id, AgentSessionStatus.PAUSED)
        assert paused.status is AgentSessionStatus.PAUSED
        return

    started = asyncio.Event()
    release = asyncio.Event()
    original_get = first.get_session

    async def gated_get(session_id: str):
        found = await original_get(session_id)
        if not started.is_set():
            started.set()
            await release.wait()
        return found

    first.get_session = gated_get  # type: ignore[method-assign]
    pending = asyncio.create_task(first.update_focus(session.session_id, {"goal": "new"}))
    await asyncio.wait_for(started.wait(), timeout=2)
    await second.set_status(session.session_id, AgentSessionStatus.PAUSED)
    release.set()
    updated = await asyncio.wait_for(pending, timeout=2)
    assert updated.focus == {"goal": "new"}
    stored = await second.get_session(session.session_id)
    assert stored is not None
    assert stored.status is AgentSessionStatus.PAUSED
    assert stored.focus == {"goal": "new"}


async def test_update_focus_is_allowed_while_paused(backend) -> None:
    """PAUSED suspends the loop, not the record: setting what a resumed
    session should focus on is exactly the bookkeeping a pause wants."""
    session = await _session(backend)
    store = await backend.store()
    paused = await store.set_status(session.session_id, AgentSessionStatus.PAUSED)
    assert paused.status is AgentSessionStatus.PAUSED
    updated = await store.update_focus(session.session_id, {"goal": "on-resume"})
    assert updated.focus == {"goal": "on-resume"}
    assert updated.status is AgentSessionStatus.PAUSED


async def test_closed_session_rejects_all_state_and_history_writes(backend) -> None:
    """CLOSED freezes both the loop state and its audit history. The only
    operation accepted against a CLOSED session is a read; otherwise an
    action or ledger entry could be backfilled after the agent was closed."""
    session = await _session(backend)
    store = await backend.store()
    await store.set_status(session.session_id, AgentSessionStatus.CLOSED)
    with pytest.raises(InvalidTransition):
        await store.update_focus(session.session_id, {"goal": "too-late"})
    with pytest.raises(InvalidTransition):
        await store.record_action(
            session_id=session.session_id,
            user_id=session.user_id,
            kind="goal.create",
            outcome=ActionOutcome.SUCCEEDED,
        )
    with pytest.raises(InvalidTransition):
        await store.record_ledger_entry(
            session_id=session.session_id,
            baseline_graph_hash="baseline",
            candidate_graph_hash="candidate",
            verdict=LedgerVerdict.PROMOTED,
        )
    assert await store.list_actions(session.session_id) == []
    assert await store.list_ledger(session.session_id) == []


async def test_action_user_must_own_session(backend) -> None:
    """The audit actor is the session's canonical user, never a caller-chosen
    identity that could forge attribution under someone else's resident."""
    session = await _session(backend)
    store = await backend.store()
    with pytest.raises(AgentSessionError):
        await store.record_action(
            session_id=session.session_id,
            user_id="somebody-else",
            kind="goal.create",
            outcome=ActionOutcome.SUCCEEDED,
        )
    assert await store.list_actions(session.session_id) == []


# ---------------------------------------------------------------------------
# Status transitions
# ---------------------------------------------------------------------------


async def test_pause_and_resume_round_trip_and_same_status_is_a_noop(backend) -> None:
    session = await _session(backend)
    store = await backend.store()
    paused = await store.set_status(session.session_id, AgentSessionStatus.PAUSED)
    assert paused.status is AgentSessionStatus.PAUSED
    assert await store.set_status(session.session_id, AgentSessionStatus.PAUSED) == paused
    resumed = await store.set_status(session.session_id, AgentSessionStatus.ACTIVE)
    assert resumed.status is AgentSessionStatus.ACTIVE
    assert resumed.updated_at > resumed.created_at
    reopened = await backend.store()
    fetched = await reopened.get_session(session.session_id)
    assert fetched is not None
    assert fetched.status is AgentSessionStatus.ACTIVE


async def test_closed_is_reachable_only_through_set_status(backend) -> None:
    """``create_session`` takes no status; ``update_focus`` moves no status.
    The one door to CLOSED is ``set_status`` — and a CLOSED session keeps its
    rows readable, because its history must stay attributable."""
    session = await _session(backend)
    store = await backend.store()
    touched = await store.update_focus(session.session_id, {"goal": "g"})
    assert touched.status is AgentSessionStatus.ACTIVE

    closed = await store.set_status(session.session_id, AgentSessionStatus.CLOSED)
    assert closed.status is AgentSessionStatus.CLOSED
    assert closed.is_closed
    reopened = await backend.store()
    assert (await reopened.get_session(session.session_id)) == closed


async def test_closed_is_terminal(backend) -> None:
    """Nothing moves out of CLOSED. The refusal names the move it refused,
    so a caller that hits it learns the lifecycle, not just that something
    failed."""
    session = await _session(backend)
    store = await backend.store()
    await store.set_status(session.session_id, AgentSessionStatus.CLOSED)
    for target in (AgentSessionStatus.ACTIVE, AgentSessionStatus.PAUSED):
        with pytest.raises(InvalidTransition) as refused:
            await store.set_status(session.session_id, target)
        assert isinstance(refused.value, AgentSessionError)
        assert refused.value.current == AgentSessionStatus.CLOSED
        assert refused.value.requested is target


# ---------------------------------------------------------------------------
# Actions: append-only audit trail
# ---------------------------------------------------------------------------


async def test_recorded_actions_list_newest_first_with_limit(backend) -> None:
    """The audit view reads the head: newest first, ``limit`` rows, and
    ``limit=0`` answers an empty page rather than everything."""
    session = await _session(backend)
    store = await backend.store()
    kinds = ["goal.create", "task.plan", "graph.author", "settings.update"]
    for kind in kinds:
        await store.record_action(
            session_id=session.session_id,
            user_id=session.user_id,
            kind=kind,
            outcome=ActionOutcome.SUCCEEDED,
            reason={"goal_id": "g-1"},
            detail={"requested_by": "user"},
        )
        await asyncio.sleep(0.005)

    listed = await store.list_actions(session.session_id)
    assert [a.kind for a in listed] == list(reversed(kinds))
    head = await store.list_actions(session.session_id, limit=2)
    assert [a.kind for a in head] == ["settings.update", "graph.author"]
    assert await store.list_actions(session.session_id, limit=0) == []
    # Every row is a full record, not a projection.
    assert isinstance(listed[-1], AgentAction)
    assert listed[-1].reason == {"goal_id": "g-1"}
    assert listed[-1].outcome is ActionOutcome.SUCCEEDED


async def test_actions_are_append_only(backend) -> None:
    """No update, no delete, and no re-record under an id already used: the
    audit trail is history, not state. The surface itself is the proof —
    a store that exposed a rewrite path would pass every value check."""
    session = await _session(backend)
    store = await backend.store()
    for forbidden in (
        "update_action",
        "delete_action",
        "update_ledger_entry",
        "delete_ledger_entry",
    ):
        assert not hasattr(store, forbidden), forbidden
    action = await store.record_action(
        session_id=session.session_id,
        user_id=session.user_id,
        kind="goal.create",
        outcome=ActionOutcome.SUCCEEDED,
    )
    with pytest.raises(AgentSessionError):
        await store.record_action(
            session_id=session.session_id,
            user_id=session.user_id,
            kind="goal.create",
            outcome=ActionOutcome.FAILED,
            action_id=action.action_id,
        )
    reopened = await backend.store()
    listed = await reopened.list_actions(session.session_id)
    assert len(listed) == 1
    assert listed[0].outcome is ActionOutcome.SUCCEEDED  # the first write stands


async def test_record_action_refuses_a_missing_session(backend) -> None:
    store = await backend.store()
    with pytest.raises(SessionNotFound):
        await store.record_action(
            session_id=f"missing-{uuid4().hex}",
            user_id="u-1",
            kind="goal.create",
            outcome=ActionOutcome.SUCCEEDED,
        )


# ---------------------------------------------------------------------------
# Ledger: the iteration chain
# ---------------------------------------------------------------------------


async def test_ledger_records_iterations_in_chain_order(backend) -> None:
    """Entry N's candidate is entry N+1's baseline, so the ledger reads as
    the argument the agent made — oldest first, verdicts and evaluations
    intact, and a goal-less iteration round-trips as ``goal_id=None``."""
    session = await _session(backend)
    store = await backend.store()
    chain = [
        ("hash-0", "hash-1", LedgerVerdict.PROMOTED, {"metric": 0.9}, "g-1"),
        ("hash-1", "hash-2", LedgerVerdict.DISCARDED, {"metric": 0.4}, "g-1"),
        ("hash-2", "hash-3", LedgerVerdict.ESCALATED, {"metric": None}, None),
    ]
    entries = []
    for baseline, candidate, verdict, evaluation, goal_id in chain:
        entries.append(
            await store.record_ledger_entry(
                session_id=session.session_id,
                baseline_graph_hash=baseline,
                candidate_graph_hash=candidate,
                verdict=verdict,
                evaluation=evaluation,
                goal_id=goal_id,
            )
        )
        await asyncio.sleep(0.005)

    assert isinstance(entries[-1], AgentRunLedgerEntry)
    assert entries[-1].goal_id is None
    assert entries[-1].verdict is LedgerVerdict.ESCALATED

    reopened = await backend.store()
    ledger = await reopened.list_ledger(session.session_id)
    assert [e.entry_id for e in ledger] == [e.entry_id for e in entries]
    assert [e.baseline_graph_hash for e in ledger] == ["hash-0", "hash-1", "hash-2"]
    assert [e.candidate_graph_hash for e in ledger] == ["hash-1", "hash-2", "hash-3"]
    assert ledger[1].evaluation == {"metric": 0.4}
    assert ledger[1].created_at == entries[1].created_at


async def test_ledger_refuses_a_missing_session(backend) -> None:
    store = await backend.store()
    with pytest.raises(SessionNotFound):
        await store.record_ledger_entry(
            session_id=f"missing-{uuid4().hex}",
            baseline_graph_hash="a",
            candidate_graph_hash="b",
            verdict=LedgerVerdict.DISCARDED,
        )


# ---------------------------------------------------------------------------
# Duplicate identity
# ---------------------------------------------------------------------------


async def test_duplicate_session_id_is_refused(backend) -> None:
    session_id = f"s-{uuid4().hex}"
    await _session(backend, session_id=session_id)
    store = await backend.store()
    with pytest.raises(AgentSessionError):
        await store.create_session(
            user_id=f"u-{uuid4().hex[:6]}", workspace_id="w-x", session_id=session_id
        )


async def test_model_refuses_blank_audit_fields() -> None:
    from maistro.agent_session.model import AgentAction, AgentRunLedgerEntry, AgentSession

    with pytest.raises(ValueError, match="must not be blank"):
        AgentSession(user_id=" ", workspace_id="ws")
    with pytest.raises(ValueError, match="kind must not be blank"):
        AgentAction(
            session_id="s",
            user_id="u",
            kind="  ",
            outcome=ActionOutcome.SUCCEEDED,
        )
    with pytest.raises(ValueError, match="graph hashes must not be blank"):
        AgentRunLedgerEntry(
            session_id="s",
            baseline_graph_hash="",
            candidate_graph_hash=" ",
            verdict=LedgerVerdict.DISCARDED,
        )
    with pytest.raises(ValueError, match="baseline_graph_hash"):
        AgentRunLedgerEntry(
            session_id="s",
            baseline_graph_hash="  ",
            candidate_graph_hash="abc",
            verdict=LedgerVerdict.DISCARDED,
        )
    genesis = AgentRunLedgerEntry(
        session_id="s",
        baseline_graph_hash="",
        candidate_graph_hash="abc",
        verdict=LedgerVerdict.DISCARDED,
    )
    assert genesis.baseline_graph_hash == ""


async def test_sqlite_focus_write_refuses_a_session_closed_after_the_precheck(tmp_path) -> None:
    import aiosqlite

    from maistro.agent_session.sqlite_store import SqliteAgentSessionStore

    conn = await aiosqlite.connect(tmp_path / "focus-race.db")
    store = SqliteAgentSessionStore(conn)
    await store.ensure_schema()
    session = await store.create_session(user_id="u-race", workspace_id="w-race")
    original = store._require_mutable

    async def close_after_precheck(session_id: str) -> AgentSession:
        current = await original(session_id)
        await conn.execute(
            "UPDATE agent_sessions SET status = 'closed' WHERE session_id = ?",
            (session_id,),
        )
        await conn.commit()
        return current

    store._require_mutable = close_after_precheck  # type: ignore[method-assign]
    try:
        with pytest.raises((InvalidTransition, SessionNotFound)):
            await store.update_focus(session.session_id, {"goal": "late"})
        with pytest.raises((InvalidTransition, SessionNotFound)):
            await store.set_status(session.session_id, AgentSessionStatus.PAUSED)
    finally:
        await conn.close()


async def test_duplicate_ledger_entry_id_is_refused(backend) -> None:
    session = await _session(backend)
    store = await backend.store()
    entry = await store.record_ledger_entry(
        session_id=session.session_id,
        baseline_graph_hash="",
        candidate_graph_hash="hash-1",
        verdict=LedgerVerdict.PROMOTED,
    )
    with pytest.raises(AgentSessionError):
        await store.record_ledger_entry(
            session_id=session.session_id,
            baseline_graph_hash="hash-1",
            candidate_graph_hash="hash-2",
            verdict=LedgerVerdict.PROMOTED,
            entry_id=entry.entry_id,
        )
