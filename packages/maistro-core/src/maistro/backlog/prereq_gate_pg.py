"""PostgreSQL persistence for the prerequisite wait/wake registry (#3104).

The durable twin of `prereq_gate.py`'s reference, read against the same
conformance suite. Like the backlog claims (#100), every decision is one
transaction and every transition first takes `SELECT ... FOR UPDATE` on the
rows it decides about: the serialisation point for "one open wait per waiter
per item" and for the wake fan-out, so two workers waking or declaring
concurrently cannot interleave half a transition.

Payloads are JSONB and come back as dicts (the pool registers a JSON codec,
`maistro.persistence._register_json_codecs`), which is why this reads
`model_of`/`json_of`-style parsing like the other PG twins.

The table ships twice by the module's own convention (see
`maistro.workspaces.agent_delegation.pg_store`): Alembic migration
`081_prerequisite_wait_wake` owns it on migrated deployments, and the guarded
`CREATE TABLE IF NOT EXISTS` below lets a test or an embedding product
provision it without a second schema *owner* — the DDL is identical and the
migration remains the canonical authority for production deployments.
"""

from __future__ import annotations

import json
import uuid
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
    import asyncpg

POSTGRES_PREREQ_WAIT_SCHEMA = """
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
    declared_at TIMESTAMPTZ NOT NULL,
    woken_at TIMESTAMPTZ,
    consumed_at TIMESTAMPTZ,
    payload JSONB NOT NULL
)
"""

POSTGRES_PREREQ_WAIT_INDEXES = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_prereq_waits_open
    ON prerequisite_waits (item_id, waiter) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_prereq_waits_item
    ON prerequisite_waits (item_id, status);
"""

_WAIT_COLUMNS = (
    "wait_id, workspace_id, item_id, waiter, goal_id, goal_revision, "
    "subject, status, evidence_refs, declared_at, woken_at, consumed_at, payload"
)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


class PgPrereqGate:
    """Durable prerequisite wait/wake registry on a PostgreSQL pool."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        """Provision the wait registry with the migration's own DDL."""
        async with self._pool.acquire() as conn:
            await conn.execute(POSTGRES_PREREQ_WAIT_SCHEMA)
            await conn.execute(POSTGRES_PREREQ_WAIT_INDEXES)

    def _wait_from_row(self, row: Any) -> PrereqWait:
        payload = (
            json.loads(row["payload"]) if isinstance(row["payload"], str) else dict(row["payload"])
        )
        payload.update(
            {
                "wait_id": row["wait_id"],
                "workspace_id": row["workspace_id"],
                "item_id": row["item_id"],
                "waiter": row["waiter"],
                "goal_id": row["goal_id"],
                "goal_revision": row["goal_revision"],
                "subject": row["subject"],
                "status": row["status"],
                "evidence_refs": tuple(json.loads(row["evidence_refs"])),
                "declared_at": row["declared_at"],
                "woken_at": row["woken_at"],
                "consumed_at": row["consumed_at"],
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
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT wait_id FROM prerequisite_waits WHERE item_id = $1 FOR UPDATE",
                item_id,
            )
            now = at if at is not None else datetime.now(UTC)
            existing = await conn.fetchrow(
                "SELECT * FROM prerequisite_waits WHERE item_id = $1 AND waiter = $2 "
                "AND status IN ('open', 'woken') ORDER BY declared_at DESC",
                item_id,
                waiter,
            )
            if existing is not None:
                found = self._wait_from_row(existing)
                for field, value in (
                    ("goal_id", goal_id),
                    ("goal_revision", goal_revision),
                    ("subject", subject),
                ):
                    if getattr(found, field) != value:
                        raise PrereqWaitError(
                            f"waiter {waiter!r} already holds a pending wait on item {item_id} "
                            f"declared under {field}={getattr(found, field)!r}; redeclaring "
                            f"it under {field}={value!r} would fork one waiter's wait"
                        )
                return found
            resolved_id = wait_id or uuid.uuid4().hex[:12]
            duplicate = await conn.fetchval(
                "SELECT wait_id FROM prerequisite_waits WHERE wait_id = $1", resolved_id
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
                f"""
                INSERT INTO prerequisite_waits ({_WAIT_COLUMNS})
                VALUES ($1, $2, $3, $4, $5, $6, $7, 'open', '[]', $8, NULL, NULL, $9::text::jsonb)
                """,
                resolved_id,
                workspace_id,
                item_id,
                waiter,
                goal_id,
                goal_revision,
                subject,
                now,
                json.dumps(payload, sort_keys=True),
            )
            row = await conn.fetchrow(
                f"SELECT {_WAIT_COLUMNS} FROM prerequisite_waits WHERE wait_id = $1",
                resolved_id,
            )
            assert row is not None
            return self._wait_from_row(row)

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
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT wait_id FROM prerequisite_waits WHERE item_id = $1 FOR UPDATE",
                item_id,
            )
            now = at if at is not None else datetime.now(UTC)
            rows = await conn.fetch(
                "SELECT * FROM prerequisite_waits WHERE item_id = $1 ORDER BY declared_at, wait_id",
                item_id,
            )
            woken: list[str] = []
            fenced: list[str] = []
            refs_json = json.dumps(list(evidence_refs))
            for row in rows:
                wait_id = row["wait_id"]
                if row["status"] != "open":
                    raise WakeAlreadyDelivered(item_id, wait_id)
                if row["goal_revision"] != goal_revision:
                    payload = self._mutated_payload(row["payload"], evidence_refs=(), now=None)
                    await conn.execute(
                        "UPDATE prerequisite_waits SET status = 'fenced', payload = $1::text::jsonb "
                        "WHERE wait_id = $2",
                        json.dumps(payload, sort_keys=True),
                        wait_id,
                    )
                    fenced.append(wait_id)
                    continue
                payload = self._mutated_payload(row["payload"], evidence_refs, now)
                await conn.execute(
                    "UPDATE prerequisite_waits SET status = 'woken', evidence_refs = $1, "
                    "woken_at = $2, payload = $3::text::jsonb WHERE wait_id = $4",
                    refs_json,
                    now,
                    json.dumps(payload, sort_keys=True),
                    wait_id,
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
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM prerequisite_waits WHERE wait_id = $1 FOR UPDATE", wait_id
            )
            if row is None:
                raise PrereqWaitNotFound(wait_id)
            found = self._wait_from_row(row)
            if found.waiter != waiter:
                raise StaleWaiterRefused(wait_id, found.waiter, waiter)
            if found.status != "woken":
                raise PrereqWaitError(
                    f"wait {wait_id} is {found.status}; only a woken wake can be consumed"
                )
            now = at if at is not None else datetime.now(UTC)
            payload = self._mutated_payload(row["payload"], found.evidence_refs, found.woken_at)
            payload["consumed_at"] = _iso(now)
            await conn.execute(
                "UPDATE prerequisite_waits SET status = 'consumed', consumed_at = $1, "
                "payload = $2::text::jsonb WHERE wait_id = $3",
                now,
                json.dumps(payload, sort_keys=True),
                wait_id,
            )
            updated = await conn.fetchrow(
                f"SELECT {_WAIT_COLUMNS} FROM prerequisite_waits WHERE wait_id = $1", wait_id
            )
            assert updated is not None
            return self._wait_from_row(updated)

    async def wait(self, wait_id: str) -> PrereqWait | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {_WAIT_COLUMNS} FROM prerequisite_waits WHERE wait_id = $1", wait_id
            )
        return self._wait_from_row(row) if row is not None else None

    async def waits_for_item(self, item_id: str) -> list[PrereqWait]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM prerequisite_waits WHERE item_id = $1 ORDER BY declared_at, wait_id",
                item_id,
            )
        return [self._wait_from_row(row) for row in rows]

    async def pending_wait(self, item_id: str, waiter: str) -> PrereqWait | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM prerequisite_waits WHERE item_id = $1 AND waiter = $2 "
                "AND status IN ('open', 'woken') ORDER BY declared_at DESC LIMIT 1",
                item_id,
                waiter,
            )
        return self._wait_from_row(row) if row is not None else None

    def _mutated_payload(
        self,
        payload: Any,
        evidence_refs: tuple[str, ...],
        now: datetime | None,
    ) -> dict[str, Any]:
        base = json.loads(payload) if isinstance(payload, str) else dict(payload)
        base["evidence_refs"] = list(evidence_refs)
        base["woken_at"] = _iso(now)
        base["consumed_at"] = None
        return base
