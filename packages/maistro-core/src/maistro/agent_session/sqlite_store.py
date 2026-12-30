"""Durable agent-session records over the deployment's SQLite database.

Same convention as `users/sqlite_store.py`: an injected ``aiosqlite``
connection, plain typed columns for everything that filters or orders, a JSON
payload column the model round-trips through, and an ``ensure_schema()`` under
the shared ``serialized_schema_upgrade`` discipline. The PostgreSQL tables come
from this store's mirrored DDL (``pg_store.py``); there is no Alembic
migration in this slice — the durable tables exist for tests and
single-command dev runs the way ``ensure_user_schema`` does.

Three tables:

- ``agent_sessions`` — identity (``user_id``, ``workspace_id``), lifecycle
  status, and the payload. ``user_id`` and ``workspace_id`` are indexed
  because every list a UI renders filters on them.
- ``agent_actions`` — the append-only audit trail. ``session_id`` and
  ``user_id`` indexed; there is no UPDATE and no DELETE anywhere in this
  store for actions, because an audit trail the agent could rewrite would be
  worthless as an audit trail.
- ``agent_run_ledger`` — one row per graph iteration, in chain order.

Lifecycle is enforced by guarded statements where it matters:
``update_focus`` writes ``WHERE status != 'closed'`` so the freeze is the
row's state and not only the operation lock's turn order; ``set_status`` is
the one write that reaches ``CLOSED`` and the one a CLOSED row refuses.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.agent_session.model import (
    ActionOutcome,
    AgentAction,
    AgentRunLedgerEntry,
    AgentSession,
    AgentSessionError,
    AgentSessionStatus,
    InvalidTransition,
    LedgerVerdict,
    SessionNotFound,
)
from maistro.agent_session.store import AgentSessionStore
from maistro.runs.evidence_json import json_of, model_of_json
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_sessions (
    session_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_user ON agent_sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_workspace ON agent_sessions (workspace_id);

CREATE TABLE IF NOT EXISTS agent_actions (
    action_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    outcome TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_actions_session ON agent_actions (session_id);
CREATE INDEX IF NOT EXISTS idx_agent_actions_user ON agent_actions (user_id);

CREATE TABLE IF NOT EXISTS agent_run_ledger (
    entry_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    goal_id TEXT,
    baseline_graph_hash TEXT NOT NULL,
    candidate_graph_hash TEXT NOT NULL,
    verdict TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_run_ledger_session ON agent_run_ledger (session_id);
"""


def _integrity_error() -> type[Exception]:
    """sqlite3's constraint error, resolved where the SQLite path runs."""
    import sqlite3

    err: type[Exception] = sqlite3.IntegrityError
    return err


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SqliteAgentSessionStore(AgentSessionStore):
    """The durable twin over one ``aiosqlite`` connection.

    M1 product-local projection: Agent

    SQLite twin of the session/loop-state projection of the canonical
    ``Agent`` (ontology owner: ``maistro.agents``) — conversation/loop state
    only; identity is ``maistro.users``, not this store.

    One connection, one operation lock: read-guard-write stays one operation
    for ordinary callers. Terminality is *also* expressed in the guarded
    statement, so a CLOSED refusal is the row's state and not only the
    lock's turn order.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        """Create the agent-session tables if the database does not have
        them yet."""
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
            await self._conn.commit()

    async def create_session(
        self,
        *,
        user_id: str,
        workspace_id: str,
        session_id: str | None = None,
        focus: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
    ) -> AgentSession:
        session = AgentSession(
            session_id=session_id
            or AgentSession.model_fields["session_id"].get_default(call_default_factory=True),
            user_id=user_id,
            workspace_id=workspace_id,
            focus=dict(focus or {}),
            config=dict(config or {}),
        )
        async with self._lock:
            try:
                await self._conn.execute(
                    """INSERT INTO agent_sessions (session_id, user_id, workspace_id, status,
                       created_at, updated_at, payload)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        session.session_id,
                        session.user_id,
                        session.workspace_id,
                        str(session.status),
                        session.created_at.isoformat(),
                        session.updated_at.isoformat(),
                        json_of(session),
                    ),
                )
            except _integrity_error() as exc:
                # A refused insert leaves the driver's implicit write
                # transaction open; rolling back releases the row locks so
                # the refusal does not deadlock the database for the next
                # writer.
                await self._conn.rollback()
                message = str(exc)
                if "session_id" in message:
                    raise AgentSessionError(
                        f"session id {session.session_id!r} already exists"
                    ) from exc
                raise
            await self._conn.commit()
        return session

    async def get_session(self, session_id: str) -> AgentSession | None:
        async with self._lock:
            return await self._load(session_id)

    async def _load(self, session_id: str) -> AgentSession | None:
        """Read one session. The caller holds ``_lock``."""
        cursor = await self._conn.execute(
            "SELECT payload FROM agent_sessions WHERE session_id = ?", (session_id,)
        )
        row = await cursor.fetchone()
        return None if row is None else model_of_json(AgentSession, row[0])

    async def list_sessions_by_user(
        self, user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[AgentSession]:
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM agent_sessions
                   WHERE user_id = ?
                   ORDER BY created_at, session_id LIMIT ? OFFSET ?""",
                (user_id, limit, offset),
            )
            rows = await cursor.fetchall()
        return [model_of_json(AgentSession, r[0]) for r in rows]

    async def update_focus(self, session_id: str, focus: dict[str, Any]) -> AgentSession:
        # The pre-check keeps the public refusal. The write re-reads under the
        # lock so a pause that landed after this read stays in the payload.
        await self._require_mutable(session_id)
        replacement = dict(focus)
        refused = False
        updated: AgentSession | None = None
        async with self._lock:
            current = await self._load(session_id)
            if current is None or current.status is AgentSessionStatus.CLOSED:
                refused = True
            else:
                updated = current.model_copy(update={"focus": replacement, "updated_at": _utcnow()})
                cursor = await self._conn.execute(
                    """UPDATE agent_sessions
                       SET payload = ?, updated_at = ?
                       WHERE session_id = ? AND status != 'closed'""",
                    (json_of(updated), updated.updated_at.isoformat(), updated.session_id),
                )
                await self._conn.commit()
                if cursor.rowcount == 0:
                    refused = True
                    updated = None
        if updated is not None and not refused:
            return updated
        await self._require_mutable(session_id)
        raise SessionNotFound(session_id)

    async def set_status(self, session_id: str, status: AgentSessionStatus) -> AgentSession:
        updated: AgentSession | None = None
        async with self._lock:
            session = await self._load(session_id)
            if session is None:
                raise SessionNotFound(session_id)
            if session.status is status:
                return session
            if session.status is AgentSessionStatus.CLOSED:
                raise InvalidTransition(session_id, session.status, status)
            updated = session.model_copy(update={"status": status, "updated_at": _utcnow()})
            # The one write that reaches CLOSED, and the one a CLOSED row refuses
            # by the guard above: pausing and resuming are reversible, closing is
            # not.
            cursor = await self._conn.execute(
                """UPDATE agent_sessions
                   SET status = ?, payload = ?, updated_at = ?
                   WHERE session_id = ? AND status != 'closed'""",
                (str(status), json_of(updated), updated.updated_at.isoformat(), session_id),
            )
            await self._conn.commit()
            if cursor.rowcount == 0:
                updated = None
        if updated is not None:
            return updated
        current = await self._require(session_id)
        raise InvalidTransition(session_id, current.status, status)

    async def record_action(
        self,
        *,
        session_id: str,
        user_id: str,
        kind: str,
        outcome: ActionOutcome,
        reason: dict[str, Any] | None = None,
        detail: dict[str, Any] | None = None,
        action_id: str | None = None,
    ) -> AgentAction:
        action = AgentAction(
            action_id=action_id
            or AgentAction.model_fields["action_id"].get_default(call_default_factory=True),
            session_id=session_id,
            user_id=user_id,
            kind=kind,
            outcome=outcome,
            reason=dict(reason or {}),
            detail=dict(detail or {}),
        )
        async with self._lock:
            try:
                cursor = await self._conn.execute(
                    """INSERT INTO agent_actions (action_id, session_id, user_id, kind, outcome,
                       created_at, payload)
                       SELECT ?, ?, ?, ?, ?, ?, ?
                       WHERE EXISTS (SELECT 1 FROM agent_sessions
                                     WHERE session_id = ? AND user_id = ? AND status != 'closed')""",
                    (
                        action.action_id,
                        action.session_id,
                        action.user_id,
                        action.kind,
                        str(action.outcome),
                        action.created_at.isoformat(),
                        json_of(action),
                        session_id,
                        user_id,
                    ),
                )
            except _integrity_error() as exc:
                # Same discipline as create_session: release the dangling
                # write transaction before refusing.
                await self._conn.rollback()
                message = str(exc)
                if "action_id" in message:
                    raise AgentSessionError(
                        f"action id {action.action_id!r} already exists"
                    ) from exc
                raise
            await self._conn.commit()
            inserted = cursor.rowcount
        if inserted == 0:
            session = await self._require(session_id)
            if session.user_id != user_id:
                raise AgentSessionError(
                    f"action user {user_id!r} does not own session {session_id!r}"
                )
            raise InvalidTransition(session_id, session.status, "record_action")
        return action

    async def list_actions(self, session_id: str, *, limit: int = 100) -> list[AgentAction]:
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM agent_actions
                   WHERE session_id = ?
                   ORDER BY created_at DESC, action_id DESC LIMIT ?""",
                (session_id, limit),
            )
            rows = await cursor.fetchall()
        return [model_of_json(AgentAction, r[0]) for r in rows]

    async def record_ledger_entry(
        self,
        *,
        session_id: str,
        baseline_graph_hash: str,
        candidate_graph_hash: str,
        verdict: LedgerVerdict,
        goal_id: str | None = None,
        evaluation: dict[str, Any] | None = None,
        entry_id: str | None = None,
    ) -> AgentRunLedgerEntry:
        entry = AgentRunLedgerEntry(
            entry_id=entry_id
            or AgentRunLedgerEntry.model_fields["entry_id"].get_default(call_default_factory=True),
            session_id=session_id,
            goal_id=goal_id,
            baseline_graph_hash=baseline_graph_hash,
            candidate_graph_hash=candidate_graph_hash,
            evaluation=dict(evaluation or {}),
            verdict=verdict,
        )
        async with self._lock:
            try:
                cursor = await self._conn.execute(
                    """INSERT INTO agent_run_ledger (entry_id, session_id, goal_id,
                       baseline_graph_hash, candidate_graph_hash, verdict, created_at, payload)
                       SELECT ?, ?, ?, ?, ?, ?, ?, ?
                       WHERE EXISTS (SELECT 1 FROM agent_sessions
                                     WHERE session_id = ? AND status != 'closed')""",
                    (
                        entry.entry_id,
                        entry.session_id,
                        entry.goal_id,
                        entry.baseline_graph_hash,
                        entry.candidate_graph_hash,
                        str(entry.verdict),
                        entry.created_at.isoformat(),
                        json_of(entry),
                        session_id,
                    ),
                )
            except _integrity_error() as exc:
                # Same discipline as create_session: release the dangling
                # write transaction before refusing.
                await self._conn.rollback()
                message = str(exc)
                if "entry_id" in message:
                    raise AgentSessionError(
                        f"ledger entry id {entry.entry_id!r} already exists"
                    ) from exc
                raise
            await self._conn.commit()
            inserted = cursor.rowcount
        if inserted == 0:
            session = await self._require(session_id)
            raise InvalidTransition(session_id, session.status, "record_ledger_entry")
        return entry

    async def list_ledger(self, session_id: str, *, limit: int = 100) -> list[AgentRunLedgerEntry]:
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM agent_run_ledger
                   WHERE session_id = ?
                   ORDER BY created_at, entry_id LIMIT ?""",
                (session_id, limit),
            )
            rows = await cursor.fetchall()
        return [model_of_json(AgentRunLedgerEntry, r[0]) for r in rows]

    # -- internals ---------------------------------------------------------

    async def _require(self, session_id: str) -> AgentSession:
        session = await self.get_session(session_id)
        if session is None:
            raise SessionNotFound(session_id)
        return session

    async def _require_mutable(self, session_id: str) -> AgentSession:
        """A session a mutator other than ``set_status`` may touch. CLOSED is
        the freeze — the typed refusal, re-derived from the record rather
        than guessed."""
        session = await self._require(session_id)
        if session.status is AgentSessionStatus.CLOSED:
            raise InvalidTransition(session_id, session.status, "mutate")
        return session


__all__ = ["SqliteAgentSessionStore"]
