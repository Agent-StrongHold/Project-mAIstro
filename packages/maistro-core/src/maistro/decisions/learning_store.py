"""Memory and SQLite storage for general decisions (ADR-122826-b70a).

Durable twins keep one owner's history in the ``decision_feedback_events`` and
``decision_preference_heads`` tables under a reserved key namespace. Writes that
depend on an earlier event go through only while that event still exists, so a
reset cannot be undone by work that was already in flight.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import TypeAdapter

from maistro.decisions.learning import DecisionRecord, FamilyHead, ResponseRecord, event_key
from maistro.decisions.preference_store import _SQLITE_FEEDBACK_SCHEMA, _SQLITE_HEAD_SCHEMA

if TYPE_CHECKING:
    import aiosqlite

NAMESPACE = "urn:maistro:learning:"
_DECISION, _SHOWN, _RESPONSE = "decision", "shown", "response"
_DECISIONS = TypeAdapter(DecisionRecord)
_RESPONSES = TypeAdapter(ResponseRecord)
_HEADS = TypeAdapter(dict[str, FamilyHead])


def owner_key(owner_id: str) -> str:
    """Storage key for an owner's general decision history."""
    return NAMESPACE + owner_id


@dataclass(frozen=True)
class StoredEvent:
    """One row of an owner's history."""

    key: str
    owner: str
    decision_id: str
    family: str
    option_id: str
    kind: str
    at: datetime
    body: str
    reward: float = 0.0
    propensity: float = 1.0


class Rows(Protocol):
    """Row operations a backend provides."""

    async def insert(self, event: StoredEvent, anchor: str | None) -> bool: ...
    async def select(
        self, owner: str, decision_id: str | None, family: str | None
    ) -> list[StoredEvent]: ...
    async def owners(self) -> list[tuple[str, str]]: ...
    async def load(self, owner: str) -> tuple[str, int] | None: ...
    async def save(
        self, owner: str, body: str, expected: int, version: int, anchor: str
    ) -> bool: ...
    async def erase(self, owner: str) -> None: ...


class LearningStore:
    """Decision history and per-family heads for each owner."""

    def __init__(self, rows: Rows | None = None) -> None:
        self._rows: Rows = rows or _MemoryRows()

    @staticmethod
    def _anchor(owner_id: str, decision_id: str) -> str:
        return event_key(owner_id, _DECISION, decision_id)

    async def add_decision(self, record: DecisionRecord) -> None:
        """Store a new decision."""
        body = _DECISIONS.dump_json(replace(record, shown_at=None)).decode()
        await self._rows.insert(
            StoredEvent(
                self._anchor(record.owner_id, record.decision_id),
                owner_key(record.owner_id),
                record.decision_id,
                record.family,
                record.chosen_id,
                _DECISION,
                record.decided_at,
                body,
                propensity=record.propensity,
            ),
            None,
        )

    async def mark_shown(self, record: DecisionRecord, at: datetime) -> bool:
        """Record the first time the owner saw a decision."""
        return await self._append(
            record, event_key(record.owner_id, _SHOWN, record.decision_id), _SHOWN, at, "{}"
        )

    async def add_response(self, record: DecisionRecord, response: ResponseRecord) -> bool:
        """Store a response once per action id; False when it was not stored."""
        key = event_key(record.owner_id, _RESPONSE, record.decision_id, response.action_id)
        body = _RESPONSES.dump_json(response).decode()
        return await self._append(
            record, key, _RESPONSE, response.responded_at, body, response.reward
        )

    async def _append(
        self, r: DecisionRecord, key: str, kind: str, at: datetime, body: str, reward: float = 0.0
    ) -> bool:
        event = StoredEvent(
            key,
            owner_key(r.owner_id),
            r.decision_id,
            r.family,
            r.chosen_id,
            kind,
            at,
            body,
            reward,
            r.propensity,
        )
        return await self._rows.insert(event, self._anchor(r.owner_id, r.decision_id))

    async def history(
        self, owner_id: str, *, family: str | None = None, decision_id: str | None = None
    ) -> tuple[list[DecisionRecord], list[ResponseRecord]]:
        """Decisions and responses of one owner, oldest first."""
        events = sorted(
            await self._rows.select(owner_key(owner_id), decision_id, family), key=lambda e: e.at
        )
        shown = {e.decision_id: e.at for e in events if e.kind == _SHOWN}
        decisions = [
            replace(_DECISIONS.validate_json(e.body), shown_at=shown.get(e.decision_id))
            for e in events
            if e.kind == _DECISION
        ]
        responses = [_RESPONSES.validate_json(e.body) for e in events if e.kind == _RESPONSE]
        return decisions, responses

    async def owners(self) -> list[tuple[str, str]]:
        """Every (owner, family) pair with history."""
        return sorted((key[len(NAMESPACE) :], family) for key, family in await self._rows.owners())

    async def heads(self, owner_id: str) -> tuple[dict[str, FamilyHead], int]:
        """An owner's heads by family and the version guarding them."""
        row = await self._rows.load(owner_key(owner_id))
        return ({}, 0) if row is None else (_HEADS.validate_json(row[0]), row[1])

    async def save_heads(
        self, owner_id: str, heads: dict[str, FamilyHead], *, expected: int, anchor: str
    ) -> bool:
        """Save heads if unchanged since ``expected`` and decision ``anchor`` exists."""
        body = _HEADS.dump_json(heads).decode()
        return await self._rows.save(
            owner_key(owner_id), body, expected, expected + 1, self._anchor(owner_id, anchor)
        )

    async def reset(self, owner_id: str) -> None:
        """Delete every decision, response and head of one owner."""
        await self._rows.erase(owner_key(owner_id))


class _MemoryRows:
    def __init__(self) -> None:
        self._events: dict[str, StoredEvent] = {}
        self._heads: dict[str, tuple[str, int]] = {}

    async def insert(self, event: StoredEvent, anchor: str | None) -> bool:
        if event.key in self._events or (anchor is not None and anchor not in self._events):
            return False
        self._events[event.key] = event
        return True

    async def select(
        self, owner: str, decision_id: str | None, family: str | None
    ) -> list[StoredEvent]:
        return [
            e
            for e in self._events.values()
            if e.owner == owner
            and decision_id in (None, e.decision_id)
            and family in (None, e.family)
        ]

    async def owners(self) -> list[tuple[str, str]]:
        return list({(e.owner, e.family) for e in self._events.values()})

    async def load(self, owner: str) -> tuple[str, int] | None:
        return self._heads.get(owner)

    async def save(self, owner: str, body: str, expected: int, version: int, anchor: str) -> bool:
        if anchor not in self._events or self._heads.get(owner, ("", 0))[1] != expected:
            return False
        self._heads[owner] = (body, version)
        return True

    async def erase(self, owner: str) -> None:
        self._events = {k: e for k, e in self._events.items() if e.owner != owner}
        self._heads.pop(owner, None)


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def event_values(event: StoredEvent) -> tuple[Any, ...]:
    """Column values in storage column order."""
    return tuple(asdict(event).values())


class _SqliteRows:
    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()
        self._ready = False

    async def _run(self, *statements: tuple[str, tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        async with self._lock:
            if not self._ready:
                for ddl in (_SQLITE_HEAD_SCHEMA, _SQLITE_FEEDBACK_SCHEMA):
                    await self._conn.execute(ddl)
                self._ready = True
            rows: list[tuple[Any, ...]] = []
            for sql, args in statements:
                async with self._conn.execute(sql, args) as cursor:
                    rows = [tuple(r) for r in await cursor.fetchall()]
            await self._conn.commit()
            return rows

    async def insert(self, event: StoredEvent, anchor: str | None) -> bool:
        values = event_values(event)
        rows = await self._run(
            (
                "INSERT INTO decision_feedback_events (event_id, user_id, session_id, family, option_id, kind, recorded_at, metadata_json, reward, propensity, features_json) "
                "SELECT ?,?,?,?,?,?,?,?,?,?,'[]' WHERE ? IS NULL OR EXISTS "
                "(SELECT 1 FROM decision_feedback_events WHERE event_id = ?) "
                "ON CONFLICT(event_id) DO NOTHING RETURNING event_id",
                (*values[:6], _stamp(event.at), *values[7:], anchor, anchor),
            )
        )
        return bool(rows)

    async def select(
        self, owner: str, decision_id: str | None, family: str | None
    ) -> list[StoredEvent]:
        rows = await self._run(
            (
                "SELECT event_id, user_id, session_id, family, option_id, kind, recorded_at, metadata_json, reward, propensity FROM decision_feedback_events WHERE user_id = ? "
                "AND (? IS NULL OR session_id = ?) AND (? IS NULL OR family = ?)",
                (owner, decision_id, decision_id, family, family),
            )
        )
        return [
            StoredEvent(
                r[0], r[1], r[2], r[3], r[4], r[5], datetime.fromisoformat(r[6]), r[7], r[8], r[9]
            )
            for r in rows
        ]

    async def owners(self) -> list[tuple[str, str]]:
        rows = await self._run(
            (
                "SELECT DISTINCT user_id, family FROM decision_feedback_events WHERE substr(user_id, 1, ?) = ?",
                (len(NAMESPACE), NAMESPACE),
            )
        )
        return [(r[0], r[1]) for r in rows]

    async def load(self, owner: str) -> tuple[str, int] | None:
        rows = await self._run(
            (
                "SELECT state_json, version FROM decision_preference_heads WHERE user_id = ?",
                (owner,),
            )
        )
        return (rows[0][0], rows[0][1]) if rows else None

    async def save(self, owner: str, body: str, expected: int, version: int, anchor: str) -> bool:
        if expected == 0:
            sql = (
                "INSERT INTO decision_preference_heads (user_id, state_json, version) "
                "SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM decision_feedback_events WHERE event_id = ?) ON CONFLICT(user_id) DO NOTHING RETURNING user_id"
            )
            args: tuple[Any, ...] = (owner, body, version, anchor)
        else:
            sql = (
                "UPDATE decision_preference_heads SET state_json = ?, version = ? WHERE user_id = ? AND version = ? "
                "AND EXISTS (SELECT 1 FROM decision_feedback_events WHERE event_id = ?) RETURNING user_id"
            )
            args = (body, version, owner, expected, anchor)
        return bool(await self._run((sql, args)))

    async def erase(self, owner: str) -> None:
        await self._run(
            ("DELETE FROM decision_feedback_events WHERE user_id = ?", (owner,)),
            ("DELETE FROM decision_preference_heads WHERE user_id = ?", (owner,)),
        )


def sqlite_learning_store(conn: aiosqlite.Connection) -> LearningStore:
    """A learning store on a SQLite connection."""
    return LearningStore(_SqliteRows(conn))
