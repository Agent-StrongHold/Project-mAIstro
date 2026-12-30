"""PostgreSQL session store."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from maistro.observability.correlation import observed_provenance
from maistro.observability.metrics import (
    PostgresFetchRow,
    postgres_table_sample,
    publish_retention_table_health,
    retention_health_probe_due,
)
from maistro.sessions.turns import SessionNotOwned, owner_key, reject_blank_turn_id

if TYPE_CHECKING:
    import asyncpg
    import asyncpg.pool


_SESSION_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))"

#: The owner binding (2026-12-20): one row per session, written on its first
#: append and never rewritten. Mirrors alembic migration ``082_users_and_session_owners``;
#: ``ensure_schema`` creates it for databases that never ran the chain, the
#: same contract the Goal and event stores ship.
_OWNERS_LOCK_KEY = 0x7365_7373  # "sess"

_OWNERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_owners (
    session_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    bound_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

#: A read is scoped by requiring the binding row to match the caller's pair.
#: A missing session and a foreign one both answer empty -- the same query
#: shape for both, so timing cannot tell them apart either.
_OWNED_SQL = """EXISTS (
    SELECT 1 FROM session_owners o
    WHERE o.session_id = $1 AND o.owner_id = $3 AND o.workspace_id = $4
)"""

#: ``produced_runs`` binds the session and the owner pair and nothing else.
#: History reads also bind a cutoff, which is why their owner predicate
#: starts at ``$3``.
_OWNED_PAIR_SQL = """EXISTS (
    SELECT 1 FROM session_owners o
    WHERE o.session_id = $1 AND o.owner_id = $2 AND o.workspace_id = $3
)"""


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

    async def ensure_schema(self) -> None:
        """Create the owner-binding table when the database does not have it.

        Idempotent and safe to call concurrently (advisory-locked, released on
        transaction end). Migration 082 is the managed path; this is what lets
        a Container come up on a database that never ran the chain.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _OWNERS_LOCK_KEY)
            await conn.execute(_OWNERS_SCHEMA)

    async def get_history(
        self,
        session_id: str,
        max_messages: int | None = None,
        ttl_seconds: int | None = None,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Retrieve conversation history, pruning expired messages.

        Scoped to the caller's ``(owner, workspace)`` pair through the binding
        row; a session the caller did not create reads as empty."""
        max_msg = max_messages or self._max_messages
        # `or` here would swallow an explicit 0; see purge_expired below.
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl
        owner, workspace = owner_key(owner_id, workspace_id)

        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""SELECT role, content FROM sessions
                   WHERE session_id = $1 AND timestamp > to_timestamp($2)
                     AND {_OWNED_SQL}
                   ORDER BY seq DESC LIMIT $5""",
                session_id,
                cutoff,
                owner,
                workspace,
                max_msg,
            )
        rows = list(reversed(rows))
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    async def transcript(
        self,
        session_id: str,
        ttl_seconds: int | None = None,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Return every retained message, oldest first.

        The full TTL-bounded transcript without the model-context
        ``max_messages`` truncation ``get_history`` applies — the body
        ADR-048 session search aggregates over.
        """
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl
        owner, workspace = owner_key(owner_id, workspace_id)

        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""SELECT role, content FROM sessions
                   WHERE session_id = $1 AND timestamp > to_timestamp($2)
                     AND {_OWNED_SQL}
                   ORDER BY seq""",
                session_id,
                cutoff,
                owner,
                workspace,
            )
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    async def append_messages(
        self,
        session_id: str,
        messages: list[dict[str, str]],
        turn_id: str | None = None,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> None:
        """Append one complete message batch atomically, at most once.

        Ownership is bound on the first append and refused on a later append
        under a different ``(owner, workspace)`` pair (``SessionNotOwned``),
        inside the same transaction and under the same session lock as the
        messages, so binding and first write are atomic and two concurrent
        first-writers leave exactly one owner.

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
        owner, workspace = owner_key(owner_id, workspace_id)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(_SESSION_LOCK_SQL, session_id)
            await self._bind_owner(conn, session_id, owner, workspace)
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

            for msg in messages:
                role = msg.get("role", "")
                content = msg.get("content", "")
                if role in ("user", "assistant"):
                    await conn.execute(
                        """INSERT INTO sessions (session_id, seq, role, content)
                           VALUES ($1, $2, $3, $4)""",
                        session_id,
                        next_seq,
                        role,
                        content,
                    )
                    next_seq += 1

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

            # Purge inline while the append transaction is still open. A normal
            # positive TTL cannot delete the just-inserted rows because their
            # server timestamp is newer than this cutoff; an explicit zero or
            # negative TTL intentionally means "purge through now".
            await _purge_through(conn, time.time() - self._ttl_seconds)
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
        # One transaction, because `_purge_through` issues two DELETEs and the
        # state between them is exactly the one the marker must never be left
        # in: messages gone, marker committed, and the next retry of that turn
        # silently suppressed. Without this the two run as separate implicit
        # transactions, so a cancellation or a failure between them commits it
        # (Codex, #327). `append_messages` was already inside one.
        async with self._pool.acquire() as conn, conn.transaction():
            status = await _purge_through(conn, time.time() - ttl)
        await self._publish_table_health()
        # asyncpg returns a command tag such as "DELETE 12".
        try:
            return int(str(status).rsplit(" ", 1)[-1])
        except ValueError:  # pragma: no cover - defensive
            return 0

    async def _bind_owner(self, conn: Any, session_id: str, owner: str, workspace: str) -> None:
        """Bind a session to its first writer, or refuse a foreign write.

        Under the session lock the SELECT and INSERT are one critical section,
        so the only way two first-writers race is if one already committed.
        ``ON CONFLICT DO NOTHING`` keeps the original binding authoritative;
        the re-read afterwards decides whether this writer is that owner.
        """
        await conn.execute(
            """INSERT INTO session_owners (session_id, owner_id, workspace_id)
               VALUES ($1, $2, $3) ON CONFLICT (session_id) DO NOTHING""",
            session_id,
            owner,
            workspace,
        )
        bound = await conn.fetchrow(
            "SELECT owner_id, workspace_id FROM session_owners WHERE session_id = $1",
            session_id,
        )
        if bound is not None and (bound["owner_id"], bound["workspace_id"]) != (owner, workspace):
            raise SessionNotOwned(session_id, owner)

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

    async def produced_runs(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> list[str]:
        """The canonical Runs that produced this session's turns, oldest first.

        The session-to-Run direction, which until ADR-083026-56ee existed only
        as a coincidence of one call site passing a Run id as an opaque turn
        identity. Distinct, and never blank: a turn appended with no execution
        in scope contributes nothing rather than an empty name. Scoped to the
        owner pair: a foreign session has no runs the caller may see.
        """
        owner, workspace = owner_key(owner_id, workspace_id)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""SELECT t.run_id FROM session_turns t
                   WHERE t.session_id = $1 AND t.run_id IS NOT NULL
                     AND {_OWNED_PAIR_SQL}
                   GROUP BY t.run_id ORDER BY MIN(t.timestamp)""",
                session_id,
                owner,
                workspace,
            )
        # `GROUP BY` rather than `DISTINCT ON`, which would have to lead its
        # sort with `run_id` and so could not also promise oldest-first.
        return [r["run_id"] for r in rows]

    async def delete_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> None:
        """Delete a session without interleaving with an append to it.

        Scoped to the owner pair: a foreign session is a no-op (nothing is
        deleted and the caller learns nothing about whether it existed).
        """
        owner, workspace = owner_key(owner_id, workspace_id)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(_SESSION_LOCK_SQL, session_id)
            if not await conn.fetchval(
                "SELECT 1 FROM session_owners WHERE session_id = $1 AND owner_id = $2 "
                "AND workspace_id = $3",
                session_id,
                owner,
                workspace,
            ):
                return
            await conn.execute("DELETE FROM session_owners WHERE session_id = $1", session_id)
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
