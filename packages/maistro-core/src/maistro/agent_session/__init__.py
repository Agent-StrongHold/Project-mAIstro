"""The persistent agent's durable state (`maistro.agent_session`).

The resident intelligence of a workspace (``docs/architecture/persistent-agent.md``):
one :class:`AgentSessionStore` protocol with an in-memory reference and
SQLite and PostgreSQL twins, all held to one conformance suite. The session
owns the loop's durable state; :class:`AgentAction` is the append-only audit
trail of what the agent did on the user's behalf; :class:`AgentRunLedgerEntry`
records each graph iteration's baseline, candidate, evaluation, and verdict.
Identity is the canonical ``User`` (``maistro.users``); the agent acts as the
user and never holds rights of its own.
"""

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
from maistro.agent_session.store import AgentSessionStore, InMemoryAgentSessionStore

__all__ = [
    "ActionOutcome",
    "AgentAction",
    "AgentRunLedgerEntry",
    "AgentSession",
    "AgentSessionError",
    "AgentSessionStatus",
    "AgentSessionStore",
    "InMemoryAgentSessionStore",
    "InvalidTransition",
    "LedgerVerdict",
    "SessionNotFound",
]
