"""PostgreSQL persistence for the PersistentAgent identity.

The durable twin of `sqlite_store.py` and of ``InMemoryPersistentAgentStore``,
run against the same conformance suite. For a managed deployment the table
comes from Alembic migration ``083_persistent_agents``;
``ensure_persistent_agent_schema`` mirrors that DDL for tests and
single-command dev runs the way ``ensure_user_schema`` mirrors migration 081
— a database that never ran the chain still gets the real durable table,
never a substitute schema nobody migrates. The two DDL sources are held to
one catalogue by
``packages/maistro-core/tests/agents/test_persistent_agent_pg_schema_agreement.py``.

Layout follows the other canonical stores: the columns every read filters or
constrains on are real columns (``agent_id``, ``org_id``, ``owner_type``,
``owner_id``, ``status``, ``created_at``), and the whole record rides in
``payload JSONB`` so a new PersistentAgent field is a model change, not a
migration.

Three rules are enforced by the database rather than by a
check-then-write alone:

- **Exactly one personal agent per user** is a partial UNIQUE index on
  ``owner_id`` where ``owner_type = 'user'``. A lost insert-after-check race
  surfaces as ``UniqueViolationError`` and is translated by *matching the
  constraint name* (:data:`PERSONAL_OWNER_CONSTRAINT`) to
  :class:`PersonalAgentAlreadyExists`, while a PK collision
  (:data:`AGENTS_PK_CONSTRAINT`) keeps its own distinct error — so a
  violation on any *other* constraint keeps its own identity too.
  ``ensure_personal_agent`` is that race worn as a feature: one creator
  wins, the losers re-read the winner's committed row.
- **The owner is validated at the door.** The injected canonical
  ``UserStore`` is consulted before any insert — unknown or non-active
  principals create no rows.
- **Transitions are guarded on the UPDATE.** ``set_status`` writes
  ``WHERE agent_id = $1 AND status = $2`` with the status it read; a zero
  rowcount re-reads once and raises the typed refusal the row's fresh state
  dictates, so a concurrent mover cannot be silently overwritten.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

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
from maistro.agents.persistent.store import PersistentAgentStore
from maistro.runs.evidence_json import json_of, model_of
from maistro.users import UserStore

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

#: The table the PostgreSQL persistent-agent store answers through.
#: Migration 083 owns its DDL for managed deployments; ``_PG_SCHEMA`` below
#: mirrors it.
PERSISTENT_AGENTS_PG_TABLES: Final = ("persistent_agents",)

#: Matched against ``UniqueViolationError.constraint_name`` so the lost
#: insert-after-check race is translated into the domain error it means —
#: and only that race: a PK collision is a different refusal.
PERSONAL_OWNER_CONSTRAINT = "uq_persistent_agents_personal_owner"
AGENTS_PK_CONSTRAINT = "persistent_agents_pkey"

#: The persistent-agent table's DDL, mirroring
#: ``alembic/versions/083_persistent_agents.py`` statement for statement
#: (same discipline as users/pg_store.py mirrors migration 081).
_PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS persistent_agents (
    agent_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    owner_type TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_persistent_agents_personal_owner
    ON persistent_agents (owner_id) WHERE owner_type = 'user';
CREATE INDEX IF NOT EXISTS idx_persistent_agents_status ON persistent_agents (status);
"""

#: Advisory-lock namespace for ``ensure_persistent_agent_schema``. Distinct
#: from every other store's key (``"user"``, ``"sess"``, ``"goal"``,
#: ``"mais"``, ``"work"``, ``"prop"``, ``"refe"``, ``"mael"``, ``"mau"``):
#: any two processes running it must agree, and no unrelated lock in this
#: database should pick it.
_SCHEMA_LOCK_KEY = 0x6167_6E74  # "agnt"


async def ensure_persistent_agent_schema(pool: asyncpg.Pool) -> None:
    """Create the persistent-agent table when the database does not have it.

    Idempotent and safe to call concurrently: ``CREATE TABLE IF NOT EXISTS``
    is not serialised, so two workers that both see the table as absent can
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


class PgPersistentAgentStore(PersistentAgentStore):
    """The PostgreSQL PersistentAgent store. One pool; the exactly-one
    invariant and the transition guard are the database's, not only a
    check-then-write's."""

    async def ensure_schema(self) -> None:
        """Create the persistent-agent table if the database does not have
        it."""
        await ensure_persistent_agent_schema(self._pool)

    def __init__(self, pool: asyncpg.Pool, users: UserStore) -> None:
        self._pool = pool
        self._users = users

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
        async with self._pool.acquire() as conn:
            try:
                await conn.execute(  # pi-lens-ignore: python-sql-injection -- static INSERT; every value is bound
                    """INSERT INTO persistent_agents (agent_id, org_id, owner_type, owner_id,
                       status, created_at, updated_at, payload)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8::text::jsonb)""",
                    agent.agent_id,
                    agent.org_id,
                    agent.owner.type,
                    agent.owner.id,
                    str(agent.status),
                    agent.created_at,
                    agent.updated_at,
                    json_of(agent),
                )
            except _unique_violation() as exc:
                constraint = str(getattr(exc, "constraint_name", "") or "")
                if constraint == PERSONAL_OWNER_CONSTRAINT:
                    raise PersonalAgentAlreadyExists(agent.owner.id) from exc
                if constraint == AGENTS_PK_CONSTRAINT:
                    raise PersistentAgentError(
                        f"agent id {agent.agent_id!r} already exists"
                    ) from exc
                raise
        return agent

    async def get(self, agent_id: str) -> PersistentAgent | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT payload FROM persistent_agents WHERE agent_id = $1", agent_id
            )
        return None if row is None else model_of(PersistentAgent, row["payload"])

    async def get_personal_agent(self, owner_user_id: str) -> PersistentAgent | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT payload FROM persistent_agents
                   WHERE owner_type = 'user' AND owner_id = $1""",
                owner_user_id,
            )
        return None if row is None else model_of(PersistentAgent, row["payload"])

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
            # The race was lost to a concurrent creator. Under the unique
            # index the violation is proof a committed row exists — PG
            # blocks the second insert until the first commits — so the
            # loser re-reads and returns the winner's row.
            existing = await self.get_personal_agent(owner_user_id)
            if existing is None:  # pragma: no cover - the violation proves a row exists
                raise
            return existing

    async def list_for_owner(
        self, owner_user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[PersistentAgent]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM persistent_agents
                   WHERE owner_type = 'user' AND owner_id = $1
                   ORDER BY created_at, agent_id LIMIT $2 OFFSET $3""",
                owner_user_id,
                limit,
                offset,
            )
        return [model_of(PersistentAgent, r["payload"]) for r in rows]

    async def set_status(self, agent_id: str, status: PersistentAgentStatus) -> PersistentAgent:
        agent = await self._require(agent_id)
        if agent.status is status:
            return agent
        if not is_legal_transition(agent.status, status):
            raise InvalidAgentTransition(agent_id, agent.status, status)
        updated = agent.model_copy(update={"status": status, "updated_at": _utcnow()})
        async with self._pool.acquire() as conn:
            rowcount = await conn.execute(  # pi-lens-ignore: python-sql-injection -- static UPDATE; every value is bound
                """UPDATE persistent_agents
                   SET status = $2, payload = $3::text::jsonb, updated_at = $4
                   WHERE agent_id = $1 AND status = $5""",
                agent_id,
                str(status),
                json_of(updated),
                updated.updated_at,
                str(agent.status),
            )
        if rowcount.split()[-1] == "0":
            # Another process moved the row between the read and this write
            # (the pool shares this database). Re-derive the refusal from a
            # fresh read so it is the same typed error a sequential caller
            # gets.
            current = await self._require(agent_id)
            raise InvalidAgentTransition(agent_id, current.status, status)
        return updated

    async def exists(self, agent_id: str) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM persistent_agents WHERE agent_id = $1", agent_id
            )
        return row is not None

    # -- internals ---------------------------------------------------------

    async def _require(self, agent_id: str) -> PersistentAgent:
        agent = await self.get(agent_id)
        if agent is None:
            raise AgentNotFound(agent_id)
        return agent

    async def _validate_owner(self, owner: AgentOwner) -> None:
        """The door check: one authoritative owner, validated against the
        canonical ``User`` — fail closed by name for every refusal."""
        if owner.type == "team":
            raise TeamOwnerUnavailable(owner.id)
        user = await self._users.get(owner.id)
        if user is None:
            raise OwnerUserNotFound(owner.id)
        if not user.is_active:
            raise OwnerUserDisabled(owner.id, user.status)


__all__ = [
    "AGENTS_PK_CONSTRAINT",
    "PERSISTENT_AGENTS_PG_TABLES",
    "PERSONAL_OWNER_CONSTRAINT",
    "PgPersistentAgentStore",
    "ensure_persistent_agent_schema",
]
