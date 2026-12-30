"""The agent-session store: one protocol, one conformance suite, three backends.

Same discipline as `users/store.py`: the in-memory store is the reference —
the definition of the contract — and the SQLite and PostgreSQL stores are its
durable twins over the deployment's existing database. All three run the same
conformance suite (``tests/agent_session/test_agent_session_store_conformance.py``),
so "the durable stores behave like the reference" is a comparison, not a
docstring assertion.

The store owns the resident's durable state and enforces the lifecycle rules
that make it trustworthy as an audit surface:

- **CLOSED is terminal and only ``set_status`` reaches it.** No method other
  than :meth:`AgentSessionStore.set_status` accepts ``CLOSED`` as a target,
  and every mutator except ``set_status`` refuses a CLOSED session with
  :class:`InvalidTransition` — an audit trail must not be editable after the
  fact, and a resumed session must never be one the user closed.
- **Actions and ledger entries are append-only.** The store builds each
  record (id, timestamp) and exposes no update or delete for either: what
  the agent did, and which graph version won, are history, not state.
- **Every record hangs off a real session.** ``record_action`` and
  ``record_ledger_entry`` refuse a session id that names nothing — an audit
  row pointing at a ghost session would be worse than no row.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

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


@runtime_checkable
class AgentSessionStore(Protocol):
    """Durable home of the persistent agent's state (`maistro.agent_session`).

    M1 product-local projection: Agent

    This store is the M1 product-local projection of the canonical ``Agent``
    (ontology owner: ``maistro.agents``) for conversation/loop state — it
    persists one agent's session, actions, and run ledger, not who the agent
    is: identity resolves through ``maistro.users``, not this store.
    """

    async def create_session(
        self,
        *,
        user_id: str,
        workspace_id: str,
        session_id: str | None = None,
        focus: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
    ) -> AgentSession:
        """Create an ACTIVE session for this user in this workspace. A new
        resident always starts ACTIVE — there is no caller-supplied status,
        because a session that began closed or paused never lived.

        Raises :class:`AgentSessionError` when ``session_id`` is already
        taken."""
        ...

    async def get_session(self, session_id: str) -> AgentSession | None:
        """The session with this id in any status, or ``None``. A CLOSED
        session stays readable — its history must remain attributable."""
        ...

    async def list_sessions_by_user(
        self, user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[AgentSession]:
        """The user's sessions across every workspace, oldest-created first
        with id as the tie-breaker. Closed sessions are included: the list
        answers "what has my agent been doing", not only "what is it doing
        now"."""
        ...

    async def update_focus(self, session_id: str, focus: dict[str, Any]) -> AgentSession:
        """Replace the loop-state document whole. Allowed while ACTIVE or
        PAUSED (paused suspends the loop, not the record); refused with
        :class:`InvalidTransition` on a CLOSED session — the one way the
        freeze is enforced twice."""
        ...

    async def set_status(self, session_id: str, status: AgentSessionStatus) -> AgentSession:
        """Move the lifecycle. The one mutation that accepts ``CLOSED``, and
        the one that acts on a CLOSED session — by refusing: a terminal
        session raises :class:`InvalidTransition` for any target. Pausing
        and resuming are reversible by design; closing is not."""
        ...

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
        """Append one audit row. The store assigns ``created_at``; the record
        is never updated or deleted afterwards. Raises
        :class:`SessionNotFound` when the session does not exist and
        :class:`AgentSessionError` when ``action_id`` is already taken."""
        ...

    async def list_actions(self, session_id: str, *, limit: int = 100) -> list[AgentAction]:
        """The session's audit trail, newest first — the UI's "what has the
        agent been doing" view reads the head of this list, so the newest
        entry is the cheapest one to fetch."""
        ...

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
        """Append one iteration to the run ledger. Raises
        :class:`SessionNotFound` when the session does not exist."""
        ...

    async def list_ledger(self, session_id: str, *, limit: int = 100) -> list[AgentRunLedgerEntry]:
        """The session's iterations in chain order (oldest first): entry N's
        candidate is entry N+1's baseline, so the ledger reads as the
        argument the agent made over time."""
        ...


class InMemoryAgentSessionStore:
    """Reference agent-session store: the contract the durable twins are
    held to.

    M1 product-local projection: Agent

    In-memory twin of the session/loop-state projection of the canonical
    ``Agent`` (ontology owner: ``maistro.agents``) — conversation/loop state
    only; identity is ``maistro.users``, not this store.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, AgentSession] = {}
        self._actions: dict[str, AgentAction] = {}
        self._ledger: dict[str, AgentRunLedgerEntry] = {}
        self._lock = asyncio.Lock()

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
            if session.session_id in self._sessions:
                raise AgentSessionError(f"session id {session.session_id!r} already exists")
            self._sessions[session.session_id] = session
        return session

    async def get_session(self, session_id: str) -> AgentSession | None:
        return self._sessions.get(session_id)

    async def list_sessions_by_user(
        self, user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[AgentSession]:
        ordered = sorted(
            (s for s in self._sessions.values() if s.user_id == user_id),
            key=lambda s: (s.created_at, s.session_id),
        )
        return ordered[offset : offset + limit]

    async def update_focus(self, session_id: str, focus: dict[str, Any]) -> AgentSession:
        async with self._lock:
            session = self._require_mutable(session_id)
            updated = session.model_copy(
                update={"focus": dict(focus), "updated_at": datetime.now(UTC)}
            )
            self._sessions[session_id] = updated
            return updated

    async def set_status(self, session_id: str, status: AgentSessionStatus) -> AgentSession:
        async with self._lock:
            session = self._require(session_id)
            if session.status is AgentSessionStatus.CLOSED:
                raise InvalidTransition(session_id, session.status, status)
            if session.status is status:
                return session
            updated = session.model_copy(update={"status": status, "updated_at": datetime.now(UTC)})
            self._sessions[session_id] = updated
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
        async with self._lock:
            session = self._require_mutable(session_id)
            if session.user_id != user_id:
                raise AgentSessionError(
                    f"action user {user_id!r} does not own session {session_id!r}"
                )
            if action.action_id in self._actions:
                raise AgentSessionError(f"action id {action.action_id!r} already exists")
            self._actions[action.action_id] = action
        return action

    async def list_actions(self, session_id: str, *, limit: int = 100) -> list[AgentAction]:
        ordered = sorted(
            (a for a in self._actions.values() if a.session_id == session_id),
            key=lambda a: (a.created_at, a.action_id),
            reverse=True,
        )
        return ordered[:limit]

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
            self._require_mutable(session_id)
            if entry.entry_id in self._ledger:
                raise AgentSessionError(f"ledger entry id {entry.entry_id!r} already exists")
            self._ledger[entry.entry_id] = entry
        return entry

    async def list_ledger(self, session_id: str, *, limit: int = 100) -> list[AgentRunLedgerEntry]:
        ordered = sorted(
            (e for e in self._ledger.values() if e.session_id == session_id),
            key=lambda e: (e.created_at, e.entry_id),
        )
        return ordered[:limit]

    # -- internals ---------------------------------------------------------

    def _require(self, session_id: str) -> AgentSession:
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFound(session_id)
        return session

    def _require_mutable(self, session_id: str) -> AgentSession:
        """A session a mutator other than ``set_status`` may touch: any live
        status. CLOSED is the freeze — the typed refusal, re-derived from the
        record rather than guessed."""
        session = self._require(session_id)
        if session.status is AgentSessionStatus.CLOSED:
            raise InvalidTransition(session_id, session.status, "mutate")
        return session


__all__ = [
    "AgentSessionStore",
    "InMemoryAgentSessionStore",
]
