"""PostgreSQL storage for general decisions (ADR-122826-b70a).

Shares the tables of migration 080. Writes that depend on an earlier event lock
that event row, and a reset removes events first, so the two serialize.
JSON travels as text so any pool codec works.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from maistro.decisions.learning_store import NAMESPACE, LearningStore, StoredEvent

if TYPE_CHECKING:
    import asyncpg


class _PgRows:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(self, event: StoredEvent, anchor: str | None) -> bool:
        row = await self._pool.fetchval(
            """WITH a AS (SELECT 1 FROM decision_feedback_events WHERE event_id = $11 FOR KEY SHARE)
               INSERT INTO decision_feedback_events
               (event_id, user_id, session_id, family, option_id, kind, recorded_at,
                metadata_json, reward, propensity, features_json)
               SELECT $1, $2, $3, $4, $5, $6, $7, $8::text::jsonb, $9, $10, '[]'::jsonb
               WHERE $11::text IS NULL OR EXISTS (SELECT 1 FROM a)
               ON CONFLICT (event_id) DO NOTHING RETURNING event_id""",
            event.key,
            event.owner,
            event.decision_id,
            event.family,
            event.option_id,
            event.kind,
            event.at,
            event.body,
            event.reward,
            event.propensity,
            anchor,
        )
        return row is not None

    async def select(
        self, owner: str, decision_id: str | None, family: str | None
    ) -> list[StoredEvent]:
        rows = await self._pool.fetch(
            """SELECT event_id, user_id, session_id, family, option_id, kind, recorded_at,
                      metadata_json::text, reward, propensity
               FROM decision_feedback_events
               WHERE user_id = $1 AND ($2::text IS NULL OR session_id = $2)
                 AND ($3::text IS NULL OR family = $3)""",
            owner,
            decision_id,
            family,
        )
        return [StoredEvent(*r.values()) for r in rows]

    async def owners(self) -> list[tuple[str, str]]:
        rows = await self._pool.fetch(
            "SELECT DISTINCT user_id, family FROM decision_feedback_events WHERE starts_with(user_id, $1)",
            NAMESPACE,
        )
        return [(r[0], r[1]) for r in rows]

    async def load(self, owner: str) -> tuple[str, int] | None:
        row = await self._pool.fetchrow(
            "SELECT state_json::text, version FROM decision_preference_heads WHERE user_id = $1",
            owner,
        )
        return None if row is None else (row[0], row[1])

    async def save(self, owner: str, body: str, expected: int, version: int, anchor: str) -> bool:
        if expected == 0:
            row = await self._pool.fetchval(
                """WITH a AS (SELECT 1 FROM decision_feedback_events WHERE event_id = $4 FOR KEY SHARE)
                   INSERT INTO decision_preference_heads (user_id, state_json, version)
                   SELECT $1, $2::text::jsonb, $3 FROM a
                   ON CONFLICT (user_id) DO NOTHING RETURNING user_id""",
                owner,
                body,
                version,
                anchor,
            )
        else:
            row = await self._pool.fetchval(
                """WITH a AS (SELECT 1 FROM decision_feedback_events WHERE event_id = $5 FOR KEY SHARE)
                   UPDATE decision_preference_heads SET state_json = $2::text::jsonb, version = $3
                   WHERE user_id = $1 AND version = $4 AND EXISTS (SELECT 1 FROM a)
                   RETURNING user_id""",
                owner,
                body,
                version,
                expected,
                anchor,
            )
        return row is not None

    async def erase(self, owner: str) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            # The second pass removes dependants committed while the first waited.
            for _ in range(2):
                await conn.execute("DELETE FROM decision_feedback_events WHERE user_id = $1", owner)
            await conn.execute("DELETE FROM decision_preference_heads WHERE user_id = $1", owner)


def pg_learning_store(pool: asyncpg.Pool) -> LearningStore:
    """A learning store on a migrated PostgreSQL pool."""
    return LearningStore(_PgRows(pool))
