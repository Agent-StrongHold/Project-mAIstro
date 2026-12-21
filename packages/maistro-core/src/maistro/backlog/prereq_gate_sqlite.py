"""SQLite persistence for the prerequisite wait/wake registry (#3104).

The durable twin of `prereq_gate.py`'s reference, read against the same
conformance suite. Every status transition runs in one ``BEGIN IMMEDIATE``
transaction — the same single-writer critical section the backlog claims use
— so a waiter declared and a wake fanned out are never observed apart, and a
crash between them leaves the prior durable state intact.

The partial unique index on ``(item_id, waiter) WHERE status = 'open'``
enforces at the database level what the reference enforces in memory: one
open wait per waiter per item. A waiter may declare again after its wake is
consumed (an item reopened is work worth waiting on again), but never fork
one waiter's open wait into two.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.backlog.prereq_gate import (
    PrereqWait,
    PrereqWaitError,
    PrereqWaitNotFound,
    StaleWaiterRefused,
    SupersededGoalFenced,
    WakeAlreadyDelivered,
    WakeFanout,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prerequisite_waits (
    wait_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    waiter TEXT NOT NULL,
    goal_id TEXT NOT NULL,
    goal_revision INTEGER NOT NULL,
    subject TEXT NOT NULL,
    status TEXT NOT NULL,
    evidence_refs TEXT NOT NULL,
    declared_at TEXT NOT NULL,
    woken_at TEXT,
    consumed_at TEXT,
    payload TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_prereq_waits_open
    ON prerequisite_waits (item_id, waiter) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_prereq_waits_item
    ON prerequisite_waits (item_id, status);
"""


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _from_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


class SqlitePrereqGate:
    """Durable prerequisite wait/wake registry for a single instance."""

    def __init__(
        self, conn: aiosqlite.Connection, *, write_lock: asyncio.Lock | None = None
    ) -> None:
        self._conn = conn
        #: One connection, one transaction at a time. When the gate shares a
        #: connection with another store (the harness pairs it with the
        #: backlog store on one file), pass that store's write lock: two
        #: stores each holding their own lock would interleave two
        #: ``BEGIN IMMEDIATE`` transactions on one connection and fail with
        #: "cannot start a transaction within a transaction".
        self._write_lock = write_lock if write_lock is not None else asyncio.Lock()

    async def ensure_schema(self) -> None:
        """Create the wait registry table and its indexes."""
        async with self._write_lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                await self._conn.executescript(_SCHEMA)
            except BaseException:
                await self._conn.rollback()
                raise
            else:
                await self._conn.commit()

    @asynccontextmanager
    async def _write(self) -> AsyncIterator[aiosqlite.Connection]:
        """The one write-critical section: `BEGIN IMMEDIATE`, yield, commit."""
        async with self._write_lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                await self._conn.rollback()
                raise
            else:
                await self._conn.commit()

    async def _fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        """Fetch rows as tuples; readers use :meth:`_row_to_wait`'s column order."""
        async with self._conn.execute(sql, params) as cursor:
            return list(await cursor.fetchall())

    async def _fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> Any | None:
        async with self._conn.execute(sql, params) as cursor:
            return await cursor.fetchone()

    async def _row_to_wait(self, row: Any) -> PrereqWait:
        """Decode one row; column order is the `_SCHEMA` DDL order.

        A ``SELECT *`` row reads positionally: wait_id, workspace_id, item_id,
        waiter, goal_id, goal_revision, subject, status, evidence_refs,
        declared_at, woken_at, consumed_at, payload. The payload JSONB is the
        model's durable record; the columns are the indexed/queryable
        projection, and every quoted field is re-read from it so a payload
        that predates a column change still decodes.
        """
        payload = json.loads(row[12])
        payload.update(
            {
                "wait_id": row[0],
                "workspace_id": row[1],
                "item_id": row[2],
                "waiter": row[3],
                "goal_id": row[4],
                "goal_revision": row[5],
                "subject": row[6],
                "status": row[7],
                "evidence_refs": tuple(json.loads(row[8])),
                "declared_at": _from_iso(row[9]),
                "woken_at": _from_iso(row[10]),
                "consumed_at": _from_iso(row[11]),
            }
        )
        return PrereqWait.model_validate(payload)

    async def declare_wait(
        self,
        *,
        workspace_id: str,
        item_id: str,
        waiter: str,
        goal_id: str,
        goal_revision: int,
        subject: str,
        wait_id: str | None = None,
        at: datetime | None = None,
    ) -> PrereqWait:
        async with self._write() as conn:
            now = at if at is not None else datetime.now(UTC)
            existing = await self._pending_wait_in(conn, item_id, waiter)
            if existing is not None:
                for field, value in (
                    ("goal_id", goal_id),
                    ("goal_revision", goal_revision),
                    ("subject", subject),
                ):
                    if getattr(existing, field) != value:
                        raise PrereqWaitError(
                            f"waiter {waiter!r} already holds a pending wait on item {item_id} "
                            f"declared under {field}={getattr(existing, field)!r}; redeclaring "
                            f"it under {field}={value!r} would fork one waiter's wait"
                        )
                return existing
            resolved_id = wait_id if wait_id is not None else uuid.uuid4().hex[:12]
            duplicate = await self._fetchone_in(
                conn, "SELECT wait_id FROM prerequisite_waits WHERE wait_id = ?", (resolved_id,)
            )
            if duplicate is not None:
                raise PrereqWaitError(f"wait id {resolved_id!r} already exists")
            probe = PrereqWait(
                workspace_id=workspace_id,
                item_id=item_id,
                waiter=waiter,
                goal_id=goal_id,
                goal_revision=goal_revision,
                subject=subject,
                declared_at=now,
            )
            payload = probe.model_dump(mode="json")
            payload.pop("wait_id")
            await conn.execute(
                """
                INSERT INTO prerequisite_waits (
                    wait_id, workspace_id, item_id, waiter, goal_id, goal_revision,
                    subject, status, evidence_refs, declared_at, woken_at, consumed_at, payload
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', '[]', ?, NULL, NULL, ?)
                """,
                (
                    resolved_id,
                    workspace_id,
                    item_id,
                    waiter,
                    goal_id,
                    goal_revision,
                    subject,
                    _iso(now),
                    json.dumps(payload, sort_keys=True),
                ),
            )
            stored = await self._get_in(conn, resolved_id)
            assert stored is not None
            return stored

    async def wake_item(
        self,
        item_id: str,
        *,
        evidence_refs: tuple[str, ...],
        goal_revision: int,
        actor: str,
        at: datetime | None = None,
    ) -> WakeFanout:
        if not actor.strip():
            raise PrereqWaitError("wake actor must be a non-empty string")
        if not evidence_refs:
            raise PrereqWaitError(
                "a wake delivers evidence; waking with no evidence refs would claim a "
                "verified artifact that does not exist"
            )
        fenced: list[str] = []
        async with self._write() as conn:
            now = at if at is not None else datetime.now(UTC)
            rows = await self._fetchall(
                "SELECT * FROM prerequisite_waits WHERE item_id = ? ORDER BY declared_at, wait_id",
                (item_id,),
            )
            woken: list[str] = []
            for row in rows:
                wait_id = row[0]
                status = row[7]
                if status != "open":
                    raise WakeAlreadyDelivered(item_id, wait_id)
                if row[5] != goal_revision:
                    await conn.execute(
                        "UPDATE prerequisite_waits SET status = 'fenced', payload = ? "
                        "WHERE wait_id = ?",
                        (
                            json.dumps(await self._fenced_payload(conn, wait_id), sort_keys=True),
                            wait_id,
                        ),
                    )
                    fenced.append(wait_id)
                    continue
                refs = json.dumps(list(evidence_refs))
                await conn.execute(
                    "UPDATE prerequisite_waits SET status = 'woken', evidence_refs = ?, "
                    "woken_at = ?, payload = ? WHERE wait_id = ?",
                    (
                        refs,
                        _iso(now),
                        json.dumps(
                            await self._woken_payload(conn, wait_id, evidence_refs, now),
                            sort_keys=True,
                        ),
                        wait_id,
                    ),
                )
                woken.append(wait_id)
            fanout = WakeFanout(
                item_id=item_id,
                evidence_refs=tuple(evidence_refs),
                woken=tuple(woken),
                fenced=tuple(fenced),
            )
        # The fenced transitions are durable audit state: they commit even
        # when the landing wakes nobody, so the producer's failure and the
        # waiters' fences agree on what happened.
        if not woken and fenced:
            raise SupersededGoalFenced(item_id, goal_revision, fanout.fenced)
        return fanout

    async def consume_wake(
        self, wait_id: str, *, waiter: str, at: datetime | None = None
    ) -> PrereqWait:
        async with self._write() as conn:
            row = await self._fetchone(
                "SELECT * FROM prerequisite_waits WHERE wait_id = ?", (wait_id,)
            )
            if row is None:
                raise PrereqWaitNotFound(wait_id)
            found = await self._row_to_wait(row)
            if found.waiter != waiter:
                raise StaleWaiterRefused(wait_id, found.waiter, waiter)
            if found.status != "woken":
                raise PrereqWaitError(
                    f"wait {wait_id} is {found.status}; only a woken wake can be consumed"
                )
            now = at if at is not None else datetime.now(UTC)
            payload = found.model_dump(mode="json")
            payload["consumed_at"] = _iso(now)
            await conn.execute(
                "UPDATE prerequisite_waits SET status = 'consumed', consumed_at = ?, "
                "payload = ? WHERE wait_id = ?",
                (_iso(now), json.dumps(payload, sort_keys=True), wait_id),
            )
            stored = await self._get_in(conn, wait_id)
            assert stored is not None
            return stored

    async def wait(self, wait_id: str) -> PrereqWait | None:
        return await self._get(wait_id)

    async def waits_for_item(self, item_id: str) -> list[PrereqWait]:
        rows = await self._fetchall(
            "SELECT * FROM prerequisite_waits WHERE item_id = ? ORDER BY declared_at, wait_id",
            (item_id,),
        )
        return [await self._row_to_wait(row) for row in rows]

    async def pending_wait(self, item_id: str, waiter: str) -> PrereqWait | None:
        row = await self._fetchone(
            "SELECT * FROM prerequisite_waits WHERE item_id = ? AND waiter = ? "
            "AND status IN ('open', 'woken') ORDER BY declared_at DESC LIMIT 1",
            (item_id, waiter),
        )
        return await self._row_to_wait(row) if row is not None else None

    # -- transactional helpers ------------------------------------------

    async def _get(self, wait_id: str) -> PrereqWait | None:
        row = await self._fetchone("SELECT * FROM prerequisite_waits WHERE wait_id = ?", (wait_id,))
        return await self._row_to_wait(row) if row is not None else None

    async def _fetchone_in(
        self, conn: aiosqlite.Connection, sql: str, params: tuple[Any, ...] = ()
    ) -> Any | None:
        async with conn.execute(sql, params) as cursor:
            return await cursor.fetchone()

    async def _get_in(self, conn: aiosqlite.Connection, wait_id: str) -> PrereqWait | None:
        row = await self._fetchone_in(
            conn, "SELECT * FROM prerequisite_waits WHERE wait_id = ?", (wait_id,)
        )
        return await self._row_to_wait(row) if row is not None else None

    async def _pending_wait_in(
        self, conn: aiosqlite.Connection, item_id: str, waiter: str
    ) -> PrereqWait | None:
        """The waiter's still-pending wait: open, or woken but not yet consumed."""
        row = await self._fetchone_in(
            conn,
            "SELECT * FROM prerequisite_waits WHERE item_id = ? AND waiter = ? "
            "AND status IN ('open', 'woken') ORDER BY declared_at DESC",
            (item_id, waiter),
        )
        return await self._row_to_wait(row) if row is not None else None

    async def _base_payload(self, conn: aiosqlite.Connection, wait_id: str) -> dict[str, Any]:
        row = await self._fetchone_in(
            conn, "SELECT payload FROM prerequisite_waits WHERE wait_id = ?", (wait_id,)
        )
        return json.loads(row[0]) if row is not None else {}

    async def _fenced_payload(self, conn: aiosqlite.Connection, wait_id: str) -> dict[str, Any]:
        payload = await self._base_payload(conn, wait_id)
        payload["evidence_refs"] = []
        payload["woken_at"] = None
        payload["consumed_at"] = None
        return payload

    async def _woken_payload(
        self,
        conn: aiosqlite.Connection,
        wait_id: str,
        evidence_refs: tuple[str, ...],
        now: datetime,
    ) -> dict[str, Any]:
        payload = await self._base_payload(conn, wait_id)
        payload["evidence_refs"] = list(evidence_refs)
        payload["woken_at"] = _iso(now)
        payload["consumed_at"] = None
        return payload
