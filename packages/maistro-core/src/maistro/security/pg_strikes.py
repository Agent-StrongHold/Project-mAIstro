"""Postgres-backed strike tracker — survives restarts, works across workers/pods.

Satisfies `maistro.protocols.StrikeTracker`, the same protocol
`InMemoryStrikeTracker` does, so `Gate` cannot tell them apart (#134). It did
not before: both methods returned `dict`, while `Gate` does attribute access on
the result, so wiring this tracker raised `AttributeError` on the **first
security violation**. The docstring claimed it "replaces InMemoryStrikeTracker"
and the type system was not asked to check that, because both `Gate.__init__`
and `Container.strike_tracker` were typed against the concrete in-memory class.

The two implementations are now held to one conformance suite rather than one
docstring — see `tests/security/test_strike_tracker_conformance.py`.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

from maistro.observability.metrics import (
    PostgresFetchRow,
    postgres_table_sample,
    publish_retention_table_health,
    retention_health_probe_due,
)
from maistro.security.strikes import LOCKOUT_DURATION, StrikeRecord, ViolationRecord

logger = logging.getLogger("maistro.strikes")

# LOCKOUT_DURATION comes from `strikes.py` rather than being redeclared here.
# Two copies of a lockout window is two windows, and the one that matters is
# whichever module the reader happens to open.

_SCHEMA = """
CREATE TABLE IF NOT EXISTS security_strikes (
    user_id TEXT PRIMARY KEY,
    strike_count INTEGER NOT NULL DEFAULT 0,
    scrutiny_level TEXT NOT NULL DEFAULT 'normal',
    locked_until TIMESTAMPTZ,
    disabled BOOLEAN NOT NULL DEFAULT FALSE,
    last_violation_at TIMESTAMPTZ,
    last_appeal TEXT DEFAULT '',
    last_appeal_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS security_violations (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES security_strikes(user_id),
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    flags TEXT[] NOT NULL DEFAULT '{}',
    boundary TEXT NOT NULL DEFAULT 'user_input',
    detail TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS security_rate_limits (
    key TEXT NOT NULL,
    window_start TIMESTAMPTZ NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (key, window_start)
);
CREATE INDEX IF NOT EXISTS idx_rate_limits_expiry ON security_rate_limits(window_start);
CREATE INDEX IF NOT EXISTS idx_security_violations_timestamp
    ON security_violations(timestamp, id);
"""


class PgStrikeTracker:
    """Postgres-backed strike tracker with atomic operations."""

    def __init__(self, pool: Any = None, db_url: str | None = None):
        """Either the container's pool, or a URL to open one of its own.

        `pool` is how the container wires this (#134): every other durable store
        takes the one pool the process already opened, and a tracker that opened
        a second would double the connection budget while the two disagreed
        about which database a `DATABASE_URL` change had switched to.

        A supplied pool also skips `_SCHEMA`. Migration `005_engine_runtime_tables`
        owns `security_strikes`, `security_violations` and `security_rate_limits`
        now, and `CREATE TABLE IF NOT EXISTS` running behind a migration chain is
        how a table silently keeps a shape nobody migrated -- the failure #178
        found in migration 003. The container's preflight names these tables
        instead, so an unmigrated database is refused at startup with the command
        that fixes it rather than served from a runtime-invented schema.

        `db_url` remains for the standalone caller that has no container, and
        keeps creating its own pool and schema exactly as before.
        """
        # DATABASE_URL is the standalone caller's canonical selection. The
        # container path passes its already-selected pool, so accepting a
        # second deployment-specific URL here would split security state from
        # the application's other durable stores (#1172).
        self._db_url = db_url or os.environ.get("DATABASE_URL")
        self._pool: Any = pool

    async def _get_pool(self) -> Any:
        if self._pool is None:
            try:
                import asyncpg

                statement_cache_size = int(os.getenv("MAISTRO_DB_STATEMENT_CACHE_SIZE", "100"))
                self._pool = await asyncpg.create_pool(
                    self._db_url,
                    min_size=1,
                    max_size=5,
                    statement_cache_size=statement_cache_size,
                )
                await self._pool.execute(_SCHEMA)
            except Exception as e:
                logger.error("pg_strikes_init_failed: %s", e)
                raise
        return self._pool

    async def record_violation(
        self,
        *,
        user_id: str,
        flags: tuple[str, ...],
        boundary: str = "user_input",
        detail: str = "",
    ) -> StrikeRecord:
        """Atomic: upsert strike record + escalate + insert violation in one transaction."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            # Upsert and increment atomically
            row = await conn.fetchrow(
                """
                    INSERT INTO security_strikes (user_id, strike_count, scrutiny_level, last_violation_at, updated_at)
                    VALUES ($1, 1, 'elevated', NOW(), NOW())
                    ON CONFLICT (user_id) DO UPDATE SET
                        strike_count = security_strikes.strike_count + 1,
                        last_violation_at = NOW(),
                        updated_at = NOW()
                    RETURNING user_id, strike_count, scrutiny_level, locked_until, disabled
                """,
                user_id,
            )

            strike_count = row["strike_count"]

            # Escalate
            if strike_count >= 3:
                await conn.execute(
                    """
                        UPDATE security_strikes SET scrutiny_level='disabled', disabled=TRUE WHERE user_id=$1
                    """,
                    user_id,
                )
                logger.warning("ACCOUNT DISABLED: user=%s strikes=%d", user_id, strike_count)
            elif strike_count == 2:
                locked_until = datetime.now(UTC) + LOCKOUT_DURATION
                await conn.execute(
                    """
                        UPDATE security_strikes SET scrutiny_level='locked', locked_until=$2 WHERE user_id=$1
                    """,
                    user_id,
                    locked_until,
                )
                logger.warning(
                    "ACCOUNT LOCKED: user=%s until=%s", user_id, locked_until.isoformat()
                )
            elif strike_count == 1:
                await conn.execute(
                    """
                        UPDATE security_strikes SET scrutiny_level='elevated' WHERE user_id=$1
                    """,
                    user_id,
                )

            # Record the violation
            await conn.execute(
                """
                    INSERT INTO security_violations (user_id, flags, boundary, detail)
                    VALUES ($1, $2, $3, $4)
                """,
                user_id,
                list(flags),
                boundary,
                detail[:1000],
            )

            # Re-read rather than assembling a summary from what this function
            # happened to write. The escalation above is three separate UPDATEs
            # and returning `{"strike_count": n, "escalated": True}` described
            # the *change* while `Gate` reports the *state* — so a locked
            # account was announced to the caller as merely struck. Inside the
            # transaction, so the row read is the row written.
            record = await self._read(conn, user_id)
            if record is None:  # pragma: no cover - the upsert above guarantees a row
                msg = f"security_strikes row for {user_id!r} vanished mid-transaction"
                raise RuntimeError(msg)
            return record

    @staticmethod
    async def _read(conn: Any, user_id: str) -> StrikeRecord | None:
        """One row plus its violations, as the shared `StrikeRecord`."""
        row = await conn.fetchrow("SELECT * FROM security_strikes WHERE user_id=$1", user_id)
        if row is None:
            return None
        violations = await conn.fetch(
            "SELECT timestamp, flags, boundary, detail FROM security_violations "
            "WHERE user_id=$1 ORDER BY timestamp, id",
            user_id,
        )
        return StrikeRecord(
            user_id=row["user_id"],
            strike_count=row["strike_count"],
            scrutiny_level=row["scrutiny_level"],
            locked_until=row["locked_until"],
            disabled=row["disabled"],
            violations=[
                ViolationRecord(
                    timestamp=v["timestamp"],
                    flags=tuple(v["flags"] or ()),
                    boundary=v["boundary"],
                    detail=v["detail"] or "",
                )
                for v in violations
            ],
            last_violation_at=row["last_violation_at"],
            last_appeal=row["last_appeal"] or "",
            last_appeal_at=row["last_appeal_at"],
        )

    async def purge_expired(
        self,
        *,
        before: datetime,
        limit: int = 1_000,
        legal_hold_user_ids: tuple[str, ...] = (),
    ) -> int:
        """Purge old violation evidence, never current strike state.

        The violation rows are immutable evidence and the strike summary is
        live enforcement state. They therefore have separate lifetimes: this
        operation only removes old evidence and leaves ``security_strikes``
        untouched. A database transaction makes retries safe after a crash;
        the limit makes each replica's lock hold bounded.
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        hold = "" if not legal_hold_user_ids else " AND user_id <> ALL($2::text[])"
        params: tuple[Any, ...]
        if legal_hold_user_ids:
            params = (before.astimezone(UTC), list(legal_hold_user_ids), limit)
            limit_mark = "$3"
        else:
            params = (before.astimezone(UTC), limit)
            limit_mark = "$2"
        query = (
            "DELETE FROM security_violations WHERE id IN ("
            "SELECT id FROM security_violations WHERE timestamp < $1"
            + hold
            + " ORDER BY timestamp, id LIMIT "
            + limit_mark
            + ") RETURNING id"
        )
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(query, *params)
        await self._publish_table_health()
        return len(rows)

    async def _publish_table_health(self) -> None:
        """Publish the violation evidence's stored volume after a purge (#325).

        `security_violations` was the issue's named unbounded-evidence table:
        its stored level, size, and the age of the oldest retained record are
        the signal that the bounded mechanism is actually being driven, and
        how much evidence a deployment still holds. Throttled per store by
        the publisher.
        """
        if not retention_health_probe_due("security:postgres"):
            return
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            fetchrow: PostgresFetchRow = conn.fetchrow
            sample = await postgres_table_sample(
                fetchrow, "security_violations", "timestamp", oldest_unit="datetime"
            )
        if sample is not None:
            publish_retention_table_health(
                "security:postgres", "postgres", [sample], min_interval_s=0.0
            )

    async def get(self, user_id: str) -> StrikeRecord | None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            return await self._read(conn, user_id)

    async def is_locked(self, user_id: str) -> bool:
        record = await self.get(user_id)
        # `StrikeRecord.is_locked` rather than a second copy of the rule. The
        # dict form recomputed it here, which is how two implementations end up
        # disagreeing about whether an account is locked.
        return record.is_locked if record else False

    async def unlock(self, user_id: str) -> StrikeRecord | None:
        """Clear a temporary lock without changing disabled state."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            changed = await conn.fetchrow(
                """
                    UPDATE security_strikes
                    SET locked_until = NULL,
                        scrutiny_level = CASE
                            WHEN disabled THEN scrutiny_level
                            WHEN strike_count >= 1 THEN 'elevated'
                            ELSE 'normal'
                        END,
                        updated_at = NOW()
                    WHERE user_id = $1
                    RETURNING user_id
                """,
                user_id,
            )
            if changed is None:
                return None
            record = await self._read(conn, user_id)
            logger.info("Account unlocked: user=%s", user_id)
            return record

    async def enable(self, user_id: str) -> StrikeRecord | None:
        """Re-enable an account, preserving its strike history."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            changed = await conn.fetchrow(
                """
                    UPDATE security_strikes
                    SET disabled = FALSE,
                        locked_until = NULL,
                        scrutiny_level = CASE
                            WHEN strike_count >= 1 THEN 'elevated'
                            ELSE 'normal'
                        END,
                        updated_at = NOW()
                    WHERE user_id = $1
                    RETURNING user_id
                """,
                user_id,
            )
            if changed is None:
                return None
            record = await self._read(conn, user_id)
            logger.info("Account re-enabled: user=%s", user_id)
            return record

    async def remove_strikes(
        self,
        user_id: str,
        count: int | None = None,
    ) -> StrikeRecord | None:
        """Remove strikes and apply the in-memory ladder's exact recalculation."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            changed = await conn.fetchrow(
                """
                    UPDATE security_strikes
                    SET strike_count = GREATEST(0, strike_count - COALESCE($2, strike_count)),
                        scrutiny_level = CASE
                            WHEN GREATEST(0, strike_count - COALESCE($2, strike_count)) >= 3
                                THEN 'disabled'
                            WHEN GREATEST(0, strike_count - COALESCE($2, strike_count)) = 2
                                THEN 'locked'
                            WHEN GREATEST(0, strike_count - COALESCE($2, strike_count)) >= 1
                                THEN 'elevated'
                            ELSE 'normal'
                        END,
                        disabled = CASE
                            WHEN GREATEST(0, strike_count - COALESCE($2, strike_count)) >= 3
                                THEN TRUE
                            WHEN GREATEST(0, strike_count - COALESCE($2, strike_count)) = 2
                                THEN disabled
                            ELSE FALSE
                        END,
                        locked_until = CASE
                            WHEN GREATEST(0, strike_count - COALESCE($2, strike_count)) >= 3
                                THEN locked_until
                            WHEN GREATEST(0, strike_count - COALESCE($2, strike_count)) = 2
                                THEN locked_until
                            ELSE NULL
                        END,
                        updated_at = NOW()
                    WHERE user_id = $1
                    RETURNING user_id
                """,
                user_id,
                count,
            )
            if changed is None:
                return None
            record = await self._read(conn, user_id)
            if record is not None:
                logger.info(
                    "Strikes removed: user=%s new_count=%d level=%s",
                    user_id,
                    record.strike_count,
                    record.scrutiny_level,
                )
            return record

    async def submit_appeal(self, user_id: str, appeal_text: str) -> bool:
        """Persist an appeal for a principal with at least one strike."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            changed = await conn.fetchrow(
                """
                    UPDATE security_strikes
                    SET last_appeal = $2, last_appeal_at = NOW(), updated_at = NOW()
                    WHERE user_id = $1 AND strike_count > 0
                    RETURNING user_id
                """,
                user_id,
                appeal_text,
            )
            if changed is None:
                return False
            logger.info("Appeal submitted: user=%s text=%s", user_id, appeal_text[:100])
            return True


class PgRateLimiter:
    """Postgres-backed sliding window rate limiter — atomic check-and-record (fixes TOCTOU)."""

    def __init__(
        self,
        pool: Any = None,
        db_url: str | None = None,
        window_seconds: int = 60,
        max_requests: int = 60,
    ):
        """Same two ways in as `PgStrikeTracker`, for the same reasons."""
        # Keep rate limiting on the same canonical database-selection axis as
        # the rest of the application; DEPLOY_TARGET_DB_URL was a second,
        # security-only database choice (#1172).
        self._db_url = db_url or os.environ.get("DATABASE_URL")
        self._window_seconds = window_seconds
        self._max_requests = max_requests
        self._pool: Any = pool

    async def _get_pool(self) -> Any:
        if self._pool is None:
            import asyncpg

            self._pool = await asyncpg.create_pool(self._db_url, min_size=1, max_size=5)
            await self._pool.execute(_SCHEMA)
        return self._pool

    async def check_and_record(self, key: str) -> tuple[bool, int]:
        """Atomic check+record in one statement. Returns (allowed, current_count).

        This is a single INSERT ... ON CONFLICT with a conditional — no TOCTOU gap.
        """
        pool = await self._get_pool()
        window_start = datetime.now(UTC).replace(second=0, microsecond=0)
        window_floor = window_start - timedelta(seconds=self._window_seconds)

        async with pool.acquire() as conn, conn.transaction():
            # Clean expired windows
            await conn.execute(
                "DELETE FROM security_rate_limits WHERE window_start < $1", window_floor
            )

            # Atomic upsert + count check in one round-trip
            row = await conn.fetchrow(
                """
                    INSERT INTO security_rate_limits (key, window_start, count)
                    VALUES ($1, $2, 1)
                    ON CONFLICT (key, window_start) DO UPDATE SET count = security_rate_limits.count + 1
                    RETURNING count
                """,
                key,
                window_start,
            )

            current = row["count"]
            allowed = current <= self._max_requests
            return allowed, current

    async def purge_expired(self, *, before: datetime, limit: int = 1_000) -> int:
        """Bound the short-lived throttle table independently of check traffic.

        check_and_record prunes expired windows opportunistically on the hot
        path; this is the explicit bounded batch for a caller that sweeps
        (#325 mechanism, same transaction-and-limit discipline as the other
        durable purges).
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(
                "DELETE FROM security_rate_limits WHERE (key, window_start) IN ("
                "SELECT key, window_start FROM security_rate_limits "
                "WHERE window_start < $1 ORDER BY window_start LIMIT $2) RETURNING key",
                before.astimezone(UTC),
                limit,
            )
        await self._publish_rate_limit_health()
        return len(rows)

    async def _publish_rate_limit_health(self) -> None:
        """Publish the throttle table's stored volume after a purge (#325).

        The window table is bounded by design (one row per key per minute);
        its level is how a deployment notices the throttle table itself
        growing without bound when keys are attacker-controlled.

        The probe key is this store's own, not `PgStrikeTracker`'s
        `security:postgres`: the throttle ledger is per store, and two
        purges sharing one key starve whichever runs second — a sweep loop
        that drives both back-to-back would publish exactly one of the two
        security tables' series forever.
        """
        if not retention_health_probe_due("security_rate_limits:postgres"):
            return
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            fetchrow: PostgresFetchRow = conn.fetchrow
            sample = await postgres_table_sample(
                fetchrow, "security_rate_limits", "window_start", oldest_unit="datetime"
            )
        if sample is not None:
            # Publish under this store's own key: the gate above already
            # stamped `security_rate_limits:postgres`, and re-stamping
            # `security:postgres` here would throttle PgStrikeTracker's
            # violations publication whenever a sweep drives both purges
            # back-to-back.
            publish_retention_table_health(
                "security_rate_limits:postgres", "postgres", [sample], min_interval_s=0.0
            )
