"""PostgreSQL session store."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from maistro.observability.correlation import observed_provenance
from maistro.observability.metrics import (
    PostgresFetchRow,
    postgres_table_sample,
    publish_retention_table_health,
    retention_health_probe_due,
)
from maistro.sessions.turns import reject_blank_turn_id

if TYPE_CHECKING:
    import asyncpg
    import asyncpg.pool


_SESSION_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))"
_PURGE_BATCH_LIMIT = 500
_APPEND_PURGE_MIN_INTERVAL_S = 30.0

# One complete statement per table, in purge order. Each is a literal: the
# cutoff and the batch size are the only values that vary, and both are bound.
_PURGE_BATCH_SQL: tuple[tuple[str, str], ...] = (
    (
        "sessions",
        "DELETE FROM sessions WHERE ctid IN ("
        "SELECT ctid FROM sessions WHERE timestamp <= to_timestamp($1) "
        "ORDER BY timestamp LIMIT $2)",
    ),
    (
        "session_turns",
        "DELETE FROM session_turns WHERE ctid IN ("
        "SELECT ctid FROM session_turns WHERE timestamp <= to_timestamp($1) "
        "ORDER BY timestamp LIMIT $2)",
    ),
)


async def _purge_through(
    conn: asyncpg.Connection | asyncpg.pool.PoolConnectionProxy, cutoff: float
) -> str:
    """Delete expired messages and the turn markers that admitted them.

    Both, always, and inside the caller's transaction. A marker outliving its
    messages would suppress a retry of a turn that no longer exists; messages
    outliving their marker would let one duplicate. Neither half may commit
    alone, so every caller wraps this -- the two `execute` calls here are one
    unit or they are a bug.

    The returned command tag counts messages only: `purge_expired` reports how
    much conversation it removed, and markers are bookkeeping.
    """
    status: str = await conn.execute(
        "DELETE FROM sessions WHERE timestamp <= to_timestamp($1)",
        cutoff,
    )
    await conn.execute(
        "DELETE FROM session_turns WHERE timestamp <= to_timestamp($1)",
        cutoff,
    )
    return status


async def _purge_batched(
    conn: asyncpg.Connection | asyncpg.pool.PoolConnectionProxy,
    cutoff: float,
    *,
    limit: int = _PURGE_BATCH_LIMIT,
) -> tuple[int, bool]:
    """Delete at most ``limit`` expired rows per table (retention without full scans).

    Returns the message rows (``sessions``) removed and whether either table
    filled its batch, which is the only case in which expired rows can remain.
    Turn markers are purged by the same cutoff but are not messages.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")
    messages_removed = 0
    may_hold_more = False
    for table, purge_sql in _PURGE_BATCH_SQL:
        status = await conn.execute(purge_sql, cutoff, limit)
        try:
            removed = int(str(status).rsplit(" ", 1)[-1])
        except ValueError:
            continue
        if table == "sessions":
            messages_removed = removed
        may_hold_more = may_hold_more or removed >= limit
    return messages_removed, may_hold_more


def _admitted_rows(
    messages: list[dict[str, str]], next_seq: int
) -> tuple[list[int], list[str], list[str]]:
    """Sequence the user/assistant messages from ``next_seq``; other roles take no seq."""
    seqs: list[int] = []
    roles: list[str] = []
    contents: list[str] = []
    for msg in messages:
        role = msg.get("role", "")
        if role in ("user", "assistant"):
            seqs.append(next_seq)
            roles.append(role)
            contents.append(msg.get("content", ""))
            next_seq += 1
    return seqs, roles, contents


class PgSessionStore:
    """PostgreSQL-backed session store."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        max_messages: int = 20,
        ttl_seconds: int = 86400,
    ) -> None:
        self._pool = pool
        self._max_messages = max_messages
        self._ttl_seconds = ttl_seconds
        self._last_append_purge_mono = 0.0

    async def get_history(
        self,
        session_id: str,
        max_messages: int | None = None,
        ttl_seconds: int | None = None,
    ) -> list[dict[str, str]]:
        """Retrieve conversation history, pruning expired messages."""
        max_msg = max_messages or self._max_messages
        # `or` here would swallow an explicit 0; see purge_expired below.
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl

        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT role, content FROM sessions
                   WHERE session_id = $1 AND timestamp > to_timestamp($2)
                   ORDER BY seq DESC LIMIT $3""",
                session_id,
                cutoff,
                max_msg,
            )
        rows = list(reversed(rows))
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    async def transcript(
        self,
        session_id: str,
        ttl_seconds: int | None = None,
    ) -> list[dict[str, str]]:
        """Return every retained message, oldest first.

        The full TTL-bounded transcript without the model-context
        ``max_messages`` truncation ``get_history`` applies — the body
        ADR-048 session search aggregates over.
        """
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl

        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT role, content FROM sessions
                   WHERE session_id = $1 AND timestamp > to_timestamp($2)
                   ORDER BY seq""",
                session_id,
                cutoff,
            )
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    async def append_messages(
        self,
        session_id: str,
        messages: list[dict[str, str]],
        turn_id: str | None = None,
    ) -> None:
        """Append one complete message batch atomically, at most once.

        Sequence numbers are scoped to a session, so a transaction-scoped
        advisory lock on that identity is the narrowest database authority that
        can serialize ``MAX(seq) + 1`` across independent connections. The lock,
        sequence read, every insert, the turn marker, and the inline retention
        purge are one transaction: a failed message cannot commit a prefix, and
        another writer cannot observe the next sequence until the whole batch is
        durable.

        ``turn_id`` names the turn this batch belongs to (ADR-083026-5fab). It
        is opaque -- never parsed, never derived here -- and a batch appended
        under an identity already recorded for this session is a retry: nothing
        is written and nothing is raised. Without one the append is unchanged,
        because a store cannot invent an identity for a turn it did not observe
        being retried, and deduplicating on content would silently drop a user
        who says the same thing twice.

        The turn marker also records the execution that produced it, resolved
        from the ambient context (ADR-083026-56ee). That is a *separate* fact
        from ``turn_id``: the one production caller happens to pass a Run id as
        the turn identity, but the identity is opaque by contract and any caller
        may pass any non-empty string, so a reader of ``session_turns`` could
        not tell a Run id from a UUID. The provenance columns can be read as
        Run ids because nothing else is ever written to them.
        """
        reject_blank_turn_id(turn_id)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(_SESSION_LOCK_SQL, session_id)
            if turn_id is not None and await conn.fetchval(
                "SELECT 1 FROM session_turns WHERE session_id = $1 AND turn_id = $2",
                session_id,
                turn_id,
            ):
                return
            row = await conn.fetchrow(
                "SELECT COALESCE(MAX(seq), -1) + 1 AS next_seq FROM sessions WHERE session_id = $1",
                session_id,
            )
            next_seq: int = row["next_seq"] if row else 0
            seqs, roles, contents = _admitted_rows(messages, next_seq)

            if len(seqs) == 1:
                await conn.execute(
                    """INSERT INTO sessions (session_id, seq, role, content)
                       VALUES ($1, $2, $3, $4)""",
                    session_id,
                    seqs[0],
                    roles[0],
                    contents[0],
                )
            elif len(seqs) > 1:
                await conn.execute(
                    """INSERT INTO sessions (session_id, seq, role, content)
                       SELECT $1, seq, role, content
                       FROM UNNEST($2::int[], $3::text[], $4::text[])
                       AS t(seq, role, content)""",
                    session_id,
                    seqs,
                    roles,
                    contents,
                )

            if turn_id is not None:
                # Inside the same transaction as the messages it admits, so a
                # batch that fails partway leaves the identity free for a later
                # append. The primary key is what makes at-most-once a database
                # guarantee rather than a property of everyone remembering to
                # take the lock above.
                await conn.execute(
                    """INSERT INTO session_turns
                           (session_id, turn_id, run_id, node_run_id, attempt_id)
                       VALUES ($1, $2, $3, $4, $5)""",
                    session_id,
                    turn_id,
                    *observed_provenance().as_columns(),
                )

            # Full-table purge on every turn was removed for positive TTLs (#scaling).
            # Explicit zero/negative TTL still purges through now (test contract).
            if self._ttl_seconds <= 0:
                await _purge_through(conn, time.time())
            else:
                now_wall = time.time()
                if now_wall - self._last_append_purge_mono >= _APPEND_PURGE_MIN_INTERVAL_S:
                    self._last_append_purge_mono = now_wall
                    await _purge_batched(conn, time.time() - self._ttl_seconds)
        # Published after the `async with` exits, so the probe reads a snapshot
        # that includes this append and can never race a purge that is still
        # uncommitted. Appends are where normal traffic drives retention, so
        # this -- not only an explicit `purge_expired` -- must refresh the
        # stored volume; the publisher throttles it (a retry that returned
        # early above purged nothing and skips this, as it should).
        await self._publish_table_health()

    async def purge_expired(self, ttl_seconds: int | None = None) -> int:
        """Delete messages older than the TTL. Returns the number removed."""
        # `ttl_seconds or self._ttl_seconds` treated an explicit 0 as "not
        # supplied" and fell back to the default TTL, so the one call that means
        # "purge everything" was the one call that purged nothing. Same shape as
        # the `task.user_id and ...` scope bug: a falsy but meaningful value
        # swallowed by `or`.
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl
        total = 0
        if ttl <= 0:
            async with self._pool.acquire() as conn, conn.transaction():
                status = await _purge_through(conn, cutoff)
            try:
                total = int(str(status).rsplit(" ", 1)[-1])
            except ValueError:
                total = 0
        else:
            may_hold_more = True
            while may_hold_more:
                async with self._pool.acquire() as conn, conn.transaction():
                    removed, may_hold_more = await _purge_batched(conn, cutoff)
                total += removed
        await self._publish_table_health()
        return total

    async def _publish_table_health(self) -> None:
        """Publish the conversation tables' stored volume after a purge (#325).

        Same contract as the SQLite store's inline probe: the TTL is driven
        on every append, and the stored level plus the oldest retained turn
        is what shows it actually bounding the tables. PostgreSQL adds the
        per-table size. Throttled per store by the publisher.
        """
        if not retention_health_probe_due("sessions:postgres"):
            return
        samples = []
        async with self._pool.acquire() as conn:
            fetchrow: PostgresFetchRow = conn.fetchrow
            for table in ("sessions", "session_turns"):
                # Migrations 005/023 type both columns TIMESTAMPTZ, which
                # asyncpg returns as `datetime` — the `unix_s` conversion
                # would `float()` it, catch the TypeError, and report no
                # oldest record for tables that have one.
                sample = await postgres_table_sample(
                    fetchrow, table, "timestamp", oldest_unit="datetime"
                )
                if sample is not None:
                    samples.append(sample)
        publish_retention_table_health("sessions:postgres", "postgres", samples, min_interval_s=0.0)

    async def produced_runs(self, session_id: str) -> list[str]:
        """The canonical Runs that produced this session's turns, oldest first.

        The session-to-Run direction, which until ADR-083026-56ee existed only
        as a coincidence of one call site passing a Run id as an opaque turn
        identity. Distinct, and never blank: a turn appended with no execution
        in scope contributes nothing rather than an empty name.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT run_id FROM session_turns
                   WHERE session_id = $1 AND run_id IS NOT NULL
                   GROUP BY run_id ORDER BY MIN(timestamp)""",
                session_id,
            )
        # `GROUP BY` rather than `DISTINCT ON`, which would have to lead its
        # sort with `run_id` and so could not also promise oldest-first.
        return [r["run_id"] for r in rows]

    async def delete_session(self, session_id: str) -> None:
        """Delete a session without interleaving with an append to that session."""
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(_SESSION_LOCK_SQL, session_id)
            await conn.execute(
                "DELETE FROM sessions WHERE session_id = $1",
                session_id,
            )
            # A session recreated under a reused id must not have its first
            # turn silently swallowed by the deleted one's marker.
            await conn.execute(
                "DELETE FROM session_turns WHERE session_id = $1",
                session_id,
            )
