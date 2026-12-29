"""PostgreSQL PreferenceStore twin."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM
from maistro.decisions.preference_store import (
    InMemoryPreferenceStore,
    _deserialize_state,
    _serialize_state,
)
from maistro.decisions.types import DecisionFamily, FeedbackEvent, FeedbackKind, PreferenceHeadState

if TYPE_CHECKING:
    import asyncpg


class PgPreferenceStore(InMemoryPreferenceStore):
    def __init__(self, pool: asyncpg.Pool, *, feature_dim: int = PREFERENCE_FEATURE_DIM) -> None:
        super().__init__(feature_dim=feature_dim)
        self._pool = pool

    async def load_head(self, user_id: str) -> PreferenceHeadState:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT state_json FROM decision_preference_heads WHERE user_id = $1",
                user_id,
            )
        if row is None:
            return self._head.cold_start()
        return _deserialize_state(row["state_json"], head=self._head)

    async def save_head(
        self,
        user_id: str,
        state: PreferenceHeadState,
        *,
        expected_version: int,
    ) -> bool:
        # One statement: insert when absent, else overwrite only the row still at
        # ``expected_version``; RETURNING is empty when the conflict row was
        # skipped. ``SELECT ... FOR UPDATE`` first locks nothing when no row
        # exists, so two first writers both passed it and the later overwrote.
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """INSERT INTO decision_preference_heads (user_id, state_json, version)
                   VALUES ($1, $2, $3)
                   ON CONFLICT (user_id) DO UPDATE
                   SET state_json = EXCLUDED.state_json, version = EXCLUDED.version
                   WHERE decision_preference_heads.version = $4
                   RETURNING user_id""",
                user_id,
                _serialize_state(state),
                state.version,
                expected_version,
            )
        return row is not None

    async def append_feedback(self, event: FeedbackEvent) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO decision_feedback_events
                   (event_id, user_id, session_id, family, option_id, kind, reward,
                    propensity, features_json, recorded_at, metadata_json)
                   VALUES (gen_random_uuid()::text, $1, $2, $3, $4, $5, $6, $7, $8, $9, $10)""",
                event.user_id,
                event.session_id,
                event.family.value,
                event.option_id,
                event.kind.value,
                event.reward,
                event.propensity,
                json.dumps(list(event.features)),
                event.recorded_at,
                json.dumps(event.metadata),
            )
        await super().append_feedback(event)

    async def reset_user(self, user_id: str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute("DELETE FROM decision_preference_heads WHERE user_id = $1", user_id)
            await conn.execute("DELETE FROM decision_feedback_events WHERE user_id = $1", user_id)
        await super().reset_user(user_id)

    async def list_feedback_since(
        self, user_id: str, *, limit: int | None = 500
    ) -> list[FeedbackEvent]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT user_id, session_id, family, option_id, kind, reward, propensity,
                          features_json, recorded_at, metadata_json
                   FROM decision_feedback_events WHERE user_id = $1
                   ORDER BY recorded_at DESC LIMIT $2""",
                user_id,
                limit,
            )
        events: list[FeedbackEvent] = []
        for row in reversed(rows):
            events.append(
                FeedbackEvent(
                    user_id=row["user_id"],
                    session_id=row["session_id"],
                    family=DecisionFamily(row["family"]),
                    option_id=row["option_id"],
                    kind=FeedbackKind(row["kind"]),
                    reward=float(row["reward"]),
                    propensity=float(row["propensity"]),
                    features=tuple(json.loads(row["features_json"])),
                    recorded_at=row["recorded_at"],
                    metadata=json.loads(row["metadata_json"]),
                )
            )
        return events
