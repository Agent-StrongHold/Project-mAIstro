"""PreferenceStore twins: memory, SQLite, and session working set."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM, LinearThompsonSamplingHead
from maistro.decisions.types import DecisionFamily, FeedbackEvent, FeedbackKind, PreferenceHeadState

if TYPE_CHECKING:
    import aiosqlite

_log = logging.getLogger(__name__)


def _serialize_state(state: PreferenceHeadState) -> str:
    return json.dumps(
        {
            "theta": state.theta,
            "precision": state.precision,
            "version": state.version,
            "global_prior": state.global_prior,
            "updated_at": state.updated_at.isoformat(),
            "promoted_revision": state.promoted_revision,
        }
    )


def _deserialize_state(raw: str, *, head: LinearThompsonSamplingHead) -> PreferenceHeadState:
    data = json.loads(raw)
    updated = datetime.fromisoformat(data["updated_at"])
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    state = PreferenceHeadState(
        theta=list(data["theta"]),
        precision=list(data["precision"]),
        version=int(data["version"]),
        global_prior=list(data["global_prior"]),
        updated_at=updated,
        promoted_revision=int(data.get("promoted_revision", 0)),
    )
    width = head.feature_dim
    if {len(state.theta), len(state.precision), len(state.global_prior)} != {width}:
        # Saved at another feature width (the default widened from 8 to 64), so
        # its coordinates mean nothing for today's features and would break an
        # update. Start again from the prior, keeping the stored version so the
        # next save, which expects that version, replaces the old row.
        _log.info(
            "discarding a decision preference head of width %d; expected %d",
            len(state.theta),
            width,
        )
        return replace(
            head.cold_start(), version=state.version, promoted_revision=state.promoted_revision
        )
    return state


def _copy_state(state: PreferenceHeadState) -> PreferenceHeadState:
    """A head that shares no list with ``state``."""
    return replace(
        state,
        theta=list(state.theta),
        precision=list(state.precision),
        global_prior=list(state.global_prior),
    )


class InMemoryPreferenceStore:
    """Homelab / test store.

    Heads are copied on the way in and on the way out, as the durable twins do
    by serialising: a caller editing a loaded head changes nothing stored until
    it saves, and the version check compares against what was last saved.
    """

    def __init__(self, *, feature_dim: int = PREFERENCE_FEATURE_DIM) -> None:
        self._head = LinearThompsonSamplingHead(feature_dim=feature_dim)
        self._states: dict[str, PreferenceHeadState] = {}
        self._feedback: list[FeedbackEvent] = []
        self._session_drafts: dict[tuple[str, str], PreferenceHeadState] = {}

    async def load_head(self, user_id: str) -> PreferenceHeadState:
        stored = self._states.get(user_id)
        return self._head.cold_start() if stored is None else _copy_state(stored)

    async def save_head(
        self,
        user_id: str,
        state: PreferenceHeadState,
        *,
        expected_version: int,
    ) -> bool:
        current = self._states.get(user_id)
        if current is not None and current.version != expected_version:
            return False
        self._states[user_id] = _copy_state(state)
        return True

    async def append_feedback(self, event: FeedbackEvent) -> None:
        self._feedback.append(event)

    async def consolidate_session(
        self,
        user_id: str,
        session_id: str,
        state: PreferenceHeadState,
    ) -> bool:
        draft_key = (user_id, session_id)
        prior = self._session_drafts.get(draft_key)
        if prior is not None and prior.version >= state.version:
            return True
        self._session_drafts[draft_key] = state
        current = await self.load_head(user_id)
        return await self.save_head(user_id, state, expected_version=current.version)

    async def reset_user(self, user_id: str) -> None:
        self._states.pop(user_id, None)
        self._feedback = [e for e in self._feedback if e.user_id != user_id]
        # Markers record what was saved for this user's head. Once it is reset they
        # are stale: a session marked at version 2 would swallow relearned version 1.
        self._session_drafts = {
            key: draft for key, draft in self._session_drafts.items() if key[0] != user_id
        }

    async def list_feedback_since(
        self, user_id: str, *, limit: int | None = 500
    ) -> list[FeedbackEvent]:
        items = [e for e in self._feedback if e.user_id == user_id]
        return items if limit is None else items[-limit:]


_SQLITE_HEAD_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_preference_heads (
    user_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    version INTEGER NOT NULL
)
"""

_SQLITE_FEEDBACK_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_feedback_events (
    event_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    family TEXT NOT NULL,
    option_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    reward REAL NOT NULL,
    propensity REAL NOT NULL,
    features_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL
)
"""


class SqlitePreferenceStore(InMemoryPreferenceStore):
    """SQLite twin implementing the same async protocol."""

    def __init__(
        self, conn: aiosqlite.Connection, *, feature_dim: int = PREFERENCE_FEATURE_DIM
    ) -> None:
        super().__init__(feature_dim=feature_dim)
        self._conn = conn
        self._schema_ready = False

    async def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        await self._conn.execute(_SQLITE_HEAD_SCHEMA)
        await self._conn.execute(_SQLITE_FEEDBACK_SCHEMA)
        await self._conn.commit()
        self._schema_ready = True

    async def load_head(self, user_id: str) -> PreferenceHeadState:
        await self.ensure_schema()
        cursor = await self._conn.execute(
            "SELECT state_json FROM decision_preference_heads WHERE user_id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return self._head.cold_start()
        return _deserialize_state(row[0], head=self._head)

    async def save_head(
        self,
        user_id: str,
        state: PreferenceHeadState,
        *,
        expected_version: int,
    ) -> bool:
        await self.ensure_schema()
        # One statement: insert when absent, else overwrite only the row still at
        # ``expected_version``. A separate read of the version would let two
        # writers holding the same version both pass it before either writes.
        cursor = await self._conn.execute(
            """INSERT INTO decision_preference_heads (user_id, state_json, version)
               VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET state_json = excluded.state_json,
               version = excluded.version
               WHERE decision_preference_heads.version = ?""",
            (user_id, _serialize_state(state), state.version, expected_version),
        )
        written = cursor.rowcount == 1
        await self._conn.commit()
        return written

    async def append_feedback(self, event: FeedbackEvent) -> None:
        await self.ensure_schema()
        await self._conn.execute(
            """INSERT INTO decision_feedback_events
               (event_id, user_id, session_id, family, option_id, kind, reward,
                propensity, features_json, recorded_at, metadata_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                uuid4().hex,
                event.user_id,
                event.session_id,
                event.family.value,
                event.option_id,
                event.kind.value,
                event.reward,
                event.propensity,
                json.dumps(list(event.features)),
                event.recorded_at.isoformat(),
                json.dumps(event.metadata),
            ),
        )
        await self._conn.commit()
        await super().append_feedback(event)

    async def list_feedback_since(
        self, user_id: str, *, limit: int | None = 500
    ) -> list[FeedbackEvent]:
        await self.ensure_schema()
        cursor = await self._conn.execute(
            """SELECT user_id, session_id, family, option_id, kind, reward, propensity,
                      features_json, recorded_at, metadata_json
               FROM decision_feedback_events WHERE user_id = ?
               ORDER BY recorded_at DESC LIMIT ?""",
            (user_id, -1 if limit is None else limit),
        )
        rows = list(await cursor.fetchall())
        events: list[FeedbackEvent] = []
        for row in reversed(rows):
            recorded = datetime.fromisoformat(row[8])
            if recorded.tzinfo is None:
                recorded = recorded.replace(tzinfo=UTC)
            events.append(
                FeedbackEvent(
                    user_id=row[0],
                    session_id=row[1],
                    family=DecisionFamily(row[2]),
                    option_id=row[3],
                    kind=FeedbackKind(row[4]),
                    reward=float(row[5]),
                    propensity=float(row[6]),
                    features=tuple(json.loads(row[7])),
                    recorded_at=recorded,
                    metadata=json.loads(row[9]),
                )
            )
        return events

    async def reset_user(self, user_id: str) -> None:
        await self.ensure_schema()
        await self._conn.execute(
            "DELETE FROM decision_preference_heads WHERE user_id = ?", (user_id,)
        )
        await self._conn.execute(
            "DELETE FROM decision_feedback_events WHERE user_id = ?", (user_id,)
        )
        await self._conn.commit()
        await super().reset_user(user_id)
