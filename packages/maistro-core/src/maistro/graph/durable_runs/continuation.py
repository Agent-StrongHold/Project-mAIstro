"""What is left of a durable graph run once the spine is the store's.

`DurableRunRecord` is two things wearing one shape: the canonical Run,
NodeRuns and Attempts -- which belong in `RunStore` and nowhere else -- and the
Graph-specific continuation that has no home on the spine at all, because a
frontier, a blackboard and a routing history are not execution lifecycle
(ADR-062, ADR-082826-d9f5). This module is that second half, stored beside the
canonical rows rather than wrapped around them.

The index columns (`status`, `project_id`, `created_at`, `resume_at`,
`hitl_deadline_at`) are
denormalized from the canonical Run/continuation on every write. They exist so
recovery can find eligible graph runs with bounded indexed queries rather than
a scan of every Run on the spine; the Run remains the lifecycle authority, and
assembly always reads the status back from it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.traversal_commit import TraversalCheckpoint, TraversalCommit, graph_state_hash
from maistro.runs.model import RunStatus
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade

from .fair_scan import cursor_time
from .hitl import (
    earliest_hitl_deadline,
    earliest_hitl_deadline_from_state,
    has_active_hitl_pause,
)
from .types import DurableRunRecord

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_RECOVERY_VISIBLE_STATUSES = frozenset({RunStatus.WAITING, RunStatus.PAUSED, RunStatus.RUNNING})


class GraphStateEpoch(BaseModel):
    """One full durable GraphExecutionState, recorded at a per-Run event position.

    TraversalCommit/TraversalCheckpoint facts are content-addressed hashes, so
    on their own they can verify a state but not reconstruct one. The epoch is
    the persisted full content for its position (#1612): ``state_hash`` ties it
    to whichever traversal fact claimed the same content, and
    ``graph_snapshot_hash`` ties it to the Run's admitted Graph revision, so a
    timeline can never quietly describe a different Graph.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=1)
    state: GraphExecutionState
    state_hash: str
    graph_snapshot_hash: str
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # Linked traversal fact, when this state was a commit result or a captured
    # checkpoint. An intermediate persisted checkpoint may have neither.
    commit_sequence: int | None = Field(default=None, ge=1)
    checkpoint_sequence: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _validate_content(self) -> GraphStateEpoch:
        if not self.state_hash.strip() or not self.graph_snapshot_hash.strip():
            raise ValueError("GraphStateEpoch hashes must be non-empty")
        if graph_state_hash(self.state) != self.state_hash:
            raise ValueError("GraphStateEpoch state_hash must match its state content")
        return self


class GraphContinuation(BaseModel):
    """Graph traversal state for one canonical Run, and its lookup columns."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    graph_state: GraphExecutionState
    traversal_checkpoints: tuple[TraversalCheckpoint, ...] = Field(default_factory=tuple)
    traversal_commits: tuple[TraversalCommit, ...] = Field(default_factory=tuple)
    #: Full state content per distinct persisted state, sequence 1..N (#1612).
    #: Appended only at the canonical store's persistence boundary; positions
    #: are stable once recorded.
    state_timeline: tuple[GraphStateEpoch, ...] = Field(default_factory=tuple)
    resume_at: datetime | None = None
    # Lookup projection only; the pause entry in graph_state remains authoritative.
    hitl_deadline_at: datetime | None = None
    # Pause-kind projection (#1109): whether the durable frontier holds at
    # least one human pause, deadline or not. Pending discovery pages this
    # instead of the generic PAUSED prefix, so machine-only pauses cannot
    # occupy a page that human work behind them needs.
    has_hitl_pause: bool = False
    version: int = Field(default=0, ge=0)
    # Approved Run-level category only, never exception text or a NodeRun error.
    # None means a historical checkpoint did not record this evidence.
    terminal_cause: (
        Literal[
            "ExecutionCancelled",
            "NodeFailure",
            "ReplayRefused",
            "CycleBudgetExhausted",
            "UnknownNode",
            "AttemptDeadlineExceeded",
            "PhysicalExecutionError",
            "PlanPostStateMismatch",
            "HaltRequested",
            "StepBudgetExhausted",
        ]
        | None
    ) = None
    status: RunStatus = RunStatus.CREATED
    project_id: str = ""
    created_at: datetime | None = None

    @classmethod
    def of(cls, record: DurableRunRecord) -> GraphContinuation:
        cause: str | None = None
        if record.run.status is RunStatus.CANCELLED:
            cause = "ExecutionCancelled"
        elif record.run.status is RunStatus.FAILED:
            prefix = (record.run.error or "").partition(":")[0]
            cause = (
                prefix
                if prefix
                in {
                    "ReplayRefused",
                    "CycleBudgetExhausted",
                    "UnknownNode",
                    "AttemptDeadlineExceeded",
                    "PhysicalExecutionError",
                    "PlanPostStateMismatch",
                    "HaltRequested",
                    "StepBudgetExhausted",
                }
                else "NodeFailure"
            )
        return cls(
            run_id=record.run_id,
            terminal_cause=cause,  # type: ignore[arg-type]  # validated closed vocabulary
            graph_state=record.graph_state,
            traversal_checkpoints=record.traversal_checkpoints,
            traversal_commits=record.traversal_commits,
            resume_at=record.resume_at,
            hitl_deadline_at=earliest_hitl_deadline(record),
            has_hitl_pause=has_active_hitl_pause(
                record.graph_state.active_node_ids, record.graph_state.metadata
            ),
            version=record.version,
            status=record.run.status,
            project_id=record.run.project_id,
            created_at=record.run.created_at,
        )


@runtime_checkable
class GraphContinuationStore(Protocol):
    """Persist the Graph half of a durable run, keyed by canonical Run id."""

    async def create(self, continuation: GraphContinuation) -> GraphContinuation: ...

    async def get(self, run_id: str) -> GraphContinuation | None: ...

    async def update(self, continuation: GraphContinuation) -> GraphContinuation:
        """Persist a strictly newer optimistic-concurrency version."""
        ...

    async def delete(self, run_id: str) -> bool: ...

    async def list_run_ids_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        project_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        """Run ids in ``status``, oldest-created-first.

        ``after`` is a ``(created_at_iso, run_id)`` keyset cursor: strictly
        newer than what a caller has already inspected. Fair bounded scans
        (#1056, #1109) page through it rather than re-reading the same fixed
        prefix every tick.
        """
        ...

    async def list_due_run_ids(
        self,
        *,
        now: datetime,
        limit: int = 100,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        """Return persisted wait/claim continuations whose deadline is due.

        ``after`` is a ``(resume_at_iso, run_id)`` keyset cursor, the same
        deadline-then-run_id order the underlying index uses (#1098).
        """
        ...

    async def list_hitl_due_run_ids(self, *, now: datetime, limit: int = 100) -> list[str]:
        """Return paused continuations whose indexed HITL deadline is due."""
        ...

    async def list_hitl_paused_run_ids(
        self,
        *,
        limit: int = 100,
        project_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        """Paused continuations whose frontier holds a human pause (#1109).

        The pause-kind projection, oldest-created-first: pending human
        discovery pages this instead of the generic PAUSED listing, so the
        caller's ``limit`` bounds returned human work rather than an
        arbitrarily long prefix of machine-only pauses. ``after`` is the same
        ``(created_at_iso, run_id)`` keyset cursor ``list_run_ids_by_status``
        uses.
        """
        ...

    async def list_run_ids_for_project(self, project_id: str, *, limit: int = 25) -> list[str]: ...


def _clone(continuation: GraphContinuation) -> GraphContinuation:
    return GraphContinuation.model_validate_json(continuation.model_dump_json())


def _created_cursor(row: GraphContinuation) -> tuple[str, str]:
    """The ``(created_at_iso, run_id)`` keyset position of one row (#1056, #1109)."""
    created = cursor_time(row.created_at) if row.created_at is not None else ""
    return (created, row.run_id)


def _hitl_paused_rows(
    rows: Iterable[GraphContinuation], *, project_id: str | None
) -> list[GraphContinuation]:
    """Paused rows whose pause-kind projection claims a human pause (#1109).

    The shared eligibility filter behind ``list_hitl_paused_run_ids``: the
    projection plus PAUSED status decide eligibility before the caller's
    limit is applied, so machine-only rows cannot occupy a page that human
    work behind them needs.
    """
    return [
        row
        for row in rows
        if row.status is RunStatus.PAUSED
        and row.has_hitl_pause
        and (project_id is None or row.project_id == project_id)
    ]


def _due_cursor(row: GraphContinuation) -> tuple[str, str]:
    """The ``(resume_at_iso, run_id)`` keyset position of one due row (#1098)."""
    assert row.resume_at is not None  # narrowed by the due-status/deadline filter above
    return (cursor_time(row.resume_at), row.run_id)


class InMemoryGraphContinuationStore:
    """In-process continuation store, for tests and single-process homelab runs."""

    def __init__(self) -> None:
        self._rows: dict[str, GraphContinuation] = {}
        self._lock = asyncio.Lock()

    async def create(self, continuation: GraphContinuation) -> GraphContinuation:
        async with self._lock:
            if continuation.run_id in self._rows:
                raise ValueError(f"run_id collision: {continuation.run_id!r}")
            self._rows[continuation.run_id] = _clone(continuation)
            return _clone(continuation)

    async def get(self, run_id: str) -> GraphContinuation | None:
        stored = self._rows.get(run_id)
        return _clone(stored) if stored is not None else None

    async def update(self, continuation: GraphContinuation) -> GraphContinuation:
        async with self._lock:
            existing = self._rows.get(continuation.run_id)
            if existing is None:
                raise KeyError(f"no such run: {continuation.run_id!r}")
            if continuation.version <= existing.version:
                raise ValueError(
                    f"version regression: stored={existing.version} incoming={continuation.version}"
                )
            self._rows[continuation.run_id] = _clone(continuation)
            return _clone(continuation)

    async def delete(self, run_id: str) -> bool:
        async with self._lock:
            return self._rows.pop(run_id, None) is not None

    async def list_run_ids_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        project_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        rows = [
            row
            for row in self._rows.values()
            if row.status is status and (project_id is None or row.project_id == project_id)
        ]
        rows.sort(key=lambda row: (row.created_at or datetime.min, row.run_id))
        if after is not None:
            rows = [row for row in rows if _created_cursor(row) > after]
        return [row.run_id for row in rows[:limit]]

    async def list_due_run_ids(
        self,
        *,
        now: datetime,
        limit: int = 100,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        rows = [
            row
            for row in self._rows.values()
            if row.status in _RECOVERY_VISIBLE_STATUSES
            and row.resume_at is not None
            and row.resume_at <= now
        ]
        rows.sort(key=lambda row: (row.resume_at, row.run_id))
        if after is not None:
            rows = [row for row in rows if _due_cursor(row) > after]
        return [row.run_id for row in rows[:limit]]

    async def list_hitl_due_run_ids(self, *, now: datetime, limit: int = 100) -> list[str]:
        rows = [
            row
            for row in self._rows.values()
            if row.status is RunStatus.PAUSED
            and row.hitl_deadline_at is not None
            and row.hitl_deadline_at <= now
        ]
        rows.sort(key=lambda row: (row.hitl_deadline_at, row.run_id))
        return [row.run_id for row in rows[:limit]]

    async def list_hitl_paused_run_ids(
        self,
        *,
        limit: int = 100,
        project_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        rows = _hitl_paused_rows(self._rows.values(), project_id=project_id)
        rows.sort(key=lambda row: (row.created_at or datetime.min, row.run_id))
        if after is not None:
            rows = [row for row in rows if _created_cursor(row) > after]
        return [row.run_id for row in rows[:limit]]

    async def list_run_ids_for_project(self, project_id: str, *, limit: int = 25) -> list[str]:
        rows = [row for row in self._rows.values() if row.project_id == project_id]
        rows.sort(
            key=lambda row: (row.created_at or datetime.min, row.run_id),
            reverse=True,
        )
        return [row.run_id for row in rows[:limit]]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS graph_continuations (
    run_id            TEXT PRIMARY KEY,
    status            TEXT NOT NULL,
    project_id        TEXT NOT NULL,
    created_at        TEXT,
    resume_at         TEXT,
    hitl_deadline_at   TEXT,
    version           INTEGER NOT NULL DEFAULT 0,
    continuation_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_graph_continuations_status
    ON graph_continuations (status, project_id);

CREATE INDEX IF NOT EXISTS idx_graph_continuations_project
    ON graph_continuations (project_id, created_at);

CREATE INDEX IF NOT EXISTS idx_graph_continuations_resume_at
    ON graph_continuations (resume_at);
"""


class SqliteGraphContinuationStore:
    """The homelab twin, on the same connection as the canonical spine."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
            columns = await self._conn.execute_fetchall("PRAGMA table_info(graph_continuations)")
            if not any(row[1] == "hitl_deadline_at" for row in columns):
                await self._conn.execute(
                    "ALTER TABLE graph_continuations ADD COLUMN hitl_deadline_at TEXT"
                )
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_graph_continuations_hitl_deadline "
                "ON graph_continuations (status, hitl_deadline_at)"
            )
            if not any(row[1] == "has_hitl_pause" for row in columns):
                await self._conn.execute(
                    "ALTER TABLE graph_continuations ADD COLUMN has_hitl_pause INTEGER"
                )
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_graph_continuations_hitl_paused "
                "ON graph_continuations (status, has_hitl_pause, created_at, run_id)"
            )
            await self._backfill_hitl_deadlines()
            await self._backfill_hitl_pauses()

    async def _backfill_hitl_deadlines(self) -> None:
        """Restore the lookup projection for continuations written pre-033."""
        cursor = await self._conn.execute(
            """SELECT run_id, continuation_json FROM graph_continuations
                WHERE status = ? AND hitl_deadline_at IS NULL""",
            (RunStatus.PAUSED.value,),
        )
        rows = await cursor.fetchall()
        for run_id, payload in rows:
            continuation = GraphContinuation.model_validate_json(payload)
            deadline = earliest_hitl_deadline_from_state(
                continuation.graph_state.active_node_ids,
                continuation.graph_state.metadata,
                run_id=str(run_id),
            )
            if deadline is not None:
                await self._conn.execute(
                    "UPDATE graph_continuations SET hitl_deadline_at = ? WHERE run_id = ?",
                    (deadline.isoformat(), run_id),
                )

    async def _backfill_hitl_pauses(self) -> None:
        """Restore the pause-kind projection for rows written pre-#1109.

        The column is a lookup projection, so upgrading must populate it from
        the canonical pause entries already stored in each continuation;
        leaving old rows NULL would hide those pauses from pending discovery.
        NULL is read as "not projected", so the backfill also claims rows a
        previous write left unprojected rather than only 0/1 rows.
        """
        cursor = await self._conn.execute(
            """SELECT run_id, continuation_json FROM graph_continuations
                WHERE status = ? AND has_hitl_pause IS NULL""",
            (RunStatus.PAUSED.value,),
        )
        rows = await cursor.fetchall()
        for run_id, payload in rows:
            continuation = GraphContinuation.model_validate_json(payload)
            has_pause = has_active_hitl_pause(
                continuation.graph_state.active_node_ids,
                continuation.graph_state.metadata,
            )
            await self._conn.execute(
                "UPDATE graph_continuations SET has_hitl_pause = ? WHERE run_id = ?",
                (int(has_pause), run_id),
            )

    async def create(self, continuation: GraphContinuation) -> GraphContinuation:
        async with self._lock:
            if await self._read(continuation.run_id) is not None:
                raise ValueError(f"run_id collision: {continuation.run_id!r}")
            await self._write(continuation, insert=True)
            return _clone(continuation)

    async def get(self, run_id: str) -> GraphContinuation | None:
        return await self._read(run_id)

    async def update(self, continuation: GraphContinuation) -> GraphContinuation:
        async with self._lock:
            existing = await self._read(continuation.run_id)
            if existing is None:
                raise KeyError(f"no such run: {continuation.run_id!r}")
            if continuation.version <= existing.version:
                raise ValueError(
                    f"version regression: stored={existing.version} incoming={continuation.version}"
                )
            await self._write(continuation, insert=False)
            return _clone(continuation)

    async def delete(self, run_id: str) -> bool:
        async with self._lock:
            cursor = await self._conn.execute(
                "DELETE FROM graph_continuations WHERE run_id = ?",
                (run_id,),
            )
            await self._conn.commit()
            return cursor.rowcount > 0

    async def list_run_ids_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        project_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        sql = "SELECT run_id FROM graph_continuations WHERE status = ?"
        params: list[object] = [status.value]
        if project_id is not None:
            sql += " AND project_id = ?"
            params.append(project_id)
        if after is not None:
            sql += " AND (created_at, run_id) > (?, ?)"
            params.extend(after)
        sql += " ORDER BY created_at ASC, run_id ASC LIMIT ?"
        params.append(limit)
        cursor = await self._conn.execute(sql, params)
        return [str(row[0]) for row in await cursor.fetchall()]

    async def list_due_run_ids(
        self,
        *,
        now: datetime,
        limit: int = 100,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        sql = """SELECT run_id FROM graph_continuations
                WHERE status IN (?, ?, ?)
                  AND resume_at IS NOT NULL
                  AND resume_at <= ?"""
        params: list[object] = [
            RunStatus.WAITING.value,
            RunStatus.PAUSED.value,
            RunStatus.RUNNING.value,
            cursor_time(now),
        ]
        if after is not None:
            sql += " AND (resume_at, run_id) > (?, ?)"
            params.extend(after)
        sql += " ORDER BY resume_at ASC, run_id ASC LIMIT ?"
        params.append(limit)
        cursor = await self._conn.execute(sql, params)
        return [str(row[0]) for row in await cursor.fetchall()]

    async def list_hitl_due_run_ids(self, *, now: datetime, limit: int = 100) -> list[str]:
        cursor = await self._conn.execute(
            """SELECT run_id FROM graph_continuations
                WHERE status = ?
                  AND hitl_deadline_at IS NOT NULL
                  AND hitl_deadline_at <= ?
             ORDER BY hitl_deadline_at ASC, run_id ASC
                LIMIT ?""",
            (RunStatus.PAUSED.value, cursor_time(now), limit),
        )
        return [str(row[0]) for row in await cursor.fetchall()]

    async def list_hitl_paused_run_ids(
        self,
        *,
        limit: int = 100,
        project_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[str]:
        # Two literal statements, not `? IS NULL OR project_id = ?`: SQLite
        # cannot use `idx_graph_continuations_hitl_paused` through an OR, and
        # the project arm is the one pending discovery always passes.
        if project_id is None:
            sql = """SELECT run_id FROM graph_continuations
                    WHERE status = ? AND has_hitl_pause = 1"""
            params: list[object] = [RunStatus.PAUSED.value]
        else:
            sql = """SELECT run_id FROM graph_continuations
                    WHERE status = ? AND has_hitl_pause = 1 AND project_id = ?"""
            params = [RunStatus.PAUSED.value, project_id]
        if after is not None:
            sql += " AND (created_at, run_id) > (?, ?)"
            params.extend(after)
        sql += " ORDER BY created_at ASC, run_id ASC LIMIT ?"
        params.append(limit)
        cursor = await self._conn.execute(sql, params)
        return [str(row[0]) for row in await cursor.fetchall()]

    async def list_run_ids_for_project(self, project_id: str, *, limit: int = 25) -> list[str]:
        cursor = await self._conn.execute(
            "SELECT run_id FROM graph_continuations WHERE project_id = ? "
            "ORDER BY created_at DESC, run_id DESC LIMIT ?",
            (project_id, limit),
        )
        return [str(row[0]) for row in await cursor.fetchall()]

    async def _read(self, run_id: str) -> GraphContinuation | None:
        cursor = await self._conn.execute(
            "SELECT continuation_json FROM graph_continuations WHERE run_id = ?",
            (run_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return GraphContinuation.model_validate_json(row[0])

    async def _write(self, continuation: GraphContinuation, *, insert: bool) -> None:
        values = (
            continuation.status.value,
            continuation.project_id,
            cursor_time(continuation.created_at) if continuation.created_at else None,
            cursor_time(continuation.resume_at) if continuation.resume_at else None,
            cursor_time(continuation.hitl_deadline_at) if continuation.hitl_deadline_at else None,
            int(continuation.has_hitl_pause),
            continuation.version,
            continuation.model_dump_json(),
        )
        if insert:
            await self._conn.execute(
                """INSERT INTO graph_continuations
                       (status, project_id, created_at, resume_at, hitl_deadline_at,
                        has_hitl_pause, version, continuation_json, run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*values, continuation.run_id),
            )
        else:
            cursor = await self._conn.execute(
                """UPDATE graph_continuations
                      SET status = ?, project_id = ?, created_at = ?, resume_at = ?,
                          hitl_deadline_at = ?, has_hitl_pause = ?, version = ?,
                          continuation_json = ?
                    WHERE run_id = ? AND version < ?""",
                (*values, continuation.run_id, continuation.version),
            )
            if cursor.rowcount != 1:
                await self._conn.commit()
                raise ValueError(f"version regression: incoming={continuation.version}")
        await self._conn.commit()


__all__ = [
    "GraphContinuation",
    "GraphContinuationStore",
    "GraphStateEpoch",
    "InMemoryGraphContinuationStore",
    "SqliteGraphContinuationStore",
]


if TYPE_CHECKING:

    def _vulture_pydantic_contract_usage(epoch: GraphStateEpoch) -> None:
        _ = epoch._validate_content

    _: object
    _ = _vulture_pydantic_contract_usage
