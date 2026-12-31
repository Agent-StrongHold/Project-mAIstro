"""The durable idempotency tiers: SQLite for real, PostgreSQL at its seam.

The issue's durability box says claims must survive process restart and
replica handoff, and the stop condition forbids a process-local cache — so the
claim store's contract is proven against a real SQLite file reopened across a
simulated restart, and against the PostgreSQL store's actual statements via
the repo's fake-asyncpg pattern (`test_pg_strikes.py`). The shared claim flow
(`_ClaimFlow`) is already exercised behaviorally by `test_idempotency.py`;
what these tests own is each backend's SQL actually carrying that flow: the
primary key refusing the second claimant, the claimant-token fences keeping
complete/release/begin honest, the takeover guard meaning what `_assess`
decided, and wiring putting claims on the tier the Run spine actually chose —
provisioning the table on a spine-ready PostgreSQL, refusing to start when
that provision fails, and following the spine down (never outliving it) when
the pool is not spine-ready.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.sqlite_store import SqliteRunStore
from maistro.runs.wiring import spine_is_migrated
from maistro.tasks import queue as queue_module
from maistro.tasks.admission import TaskRunAdmitter
from maistro.tasks.idempotency import (
    DEFAULT_REPLAY_WINDOW,
    PENDING_LEASE,
    Ambiguous,
    Claimed,
    IdempotencyKeyMismatch,
    InMemoryTaskIdempotencyStore,
    Pending,
    PgTaskIdempotencyStore,
    Replayed,
    SqliteTaskIdempotencyStore,
    admission_scope_key,
    from_epoch_us,
    wire_task_idempotency,
)
from maistro.tasks.models import TaskCreate
from maistro.tasks.queue import TaskQueue
from maistro.testing.postgres import postgres_dsn
from maistro.types.errors import ConfigError

_NOW = datetime(2026, 9, 9, 12, 0, 0, tzinfo=UTC)
_LATER = _NOW + timedelta(minutes=1)
_STALL = _NOW + PENDING_LEASE + timedelta(seconds=1)
_EXPIRED = _NOW + DEFAULT_REPLAY_WINDOW + timedelta(seconds=1)


def _scope(key: str) -> str:
    return admission_scope_key(principal="u", workspace_id="w", action="tasks.submit", key=key)


# ── SQLite: the homelab tier, against a real file ─────────────────


async def _opened(tmp_path: Path) -> aiosqlite.Connection:
    return await aiosqlite.connect(tmp_path / "idempotency.db")


async def test_a_claim_survives_a_restart(tmp_path: Path) -> None:
    """The issue's durability box: the first process claims and admits, dies;
    the retry arrives at a fresh process over the same file and reconciles to
    the recorded outcome instead of minting again."""
    scope = _scope("k")
    first_conn = await _opened(tmp_path)
    first = SqliteTaskIdempotencyStore(first_conn)
    await first.ensure_schema()

    claimed = await first.claim(scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(claimed, Claimed)
    assert await first.complete(scope, token=claimed.token, task_id="t1", run_id="r1") is True
    await first_conn.close()

    second_conn = await _opened(tmp_path)
    second = SqliteTaskIdempotencyStore(second_conn)
    await second.ensure_schema()
    replay = await second.claim(scope, fingerprint="fp", request="{}", now=_LATER)
    assert isinstance(replay, Replayed)
    assert replay.record.task_id == "t1"
    assert replay.record.run_id == "r1"
    await second_conn.close()


async def test_two_connections_to_one_file_cannot_both_claim(tmp_path: Path) -> None:
    """Replica handoff on SQLite: the primary key is the claim, so the second
    process's INSERT is refused at the file and it falls into the replay
    path."""
    scope = _scope("k")
    conn_a = await _opened(tmp_path)
    store_a = SqliteTaskIdempotencyStore(conn_a)
    await store_a.ensure_schema()
    claimed = await store_a.claim(scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(claimed, Claimed)

    conn_b = await _opened(tmp_path)
    store_b = SqliteTaskIdempotencyStore(conn_b)
    await store_b.ensure_schema()
    # Inside the winner's pending lease: the loser waits rather than minting.
    soon = _NOW + timedelta(seconds=5)
    twin = await store_b.claim(scope, fingerprint="fp", request="{}", now=soon)
    assert isinstance(twin, Pending)
    # Past the lease, the same cross-connection claimant takes the stalled
    # claim over — durability includes the takeover, not just the replay.
    takeover = await store_b.claim(scope, fingerprint="fp", request="{}", now=_STALL)
    assert isinstance(takeover, Claimed)
    # And the first claimant's token is dead across the file boundary: its
    # late outcome cannot stamp the winner's row.
    assert await store_a.complete(scope, token=claimed.token, task_id="x", run_id="y") is False
    assert await store_b.complete(scope, token=takeover.token, task_id="t1", run_id="r1") is True
    await conn_a.close()
    await conn_b.close()


async def test_a_short_lease_takeover_keeps_the_generation_window(tmp_path: Path) -> None:
    """The durable tiers carry the fixed generation too (#1845): a lease
    takeover inside the unexpired window rewrites the owner fence and the
    lease, and nothing else — the row's original created_at, expiry,
    fingerprint and request survive at the file."""
    scope = _scope("k")
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()

    first = await store.claim(scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(first, Claimed)
    original = await store.get(scope)
    assert original is not None

    takeover = await store.claim(scope, fingerprint="fp", request="{}", now=_STALL)
    assert isinstance(takeover, Claimed)
    rotated = await store.get(scope)
    assert rotated is not None
    assert rotated.created_at_us == original.created_at_us
    assert rotated.expires_at_us == original.expires_at_us
    assert rotated.fingerprint == "fp"
    assert rotated.request == "{}"
    assert from_epoch_us(rotated.lease_expires_at_us) == _STALL + PENDING_LEASE
    await conn.close()


async def test_a_resolved_takeover_keeps_the_generation_window(tmp_path: Path) -> None:
    """Discovery's resolved takeover preserves the announced generation's
    window at the durable tier as well (#1845)."""
    scope = _scope("k")
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()

    first = await store.claim(scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(first, Claimed)
    original = await store.get(scope)
    assert original is not None
    assert await store.begin(scope, token=first.token, task_id="t1", now=_NOW) is True

    taken = await store.take_over_resolved(
        scope, task_id="t1", fingerprint="fp", request="{}", now=_STALL
    )
    assert isinstance(taken, Claimed)

    rotated = await store.get(scope)
    assert rotated is not None
    assert rotated.created_at_us == original.created_at_us
    assert rotated.expires_at_us == original.expires_at_us
    assert from_epoch_us(rotated.lease_expires_at_us) == _STALL + PENDING_LEASE
    await conn.close()


async def test_the_begin_announcement_and_the_ambiguous_window_are_durable(
    tmp_path: Path,
) -> None:
    """The discovery protocol, on real rows: a begun claim past its lease is
    ambiguous across processes, resolvable to a minted Run, or takeable when
    discovery finds none."""
    scope = _scope("k")
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()
    claimed = await store.claim(scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(claimed, Claimed)
    assert await store.begin(scope, token=claimed.token, task_id="t1", now=_NOW) is True

    # Cross-connection, past the lease: ambiguous, not takeover.
    ambiguous = await store.claim(scope, fingerprint="fp", request="{}", now=_STALL)
    assert isinstance(ambiguous, Ambiguous)
    assert ambiguous.record.task_id == "t1"

    # Discovery finds the minted Run: resolution records it; the claim replays.
    assert await store.resolve_run(scope, task_id="t1", run_id="r1") is True
    replay = await store.claim(scope, fingerprint="fp", request="{}", now=_STALL)
    assert isinstance(replay, Replayed)
    assert (replay.record.task_id, replay.record.run_id) == ("t1", "r1")

    # And the no-Run resolution frees a begun claim for the fenced takeover:
    # another corpse announced its receipt and died before minting anything.
    bare_scope = _scope("bare")
    bare = await store.claim(bare_scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(bare, Claimed)
    assert await store.begin(bare_scope, token=bare.token, task_id="t2", now=_NOW) is True
    resolved = await store.take_over_resolved(
        bare_scope, task_id="t2", fingerprint="fp", request="{}", now=_STALL
    )
    assert isinstance(resolved, Claimed)
    await conn.close()


async def test_the_fingerprint_contract_is_durable(tmp_path: Path) -> None:
    scope = _scope("k")
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()
    claimed = await store.claim(scope, fingerprint="fp-one", request="{}", now=_NOW)
    assert isinstance(claimed, Claimed)
    await store.complete(scope, token=claimed.token, task_id="t1", run_id="r1")

    with pytest.raises(IdempotencyKeyMismatch):
        await store.claim(scope, fingerprint="fp-two", request="{}", now=_LATER)
    await conn.close()


async def test_the_window_and_the_takeover_are_durable(tmp_path: Path) -> None:
    """Expiry and lease takeover decided by the stored integers, not by anything
    the restarting process remembers."""
    scope = _scope("k")
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()
    await store.claim(scope, fingerprint="fp", request="{}", now=_NOW)

    # Expired window: same key, same payload, fresh admission.
    assert isinstance(
        await store.claim(scope, fingerprint="fp", request="{}", now=_EXPIRED), Claimed
    )
    # Stalled pending claim: a live claimant again, but this time it never
    # completes; the next submitter takes the claim over once the lease lapses.
    stalled = await store.claim(
        scope, fingerprint="fp", request="{}", now=_EXPIRED + timedelta(minutes=1)
    )
    assert isinstance(stalled, Claimed)
    assert isinstance(
        await store.claim(
            scope,
            fingerprint="fp",
            request="{}",
            now=_EXPIRED + timedelta(minutes=1, seconds=PENDING_LEASE.total_seconds() + 1),
        ),
        Claimed,
    )
    await conn.close()


async def test_purge_and_release_run_against_real_rows(tmp_path: Path) -> None:
    old_scope, fresh_scope = _scope("old"), _scope("new")
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()
    await store.claim(old_scope, fingerprint="fp", request="{}", now=_NOW)
    fresh = await store.claim(
        fresh_scope, fingerprint="fp", request="{}", now=_NOW + timedelta(hours=24)
    )
    assert isinstance(fresh, Claimed)

    assert await store.purge_expired(now=_NOW + timedelta(hours=1)) == 0
    assert await store.purge_expired(now=_NOW + DEFAULT_REPLAY_WINDOW + timedelta(seconds=1)) == 1
    assert await store.get(old_scope) is None
    assert await store.get(fresh_scope) is not None

    assert await store.release(fresh_scope, token=fresh.token) is True
    assert await store.get(fresh_scope) is None
    await conn.close()


async def test_ensure_schema_is_idempotent(tmp_path: Path) -> None:
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()
    await store.ensure_schema()
    await conn.close()


async def test_the_takeover_guard_matches_what_the_reader_decided(tmp_path: Path) -> None:
    """A claim that is admitted inside its window must be a replay, never a
    takeover — the write-side guard and the read-side `_assess` agreeing is
    what keeps a retry from minting a second Run."""
    scope = _scope("k")
    conn = await _opened(tmp_path)
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()
    claimed = await store.claim(scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(claimed, Claimed)
    await store.complete(scope, token=claimed.token, task_id="t1", run_id="r1")

    # Inside the window: replayed, whatever the lease says.
    replay = await store.claim(
        scope, fingerprint="fp", request="{}", now=_NOW + PENDING_LEASE + timedelta(hours=1)
    )
    assert isinstance(replay, Replayed)
    await conn.close()


async def test_completion_write_fault_reconciles_the_committed_run_after_store_recreation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A completion-write fault cannot turn one admitted Run into two.

    The first process commits the Run after ``begin`` but loses the later
    claim-completion write. A fresh SQLite Run/claim pair then retries after
    the pending lease. Discovery must attach the already committed Run to the
    old claim rather than taking it over and minting another one (#1845).
    """

    class _QueueClock:
        current = _NOW

        @classmethod
        def now(cls, tz: object) -> datetime:
            assert tz is UTC
            return cls.current

    monkeypatch.setattr(queue_module, "datetime", _QueueClock)
    database = tmp_path / "admission.sqlite3"
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace")
    project = await projects.create(
        workspace_id="workspace", parent_project_id=root.project_id, name="Tasks"
    )

    first_connection = await aiosqlite.connect(database)
    first_runs = SqliteRunStore(first_connection, project_store=projects)
    first_claims = SqliteTaskIdempotencyStore(first_connection)
    await first_runs.ensure_schema()
    await first_claims.ensure_schema()

    async def completion_write_fails(*_args: object, **_kwargs: object) -> bool:
        raise OSError("injected completion write failure")

    monkeypatch.setattr(first_claims, "complete", completion_write_fails)
    request = TaskCreate(description="commit once", idempotency_key="completion-fault")
    first_queue = TaskQueue(
        admitter=TaskRunAdmitter(
            first_runs, workspace_id="workspace", project_id=project.project_id
        ),
        idempotency_store=first_claims,
    )
    first = await first_queue.submit(request, user_id="alice", workspace_id="workspace")
    assert first.run_id is not None
    assert await first_runs.get_run(first.run_id) is not None
    await first_connection.close()

    _QueueClock.current = _STALL
    second_connection = await aiosqlite.connect(database)
    second_runs = SqliteRunStore(second_connection, project_store=projects)
    second_claims = SqliteTaskIdempotencyStore(second_connection)
    await second_runs.ensure_schema()
    await second_claims.ensure_schema()
    try:
        second_queue = TaskQueue(
            admitter=TaskRunAdmitter(
                second_runs, workspace_id="workspace", project_id=project.project_id
            ),
            idempotency_store=second_claims,
        )
        retry = await second_queue.submit(request, user_id="alice", workspace_id="workspace")

        assert (retry.task_id, retry.run_id) == (first.task_id, first.run_id)
        queued = await second_runs.list_by_status(RunStatus.QUEUED, limit=10)
        assert [run.run_id for run in queued] == [first.run_id]
        scope = admission_scope_key(
            principal="alice",
            workspace_id="workspace",
            action="tasks.submit",
            key="completion-fault",
        )
        record = await second_claims.get(scope)
        assert record is not None and record.admitted
        assert (record.task_id, record.run_id) == (first.task_id, first.run_id)
    finally:
        await second_connection.close()


# ── PostgreSQL: the statements, at the pool boundary ──────────────


class FakeRecord:
    """Positional row standing in for asyncpg's Record (index access only —
    `_row_of` never names a column)."""

    def __init__(self, values: tuple[Any, ...]) -> None:
        self._values = values

    def __getitem__(self, index: int) -> Any:
        return self._values[index]


class Call:
    def __init__(self, method: str, sql: str, args: tuple[Any, ...]) -> None:
        self.method = method
        self.sql = sql
        self.args = args


class FakeConnection:
    def __init__(self, pool: FakePool) -> None:
        self._pool = pool

    async def execute(self, sql: str, *args: Any) -> str:
        if "CREATE" in sql:
            # DDL routes through the pool's provision behavior (it may refuse).
            return await self._pool._ddl(sql)
        self._pool.calls.append(Call("execute", sql, args))
        return self._pool.execute_results.pop(0)

    async def fetchrow(self, sql: str, *args: Any) -> FakeRecord | None:
        self._pool.calls.append(Call("fetchrow", sql, args))
        return self._pool.fetchrow_results.pop(0)


class FakePool:
    """`asyncpg.Pool` at the boundary this store actually uses: acquire,
    execute, fetchrow. Command tags are queued, not invented. ``fetchval``
    answers the spine-tables probe (`spine_is_migrated`): a pool hosts the
    spine unless a test says otherwise, and a *dead* pool raises out of the
    probe the way a real unreachable pool would."""

    def __init__(
        self, *, fail_ddl: bool = False, spine_ready: bool = True, dead: bool = False
    ) -> None:
        self.calls: list[Call] = []
        self.execute_results: list[str] = []
        self.fetchrow_results: list[FakeRecord | None] = []
        self.fail_ddl = fail_ddl
        self.spine_ready = spine_ready
        self.dead = dead

    def acquire(self) -> _Acquire:
        return _Acquire(FakeConnection(self))

    async def fetchval(self, sql: str, *args: Any) -> Any:
        if self.dead:
            raise RuntimeError("connection refused")
        self.calls.append(Call("fetchval", sql, args))
        return self.spine_ready

    async def _ddl(self, sql: str) -> str:
        self.calls.append(Call("execute", sql, ()))
        if self.fail_ddl:
            raise RuntimeError("permission denied for table task_idempotency")
        return "CREATE TABLE" if "CREATE TABLE" in sql else "CREATE INDEX"


class _Acquire:
    def __init__(self, conn: FakeConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> FakeConnection:
        return self._conn

    async def __aexit__(self, *exc: Any) -> None:
        return None


def _row(
    fingerprint: str = "fp",
    task_id: str | None = "t1",
    run_id: str | None = "r1",
    completed: int = 1,
) -> FakeRecord:
    """One positional row in SELECT order: scope_key first, then the record's
    fields as `_row_of` reads them."""
    return FakeRecord(
        (
            "scope",
            "claim-token-1",
            fingerprint,
            "{}",
            task_id,
            run_id,
            completed,
            int((_NOW - timedelta(minutes=1)).timestamp() * 1_000_000),
            int((_NOW + DEFAULT_REPLAY_WINDOW).timestamp() * 1_000_000),
            int((_NOW + PENDING_LEASE).timestamp() * 1_000_000),
        )
    )


def _admitted_row(fingerprint: str = "fp", task_id: str = "t1", run_id: str = "r1") -> FakeRecord:
    return _row(fingerprint=fingerprint, task_id=task_id, run_id=run_id, completed=1)


def _pending_row(fingerprint: str = "fp") -> FakeRecord:
    return _row(fingerprint=fingerprint, task_id=None, run_id=None, completed=0)


async def test_ensure_schema_provisions_the_table() -> None:
    """A configured pool gets durable claims even before migration 038 runs:
    wiring provisions the table itself, loudly better than the restart-unsafe
    in-memory fallback the previous wiring reached for."""
    pool = FakePool()
    store = PgTaskIdempotencyStore(pool)
    await store.ensure_schema()

    ddl = [c for c in pool.calls if "CREATE" in c.sql]
    assert any("CREATE TABLE IF NOT EXISTS task_idempotency" in c.sql for c in ddl)
    assert any("ix_task_idempotency_expires" in c.sql for c in ddl)
    # The provisioned shape mirrors migration 038, column for column.
    table = next(c.sql for c in ddl if "CREATE TABLE" in c.sql)
    for column in (
        "scope_key TEXT PRIMARY KEY",
        "claim_token TEXT NOT NULL",
        "fingerprint TEXT NOT NULL",
        "request TEXT NOT NULL",
        "task_id TEXT",
        "run_id TEXT",
        "completed_at BIGINT NOT NULL DEFAULT 0",
        "created_at BIGINT NOT NULL",
        "expires_at BIGINT NOT NULL",
        "lease_expires_at BIGINT NOT NULL",
    ):
        assert column in table


async def test_a_fresh_claim_inserts_with_the_conflict_clause() -> None:
    pool = FakePool()
    pool.execute_results.append("INSERT 0 1")
    store = PgTaskIdempotencyStore(pool)

    outcome = await store.claim(_scope("k"), fingerprint="fp", request="{}", now=_NOW)

    assert isinstance(outcome, Claimed)
    (insert,) = [c for c in pool.calls if c.method == "execute"]
    assert "ON CONFLICT (scope_key) DO NOTHING" in insert.sql
    assert insert.args[1] == outcome.token  # the claimant fence is stored
    assert insert.args[2].startswith("u") is False  # scope digest, not a raw key
    assert insert.args[4:] == (
        int(_NOW.timestamp() * 1_000_000),
        int((_NOW + DEFAULT_REPLAY_WINDOW).timestamp() * 1_000_000),
        int((_NOW + PENDING_LEASE).timestamp() * 1_000_000),
    )


async def test_a_conflicted_claim_replays_the_admitted_row() -> None:
    pool = FakePool()
    pool.execute_results.append("INSERT 0 0")
    pool.fetchrow_results.append(_admitted_row())
    store = PgTaskIdempotencyStore(pool)

    outcome = await store.claim(_scope("k"), fingerprint="fp", request="{}", now=_LATER)

    assert isinstance(outcome, Replayed)
    assert outcome.record.task_id == "t1"
    assert outcome.record.claim_token == "claim-token-1"


async def test_a_conflicted_claim_waits_on_a_pending_row() -> None:
    pool = FakePool()
    pool.execute_results.append("INSERT 0 0")
    pool.fetchrow_results.append(_pending_row())
    store = PgTaskIdempotencyStore(pool)

    # Inside the pending claim's lease, so the answer is wait, not takeover.
    soon = _NOW + timedelta(seconds=5)
    outcome = await store.claim(_scope("k"), fingerprint="fp", request="{}", now=soon)

    assert isinstance(outcome, Pending)


async def test_a_begun_lapsed_row_reads_as_ambiguous_at_this_tier_too() -> None:
    pool = FakePool()
    pool.execute_results.append("INSERT 0 0")
    pool.fetchrow_results.append(_row(task_id="t1", run_id=None, completed=0))
    store = PgTaskIdempotencyStore(pool)

    outcome = await store.claim(_scope("k"), fingerprint="fp", request="{}", now=_STALL)

    assert isinstance(outcome, Ambiguous)
    assert outcome.record.task_id == "t1"


async def test_a_mismatched_fingerprint_raises_at_this_tier_too() -> None:
    pool = FakePool()
    pool.execute_results.append("INSERT 0 0")
    pool.fetchrow_results.append(_admitted_row(fingerprint="other"))
    store = PgTaskIdempotencyStore(pool)

    with pytest.raises(IdempotencyKeyMismatch):
        await store.claim(_scope("k"), fingerprint="fp", request="{}", now=_LATER)


async def test_an_expired_row_is_taken_over_through_the_guard() -> None:
    pool = FakePool()
    pool.execute_results.extend(["INSERT 0 0", "UPDATE 1"])
    pool.fetchrow_results.append(_admitted_row())
    store = PgTaskIdempotencyStore(pool)

    outcome = await store.claim(_scope("k"), fingerprint="fp", request="{}", now=_EXPIRED)

    assert isinstance(outcome, Claimed)
    _, update = [c for c in pool.calls if c.method == "execute"]
    assert "expires_at <= $8" in update.sql
    assert "completed_at = 0 AND lease_expires_at <= $8" in update.sql
    assert "claim_token = $9" in update.sql
    assert "fingerprint = $10" in update.sql
    assert update.args[7] == int(_EXPIRED.timestamp() * 1_000_000)
    assert update.args[-2] == "claim-token-1"
    assert update.args[-1] == "fp"


async def test_the_takeover_statement_rotates_the_owner_inside_the_window() -> None:
    """The takeover's SET keeps the row's own generation while the window
    stands and takes the arriving stamps only past it (#1845): the CASE is
    the statement form of “a lease takeover rotates the owner only”."""
    pool = FakePool()
    pool.execute_results.extend(["INSERT 0 0", "UPDATE 1"])
    pool.fetchrow_results.append(_pending_row())
    store = PgTaskIdempotencyStore(pool)

    outcome = await store.claim(_scope("k"), fingerprint="fp", request="{}", now=_STALL)

    assert isinstance(outcome, Claimed)
    (_, update) = [c for c in pool.calls if c.method == "execute"]
    assert "created_at = CASE WHEN expires_at <= $8 THEN $5 ELSE created_at END" in update.sql
    assert "expires_at = CASE WHEN expires_at <= $8 THEN $6 ELSE expires_at END" in update.sql
    assert "fingerprint = CASE WHEN expires_at <= $8 THEN $3 ELSE fingerprint END" in update.sql
    # The guard itself is unchanged: expired window, or a lapsed lease with
    # no outcome recorded.
    assert "expires_at <= $8 OR (completed_at = 0 AND lease_expires_at <= $8)" in update.sql


async def test_the_claimant_writes_carry_the_token_fence() -> None:
    """begin/complete/release are the claimant-owned writes: each statement
    must guard on the token and the not-yet-completed row, so a superseded
    claimant's write lands nowhere."""
    pool = FakePool()
    pool.execute_results.extend(["UPDATE 1", "UPDATE 1", "DELETE 1"])
    store = PgTaskIdempotencyStore(pool)

    assert await store.begin(_scope("k"), token="tk", task_id="t1", now=_NOW) is True
    assert await store.complete(_scope("k"), token="tk", task_id="t1", run_id="r1") is True
    assert await store.release(_scope("k"), token="tk") is True

    begin_sql, complete_sql, release_sql = (c.sql for c in pool.calls if c.method == "execute")
    assert "claim_token = $4" in begin_sql
    assert "task_id IS NULL AND completed_at = 0" in begin_sql
    assert "claim_token = $5" in complete_sql
    assert "completed_at = 0" in complete_sql
    assert "claim_token = $2" in release_sql
    assert "completed_at = 0" in release_sql


async def test_resolve_run_and_take_over_resolved_carry_their_guards() -> None:
    """resolve_run writes a discovered fact onto the announced receipt;
    take_over_resolved only lands on the exact begun claim it resolved."""
    pool = FakePool()
    pool.execute_results.extend(["UPDATE 1", "UPDATE 1"])
    pool.fetchrow_results.append(_row(task_id=None, run_id=None, completed=0))
    store = PgTaskIdempotencyStore(pool)

    assert await store.resolve_run(_scope("k"), task_id="t1", run_id="r1") is True
    taken = await store.take_over_resolved(
        _scope("k"), task_id="t1", fingerprint="fp", request="{}", now=_STALL
    )

    assert isinstance(taken, Claimed)
    resolve_sql, take_sql = (c.sql for c in pool.calls if c.method == "execute")
    assert "task_id = $4 AND completed_at = 0" in resolve_sql
    assert "task_id = $8" in take_sql
    assert "completed_at = 0 AND lease_expires_at <= $9" in take_sql
    # The resolved takeover keeps the announced generation's window too
    # (#1845): fresh stamps only past the replay window.
    assert "created_at = CASE WHEN expires_at <= $9 THEN $5 ELSE created_at END" in take_sql
    assert "expires_at = CASE WHEN expires_at <= $9 THEN $6 ELSE expires_at END" in take_sql


async def test_purge_bounds_its_delete() -> None:
    pool = FakePool()
    pool.execute_results.append("DELETE 3")
    # The post-purge health probe (#325) asks for the table first; the fake
    # answers "absent" so the probe ends without further queries.
    pool.fetchrow_results.append(None)
    store = PgTaskIdempotencyStore(pool)

    assert await store.purge_expired(now=_EXPIRED, limit=7) == 3
    (purge,) = [c for c in pool.calls if c.method == "execute"]
    assert "WHERE expires_at <= $1" in purge.sql
    assert purge.args == (int(_EXPIRED.timestamp() * 1_000_000), 7)


async def test_the_store_reads_rows_back_positionally() -> None:
    pool = FakePool()
    pool.fetchrow_results.append(_admitted_row(task_id="t9", run_id="r9"))
    store = PgTaskIdempotencyStore(pool)

    record = await store.get(_scope("k"))

    assert record is not None
    assert record.task_id == "t9"
    assert record.run_id == "r9"
    assert record.admitted is True


# ── the wiring ────────────────────────────────────────────────────


async def test_no_backend_wires_the_honest_tier() -> None:
    store = await wire_task_idempotency(None)
    assert isinstance(store, InMemoryTaskIdempotencyStore)


async def test_a_connection_wires_the_sqlite_tier(tmp_path: Path) -> None:
    conn = await aiosqlite.connect(tmp_path / "idempotency.db")
    try:
        store = await wire_task_idempotency(conn)
        assert isinstance(store, SqliteTaskIdempotencyStore)
    finally:
        await conn.close()


async def test_a_configured_pg_pool_gets_durable_claims_not_a_cache(monkeypatch) -> None:
    """The restart-unsafe fallback regression: a spine-ready pool without the
    migrated table is PROVISIONED at wiring, never silently dropped to
    in-memory state — the issue's stop condition in its exact shape."""
    pool = FakePool()
    store = await wire_task_idempotency(None, pg_pool=pool)
    assert isinstance(store, PgTaskIdempotencyStore)
    ddl = [c for c in pool.calls if "CREATE TABLE IF NOT EXISTS task_idempotency" in c.sql]
    assert ddl, "wiring must provision the claim table on the configured pool"
    # The claims tier asked the spine's exact question before landing here.
    assert any(
        "to_regclass" in c.sql and any("canonical_runs" in str(a) for a in c.args)
        for c in pool.calls
    )


async def test_an_unprovisionable_spine_ready_pool_fails_the_wiring() -> None:
    """A pool that hosts the spine but cannot hold the claims table is a
    misconfiguration, not a tier to degrade onto: process-local claims beside
    a durable spine mint a second Run for the first retried submission after
    a restart, so the wiring refuses instead — no silent process-local
    fallback on a configured PostgreSQL (the stop condition's edge)."""
    pool = FakePool(fail_ddl=True)  # hosts the spine; refuses the claims DDL
    with pytest.raises(ConfigError) as excinfo:
        await wire_task_idempotency(None, pg_pool=pool)
    assert "alembic upgrade head" in str(excinfo.value)


async def test_claims_follow_the_spine_tier_when_the_pool_is_not_spine_ready(
    monkeypatch, caplog
) -> None:
    """An unmigrated pool is refused by the spine itself, and the claims tier
    follows it down instead of outliving it: durable claims beside Runs that
    die on restart would make a restart-retry replay a receipt whose Run no
    longer exists — a false reconciliation, work silently lost."""
    import logging

    pool = FakePool(spine_ready=False)
    with caplog.at_level(logging.WARNING, logger="maistro.tasks.idempotency"):
        store = await wire_task_idempotency(None, pg_pool=pool)
    assert isinstance(store, InMemoryTaskIdempotencyStore)
    assert "task_idempotency_follows_spine_tier" in caplog.text
    # No claim table was created on the pool the spine refused.
    assert not [c for c in pool.calls if c.method == "execute"]


async def test_claims_follow_a_sqlite_spine_when_the_pool_is_unmigrated(
    tmp_path: Path,
) -> None:
    """The homelab-with-a-caller-pool shape: the pool lacks the spine's
    tables, the spine lands on the SQLite file, and the claims land beside it
    — same database tier as the Runs they name."""
    pool = FakePool(spine_ready=False)
    conn = await aiosqlite.connect(tmp_path / "idempotency.db")
    try:
        store = await wire_task_idempotency(conn, pg_pool=pool)
        assert isinstance(store, SqliteTaskIdempotencyStore)
        assert not [c for c in pool.calls if c.method == "execute"]
    finally:
        await conn.close()


async def test_a_dead_pool_fails_the_wiring_rather_than_degrading() -> None:
    """An unreachable configured pool cannot be asked anything, so the wiring
    fails honestly instead of guessing a tier: the spine's wiring would have
    raised at the same probe moments earlier."""
    pool = FakePool(dead=True)
    with pytest.raises(RuntimeError, match="connection refused"):
        await wire_task_idempotency(None, pg_pool=pool)


# ── PostgreSQL for real: the durability box against a live server ──


@pytest.mark.skipif(not postgres_dsn(), reason="set MAISTRO_TEST_PG_DSN")
async def test_the_postgres_tier_reconciles_on_a_real_server(pg_pool) -> None:
    """The fake-pool tests pin the statements; this proves the durability box
    on a real PostgreSQL: the claim, its announcement, the ambiguous window
    and the claimant fence all survive across pools — what a restart or a
    replica handoff actually does. Rows are deleted, never the table: this
    database is shared with the alembic chain, and dropping a migrated table
    under alembic's feet leaves the version stamp pointing at a schema that
    is no longer there."""
    assert pg_pool is not None
    first = PgTaskIdempotencyStore(pg_pool)
    await first.ensure_schema()
    async with pg_pool.acquire() as conn:
        await conn.execute("DELETE FROM task_idempotency")

    claimed = await first.claim(_scope("k"), fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(claimed, Claimed)
    assert await first.begin(_scope("k"), token=claimed.token, task_id="t1", now=_NOW) is True
    # The process dies here: no complete, no release. A fresh pool — a fresh
    # replica — answers the retry.
    second = PgTaskIdempotencyStore(pg_pool)

    ambiguous = await second.claim(_scope("k"), fingerprint="fp", request="{}", now=_STALL)
    assert isinstance(ambiguous, Ambiguous)
    assert ambiguous.record.task_id == "t1"

    # Discovery found the minted Run; the resolution lands on the real row and
    # the replay carries it.
    assert await second.resolve_run(_scope("k"), task_id="t1", run_id="r1") is True
    replay = await second.claim(_scope("k"), fingerprint="fp", request="{}", now=_STALL)
    assert isinstance(replay, Replayed)
    assert (replay.record.task_id, replay.record.run_id) == ("t1", "r1")

    # The corpse's fenced write lands nowhere, even from the first pool.
    assert await first.complete(_scope("k"), token=claimed.token, task_id="x", run_id="y") is False

    # The wiring decision agrees with the spine's probe on a real server —
    # whichever way this database's migration state answers, the claims tier
    # and the spine tier cannot disagree here.
    if await spine_is_migrated(pg_pool):
        wired = await wire_task_idempotency(None, pg_pool=pg_pool)
        assert isinstance(wired, PgTaskIdempotencyStore)
    else:
        wired = await wire_task_idempotency(None, pg_pool=pg_pool)
        assert isinstance(wired, InMemoryTaskIdempotencyStore), (
            "claims must not outlive a spine the pool does not host"
        )

    # And the no-Run resolution: a fresh begun claim is takeable, once, by
    # exactly the discovery that resolved it.
    bare_scope = _scope("bare")
    bare = await second.claim(bare_scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(bare, Claimed)
    assert await second.begin(bare_scope, token=bare.token, task_id="t2", now=_NOW) is True
    taken = await second.take_over_resolved(
        bare_scope, task_id="t2", fingerprint="fp", request="{}", now=_STALL
    )
    assert isinstance(taken, Claimed)
    assert await second.complete(bare_scope, token=taken.token, task_id="t2", run_id="r2") is True

    async with pg_pool.acquire() as conn:
        await conn.execute("DELETE FROM task_idempotency")


@pytest.mark.skipif(not postgres_dsn(), reason="set MAISTRO_TEST_PG_DSN")
async def test_postgres_resolved_takeover_returns_its_own_token_after_successor(pg_pool) -> None:
    """A successor between the UPDATE and return must not lend its owner fence."""
    store = PgTaskIdempotencyStore(pg_pool)
    await store.ensure_schema()
    scope = _scope("resolved-token-race")
    async with pg_pool.acquire() as conn:
        await conn.execute("DELETE FROM task_idempotency WHERE scope_key = $1", scope)
    original = await store.claim(scope, fingerprint="fp", request="{}", now=_NOW)
    assert isinstance(original, Claimed)
    assert await store.begin(scope, token=original.token, task_id="old", now=_NOW)
    successor_token = "successor-token"

    class InterleavingConnection:
        def __init__(self, conn):
            self.conn = conn

        async def fetchrow(self, query, *args):
            return await self.conn.fetchrow(query, *args)

        async def execute(self, query, *args):
            result = await self.conn.execute(query, *args)
            if "SET claim_token = $2" in query:
                async with pg_pool.acquire() as other:
                    await other.execute(
                        "UPDATE task_idempotency SET claim_token = $2 WHERE scope_key = $1",
                        scope,
                        successor_token,
                    )
            return result

    class InterleavingAcquire:
        async def __aenter__(self):
            self.context = pg_pool.acquire()
            return InterleavingConnection(await self.context.__aenter__())

        async def __aexit__(self, *args):
            return await self.context.__aexit__(*args)

    class InterleavingPool:
        def acquire(self):
            return InterleavingAcquire()

    racing = PgTaskIdempotencyStore(InterleavingPool())
    taken = await racing.take_over_resolved(
        scope, task_id="old", fingerprint="fp", request="{}", now=_STALL
    )
    assert isinstance(taken, Claimed)
    assert taken.token != successor_token
    assert not await store.complete(scope, token=taken.token, task_id="wrong", run_id="wrong")
    assert await store.complete(scope, token=successor_token, task_id="right", run_id="right")
    async with pg_pool.acquire() as conn:
        await conn.execute("DELETE FROM task_idempotency WHERE scope_key = $1", scope)
