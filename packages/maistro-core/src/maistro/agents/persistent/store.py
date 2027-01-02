"""The PersistentAgent store: one protocol, one conformance suite, three backends.

Same discipline as `users/store.py` and `agent_session/store.py`: the
in-memory store is the reference — the definition of the contract — and the
SQLite and PostgreSQL stores are its durable twins over the deployment's
existing database. All three run the same conformance suite
(``tests/agents/test_persistent_agent_store_conformance.py``), so "the
durable stores behave like the reference" is a comparison, not a docstring
assertion.

The store owns the **durable identity** (§3.1, §3.3). Four rules shape every
method:

- **Identity is durable, not derived.** "Restarting the server never creates
  a new agent identity" is :meth:`PersistentAgentStore.ensure_personal_agent`
  idempotence: the partial unique index on the user owner is the race guard —
  concurrent creators produce one winner and the losers re-read — so a fresh
  process naming its user gets the row that already exists, every time. The
  read paths (:meth:`get`, :meth:`get_personal_agent`, :meth:`exists`) never
  create: a lookup for a principal with no agent answers ``None``, not a
  new identity.
- **Exactly one authoritative owner, validated at the door.** Every creation
  path validates a ``user`` owner against the injected canonical
  :class:`~maistro.users.UserStore` — unknown or non-active fails closed
  with :class:`OwnerUserNotFound` / :class:`OwnerUserDisabled`. A ``team``
  owner fails closed with :class:`TeamOwnerUnavailable`: the schema is
  team-compatible, v1 has no team authority to validate against, and an
  unvalidated owner is an owner the record must not claim.
- **Identity fields are immutable.** ``agent_id``, ``org_id`` and ``owner``
  are written once at creation; no method takes them again.
  :meth:`set_status` is the only mutation, and it moves only ``status`` and
  ``updated_at`` — identity survives pause, hibernation, wake and disable
  unchanged.
- **The lifecycle is the §12.5 v1 subset.** Legal transitions only
  (:data:`~maistro.agents.persistent.model.STATUS_TRANSITIONS`); same-status
  is an idempotent no-op; ``DISABLED`` is terminal and immutable. A disabled
  agent stays readable — its history remains attributable — but no move
  leaves disabled.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from maistro.agents.persistent.model import (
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
from maistro.users import UserStore


@runtime_checkable
class PersistentAgentStore(Protocol):
    """Durable home of the PersistentAgent identity (§3.1).

    One authoritative owner per agent, validated against the canonical
    ``User`` store every backend is constructed with.
    """

    async def create(
        self,
        *,
        owner: AgentOwner,
        org_id: str,
        configuration_ref: str = "",
        agent_id: str | None = None,
    ) -> PersistentAgent:
        """Create an ACTIVE agent for one owner.

        A ``user`` owner must name an existing, active canonical ``User``
        (:class:`OwnerUserNotFound` / :class:`OwnerUserDisabled` otherwise);
        a ``team`` owner is refused with :class:`TeamOwnerUnavailable` — v1
        has no Team store to validate against, so it fails closed rather
        than fakes an owner. Exactly one personal agent may exist per user:
        a second ``create`` for the same user raises
        :class:`PersonalAgentAlreadyExists` (under the durable twins the
        partial unique index is the race guard). ``agent_id`` lets a
        crash-surviving caller name the identity up front, the same way
        ``create_session`` does; a duplicate raises
        :class:`PersistentAgentError`.
        """
        ...

    async def get(self, agent_id: str) -> PersistentAgent | None:
        """The agent with this id in any status, or ``None``. Never creates:
        a read is a read, and an identity that does not exist must not
        silently come into being because someone asked about it."""
        ...

    async def get_personal_agent(self, owner_user_id: str) -> PersistentAgent | None:
        """The user's one personal agent, or ``None`` when they have none.
        A read, not a get-or-create — no row is born from a lookup."""
        ...

    async def ensure_personal_agent(
        self,
        owner_user_id: str,
        *,
        org_id: str,
        configuration_ref: str = "",
    ) -> PersistentAgent:
        """Idempotent get-or-create of the user's personal agent.

        This is the "restarting the server never creates a new identity"
        operation (§3.3): a fresh process names its user and its org and
        gets the row that already exists. ``org_id`` and
        ``configuration_ref`` are the create-path inputs; once the agent
        exists they are ignored — ``org_id`` is immutable identity, so the
        first caller's value stands and later callers cannot rewrite it
        through this door. Concurrent callers race on the unique index:
        one creator wins, the losers re-read and return the winner's row.
        Refuses unknown or non-active users exactly like :meth:`create`.
        """
        ...

    async def list_for_owner(
        self, owner_user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[PersistentAgent]:
        """The user's agents, oldest-created first with id as the
        tie-breaker. Exactly one row can exist per user in v1 (§3.1); the
        list answers the future shapes — post-v1 team owners — without a
        second architecture. Unknown users list empty, not missing."""
        ...

    async def set_status(self, agent_id: str, status: PersistentAgentStatus) -> PersistentAgent:
        """Move the lifecycle (:data:`STATUS_TRANSITIONS`). Same-status is an
        idempotent no-op; any illegal move — including anything out of the
        terminal ``DISABLED`` — raises :class:`InvalidAgentTransition`.
        Identity fields never move: the returned record is the same agent
        with only ``status`` and ``updated_at`` changed. Raises
        :class:`AgentNotFound` for a missing id."""
        ...

    async def exists(self, agent_id: str) -> bool:
        """Whether an agent with this id exists. Never creates."""
        ...


class InMemoryPersistentAgentStore:
    """Reference PersistentAgent store: the contract the durable twins are
    held to."""

    def __init__(self, users: UserStore) -> None:
        self._users = users
        self._agents: dict[str, PersistentAgent] = {}
        self._by_owner: dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def create(
        self,
        *,
        owner: AgentOwner,
        org_id: str,
        configuration_ref: str = "",
        agent_id: str | None = None,
    ) -> PersistentAgent:
        await self._validate_owner(owner)
        agent = PersistentAgent(
            agent_id=agent_id
            or PersistentAgent.model_fields["agent_id"].get_default(call_default_factory=True),
            org_id=org_id,
            owner=owner,
            configuration_ref=configuration_ref,
        )
        async with self._lock:
            if agent.agent_id in self._agents:
                raise PersistentAgentError(f"agent id {agent.agent_id!r} already exists")
            if agent.owner.type == "user" and agent.owner.id in self._by_owner:
                raise PersonalAgentAlreadyExists(agent.owner.id)
            self._agents[agent.agent_id] = agent
            if agent.owner.type == "user":
                self._by_owner[agent.owner.id] = agent.agent_id
        return agent

    async def get(self, agent_id: str) -> PersistentAgent | None:
        return self._agents.get(agent_id)

    async def get_personal_agent(self, owner_user_id: str) -> PersistentAgent | None:
        agent_id = self._by_owner.get(owner_user_id)
        return None if agent_id is None else self._agents.get(agent_id)

    async def ensure_personal_agent(
        self,
        owner_user_id: str,
        *,
        org_id: str,
        configuration_ref: str = "",
    ) -> PersistentAgent:
        existing = await self.get_personal_agent(owner_user_id)
        if existing is not None:
            return existing
        try:
            return await self.create(
                owner=AgentOwner(type="user", id=owner_user_id),
                org_id=org_id,
                configuration_ref=configuration_ref,
            )
        except PersonalAgentAlreadyExists:
            # The race lost to a concurrent creator: re-read and return the
            # winner's row — the same discipline the durable twins run
            # through their unique index.
            existing = await self.get_personal_agent(owner_user_id)
            if existing is None:  # pragma: no cover - the violation proves a row exists
                raise
            return existing

    async def list_for_owner(
        self, owner_user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[PersistentAgent]:
        agent_id = self._by_owner.get(owner_user_id)
        owned = [] if agent_id is None else [self._agents[agent_id]]
        return owned[offset : offset + limit]

    async def set_status(self, agent_id: str, status: PersistentAgentStatus) -> PersistentAgent:
        async with self._lock:
            agent = self._agents.get(agent_id)
            if agent is None:
                raise AgentNotFound(agent_id)
            if agent.status is status:
                return agent
            if not is_legal_transition(agent.status, status):
                raise InvalidAgentTransition(agent_id, agent.status, status)
            updated = agent.model_copy(update={"status": status, "updated_at": datetime.now(UTC)})
            self._agents[agent_id] = updated
            return updated

    async def exists(self, agent_id: str) -> bool:
        return agent_id in self._agents

    # -- internals ---------------------------------------------------------

    async def _validate_owner(self, owner: AgentOwner) -> None:
        """The door check: one authoritative owner, validated against the
        canonical ``User``. A team owner cannot be validated in v1 and is
        refused by name; an unknown or non-active user is refused by name."""
        if owner.type == "team":
            raise TeamOwnerUnavailable(owner.id)
        user = await self._users.get(owner.id)
        if user is None:
            raise OwnerUserNotFound(owner.id)
        if not user.is_active:
            raise OwnerUserDisabled(owner.id, user.status)


__all__ = [
    "InMemoryPersistentAgentStore",
    "PersistentAgentStore",
]
