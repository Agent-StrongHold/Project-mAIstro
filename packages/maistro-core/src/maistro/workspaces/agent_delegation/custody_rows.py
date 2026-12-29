"""Durable rows for server-held delegation keys, chains and opt-outs (#3373).

Private keys are stored only as ciphertext. Callers never receive the
ciphertext through this module's public readers; :class:`DelegationCustody`
is the only decryptor.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from maistro.sqlite_schema import (
    connection_transaction_lock,
    execute_schema_script,
    serialized_schema_upgrade,
)

CUSTODY_SCHEMA = """
CREATE TABLE IF NOT EXISTS delegation_keys (
    key_id TEXT PRIMARY KEY,
    subject_kind TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    public_key TEXT NOT NULL,
    encrypted_private TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    retire_after TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_delegation_keys_current
    ON delegation_keys (subject_kind, subject_id)
    WHERE status = 'current';

CREATE INDEX IF NOT EXISTS idx_delegation_keys_subject
    ON delegation_keys (subject_kind, subject_id, created_at);

CREATE TABLE IF NOT EXISTS delegation_chains (
    grant_id TEXT PRIMARY KEY,
    generation INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS delegation_opt_outs (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    opted_out_at TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id)
);
"""


@dataclass(frozen=True)
class KeyRow:
    key_id: str
    subject_kind: str
    subject_id: str
    public_key: str
    encrypted_private: str
    status: str
    created_at: str
    retire_after: str | None


@dataclass(frozen=True)
class ChainRow:
    grant_id: str
    generation: int
    expires_at: int
    payload: str


class CustodyBackend(Protocol):
    async def ensure_schema(self) -> None: ...

    async def any_ciphertext(self) -> str | None: ...

    async def keys(self, kind: str, subject: str) -> list[KeyRow]: ...

    async def insert_key(self, row: KeyRow) -> bool: ...

    async def retire_key(self, key_id: str, *, status: str, retire_after: str | None) -> None: ...

    async def chain(self, grant_id: str) -> ChainRow | None: ...

    async def replace_chain(self, row: ChainRow, *, expected: int | None) -> bool: ...

    async def opted_out(self, user_id: str, workspace_id: str) -> bool: ...

    async def set_opt_out(
        self, user_id: str, workspace_id: str, opted_out_at: str | None
    ) -> None: ...

    def write(self, subject: str) -> Any: ...


def _key_from(values: tuple[Any, ...]) -> KeyRow:
    return KeyRow(
        key_id=str(values[0]),
        subject_kind=str(values[1]),
        subject_id=str(values[2]),
        public_key=str(values[3]),
        encrypted_private=str(values[4]),
        status=str(values[5]),
        created_at=str(values[6]),
        retire_after=None if values[7] is None else str(values[7]),
    )


_KEY_SELECT = (
    "SELECT key_id, subject_kind, subject_id, public_key, encrypted_private, status,"
    " created_at, retire_after FROM delegation_keys WHERE subject_kind = {0} AND subject_id = {1}"
    " ORDER BY created_at, key_id"
)
_KEY_INSERT = (
    "INSERT INTO delegation_keys (key_id, subject_kind, subject_id, public_key,"
    " encrypted_private, status, created_at, retire_after) VALUES ({0})"
    " ON CONFLICT DO NOTHING"
)
_KEY_STATUS = "UPDATE delegation_keys SET status = {0}, retire_after = {1} WHERE key_id = {2}"
_CHAIN_SELECT = (
    "SELECT grant_id, generation, expires_at, payload FROM delegation_chains WHERE grant_id = {0}"
)
_CHAIN_INSERT = (
    "INSERT INTO delegation_chains (grant_id, generation, expires_at, payload)"
    " VALUES ({0}) ON CONFLICT DO NOTHING"
)
_CHAIN_CAS = (
    "UPDATE delegation_chains SET generation = {0}, expires_at = {1}, payload = {2}"
    " WHERE grant_id = {3} AND generation = {4}"
)
_OPT_SELECT = "SELECT 1 FROM delegation_opt_outs WHERE user_id = {0} AND workspace_id = {1}"
_OPT_INSERT = (
    "INSERT INTO delegation_opt_outs (user_id, workspace_id, opted_out_at) VALUES ({0})"
    " ON CONFLICT DO NOTHING"
)
_OPT_DELETE = "DELETE FROM delegation_opt_outs WHERE user_id = {0} AND workspace_id = {1}"


class MemoryCustodyRows:
    def __init__(self) -> None:
        self._keys: dict[str, KeyRow] = {}
        self._chains: dict[str, ChainRow] = {}
        self._opt: set[tuple[str, str]] = set()
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        return None

    async def any_ciphertext(self) -> str | None:
        for row in self._keys.values():
            return row.encrypted_private
        return None

    async def keys(self, kind: str, subject: str) -> list[KeyRow]:
        rows = [
            row
            for row in self._keys.values()
            if row.subject_kind == kind and row.subject_id == subject
        ]
        return sorted(rows, key=lambda row: (row.created_at, row.key_id))

    async def insert_key(self, row: KeyRow) -> bool:
        if row.status == "current" and any(
            existing.subject_kind == row.subject_kind
            and existing.subject_id == row.subject_id
            and existing.status == "current"
            for existing in self._keys.values()
        ):
            return False
        if row.key_id in self._keys:
            return False
        self._keys[row.key_id] = row
        return True

    async def retire_key(self, key_id: str, *, status: str, retire_after: str | None) -> None:
        row = self._keys.get(key_id)
        if row is None:
            return
        self._keys[key_id] = KeyRow(
            row.key_id,
            row.subject_kind,
            row.subject_id,
            row.public_key,
            row.encrypted_private,
            status,
            row.created_at,
            retire_after,
        )

    async def chain(self, grant_id: str) -> ChainRow | None:
        return self._chains.get(grant_id)

    async def replace_chain(self, row: ChainRow, *, expected: int | None) -> bool:
        current = self._chains.get(row.grant_id)
        if expected is None:
            if current is not None:
                return False
        elif current is None or current.generation != expected:
            return False
        self._chains[row.grant_id] = row
        return True

    async def opted_out(self, user_id: str, workspace_id: str) -> bool:
        return (user_id, workspace_id) in self._opt

    async def set_opt_out(self, user_id: str, workspace_id: str, opted_out_at: str | None) -> None:
        key = (user_id, workspace_id)
        if opted_out_at is None:
            self._opt.discard(key)
        else:
            self._opt.add(key)

    @asynccontextmanager
    async def write(self, subject: str) -> AsyncIterator[MemoryCustodyRows]:
        del subject
        async with self._lock:
            yield self


class SqliteCustodyRows:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, CUSTODY_SCHEMA)

    async def any_ciphertext(self) -> str | None:
        found = await self._rows("SELECT encrypted_private FROM delegation_keys LIMIT 1", ())
        return None if not found else str(found[0][0])

    async def _rows(self, sql: str, args: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        async with self._conn.execute(sql, args) as cursor:
            return [tuple(row) for row in await cursor.fetchall()]

    async def keys(self, kind: str, subject: str) -> list[KeyRow]:
        found = await self._rows(_KEY_SELECT.format("?", "?"), (kind, subject))
        return [_key_from(row) for row in found]

    async def insert_key(self, row: KeyRow) -> bool:
        import sqlite3

        try:
            cursor = await self._conn.execute(
                _KEY_INSERT.format("?, ?, ?, ?, ?, ?, ?, ?"),
                (
                    row.key_id,
                    row.subject_kind,
                    row.subject_id,
                    row.public_key,
                    row.encrypted_private,
                    row.status,
                    row.created_at,
                    row.retire_after,
                ),
            )
        except sqlite3.IntegrityError:
            return False
        return bool(cursor.rowcount == 1)

    async def retire_key(self, key_id: str, *, status: str, retire_after: str | None) -> None:
        await self._conn.execute(_KEY_STATUS.format("?", "?", "?"), (status, retire_after, key_id))

    async def chain(self, grant_id: str) -> ChainRow | None:
        found = await self._rows(_CHAIN_SELECT.format("?"), (grant_id,))
        if not found:
            return None
        grant, generation, expires, payload = found[0]
        return ChainRow(str(grant), int(generation), int(expires), str(payload))

    async def replace_chain(self, row: ChainRow, *, expected: int | None) -> bool:
        if expected is None:
            cursor = await self._conn.execute(
                _CHAIN_INSERT.format("?, ?, ?, ?"),
                (row.grant_id, row.generation, row.expires_at, row.payload),
            )
            return bool(cursor.rowcount == 1)
        cursor = await self._conn.execute(
            _CHAIN_CAS.format("?", "?", "?", "?", "?"),
            (row.generation, row.expires_at, row.payload, row.grant_id, expected),
        )
        return bool(cursor.rowcount == 1)

    async def opted_out(self, user_id: str, workspace_id: str) -> bool:
        return bool(await self._rows(_OPT_SELECT.format("?", "?"), (user_id, workspace_id)))

    async def set_opt_out(self, user_id: str, workspace_id: str, opted_out_at: str | None) -> None:
        if opted_out_at is None:
            await self._conn.execute(_OPT_DELETE.format("?", "?"), (user_id, workspace_id))
            return
        await self._conn.execute(
            _OPT_INSERT.format("?, ?, ?"), (user_id, workspace_id, opted_out_at)
        )

    @asynccontextmanager
    async def write(self, subject: str) -> AsyncIterator[SqliteCustodyRows]:
        del subject
        async with connection_transaction_lock(self._conn):
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self
                await self._conn.commit()
            finally:
                await self._conn.rollback()


class _PgCustody:
    def __init__(self, db: Any) -> None:
        self._db = db

    async def keys(self, kind: str, subject: str) -> list[KeyRow]:
        rows = await self._db.fetch(_KEY_SELECT.format("$1", "$2"), kind, subject)
        return [_key_from(tuple(row)) for row in rows]

    async def insert_key(self, row: KeyRow) -> bool:
        try:
            result = await self._db.execute(
                _KEY_INSERT.format("$1, $2, $3, $4, $5, $6, $7, $8"),
                row.key_id,
                row.subject_kind,
                row.subject_id,
                row.public_key,
                row.encrypted_private,
                row.status,
                row.created_at,
                row.retire_after,
            )
        except Exception as exc:
            if type(exc).__name__ == "UniqueViolationError":
                return False
            raise
        return bool(result == "INSERT 0 1")

    async def retire_key(self, key_id: str, *, status: str, retire_after: str | None) -> None:
        await self._db.execute(_KEY_STATUS.format("$1", "$2", "$3"), status, retire_after, key_id)

    async def chain(self, grant_id: str) -> ChainRow | None:
        row = await self._db.fetchrow(_CHAIN_SELECT.format("$1"), grant_id)
        if row is None:
            return None
        return ChainRow(str(row[0]), int(row[1]), int(row[2]), str(row[3]))

    async def replace_chain(self, row: ChainRow, *, expected: int | None) -> bool:
        if expected is None:
            result = await self._db.execute(
                _CHAIN_INSERT.format("$1, $2, $3, $4"),
                row.grant_id,
                row.generation,
                row.expires_at,
                row.payload,
            )
            return bool(result == "INSERT 0 1")
        result = await self._db.execute(
            _CHAIN_CAS.format("$1", "$2", "$3", "$4", "$5"),
            row.generation,
            row.expires_at,
            row.payload,
            row.grant_id,
            expected,
        )
        return bool(result == "UPDATE 1")

    async def opted_out(self, user_id: str, workspace_id: str) -> bool:
        return (
            await self._db.fetchval(_OPT_SELECT.format("$1", "$2"), user_id, workspace_id)
            is not None
        )

    async def set_opt_out(self, user_id: str, workspace_id: str, opted_out_at: str | None) -> None:
        if opted_out_at is None:
            await self._db.execute(_OPT_DELETE.format("$1", "$2"), user_id, workspace_id)
            return
        await self._db.execute(
            _OPT_INSERT.format("$1, $2, $3"), user_id, workspace_id, opted_out_at
        )


class PostgresCustodyRows(_PgCustody):
    def __init__(self, pool: Any) -> None:
        super().__init__(pool)
        self._pool = pool

    async def ensure_schema(self) -> None:
        await self._pool.execute(CUSTODY_SCHEMA)

    async def any_ciphertext(self) -> str | None:
        value = await self._pool.fetchval("SELECT encrypted_private FROM delegation_keys LIMIT 1")
        return None if value is None else str(value)

    @asynccontextmanager
    async def write(self, subject: str) -> AsyncIterator[_PgCustody]:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 3373))", subject)
            yield _PgCustody(conn)


__all__ = [
    "CUSTODY_SCHEMA",
    "ChainRow",
    "CustodyBackend",
    "KeyRow",
    "MemoryCustodyRows",
    "PostgresCustodyRows",
    "SqliteCustodyRows",
]
