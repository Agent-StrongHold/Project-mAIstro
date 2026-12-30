"""The PersistentAgent identity foundation (`maistro.agents.persistent`).

The durable intelligence identity of the persistent-agent specification
(``docs/architecture/persistent-agent.md`` §3.1, W1 #3231): one
:class:`PersistentAgentStore` protocol with an in-memory reference and
SQLite and PostgreSQL twins, all held to one conformance suite. The record
carries the one authoritative owner — validated against the canonical
:class:`~maistro.users.UserStore` every backend is constructed with — the
immutable identity fields ``agent_id``/``org_id``/``owner``, the
``configuration_ref`` pointer, and the §12.5 v1 lifecycle. Exactly one
personal agent may exist per user; a team owner is representable (the
schema is team-compatible) but no v1 door accepts it. This is identity, not
compute: workers, sessions and leases live around this record and never
own it.
"""

from maistro.agents.persistent.model import (
    STATUS_TRANSITIONS,
    AgentNotFound,
    AgentOwner,
    InvalidAgentTransition,
    OwnerUserDisabled,
    OwnerUserNotFound,
    PersistentAgent,
    PersistentAgentError,
    PersistentAgentStatus,
    PersonalAgentAlreadyExists,
    TeamOwnerUnavailable,
    is_legal_transition,
)
from maistro.agents.persistent.store import (
    InMemoryPersistentAgentStore,
    PersistentAgentStore,
)

__all__ = [
    "STATUS_TRANSITIONS",
    "AgentNotFound",
    "AgentOwner",
    "InMemoryPersistentAgentStore",
    "InvalidAgentTransition",
    "OwnerUserDisabled",
    "OwnerUserNotFound",
    "PersistentAgent",
    "PersistentAgentError",
    "PersistentAgentStatus",
    "PersistentAgentStore",
    "PersonalAgentAlreadyExists",
    "TeamOwnerUnavailable",
    "is_legal_transition",
]
