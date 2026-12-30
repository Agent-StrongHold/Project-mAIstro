"""The persistent Agent's durable session state (`maistro.agent_session`).

One :class:`AgentSessionStore` protocol with an in-memory reference and
SQLite and PostgreSQL twins, all held to one conformance suite. The session
owns conversation and loop state. It does not own the Agent's identity.
:class:`AgentAction` is the append-only audit trail of what the Agent did.
:class:`AgentRunLedgerEntry` records each graph iteration's baseline,
candidate, evaluation, and verdict.

The Agent is its own principal. A session records the owning user and the
agent, and the Agent does not authenticate as the user. The later Goal and
planning loop stays off this M1 store package.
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
