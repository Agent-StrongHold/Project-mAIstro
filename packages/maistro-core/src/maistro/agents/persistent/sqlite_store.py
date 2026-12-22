"""Durable PersistentAgent records over the deployment's SQLite database.

Same convention as `users/sqlite_store.py`: an injected ``aiosqlite``
connection, plain typed columns for everything that filters or orders, a
JSON payload column the model round-trips through, and an ``ensure_schema()``
under the shared ``serialized_schema_upgrade`` discipline. The PostgreSQL
table comes from Alembic migration ``083_persistent_agents``; this store
owns the SQLite DDL, and
``tests/agents/test_persistent_agent_pg_schema_agreement.py`` holds the two
descriptions of the same table to one dialect-neutral catalogue so they
cannot drift.

One table, ``persistent_agents``: the identity (``agent_id`` PK, ``org_id``,
``owner_type``/``owner_id``), the lifecycle state, and the payload. The
exactly-one-personal-agent invariant (§3.1) is the database's — a partial
UNIQUE index on ``owner_id`` where ``owner_type = 'user'``; an
``IntegrityError`` is translated to :class:`PersonalAgentAlreadyExists` by
inspecting the failed statement's columns, while a PK collision keeps its
own distinct identity. The owner is validated against the injected
canonical ``UserStore`` before any insert, so no row is ever written for a
principal who does not exist or is not active.

The store is one connection, one operation lock: read-guard-write stays one
operation for ordinary callers, and the index is the guard that holds
against another process on the same database — which is the whole
``ensure_personal_agent`` race story: concurrent creators, one winner,
losers re-read.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING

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
from maistro.runs.evidence_json import json_of, model_of_json
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade
from maistro.users import UserStore

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS persistent_agents (
    agent_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    owner_type TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_persistent_agents_personal_owner
    ON persistent_agents (owner_id) WHERE owner_type = 'user';
CREATE INDEX IF NOT EXISTS idx_persistent_agents_status ON persistent_agents (status);
"""


def _integrity_error() -> type[Exception]:
    """sqlite3's constraint error, resolved where the SQLite path runs."""
    import sqlite3

    err: type[Exception] = sqlite3.IntegrityError
    return err


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SqlitePersistentAgentStore(PersistentAgentStore):
    """The durable twin over one ``aiosqlite`` connection.

    One connection, one operation lock: read-guard-write stays one operation
    for ordinary callers. The partial unique index is the guard that holds
    against another process on the same database, and the guarded ``UPDATE``
    makes a lost race a typed refusal rather than a silent overwrite.
    """

    def __init__(self, conn: aiosqlite.Connection, users: UserStore) -> None:
        self._conn = conn
        self._users = users
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        """Create the persistent-agent table if the database does not have it
        yet."""
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
            await self._conn.commit()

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
            try:
                await self._conn.execute(
                    """INSERT INTO persistent_agents (agent_id, org_id, owner_type, owner_id,
                       status, created_at, updated_at, payload)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        agent.agent_id,
                        agent.org_id,
                        agent.owner.type,
                        agent.owner.id,
                        str(agent.status),
                        agent.created_at.isoformat(),
                        agent.updated_at.isoformat(),
                        json_of(agent),
                    ),
                )
            except _integrity_error() as exc:
                # A refused insert leaves the driver's implicit write
                # transaction open; rolling back releases the row locks so
                # the refusal does not deadlock the database for the next
                # writer.
                await self._conn.rollback()
                message = str(exc)
                # agent_id first: the PK's message ("...agent_id") contains
                # the owner column's substring family ("...owner_id") is
                # checked second — the reverse order would misroute PK
                # collisions to the personal-agent error.
                if "agent_id" in message:
                    raise PersistentAgentError(
                        f"agent id {agent.agent_id!r} already exists"
                    ) from exc
                if "owner_id" in message:
                    raise PersonalAgentAlreadyExists(agent.owner.id) from exc
                raise
            await self._conn.commit()
        return agent

    async def get(self, agent_id: str) -> PersistentAgent | None:
        async with self._lock:
            cursor = await self._conn.execute(
                "SELECT payload FROM persistent_agents WHERE agent_id = ?", (agent_id,)
            )
            row = await cursor.fetchone()
        return None if row is None else model_of_json(PersistentAgent, row[0])

    async def get_personal_agent(self, owner_user_id: str) -> PersistentAgent | None:
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM persistent_agents
                   WHERE owner_type = 'user' AND owner_id = ?""",
                (owner_user_id,),
            )
            row = await cursor.fetchone()
        return None if row is None else model_of_json(PersistentAgent, row[0])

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
            # The race was lost to a concurrent creator — under the index,
            # the violation proves a committed row exists — so re-read the
            # winner's row and return it.
            existing = await self.get_personal_agent(owner_user_id)
            if existing is None:  # pragma: no cover - the violation proves a row exists
                raise
            return existing

    async def list_for_owner(
        self, owner_user_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[PersistentAgent]:
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM persistent_agents
                   WHERE owner_type = 'user' AND owner_id = ?
                   ORDER BY created_at, agent_id LIMIT ? OFFSET ?""",
                (owner_user_id, limit, offset),
            )
            rows = await cursor.fetchall()
        return [model_of_json(PersistentAgent, r[0]) for r in rows]

    async def set_status(self, agent_id: str, status: PersistentAgentStatus) -> PersistentAgent:
        agent = await self._require(agent_id)
        if agent.status is status:
            return agent
        if not is_legal_transition(agent.status, status):
            raise InvalidAgentTransition(agent_id, agent.status, status)
        updated = agent.model_copy(update={"status": status, "updated_at": _utcnow()})
        async with self._lock:
            cursor = await self._conn.execute(
                """UPDATE persistent_agents
                   SET status = ?, payload = ?, updated_at = ?
                   WHERE agent_id = ? AND status = ?""",
                (
                    str(status),
                    json_of(updated),
                    updated.updated_at.isoformat(),
                    agent_id,
                    str(agent.status),
                ),
            )
            await self._conn.commit()
            if cursor.rowcount == 0:
                # Another process moved the row between the read and this
                # write. Re-derive the refusal from a fresh read so it is
                # the same typed error a sequential caller gets; this runs
                # outside the lock because _require -> get re-acquires the
                # non-reentrant lock.
                current = await self._require(agent_id)
                raise InvalidAgentTransition(agent_id, current.status, status)
        return updated

    async def exists(self, agent_id: str) -> bool:
        async with self._lock:
            cursor = await self._conn.execute(
                "SELECT 1 FROM persistent_agents WHERE agent_id = ?", (agent_id,)
            )
            row = await cursor.fetchone()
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


__all__ = ["SqlitePersistentAgentStore"]
