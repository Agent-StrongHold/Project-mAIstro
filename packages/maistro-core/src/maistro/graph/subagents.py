"""Reusable Subagent definitions that outlive the Run that uses them (#3382)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    import aiosqlite

from maistro.sqlite_schema import (
    connection_transaction_lock,
    execute_schema_script,
    serialized_schema_upgrade,
)

SUBAGENT_DEFINITIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS subagent_definitions (
    workspace_id TEXT NOT NULL,
    definition_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (workspace_id, definition_id)
);
"""


class SubagentDefinition(BaseModel):
    """Instructions, tools, limits, and typed contracts for one Subagent."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    definition_id: str = Field(min_length=1, max_length=128)
    workspace_id: str = Field(min_length=1, max_length=256)
    instructions: str = Field(min_length=1, max_length=16000)
    allowed_tools: tuple[str, ...] = ()
    model: str = Field(min_length=1, max_length=256)
    max_model_calls: int = Field(default=4, ge=1, le=32)
    model_budget_cents: int | None = Field(default=None, ge=0, le=10**12)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]


class SubagentDefinitionStore(Protocol):
    async def put(self, definition: SubagentDefinition) -> SubagentDefinition: ...

    async def get(self, workspace_id: str, definition_id: str) -> SubagentDefinition | None: ...

    async def list_workspace(self, workspace_id: str) -> list[SubagentDefinition]: ...

    async def delete(self, workspace_id: str, definition_id: str) -> bool: ...


class InMemorySubagentDefinitions:
    """Process-local definitions for tests and ephemeral containers."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], SubagentDefinition] = {}

    async def put(self, definition: SubagentDefinition) -> SubagentDefinition:
        self._rows[(definition.workspace_id, definition.definition_id)] = definition
        return definition

    async def get(self, workspace_id: str, definition_id: str) -> SubagentDefinition | None:
        return self._rows.get((workspace_id, definition_id))

    async def list_workspace(self, workspace_id: str) -> list[SubagentDefinition]:
        found = [row for key, row in self._rows.items() if key[0] == workspace_id]
        return sorted(found, key=lambda row: row.definition_id)

    async def delete(self, workspace_id: str, definition_id: str) -> bool:
        return self._rows.pop((workspace_id, definition_id), None) is not None


class SqliteSubagentDefinitions:
    """Definitions that survive a process restart on SQLite."""

    def __init__(
        self, path: str | Path | None = None, *, conn: aiosqlite.Connection | None = None
    ) -> None:
        self._path = None if path is None else str(path)
        self._conn = conn
        self._owns = conn is None
        self._ready = False
        self._lock = connection_transaction_lock(conn)

    async def ensure(self) -> None:
        await self._connection()

    async def _connection(self) -> aiosqlite.Connection:
        if self._conn is None:
            if self._path is None:
                raise RuntimeError("subagent definitions need a SQLite path or connection")
            import aiosqlite

            self._conn = await aiosqlite.connect(self._path)
            self._lock = connection_transaction_lock(self._conn)
        if not self._ready:
            async with serialized_schema_upgrade(self._conn):
                await execute_schema_script(self._conn, SUBAGENT_DEFINITIONS_SCHEMA)
            self._ready = True
        return self._conn

    async def close(self) -> None:
        if self._owns and self._conn is not None:
            await self._conn.close()
            self._conn = None
            self._ready = False

    async def put(self, definition: SubagentDefinition) -> SubagentDefinition:
        conn = await self._connection()
        async with self._lock:
            await conn.execute(
                """
                INSERT INTO subagent_definitions (workspace_id, definition_id, payload)
                VALUES (?, ?, ?)
                ON CONFLICT(workspace_id, definition_id) DO UPDATE SET payload = excluded.payload
                """,
                (
                    definition.workspace_id,
                    definition.definition_id,
                    definition.model_dump_json(),
                ),
            )
            await conn.commit()
        return definition

    async def get(self, workspace_id: str, definition_id: str) -> SubagentDefinition | None:
        conn = await self._connection()
        cursor = await conn.execute(
            """
            SELECT payload FROM subagent_definitions
            WHERE workspace_id = ? AND definition_id = ?
            """,
            (workspace_id, definition_id),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return SubagentDefinition.model_validate_json(row[0])

    async def list_workspace(self, workspace_id: str) -> list[SubagentDefinition]:
        conn = await self._connection()
        cursor = await conn.execute(
            """
            SELECT payload FROM subagent_definitions
            WHERE workspace_id = ?
            ORDER BY definition_id
            """,
            (workspace_id,),
        )
        rows = await cursor.fetchall()
        return [SubagentDefinition.model_validate_json(row[0]) for row in rows]

    async def delete(self, workspace_id: str, definition_id: str) -> bool:
        conn = await self._connection()
        async with self._lock:
            cursor = await conn.execute(
                """
                DELETE FROM subagent_definitions
                WHERE workspace_id = ? AND definition_id = ?
                """,
                (workspace_id, definition_id),
            )
            await conn.commit()
        return cursor.rowcount > 0


class PostgresSubagentDefinitions:
    """Definitions stored on the Container's PostgreSQL pool."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        self._ready = False

    async def ensure(self) -> None:
        if self._ready:
            return
        async with self._pool.acquire() as conn:
            await conn.execute(SUBAGENT_DEFINITIONS_SCHEMA)
        self._ready = True

    async def put(self, definition: SubagentDefinition) -> SubagentDefinition:
        await self.ensure()
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO subagent_definitions (workspace_id, definition_id, payload)
                VALUES ($1, $2, $3)
                ON CONFLICT (workspace_id, definition_id)
                DO UPDATE SET payload = EXCLUDED.payload
                """,
                definition.workspace_id,
                definition.definition_id,
                definition.model_dump_json(),
            )
        return definition

    async def get(self, workspace_id: str, definition_id: str) -> SubagentDefinition | None:
        await self.ensure()
        async with self._pool.acquire() as conn:
            payload = await conn.fetchval(
                """
                SELECT payload FROM subagent_definitions
                WHERE workspace_id = $1 AND definition_id = $2
                """,
                workspace_id,
                definition_id,
            )
        if payload is None:
            return None
        return SubagentDefinition.model_validate_json(payload)

    async def list_workspace(self, workspace_id: str) -> list[SubagentDefinition]:
        await self.ensure()
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT payload FROM subagent_definitions
                WHERE workspace_id = $1
                ORDER BY definition_id
                """,
                workspace_id,
            )
        return [SubagentDefinition.model_validate_json(row["payload"]) for row in rows]

    async def delete(self, workspace_id: str, definition_id: str) -> bool:
        await self.ensure()
        async with self._pool.acquire() as conn:
            result = await conn.execute(
                """
                DELETE FROM subagent_definitions
                WHERE workspace_id = $1 AND definition_id = $2
                """,
                workspace_id,
                definition_id,
            )
        return str(result).endswith("1")


async def wire_subagent_definitions(conn: Any, *, pg_pool: Any = None) -> SubagentDefinitionStore:
    """Open the definition store on the deployment's selected database."""
    if pg_pool is not None:
        pg_store = PostgresSubagentDefinitions(pg_pool)
        await pg_store.ensure()
        return pg_store
    if conn is not None:
        sqlite_store = SqliteSubagentDefinitions(conn=conn)
        await sqlite_store.ensure()
        return sqlite_store
    return InMemorySubagentDefinitions()
