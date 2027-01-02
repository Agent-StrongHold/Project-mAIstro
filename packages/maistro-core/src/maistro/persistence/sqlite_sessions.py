"""SQLite-backed session store (homelab/single-instance deployments)."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from maistro.observability.correlation import observed_provenance
from maistro.observability.metrics import (
    publish_retention_table_health,
    retention_health_probe_due,
    sqlite_table_sample,
)
from maistro.sessions.turns import SessionNotOwned, owner_key, reject_blank_turn_id
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade

if TYPE_CHECKING:
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    timestamp REAL NOT NULL,
    PRIMARY KEY (session_id, seq)
)
"""

#: The twin of migration 023's `session_turns` (#327, ADR-083026-5fab). The
#: primary key is the guarantee: at-most-once holds for a writer that reaches
#: this table without the append path's lock.
_TURNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_turns (
    session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    timestamp REAL NOT NULL,
    run_id TEXT,
    node_run_id TEXT,
    attempt_id TEXT,
    PRIMARY KEY (session_id, turn_id)
)
"""

#: The owner binding (2026-12-20): one row per session, written on its first
#: append and never rewritten. Twin of the PostgreSQL ``session_owners`` table
#: and migration ``082_users_and_session_owners``.
_OWNERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_owners (
    session_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    bound_at REAL NOT NULL
)
"""

#: The parameterised prefix every owner-scoped read shares: ``?1`` session,
#: ``?2`` cutoff, ``?3..?5`` the binding row the caller must match.
_OWNED_READ_SQL = """SELECT role, content FROM sessions
   WHERE session_id = ? AND timestamp > ?
     AND EXISTS (SELECT 1 FROM session_owners o
                 WHERE o.session_id = ? AND o.owner_id = ? AND o.workspace_id = ?)"""
_OWNED_HISTORY_SQL = _OWNED_READ_SQL + " ORDER BY seq DESC LIMIT ?"
_OWNED_TRANSCRIPT_SQL = _OWNED_READ_SQL + " ORDER BY seq"

#: Migration 028's columns, for a database file created before it (#748).
#: `CREATE TABLE IF NOT EXISTS` leaves an existing table exactly as it was, so
#: without these an older homelab file would keep a three-column table and every
#: append would fail on the insert -- the failure mode #710 hit on the same
#: shape of change.


class SqliteSessionStore:
    """SQLite-backed session store implementing the same protocol as PgSessionStore."""

    def __init__(
        self,
        conn: aiosqlite.Connection,
        max_messages: int = 20,
        ttl_seconds: int = 86400,
    ) -> None:
        self._conn = conn
        self._max_messages = max_messages
        self._ttl_seconds = ttl_seconds
        # One connection, so `BEGIN IMMEDIATE` below is a database-level write
        # lock that two coroutines on this connection would deadlock against
        # rather than queue behind. The asyncio lock is what makes them queue.
        self._write_lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        """Create the sessions table if it doesn't exist."""
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
            await execute_schema_script(self._conn, _TURNS_SCHEMA)
            await execute_schema_script(self._conn, _OWNERS_SCHEMA)
            cursor = await self._conn.execute("PRAGMA table_info(session_turns)")
            existing = {row[1] for row in await cursor.fetchall()}
            if "run_id" not in existing:
                await self._conn.execute("ALTER TABLE session_turns ADD COLUMN run_id TEXT")
            if "node_run_id" not in existing:
                await self._conn.execute("ALTER TABLE session_turns ADD COLUMN node_run_id TEXT")
            if "attempt_id" not in existing:
                await self._conn.execute("ALTER TABLE session_turns ADD COLUMN attempt_id TEXT")
            # Without this, the TTL purge is a full table scan on every append —
            # which is how a retention sweep turns into a reason to disable the
            # retention sweep.
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_timestamp ON sessions (timestamp)"
            )
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_session_turns_timestamp ON session_turns (timestamp)"
            )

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

        cursor = await self._conn.execute(
            _OWNED_HISTORY_SQL,
            (session_id, cutoff, session_id, owner, workspace, max_msg),
        )
        rows = list(reversed(list(await cursor.fetchall())))
        return [{"role": r[0], "content": r[1]} for r in rows]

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

        cursor = await self._conn.execute(
            _OWNED_TRANSCRIPT_SQL,
            (session_id, cutoff, session_id, owner, workspace),
        )
        rows = list(await cursor.fetchall())
        return [{"role": r[0], "content": r[1]} for r in rows]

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
        inside the same ``BEGIN IMMEDIATE`` transaction as the messages, so
        binding and first write are atomic.

        The twin of `PgSessionStore.append_messages`, holding the same two
        properties by the means SQLite offers. `BEGIN IMMEDIATE` takes the
        write lock before the sequence read rather than on the first write, so
        the read-then-write is serialized and a failed message rolls back the
        whole batch instead of leaving a prefix committed. `turn_id` has
        exactly the meaning it has there (ADR-083026-5fab).
        """
        reject_blank_turn_id(turn_id)
        owner, workspace = owner_key(owner_id, workspace_id)
        async with self._write_lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                await self._bind_owner(session_id, owner, workspace)
                if turn_id is not None:
                    cursor = await self._conn.execute(
                        "SELECT 1 FROM session_turns WHERE session_id = ? AND turn_id = ?",
                        (session_id, turn_id),
                    )
                    if await cursor.fetchone() is not None:
                        await self._conn.rollback()
                        return

                cursor = await self._conn.execute(
                    "SELECT COALESCE(MAX(seq), -1) + 1 FROM sessions WHERE session_id = ?",
                    (session_id,),
                )
                row = await cursor.fetchone()
                next_seq: int = row[0] if row else 0

                now = time.time()
                for msg in messages:
                    role = msg.get("role", "")
                    content = msg.get("content", "")
                    if role in ("user", "assistant"):
                        await self._conn.execute(
                            """INSERT INTO sessions (session_id, seq, role, content, timestamp)
                               VALUES (?, ?, ?, ?, ?)""",
                            (session_id, next_seq, role, content, now),
                        )
                        next_seq += 1

                if turn_id is not None:
                    # The execution that produced the turn, resolved from the
                    # ambient context and recorded beside the opaque identity
                    # rather than read out of it (ADR-083026-56ee).
                    await self._conn.execute(
                        "INSERT INTO session_turns "
                        "(session_id, turn_id, timestamp, run_id, node_run_id, attempt_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (session_id, turn_id, now, *observed_provenance().as_columns()),
                    )
            except BaseException:
                await self._conn.rollback()
                raise
            await self._conn.commit()

        # Purge as part of normal operation rather than relying on a scheduled
        # sweeper — there isn't one, which is exactly why the TTL never deleted
        # anything. This mirrors security/pg_strikes.py, which clears its
        # expired windows inline on every check.
        await self.purge_expired()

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
        cursor = await self._conn.execute(
            "SELECT t.run_id FROM session_turns t "
            "WHERE t.session_id = ? AND t.run_id IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM session_owners o WHERE o.session_id = t.session_id "
            "AND o.owner_id = ? AND o.workspace_id = ?) "
            "GROUP BY t.run_id ORDER BY MIN(t.timestamp)",
            (session_id, owner, workspace),
        )
        return [str(row[0]) for row in await cursor.fetchall()]

    async def delete_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> None:
        """Delete a session.

        Scoped to the owner pair: a foreign session is a no-op (nothing is
        deleted and the caller learns nothing about whether it existed).
        """
        owner, workspace = owner_key(owner_id, workspace_id)
        cursor = await self._conn.execute(
            "SELECT 1 FROM session_owners WHERE session_id = ? AND owner_id = ? "
            "AND workspace_id = ?",
            (session_id, owner, workspace),
        )
        if await cursor.fetchone() is None:
            return
        await self._conn.execute("DELETE FROM session_owners WHERE session_id = ?", (session_id,))
        await self._conn.execute(
            "DELETE FROM sessions WHERE session_id = ?",
            (session_id,),
        )
        # A session recreated under a reused id must not have its first turn
        # silently swallowed by the deleted one's marker.
        await self._conn.execute(
            "DELETE FROM session_turns WHERE session_id = ?",
            (session_id,),
        )
        await self._conn.commit()

    async def _bind_owner(self, session_id: str, owner: str, workspace: str) -> None:
        """Bind a session to its first writer, or refuse a foreign write.

        Called inside the ``BEGIN IMMEDIATE`` transaction, so the insert-or-
        keep and the re-read are one critical section. ``INSERT OR IGNORE``
        keeps the original binding authoritative.
        """
        await self._conn.execute(
            "INSERT OR IGNORE INTO session_owners (session_id, owner_id, workspace_id, bound_at) "
            "VALUES (?, ?, ?, ?)",
            (session_id, owner, workspace, time.time()),
        )
        cursor = await self._conn.execute(
            "SELECT owner_id, workspace_id FROM session_owners WHERE session_id = ?",
            (session_id,),
        )
        bound = await cursor.fetchone()
        if bound is not None and (bound[0], bound[1]) != (owner, workspace):
            raise SessionNotOwned(session_id, owner)

    async def purge_expired(self, ttl_seconds: int | None = None) -> int:
        """Delete messages older than the TTL. Returns the number removed.

        TTL was enforced only as a read-time filter (`timestamp > ?` in
        `get_history`), so expired conversation content was hidden but never
        removed — the table grew without bound and retained user messages
        indefinitely, which is a data-retention problem rather than a
        performance one. The only DELETE was session-id-scoped and called by
        nothing scheduled.

        `security/pg_strikes.py` already had the right shape for this: delete
        the expired window as part of normal operation rather than relying on
        an external sweeper that does not exist.
        """
        # `ttl_seconds or self._ttl_seconds` treated an explicit 0 as "not
        # supplied" and fell back to the default TTL, so the one call that means
        # "purge everything" was the one call that purged nothing. Same shape as
        # the `task.user_id and ...` scope bug: a falsy but meaningful value
        # swallowed by `or`.
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl
        cursor = await self._conn.execute(
            "DELETE FROM sessions WHERE timestamp <= ?",
            (cutoff,),
        )
        # Both, always: a marker outliving its messages would suppress a retry
        # of a turn that no longer exists, and messages outliving their marker
        # would let one duplicate. The count stays the message count, because
        # that is how much conversation was removed.
        await self._conn.execute(
            "DELETE FROM session_turns WHERE timestamp <= ?",
            (cutoff,),
        )
        await self._conn.commit()
        await self._publish_table_health()
        return cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0

    async def _publish_table_health(self) -> None:
        """Publish the conversation tables' stored volume after a purge (#325).

        `purge_expired` runs inline on every append, so a TTL silently set to
        never-expire would look identical to a healthy one in delete counts.
        The stored level of `sessions` and `session_turns` — and how far back
        the retained conversation reaches — is what actually shows the TTL
        being enforced. Throttled per store by the publisher, so the inline
        driver costs at most one probe per interval.
        """
        if not retention_health_probe_due("sessions:sqlite"):
            return
        samples = []
        for table in ("sessions", "session_turns"):
            sample = await sqlite_table_sample(self._conn, table, "timestamp", oldest_unit="unix_s")
            if sample is not None:
                samples.append(sample)
        publish_retention_table_health("sessions:sqlite", "sqlite", samples, min_interval_s=0.0)
