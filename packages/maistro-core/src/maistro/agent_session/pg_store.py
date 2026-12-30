"""PostgreSQL persistence for the persistent agent's state.

The durable twin of `sqlite_store.py` and of ``InMemoryAgentSessionStore``,
run against the same conformance suite. There is no Alembic migration in
this slice: ``ensure_agent_session_schema`` owns the DDL the way
``ensure_user_schema`` mirrors migration 081 — a database that never ran a
migration chain still gets the real durable tables, never a substitute
schema nobody migrates. The SQLite twin holds the same table catalogue under
its own dialect.

Layout follows the other canonical stores: the columns every read filters or
orders on are real columns (``session_id``, ``user_id``, ``workspace_id``,
``status``, ``created_at``; ``action_id``/``session_id``/``user_id``/``kind``/
``outcome``/``created_at`` for the audit trail; the ledger's hashes and
verdict), and the whole record rides in ``payload JSONB`` so a new field is
a model change, not a migration.

Two rules are enforced by the store rather than by a check-then-write alone:

- **Append-only surfaces stay append-only.** ``agent_actions`` and
  ``agent_run_ledger`` accept INSERT and SELECT and nothing else — an audit
  trail the agent could rewrite, and a ledger of which graph version won
  that could be edited after the fact, would be worse than no record.
- **CLOSED is the row's state, not only the lock's turn order.**
  ``update_focus`` writes ``WHERE status != 'closed'`` so the freeze holds
  against another process on the same database; a zero rowcount re-derives
  the typed refusal from a fresh read.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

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
from maistro.runs.evidence_json import json_of, model_of

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

#: The tables the PostgreSQL agent-session store answers through. This slice
#: owns their DDL via ``_PG_SCHEMA`` below; no Alembic migration exists yet.
AGENT_SESSION_PG_TABLES: Final = ("agent_sessions", "agent_actions", "agent_run_ledger")

#: Matched against ``UniqueViolationError.constraint_name`` so a lost
#: insert-after-check race is translated into the domain error it means.
SESSIONS_PK_CONSTRAINT = "agent_sessions_pkey"
ACTIONS_PK_CONSTRAINT = "agent_actions_pkey"
LEDGER_PK_CONSTRAINT = "agent_run_ledger_pkey"

#: The agent-session tables' DDL, mirroring ``sqlite_store._SCHEMA`` table
#: for table (same discipline as users/pg_store.py mirrors migration 081).
_PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_sessions (
    session_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_user ON agent_sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_workspace ON agent_sessions (workspace_id);

CREATE TABLE IF NOT EXISTS agent_actions (
    action_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    outcome TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL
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
    created_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_run_ledger_session ON agent_run_ledger (session_id);
"""

#: Advisory-lock namespace for ``ensure_agent_session_schema``. Distinct from
#: every other store's key (``"user"``, ``"goal"``, ``"mais"``, ``"work"``,
#: ``"prop"``, ``"refe"``, ``"mael"``, ``"mau"``): any two processes running
#: it must agree, and no unrelated lock in this database should pick it.
_SCHEMA_LOCK_KEY = 0x7365_7373  # "sess"


async def ensure_agent_session_schema(pool: asyncpg.Pool) -> None:
    """Create the agent-session tables when the database does not have them.

    Idempotent and safe to call concurrently: ``CREATE TABLE IF NOT EXISTS``
    is not serialised, so two workers that both see a table as absent can
    both run the DDL and one loses with a ``pg_type`` unique violation. A
    transaction-scoped advisory lock serialises them and is released when
    the transaction ends, including by crash.
    """
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_KEY
        )  # pi-lens-ignore: python-sql-injection -- static SQL; key bound as $1
        await conn.execute(
            _PG_SCHEMA
        )  # pi-lens-ignore: python-sql-injection -- static schema constant; no interpolation


def _unique_violation() -> type[Exception]:
    """The asyncpg uniqueness error, imported where the PostgreSQL path runs.

    The module imports ``asyncpg`` only for typing, so the exception class is
    resolved lazily: SQLite and in-memory deployments never pay for it.
    """
    from asyncpg.exceptions import UniqueViolationError

    violation: type[Exception] = UniqueViolationError
    return violation


def _utcnow() -> datetime:
    return datetime.now(UTC)


class PgAgentSessionStore(AgentSessionStore):
    """The PostgreSQL agent-session store. One pool; append-only surfaces and
    terminality are enforced by the statements, not only by a check.

    M1 product-local projection: Agent

    PostgreSQL twin of the session/loop-state projection of the canonical
    ``Agent`` (ontology owner: ``maistro.agents``) — conversation/loop state
    only; identity is ``maistro.users``, not this store.
    """

    async def ensure_schema(self) -> None:
        """Create the agent-session tables if the database does not have
        them."""
        await ensure_agent_session_schema(self._pool)

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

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
        async with self._pool.acquire() as conn:
            try:
                await conn.execute(  # pi-lens-ignore: python-sql-injection -- static INSERT; every value is bound
                    """INSERT INTO agent_sessions (session_id, user_id, workspace_id, status,
                       created_at, updated_at, payload)
                       VALUES ($1, $2, $3, $4, $5, $6, $7::text::jsonb)""",
                    session.session_id,
                    session.user_id,
                    session.workspace_id,
                    str(session.status),
                    session.created_at,
                    session.updated_at,
                    json_of(session),
                )
            except _unique_violation() as exc:
                constraint = str(getattr(exc, "constraint_name", "") or "")
                if constraint == SESSIONS_PK_CONSTRAINT:
                    raise AgentSessionError(
                        f"session id {session.session_id!r} already exists"
                    ) from exc
                raise
        return session

    async def get_session(self, session_id: str) -> AgentSession | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT payload FROM agent_sessions WHERE session_id = $1", session_id
            )
        return None if row is None else model_of(AgentSession, row["payload"])

    async def list_sessions_by_user(
        self, user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[AgentSession]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM agent_sessions
                   WHERE user_id = $1
                   ORDER BY created_at, session_id LIMIT $2 OFFSET $3""",
                user_id,
                limit,
                offset,
            )
        return [model_of(AgentSession, r["payload"]) for r in rows]

    async def update_focus(self, session_id: str, focus: dict[str, Any]) -> AgentSession:
        # The pre-check keeps the public refusal. The write re-reads under the
        # row lock so a pause that landed after this read stays in the payload.
        await self._require_mutable(session_id)
        replacement = dict(focus)
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT payload FROM agent_sessions WHERE session_id = $1 FOR UPDATE",
                session_id,
            )
            if row is None:
                raise SessionNotFound(session_id)
            current = model_of(AgentSession, row["payload"])
            if current.status is AgentSessionStatus.CLOSED:
                raise InvalidTransition(session_id, current.status, "mutate")
            updated = current.model_copy(update={"focus": replacement, "updated_at": _utcnow()})
            await conn.execute(  # pi-lens-ignore: python-sql-injection -- static UPDATE; every value is bound
                """UPDATE agent_sessions
                   SET payload = $2::text::jsonb, updated_at = $3
                   WHERE session_id = $1 AND status != 'closed'""",
                updated.session_id,
                json_of(updated),
                updated.updated_at,
            )
        return updated

    async def set_status(self, session_id: str, status: AgentSessionStatus) -> AgentSession:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT payload FROM agent_sessions WHERE session_id = $1 FOR UPDATE",
                session_id,
            )
            if row is None:
                raise SessionNotFound(session_id)
            session = model_of(AgentSession, row["payload"])
            if session.status is status:
                return session
            if session.status is AgentSessionStatus.CLOSED:
                raise InvalidTransition(session_id, session.status, status)
            updated = session.model_copy(update={"status": status, "updated_at": _utcnow()})
            # The one write that reaches CLOSED, and the one a CLOSED row refuses
            # by the guard above: pausing and resuming are reversible, closing is
            # not.
            rowcount = await conn.execute(  # pi-lens-ignore: python-sql-injection -- static UPDATE; every value is bound
                """UPDATE agent_sessions
                   SET status = $2, payload = $3::text::jsonb, updated_at = $4
                   WHERE session_id = $1 AND status != 'closed'""",
                session_id,
                str(status),
                json_of(updated),
                updated.updated_at,
            )
            if rowcount.split()[-1] == "0":
                raise InvalidTransition(session_id, session.status, status)
        return updated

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
        async with self._pool.acquire() as conn:
            try:
                rowcount = await conn.execute(  # pi-lens-ignore: python-sql-injection -- static INSERT; every value is bound
                    """WITH owner AS (
                           SELECT session_id FROM agent_sessions
                           WHERE session_id = $2 AND user_id = $3 AND status != 'closed'
                           FOR UPDATE
                       )
                       INSERT INTO agent_actions (action_id, session_id, user_id, kind, outcome,
                           created_at, payload)
                       SELECT $1, $2, $3, $4, $5, $6, $7::text::jsonb FROM owner""",
                    action.action_id,
                    action.session_id,
                    action.user_id,
                    action.kind,
                    str(action.outcome),
                    action.created_at,
                    json_of(action),
                )
            except _unique_violation() as exc:
                constraint = str(getattr(exc, "constraint_name", "") or "")
                if constraint == ACTIONS_PK_CONSTRAINT:
                    raise AgentSessionError(
                        f"action id {action.action_id!r} already exists"
                    ) from exc
                raise
        if rowcount.split()[-1] == "0":
            session = await self._require(session_id)
            if session.user_id != user_id:
                raise AgentSessionError(
                    f"action user {user_id!r} does not own session {session_id!r}"
                )
            raise InvalidTransition(session_id, session.status, "record_action")
        return action

    async def list_actions(self, session_id: str, *, limit: int = 100) -> list[AgentAction]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM agent_actions
                   WHERE session_id = $1
                   ORDER BY created_at DESC, action_id DESC LIMIT $2""",
                session_id,
                limit,
            )
        return [model_of(AgentAction, r["payload"]) for r in rows]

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
        async with self._pool.acquire() as conn:
            try:
                rowcount = await conn.execute(  # pi-lens-ignore: python-sql-injection -- static INSERT; every value is bound
                    """WITH owner AS (
                           SELECT session_id FROM agent_sessions
                           WHERE session_id = $2 AND status != 'closed'
                           FOR UPDATE
                       )
                       INSERT INTO agent_run_ledger (entry_id, session_id, goal_id,
                           baseline_graph_hash, candidate_graph_hash, verdict, created_at, payload)
                       SELECT $1, $2, $3, $4, $5, $6, $7, $8::text::jsonb FROM owner""",
                    entry.entry_id,
                    entry.session_id,
                    entry.goal_id,
                    entry.baseline_graph_hash,
                    entry.candidate_graph_hash,
                    str(entry.verdict),
                    entry.created_at,
                    json_of(entry),
                )
            except _unique_violation() as exc:
                constraint = str(getattr(exc, "constraint_name", "") or "")
                if constraint == LEDGER_PK_CONSTRAINT:
                    raise AgentSessionError(
                        f"ledger entry id {entry.entry_id!r} already exists"
                    ) from exc
                raise
        if rowcount.split()[-1] == "0":
            session = await self._require(session_id)
            raise InvalidTransition(session_id, session.status, "record_ledger_entry")
        return entry

    async def list_ledger(self, session_id: str, *, limit: int = 100) -> list[AgentRunLedgerEntry]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM agent_run_ledger
                   WHERE session_id = $1
                   ORDER BY created_at, entry_id LIMIT $2""",
                session_id,
                limit,
            )
        return [model_of(AgentRunLedgerEntry, r["payload"]) for r in rows]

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


__all__ = [
    "ACTIONS_PK_CONSTRAINT",
    "AGENT_SESSION_PG_TABLES",
    "LEDGER_PK_CONSTRAINT",
    "SESSIONS_PK_CONSTRAINT",
    "PgAgentSessionStore",
    "ensure_agent_session_schema",
]
