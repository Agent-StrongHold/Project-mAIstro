"""PostgreSQL persistence for the canonical :class:`EventEnvelope` (#61).

This is deliberately separate from ADR-086's legacy ``PgEventLog``. The latter
owns a reactor delivery cursor over ``LoggedEvent``; this store owns canonical
Event identity and deterministic sequence within one Workspace stream.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from maistro.events.envelope import (
    EventAppendResult,
    EventEnvelope,
    correlated,
    reconstruct_persisted_event,
)
from maistro.observability.metrics import (
    PostgresFetchRow,
    postgres_table_sample,
    publish_retention_table_health,
    retention_health_probe_due,
)

if TYPE_CHECKING:
    import asyncpg


# The columns this store consumes, not a second schema definition: no DDL,
# defaults, migration stamp or type requirements on additive columns live here.
_EVENT_COLUMN_TYPES = {
    "event_id": "text",
    "stream_id": "text",
    "sequence": "bigint",
    "type": "text",
    "timestamp": "double precision",
    "workspace_id": "text",
    "stream_scope": "text",
    "project_id": "text",
    "run_id": "text",
    "node_run_id": "text",
    "attempt_id": "text",
    "invocation_id": "text",
    "session_id": "text",
    "correlation_id": "text",
    "causation_id": "text",
    "source": "text",
    "actor_id": "text",
    "payload": "jsonb",
    "provenance": "jsonb",
}


async def ensure_canonical_event_schema(pool: asyncpg.Pool) -> None:
    """Require migration 030's read/write contract without changing the schema.

    The historical name is retained for supplied-pool callers. Alembic alone
    owns DDL; this preflight also runs through CapabilityEffectContext, so an
    unmigrated pool must fail rather than silently creating a second schema.
    Check consumed column types, SELECT/INSERT privileges and the two uniqueness
    guarantees on which event identity and stream ordering depend. Additional
    columns/indexes from newer migrations are compatible and must not require
    an exact head stamp.
    """
    async with pool.acquire() as conn:
        # Runtime reads use SELECT *, including additive columns. Also name
        # consumed columns explicitly so a missing one fails even with no rows.
        await conn.execute(
            "SELECT *, event_id, stream_id, sequence, type, timestamp, "
            "workspace_id, stream_scope, project_id, run_id, node_run_id, "
            "attempt_id, invocation_id, session_id, correlation_id, causation_id, "
            "source, actor_id, payload, provenance FROM canonical_event_log LIMIT 0"
        )
        columns = await conn.fetch(
            """SELECT a.attname, a.atttypid::regtype::text AS data_type,
                      has_column_privilege(a.attrelid, a.attnum, 'INSERT') AS can_insert
               FROM pg_attribute a
               WHERE a.attrelid = 'canonical_event_log'::regclass
                 AND a.attname = ANY($1::text[]) AND NOT a.attisdropped""",
            list(_EVENT_COLUMN_TYPES),
        )
        incompatible = [
            row["attname"]
            for row in columns
            if row["data_type"] != _EVENT_COLUMN_TYPES[row["attname"]]
        ]
        if incompatible:
            raise RuntimeError(
                "PostgreSQL canonical_event_log has incompatible column types: "
                + ", ".join(incompatible)
                + "; apply and verify Alembic migrations before starting the application"
            )
        if any(not row["can_insert"] for row in columns):
            raise RuntimeError(
                "PostgreSQL canonical_event_log requires INSERT privilege on every "
                "column written by the Event store"
            )
        # The stream watermark (075) is part of every append: its row is the
        # allocation floor and is advanced in the same transaction as the
        # envelope insert. That advance is an `ON CONFLICT DO UPDATE` upsert,
        # so the append needs SELECT (the allocation subquery reads the mark)
        # plus INSERT and UPDATE (the upsert's two paths) on the table. A
        # missing table surfaces here as the same UndefinedTableError a
        # missing log raises; a missing grant must fail readiness here rather
        # than crash the first append's transaction at runtime.
        for privilege in ("SELECT", "INSERT", "UPDATE"):
            if not await conn.fetchval(
                "SELECT has_table_privilege(current_user, $1, $2)",
                "canonical_event_stream_watermarks",
                privilege,
            ):
                raise RuntimeError(
                    "PostgreSQL canonical_event_stream_watermarks requires SELECT, INSERT "
                    "and UPDATE privilege (append upserts the mark); apply and verify "
                    "Alembic migrations before starting the application"
                )
        indexes = await conn.fetch(
            """SELECT array_agg(a.attname ORDER BY k.ord) AS columns
               FROM pg_index i
               JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) ON TRUE
               JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
               WHERE i.indrelid = 'canonical_event_log'::regclass
                 AND i.indisunique AND i.indisvalid AND i.indisready AND i.indimmediate
                 AND i.indpred IS NULL AND i.indexprs IS NULL
                 AND k.ord <= i.indnkeyatts
               GROUP BY i.indexrelid"""
        )
    keys = {tuple(row["columns"]) for row in indexes}
    if not {("event_id",), ("stream_id", "sequence")} <= keys:
        raise RuntimeError(
            "PostgreSQL canonical_event_log lacks required unique keys; "
            "apply and verify Alembic migrations before starting the application"
        )


class PgEventStore:
    """Canonical EventStore backed by PostgreSQL.

    Every append takes an event-id lock before the stream lock. The first makes
    idempotency deterministic even if a malformed retry changes stream scope;
    the second serializes ``MAX(sequence)+1`` allocation within one Workspace.
    The lock order is fixed for all writers, avoiding cross-stream deadlocks.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @property
    def pool(self) -> asyncpg.Pool:
        """The pool this store writes; the projection registry shares it."""
        return self._pool

    async def ensure_schema(self) -> None:
        """Check the Alembic-managed schema; never create or repair it."""
        await ensure_canonical_event_schema(self._pool)

    async def append(self, event: EventEnvelope) -> EventEnvelope:
        return (await self.append_with_disposition(event)).event

    async def append_with_disposition(self, event: EventEnvelope) -> EventAppendResult:
        event = correlated(event)
        if event.sequence is not None:
            raise ValueError("sequence is store-assigned and must be None on append")

        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"canonical-event:{event.event_id}",
            )
            existing = await conn.fetchrow(
                "SELECT * FROM canonical_event_log WHERE event_id = $1", event.event_id
            )
            if existing is not None:
                return EventAppendResult(_row_to_event(existing), inserted=False)

            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"canonical-stream:{event.stream_id}",
            )
            # The durable per-stream high-water mark, not the surviving rows,
            # is the allocation floor: retention deletes event rows, and
            # MAX(sequence) over what is left would rewind the stream — a
            # reader resuming from `after_sequence=N` would silently miss every
            # new event until reused numbers passed N. The mark is a table of
            # its own precisely because the purge may remove every row of the
            # stream (and may remove the highest sequence first: timestamps
            # need not follow append order). Advanced in the same transaction,
            # under the same stream lock, so allocation stays serialized.
            sequence = await conn.fetchval(
                "SELECT GREATEST("
                "COALESCE((SELECT MAX(sequence) FROM canonical_event_log "
                "WHERE stream_id = $1), 0), "
                "COALESCE((SELECT last_sequence FROM canonical_event_stream_watermarks "
                "WHERE stream_id = $1), 0)) + 1",
                event.stream_id,
            )
            persisted = replace(event, sequence=int(sequence))
            await conn.execute(
                """INSERT INTO canonical_event_log (
                    event_id, stream_id, sequence, type, timestamp,
                    workspace_id, stream_scope, project_id, run_id, node_run_id,
                    attempt_id, invocation_id, session_id, correlation_id, causation_id,
                    source, actor_id, payload, provenance
                ) VALUES (
                    $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18::jsonb,$19::jsonb
                )""",
                persisted.event_id,
                persisted.stream_id,
                persisted.sequence,
                persisted.type,
                persisted.timestamp,
                persisted.workspace_id,
                persisted.stream_scope,
                persisted.project_id,
                persisted.run_id,
                persisted.node_run_id,
                persisted.attempt_id,
                persisted.invocation_id,
                persisted.session_id,
                persisted.correlation_id,
                persisted.causation_id,
                persisted.source,
                persisted.actor_id,
                json.dumps(persisted.payload),
                json.dumps(persisted.provenance),
            )
            # Advance the mark in the same transaction as the insert: a commit
            # that moved a stream's sequence without the mark would hand the
            # next append a number the cursor model has already delivered.
            # The target's column is qualified on the right side: bare
            # `last_sequence` is ambiguous there between the existing row and
            # EXCLUDED (the sqlite twin needs no qualification — its dialect
            # resolves unqualified names to the original row).
            await conn.execute(
                "INSERT INTO canonical_event_stream_watermarks "
                "(stream_id, last_sequence) VALUES ($1, $2) "
                "ON CONFLICT (stream_id) DO UPDATE SET "
                "last_sequence = GREATEST("
                "canonical_event_stream_watermarks.last_sequence, EXCLUDED.last_sequence)",
                persisted.stream_id,
                persisted.sequence,
            )
            return EventAppendResult(persisted, inserted=True)

    async def stream_watermark(self, stream_id: str) -> int:
        # The durable mark table, not the surviving rows: retention deletes
        # rows but never rewinds the mark (see append_with_disposition).
        value = await self._pool.fetchval(
            "SELECT last_sequence FROM canonical_event_stream_watermarks WHERE stream_id = $1",
            stream_id,
        )
        return int(value) if value is not None else 0

    async def purge_expired(
        self,
        *,
        before: float,
        limit: int = 1_000,
        legal_hold_workspace_ids: tuple[str, ...] = (),
    ) -> int:
        """Remove old canonical events in bounded, scope-aware batches."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        hold = "" if not legal_hold_workspace_ids else " AND workspace_id <> ALL($2::text[])"
        params: tuple[object, ...]
        if legal_hold_workspace_ids:
            params = (before, list(legal_hold_workspace_ids), limit)
            limit_mark = "$3"
        else:
            params = (before, limit)
            limit_mark = "$2"
        query = (
            "DELETE FROM canonical_event_log WHERE event_id IN ("
            "SELECT event_id FROM canonical_event_log WHERE timestamp < $1"
            + hold
            + " ORDER BY timestamp, event_id LIMIT "
            + limit_mark
            + ")"
        )
        async with self._pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(query + " RETURNING event_id", *params)
        await self._publish_table_health()
        return len(rows)

    async def _publish_table_health(self) -> None:
        """Publish the canonical event log's stored volume after a purge (#325).

        Same contract as the SQLite store's probe, plus the per-table size
        only PostgreSQL can measure (`pg_total_relation_size`). Throttled
        per store by the publisher.
        """
        if not retention_health_probe_due("events:postgres"):
            return
        async with self._pool.acquire() as conn:
            fetchrow: PostgresFetchRow = conn.fetchrow
            sample = await postgres_table_sample(
                fetchrow, "canonical_event_log", "timestamp", oldest_unit="unix_s"
            )
        if sample is not None:
            publish_retention_table_health(
                "events:postgres", "postgres", [sample], min_interval_s=0.0
            )

    async def get(self, event_id: str) -> EventEnvelope | None:
        row = await self._pool.fetchrow(
            "SELECT * FROM canonical_event_log WHERE event_id = $1", event_id
        )
        return _row_to_event(row) if row is not None else None

    async def list_stream(
        self,
        stream_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> list[EventEnvelope]:
        if limit < 1:
            return []
        rows = await self._pool.fetch(
            """SELECT * FROM canonical_event_log
               WHERE stream_id = $1 AND sequence > $2
               ORDER BY sequence ASC LIMIT $3""",
            stream_id,
            after_sequence,
            limit,
        )
        return [_row_to_event(row) for row in rows]


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        loaded = json.loads(value)
        return dict(loaded)
    return dict(value or {})


def _row_to_event(row: Any) -> EventEnvelope:
    # Bypasses the payload/provenance size bound: a row written before #1164
    # tightened it must stay readable (see reconstruct_persisted_event).
    return reconstruct_persisted_event(
        event_id=row["event_id"],
        sequence=int(row["sequence"]),
        type=row["type"],
        timestamp=float(row["timestamp"]),
        workspace_id=row["workspace_id"],
        stream_scope=row["stream_scope"],
        project_id=row["project_id"],
        run_id=row["run_id"],
        node_run_id=row["node_run_id"],
        attempt_id=row["attempt_id"],
        invocation_id=row["invocation_id"],
        session_id=row["session_id"],
        correlation_id=row["correlation_id"],
        causation_id=row["causation_id"],
        source=row["source"],
        actor_id=row["actor_id"],
        payload=_json_object(row["payload"]),
        provenance=_json_object(row["provenance"]),
    )


__all__ = ["PgEventStore", "ensure_canonical_event_schema"]
