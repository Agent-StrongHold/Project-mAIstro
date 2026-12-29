"""Row storage for delegated agent records on memory, SQLite and PostgreSQL (#3372).

These backends hold rows and serialize writes. Every rule about who may do
what lives once, in :mod:`maistro.workspaces.agent_delegation.agents`.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any, Protocol

from maistro.sqlite_schema import (
    connection_transaction_lock,
    execute_schema_script,
    serialized_schema_upgrade,
)
from maistro.workspaces.agent_delegation.identity import DelegatedAgent
from maistro.workspaces.authorization import WorkspaceAction, WorkspaceAuthorizer
from maistro.workspaces.store_boundary import require_workspace_action_on

DELEGATED_AGENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS delegated_agents (
    agent_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    workspace_id TEXT REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    active INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_delegated_agents_persistent
    ON delegated_agents (user_id, (COALESCE(workspace_id, '')))
    WHERE kind = 'persistent' AND active = 1;

CREATE INDEX IF NOT EXISTS idx_delegated_agents_owner
    ON delegated_agents (user_id, created_at);
"""

#: PostgreSQL before the spine migration: same table without the foreign key,
#: which :func:`ensure_postgres_schema` attaches later.
DELEGATED_AGENTS_SCHEMA_NO_SPINE = DELEGATED_AGENTS_SCHEMA.replace(
    " REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE", ""
)

_ATTACH_FK = """
LOCK TABLE delegated_agents IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE contype = 'f' AND conrelid = 'delegated_agents'::regclass
    ) THEN
        DELETE FROM delegated_agents a
        WHERE a.workspace_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM canonical_workspaces w WHERE w.workspace_id = a.workspace_id
        );
        ALTER TABLE delegated_agents
            ADD CONSTRAINT delegated_agents_workspace_id_fkey
            FOREIGN KEY (workspace_id)
            REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE;
    END IF;
END $$;
"""

_FK_PRESENT = (
    "SELECT 1 FROM pg_constraint WHERE contype = 'f' AND conrelid = 'delegated_agents'::regclass"
)

_SELECT = "SELECT payload FROM delegated_agents WHERE agent_id = {}"
_LIST = "SELECT payload FROM delegated_agents WHERE user_id = {} ORDER BY created_at, agent_id"
_INSERT = (
    "INSERT INTO delegated_agents (agent_id, user_id, workspace_id, kind, created_at, active,"
    " payload) VALUES ({}) ON CONFLICT DO NOTHING"
)
_UPDATE = "UPDATE delegated_agents SET active = {}, payload = {} WHERE agent_id = {}"


class AgentRows(Protocol):
    async def load(self, agent_id: str) -> DelegatedAgent | None: ...
    async def owned(self, user_id: str) -> list[DelegatedAgent]: ...


class AgentWrite(AgentRows, Protocol):
    async def insert(self, agent: DelegatedAgent) -> bool:
        """Insert unless a unique rule refuses the row."""
        ...

    async def replace(self, agent: DelegatedAgent) -> None: ...
    async def require(self, user_id: str, workspace_id: str, action: WorkspaceAction) -> None: ...


class AgentBackend(AgentRows, Protocol):
    def write(
        self, user_id: str, workspace_id: str | None
    ) -> AbstractAsyncContextManager[AgentWrite]:
        """Open a write that excludes other writes in the same scope."""
        ...


def _columns(agent: DelegatedAgent) -> tuple[Any, ...]:
    return (
        agent.agent_id,
        agent.user_id,
        agent.workspace_id,
        agent.kind,
        agent.created_at.isoformat(),
        int(agent.retired_at is None),
        agent.model_dump_json(),
    )


def _load(payload: str | None) -> DelegatedAgent | None:
    return None if payload is None else DelegatedAgent.model_validate_json(payload).checked()


class MemoryAgentRows:
    def __init__(self, workspaces: Any) -> None:
        self._workspaces = workspaces
        self._rows: dict[str, DelegatedAgent] = {}
        self._lock = asyncio.Lock()

    async def load(self, agent_id: str) -> DelegatedAgent | None:
        return self._rows.get(agent_id)

    async def owned(self, user_id: str) -> list[DelegatedAgent]:
        await self._prune()
        rows = [row for row in self._rows.values() if row.user_id == user_id]
        return sorted(rows, key=lambda row: (row.created_at, row.agent_id))

    async def _prune(self) -> None:
        for ws in {row.workspace_id for row in self._rows.values() if row.workspace_id}:
            if await self._workspaces.get(ws) is None:
                self._rows = {k: v for k, v in self._rows.items() if v.workspace_id != ws}

    async def insert(self, agent: DelegatedAgent) -> bool:
        if agent.kind == "persistent" and any(
            row.kind == "persistent"
            and row.retired_at is None
            and (row.user_id, row.workspace_id) == (agent.user_id, agent.workspace_id)
            for row in self._rows.values()
        ):
            return False
        self._rows[agent.agent_id] = agent
        return True

    async def replace(self, agent: DelegatedAgent) -> None:
        self._rows[agent.agent_id] = agent

    async def require(self, user_id: str, workspace_id: str, action: WorkspaceAction) -> None:
        await WorkspaceAuthorizer(self._workspaces).require(user_id, workspace_id, action)

    @asynccontextmanager
    async def write(self, user_id: str, workspace_id: str | None) -> AsyncIterator[AgentWrite]:
        async with self._lock:
            await self._prune()
            yield self


class SqliteAgentRows:
    def __init__(self, conn: Any, workspaces: Any) -> None:
        self._conn = conn
        self._workspaces = workspaces

    async def _fetch(self, sql: str, value: str) -> list[str]:
        async with self._conn.execute(sql, (value,)) as cursor:
            return [row[0] for row in await cursor.fetchall()]

    async def load(self, agent_id: str) -> DelegatedAgent | None:
        rows = await self._fetch(_SELECT.format("?"), agent_id)
        return _load(rows[0] if rows else None)

    async def owned(self, user_id: str) -> list[DelegatedAgent]:
        return [
            DelegatedAgent.model_validate_json(p).checked()
            for p in await self._fetch(_LIST.format("?"), user_id)
        ]

    async def insert(self, agent: DelegatedAgent) -> bool:
        cursor = await self._conn.execute(_INSERT.format("?, ?, ?, ?, ?, ?, ?"), _columns(agent))
        return bool(cursor.rowcount == 1)

    async def replace(self, agent: DelegatedAgent) -> None:
        await self._conn.execute(
            _UPDATE.format("?", "?", "?"),
            (int(agent.retired_at is None), agent.model_dump_json(), agent.agent_id),
        )

    async def require(self, user_id: str, workspace_id: str, action: WorkspaceAction) -> None:
        await require_workspace_action_on(
            self._workspaces, self._conn, workspace_id, user_id, action
        )

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, DELEGATED_AGENTS_SCHEMA)

    @asynccontextmanager
    async def write(self, user_id: str, workspace_id: str | None) -> AsyncIterator[AgentWrite]:
        async with connection_transaction_lock(self._conn):
            # Cancellation can leave BEGIN queued on the worker after the await
            # returns, so the rollback guard has to cover the BEGIN itself.
            try:
                await self._conn.execute("BEGIN IMMEDIATE")
            except BaseException:
                await self._conn.rollback()
                raise
            try:
                yield self
                await self._conn.commit()
            finally:
                await self._conn.rollback()  # no-op once committed


async def ensure_postgres_schema(conn: Any, *, spine: bool) -> None:
    if not spine:
        await conn.execute(DELEGATED_AGENTS_SCHEMA_NO_SPINE)
        return
    await conn.execute(DELEGATED_AGENTS_SCHEMA)
    if await conn.fetchval(_FK_PRESENT) is None:
        await conn.execute(_ATTACH_FK)


class _PgRows:
    def __init__(self, db: Any, workspaces: Any) -> None:
        self._db = db
        self._workspaces = workspaces

    async def load(self, agent_id: str) -> DelegatedAgent | None:
        return _load(await self._db.fetchval(_SELECT.format("$1"), agent_id))

    async def owned(self, user_id: str) -> list[DelegatedAgent]:
        rows = await self._db.fetch(_LIST.format("$1"), user_id)
        return [DelegatedAgent.model_validate_json(row[0]).checked() for row in rows]


class _PgWrite(_PgRows):
    async def insert(self, agent: DelegatedAgent) -> bool:
        placeholders = ", ".join(f"${i}" for i in range(1, 8))
        result = await self._db.execute(_INSERT.format(placeholders), *_columns(agent))
        return bool(result == "INSERT 0 1")

    async def replace(self, agent: DelegatedAgent) -> None:
        await self._db.execute(
            _UPDATE.format("$1", "$2", "$3"),
            int(agent.retired_at is None),
            agent.model_dump_json(),
            agent.agent_id,
        )

    async def require(self, user_id: str, workspace_id: str, action: WorkspaceAction) -> None:
        await require_workspace_action_on(self._workspaces, self._db, workspace_id, user_id, action)


class PostgresAgentRows(_PgRows):
    @asynccontextmanager
    async def write(self, user_id: str, workspace_id: str | None) -> AsyncIterator[AgentWrite]:
        async with self._db.acquire() as conn, conn.transaction():
            if workspace_id is None:
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 3372))", user_id
                )
            else:
                await conn.fetchval(
                    "SELECT workspace_id FROM canonical_workspaces WHERE workspace_id = $1"
                    " FOR UPDATE",
                    workspace_id,
                )
            yield _PgWrite(conn, self._workspaces)


__all__ = [
    "DELEGATED_AGENTS_SCHEMA",
    "DELEGATED_AGENTS_SCHEMA_NO_SPINE",
    "AgentBackend",
    "AgentRows",
    "AgentWrite",
    "MemoryAgentRows",
    "PostgresAgentRows",
    "SqliteAgentRows",
    "ensure_postgres_schema",
]
