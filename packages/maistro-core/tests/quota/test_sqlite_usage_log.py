"""Coverage for maistro.quota.sqlite_usage_log.SqliteUsageLog against a real
in-memory sqlite3 DB (via aiosqlite) — no mocking needed."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator
from typing import Any

import aiosqlite
import pytest

from maistro.quota import sqlite_usage_log as sqlite_usage_mod
from maistro.quota.rate_profile import LimitUnit
from maistro.quota.sqlite_usage_log import (
    _TOMBSTONE_WINDOW_S,
    DEFAULT_PURGE_BATCH,
    SqliteUsageLog,
)
from maistro.quota.usage_log import InMemoryUsageLog


class _BlockingExecutemany:
    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self._calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def executemany(self, *args: Any, **kwargs: Any) -> Any:
        result = await self._conn.executemany(*args, **kwargs)
        self._calls += 1
        if self._calls == 1:
            self.started.set()
            await self.release.wait()
        return result


class _CommitAfterWriteFailure:
    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._failed = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def commit(self) -> None:
        await self._conn.commit()
        if not self._failed:
            self._failed = True
            raise RuntimeError("commit result lost")


@pytest.fixture
async def persist() -> AsyncIterator[SqliteUsageLog]:
    conn = await aiosqlite.connect(":memory:")
    p = SqliteUsageLog(conn)
    await p.ensure_schema()
    yield p
    await conn.close()


@pytest.mark.asyncio
async def test_snapshot_then_restore_preserves_events(persist: SqliteUsageLog) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=100, output_tokens=20, now=1000.0)
    log.record("groq:kimi-k2", input_tokens=50, output_tokens=10, now=1010.0)
    log.record("cerebras:qwen3", input_tokens=200, images=1, now=1005.0)

    await persist.snapshot(log)
    restored = await persist.restore()

    assert restored.count_since("groq:kimi-k2", 3600, now=1010.0) == 2.0
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1010.0) == 150.0
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.OUTPUT_TOKENS, now=1010.0) == 30.0
    assert restored.tokens_since("cerebras:qwen3", 3600, LimitUnit.IMAGES, now=1005.0) == 1.0


@pytest.mark.asyncio
async def test_ensure_schema_backfills_identity_for_legacy_rows() -> None:
    conn = await aiosqlite.connect(":memory:")
    await conn.execute(
        """CREATE TABLE usage_events (
            scope_key TEXT NOT NULL,
            timestamp REAL NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            images INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0.0
        )"""
    )
    await conn.execute(
        "INSERT INTO usage_events (scope_key, timestamp, input_tokens) VALUES (?, ?, ?)",
        ("groq:kimi-k2", 1000.0, 4),
    )
    await conn.commit()

    persist = SqliteUsageLog(conn)
    await persist.ensure_schema()
    restored = await persist.restore()

    assert restored.count_since("groq:kimi-k2", 3600, now=1000.0) == 1.0
    cursor = await conn.execute("SELECT event_id FROM usage_events")
    row = await cursor.fetchone()
    assert row[0] == "legacy:1"
    await conn.close()


@pytest.mark.asyncio
async def test_restore_gives_identical_cycles_remaining_before_and_after(
    persist: SqliteUsageLog,
) -> None:
    """Restart-simulation: snapshot a log with events, restore into a fresh
    log, and confirm cycles_remaining() gives the same answer before and
    after -- not just that the SQL round-trips."""
    from maistro.quota.rate_profile import (
        LimitWindow,
        ModelRateProfile,
        RateConstraint,
        cycles_remaining,
    )

    profile = ModelRateProfile(
        provider="groq",
        model="kimi-k2",
        constraints=(
            RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.DAY, limit=14_400),
        ),
    )

    log = InMemoryUsageLog()
    for i in range(5):
        log.record("groq:kimi-k2", input_tokens=10, output_tokens=5, now=1000.0 + i)

    before = cycles_remaining(
        profile, log, requests_per_cycle=1.0, tokens_per_cycle=0.0, scope_values={}
    )

    await persist.snapshot(log)
    restored = await persist.restore()

    after = cycles_remaining(
        profile, restored, requests_per_cycle=1.0, tokens_per_cycle=0.0, scope_values={}
    )

    assert before == after


@pytest.mark.asyncio
async def test_same_timestamp_events_have_distinct_durable_identities(
    persist: SqliteUsageLog,
) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=10, now=1000.0)
    log.record("groq:kimi-k2", input_tokens=20, now=1000.0)

    await persist.snapshot(log)
    restored = await persist.restore()

    assert restored.count_since("groq:kimi-k2", 3600, now=1000.0) == 2.0
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1000.0) == 30.0
    cursor = await persist._conn.execute("SELECT COUNT(DISTINCT event_id) FROM usage_events")
    row = await cursor.fetchone()
    assert row[0] == 2


@pytest.mark.asyncio
async def test_overlapping_snapshots_restore_exactly_once(persist: SqliteUsageLog) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", now=1000.0)
    blocking_conn = _BlockingExecutemany(persist._conn)
    persist._conn = blocking_conn  # type: ignore[assignment]

    first = asyncio.create_task(persist.snapshot(log))
    await asyncio.wait_for(blocking_conn.started.wait(), timeout=1.0)
    second = asyncio.create_task(persist.snapshot(log))
    await asyncio.sleep(0)
    blocking_conn.release.set()
    await asyncio.gather(first, second)

    restored = await persist.restore()
    assert restored.count_since("groq:kimi-k2", 3600, now=1000.0) == 1.0
    cursor = await persist._conn.execute("SELECT COUNT(*) FROM usage_events")
    row = await cursor.fetchone()
    assert row[0] == 1


@pytest.mark.asyncio
async def test_commit_success_then_failure_is_safe_to_retry(persist: SqliteUsageLog) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=7, now=1000.0)
    persist._conn = _CommitAfterWriteFailure(persist._conn)  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="commit result lost"):
        await persist.snapshot(log)

    # A fresh persistence object models the next process after the ambiguous
    # commit result; the durable event identity must make its retry harmless.
    persist_after_restart = SqliteUsageLog(persist._conn)
    await persist_after_restart.ensure_schema()
    await persist_after_restart.snapshot(log)

    restored = await persist_after_restart.restore()
    assert restored.count_since("groq:kimi-k2", 3600, now=1000.0) == 1.0
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1000.0) == 7.0


@pytest.mark.asyncio
async def test_snapshot_is_idempotent_across_calls(
    persist: SqliteUsageLog,
) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=10, now=1000.0)
    await persist.snapshot(log)

    log.record("groq:kimi-k2", input_tokens=20, now=1001.0)
    await persist.snapshot(log)

    restored = await persist.restore()
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1001.0) == 30.0


@pytest.mark.asyncio
async def test_restored_events_keep_identity_for_later_snapshot(
    persist: SqliteUsageLog,
) -> None:
    """Simulates a process restart and verifies restored event identities stay
    stable when the restored log is flushed again."""
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=10, now=1000.0)
    log.record("groq:kimi-k2", input_tokens=20, now=1001.0)
    await persist.snapshot(log)

    # A fresh instance sharing the same underlying connection -- exactly
    # what a restarted process would construct.
    persist_after_restart = SqliteUsageLog(persist._conn)
    restored = await persist_after_restart.restore()
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1001.0) == 30.0

    # No new events recorded -- this must be idempotent, not a duplicate insert.
    await persist_after_restart.snapshot(restored)
    restored_again = await persist_after_restart.restore()
    assert (
        restored_again.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1001.0)
        == 30.0
    )
    assert restored_again.count_since("groq:kimi-k2", 3600, now=1001.0) == 2.0


@pytest.mark.asyncio
async def test_snapshot_survives_pruning_of_the_live_log(persist: SqliteUsageLog) -> None:
    """Events already persisted remain durable even after the live log prunes
    them from its in-memory window."""
    log = InMemoryUsageLog(max_retention_s=10.0)
    log.record("groq:kimi-k2", input_tokens=1, now=1000.0)
    await persist.snapshot(log)

    # This record's own prune call evicts the first event from the LIVE log
    # (it's now older than max_retention_s), but it must already be safely
    # persisted from the prior snapshot call.
    log.record("groq:kimi-k2", input_tokens=2, now=1012.0)
    await persist.snapshot(log)

    restored = await persist.restore()
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1012.0) == 3.0


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_same_timestamp_events_are_both_persisted(persist: SqliteUsageLog) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=10, now=1000.0)
    log.record("groq:kimi-k2", input_tokens=20, now=1000.0)

    await persist.snapshot(log)
    restored = await persist.restore()

    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1000.0) == 30.0
    assert restored.count_since("groq:kimi-k2", 3600, now=1000.0) == 2.0


@pytest.mark.asyncio
async def test_overlapping_snapshots_are_idempotent(persist: SqliteUsageLog) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=10, now=1000.0)
    await asyncio.gather(persist.snapshot(log), persist.snapshot(log))

    restored = await persist.restore()
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1000.0) == 10.0
    assert restored.count_since("groq:kimi-k2", 3600, now=1000.0) == 1.0


@pytest.mark.asyncio
async def test_crash_retry_with_same_event_id_is_idempotent(persist: SqliteUsageLog) -> None:
    first = InMemoryUsageLog()
    first.record("groq:kimi-k2", input_tokens=10, now=1000.0, event_id="logical-call-1")
    await persist.snapshot(first)

    retry = InMemoryUsageLog()
    retry.record("groq:kimi-k2", input_tokens=10, now=1000.0, event_id="logical-call-1")
    await persist.snapshot(retry)

    restored = await persist.restore()
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1000.0) == 10.0
    assert restored.count_since("groq:kimi-k2", 3600, now=1000.0) == 1.0


@pytest.mark.asyncio
async def test_empty_log_snapshot_is_a_no_op(persist: SqliteUsageLog) -> None:
    log = InMemoryUsageLog()
    await persist.snapshot(log)  # must not raise
    restored = await persist.restore()
    assert restored.scope_keys() == ()


@pytest.mark.asyncio
async def test_purge_aggregates_before_deleting_and_respects_boundary(
    persist: SqliteUsageLog,
) -> None:
    log = InMemoryUsageLog()
    log.record("provider:model", input_tokens=2, output_tokens=3, now=99.0)
    log.record("provider:model", input_tokens=5, output_tokens=7, now=100.0)
    await persist.snapshot(log)

    assert await persist.purge_expired(before=100.0) == 1
    cursor = await persist._conn.execute(
        "SELECT input_tokens, output_tokens FROM usage_event_aggregates"
    )
    assert await cursor.fetchall() == [(2, 3)]
    restored = await persist.restore()
    assert restored.tokens_since("provider:model", 3600, LimitUnit.INPUT_TOKENS, now=100.0) == 5.0


@pytest.mark.asyncio
async def test_purge_is_bounded_and_legal_hold_is_scope_isolated(
    persist: SqliteUsageLog,
) -> None:
    log = InMemoryUsageLog()
    for timestamp in (1.0, 2.0, 3.0):
        log.record("held", input_tokens=1, now=timestamp)
        log.record("free", input_tokens=1, now=timestamp)
    await persist.snapshot(log)

    assert await persist.purge_expired(before=10.0, limit=1, legal_hold_scopes=("held",)) == 1
    cursor = await persist._conn.execute(
        "SELECT COUNT(*) FROM usage_events WHERE scope_key = 'held'"
    )
    assert (await cursor.fetchone())[0] == 3
    cursor = await persist._conn.execute(
        "SELECT COUNT(*) FROM usage_events WHERE scope_key = 'free'"
    )
    assert (await cursor.fetchone())[0] == 2


@pytest.mark.asyncio
async def test_repeated_bounded_purges_never_double_count_aggregates(
    persist: SqliteUsageLog,
) -> None:
    """A bounded delete must aggregate exactly the batch it deletes.

    Expired rows outnumber the batch limit here, so the sweeper must be
    called repeatedly. Aggregating every expired row while deleting only a
    bounded batch would re-aggregate the survivors on the next sweep and
    corrupt the durable reconciliation record with double-counted usage.
    """
    log = InMemoryUsageLog()
    for i in range(7):
        log.record("provider:model", input_tokens=1, output_tokens=2, now=float(i))
    log.record("other:model", input_tokens=10, now=3.0)
    await persist.snapshot(log)

    purged = 0
    for _ in range(20):
        deleted = await persist.purge_expired(before=6.5, limit=2)
        if deleted == 0:
            break
        purged += deleted

    assert purged == 8  # all rows are older than the 6.5 cutoff
    cursor = await persist._conn.execute("SELECT COUNT(*) FROM usage_events")
    assert (await cursor.fetchone())[0] == 0
    cursor = await persist._conn.execute(
        "SELECT SUM(input_tokens), SUM(output_tokens) FROM usage_event_aggregates"
    )
    # Exactly the deleted raw usage -- not the double-counted survivors of
    # earlier bounded sweeps.
    assert await cursor.fetchall() == [(7 * 1 + 10, 7 * 2)]


@pytest.mark.asyncio
async def test_restore_reproduces_max_retention_pruning(persist: SqliteUsageLog) -> None:
    log = InMemoryUsageLog()
    log.record("groq:kimi-k2", input_tokens=1, now=1000.0)
    log.record("groq:kimi-k2", input_tokens=2, now=1050.0)
    await persist.snapshot(log)

    # A short retention window means restore should prune the older event
    # away exactly as a live log would have, since it replays through the
    # same InMemoryUsageLog.record() path.
    restored = await persist.restore(max_retention_s=30.0)
    assert restored.tokens_since("groq:kimi-k2", 3600, LimitUnit.INPUT_TOKENS, now=1050.0) == 2.0


@pytest.mark.asyncio
async def test_canonical_invocation_provenance_survives_a_restart(
    persist: SqliteUsageLog,
) -> None:
    """A restart must not silently drop who made the call and what it was.

    `snapshot` wrote seven columns and `restore` read the same seven, so every
    SQLite restart discarded the invocation identity, the provider, the
    billing cycle, and the reported/unreported distinction — the four fields
    the canonical Invocation recorder attaches, and the whole durable audit
    value they exist for (Codex, #1362).
    """

    log = InMemoryUsageLog()
    log.record(
        "openai:gpt-4",
        input_tokens=100,
        output_tokens=50,
        now=1000.0,
        invocation_id="inv-7",
        provider="openai",
        billing_cycle="monthly",
        usage_reported=True,
    )
    # A legacy callback event alongside it: no identity, and none invented.
    log.record("openai:gpt-4", input_tokens=5, now=1001.0)

    await persist.snapshot(log)
    restored = await persist.restore()

    events = sorted(restored.events_for("openai:gpt-4"), key=lambda e: e.timestamp)
    assert len(events) == 2
    recorded, legacy = events

    assert recorded.invocation_id == "inv-7"
    assert recorded.provider == "openai"
    assert recorded.billing_cycle == "monthly"
    assert recorded.usage_reported is True

    # The legacy row stays honestly empty rather than defaulted.
    assert legacy.invocation_id is None
    assert legacy.provider is None
    assert legacy.billing_cycle is None
    assert legacy.usage_reported is None


@pytest.mark.asyncio
async def test_an_unreported_call_restores_as_unreported_not_missing(
    persist: SqliteUsageLog,
) -> None:
    """`False` and `None` mean different things and must stay distinguishable.

    `usage_reported=False` is "the provider was called and reported nothing";
    `None` is "nobody recorded whether it did". Storing the flag as an INTEGER
    makes the round trip easy to get wrong in the direction that conflates
    them.
    """

    log = InMemoryUsageLog()
    log.record(
        "openai:gpt-4",
        now=1000.0,
        invocation_id="inv-8",
        provider="openai",
        billing_cycle="monthly",
        usage_reported=False,
    )

    await persist.snapshot(log)
    restored = await persist.restore()

    (event,) = restored.events_for("openai:gpt-4")
    assert event.usage_reported is False


@pytest.mark.asyncio
async def test_a_purge_publishes_the_accounting_tables_stored_volume(
    persist: SqliteUsageLog,
) -> None:
    """The raw-vs-aggregate split (#325) is only provable as a level: after a
    purge the raw table's gauge shows exactly the rows that survived, the
    aggregates show the day-buckets the raw rows were folded into, and the
    oldest-record series shows how far back each reaches. A purge that
    deletes nothing still publishes — a quiet table is when the level is the
    only health signal there is."""
    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import (
        retention_oldest_record_timestamp,
        retention_table_rows,
    )

    def _rows(table: str) -> float | None:
        values = [
            float(s["value"])
            for s in retention_table_rows.collect()
            if s.get("labels", {}) == {"table": table, "backend": "sqlite"}
        ]
        return sum(values) if values else None

    retention_health._LAST_PROBE.clear()
    log = InMemoryUsageLog()
    log.record("provider:model", input_tokens=2, output_tokens=3, now=99.0)
    log.record("provider:model", input_tokens=5, output_tokens=7, now=100.0)
    await persist.snapshot(log)

    assert await persist.purge_expired(before=100.0) == 1

    assert _rows("usage_events") == 1.0  # the boundary row (t=100) is retained
    assert _rows("usage_event_aggregates") == 1.0  # the one folded day-bucket
    oldest_raw = [
        float(s["value"])
        for s in retention_oldest_record_timestamp.collect()
        if s.get("labels", {}) == {"table": "usage_events", "backend": "sqlite"}
    ]
    assert oldest_raw == [100.0]  # the retained row is the oldest retained record

    # Draining everything publishes the empty level: zero rows, no oldest
    # record — an absent series, never a fabricated epoch-origin zero.
    retention_health._LAST_PROBE.clear()
    assert await persist.purge_expired(before=1_000.0) == 1
    assert _rows("usage_events") == 0.0
    assert _rows("usage_event_aggregates") == 1.0  # aggregates outlive raw rows
    oldest_after = [
        s
        for s in retention_oldest_record_timestamp.collect()
        if s.get("labels", {}) == {"table": "usage_events", "backend": "sqlite"}
    ]
    assert oldest_after == []


@pytest.mark.asyncio
async def test_purge_then_snapshot_does_not_double_count_idle_scope(
    persist: SqliteUsageLog,
) -> None:
    """Regression (#325 review): a flush must not resurrect purged events.

    `record` prunes only the scope it touches, so a scope that goes idle can
    retain events far past the purge horizon. Before the fix, a `snapshot`
    after `purge_expired` reinserted such an event (its durable `event_id`
    row was gone), and the next sweep aggregated it a second time —
    snapshot → purge → snapshot → purge doubled a single 7-token event.
    """
    t0 = 1_000_000.0
    log = InMemoryUsageLog(max_retention_s=86_400.0)
    log.record("provider:model", input_tokens=7, now=t0)
    await persist.snapshot(log)  # flushed while fresh — 7 tokens durable

    # The scope goes idle and the process ages far past the in-memory
    # retention window; the sweep horizon is legal (older than it).
    horizon = t0 + 5 * 86_400.0
    assert await persist.purge_expired(before=horizon) == 1
    async with persist._operation_lock:
        cursor = await persist._conn.execute(
            "SELECT COALESCE(SUM(input_tokens), 0) FROM usage_event_aggregates"
        )
        assert (await cursor.fetchone())[0] == 7

    # The stale in-memory copy must not be reinserted now that its durable
    # row is gone; otherwise the next sweep aggregates it a second time.
    await persist.snapshot(log)
    assert await persist.purge_expired(before=horizon) == 0
    async with persist._operation_lock:
        cursor = await persist._conn.execute(
            "SELECT COALESCE(SUM(input_tokens), 0) FROM usage_event_aggregates"
        )
        assert (await cursor.fetchone())[0] == 7  # not 14
        cursor = await persist._conn.execute("SELECT COUNT(*) FROM usage_events")
        assert (await cursor.fetchone())[0] == 0


@pytest.mark.asyncio
async def test_retirement_by_identity_keeps_a_replicas_late_distinct_event(
    persist: SqliteUsageLog,
) -> None:
    """Regression (review): retirement is per identity, not per timestamp.

    Two replicas share this database and each hold a distinct event for one
    scope at the same timestamp. The first replica flushes, a sweep folds
    its event into the aggregates and retires it; the second replica then
    flushes late. Under the old per-scope timestamp watermark the late
    event's identical timestamp read as "already retired" and it was
    silently dropped — accounting kept 7 tokens instead of 14. A scope
    timestamp does not establish that every event at or below it has been
    accounted for, so only the tombstoned `event_id` is suppressed.
    """
    t0 = 1_000.0
    horizon = t0 + 5 * 86_400.0
    first = InMemoryUsageLog()
    first.record("provider:model", input_tokens=7, now=t0, event_id="event-a")
    second = InMemoryUsageLog()
    second.record("provider:model", input_tokens=7, now=t0, event_id="event-b")

    await persist.snapshot(first)
    assert await persist.purge_expired(before=horizon) == 1

    # The second replica's distinct event arrives only after the sweep, at
    # the retired event's timestamp — it must still be persisted.
    await persist.snapshot(second)
    async with persist._operation_lock:
        cursor = await persist._conn.execute(
            "SELECT event_id FROM usage_events WHERE scope_key = 'provider:model'"
        )
        assert [row[0] for row in await cursor.fetchall()] == ["event-b"]
        cursor = await persist._conn.execute(
            "SELECT COALESCE(SUM(input_tokens), 0) FROM usage_event_aggregates"
        )
        assert (await cursor.fetchone())[0] == 7  # only the retired event so far

    # ...and it must aggregate exactly once, like any other event.
    assert await persist.purge_expired(before=horizon) == 1
    async with persist._operation_lock:
        cursor = await persist._conn.execute(
            "SELECT COALESCE(SUM(input_tokens), 0) FROM usage_event_aggregates"
        )
        assert (await cursor.fetchone())[0] == 14
        cursor = await persist._conn.execute("SELECT COUNT(*) FROM usage_events")
        assert (await cursor.fetchone())[0] == 0

    # The retired identity itself stays suppressed: replaying the first
    # replica's stale copy must not resurrect `event-a` even though its
    # timestamp now sits at the watermark the late event passed.
    await persist.snapshot(first)
    async with persist._operation_lock:
        cursor = await persist._conn.execute("SELECT COUNT(*) FROM usage_events")
        assert (await cursor.fetchone())[0] == 0


async def test_sqlite_usage_log_mutation_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L123/L126/L268/L389 constants, keyword-only signatures, and exact defaults
    assert _TOMBSTONE_WINDOW_S == 30 * 86_400.0
    assert DEFAULT_PURGE_BATCH == 1_000
    assert (
        inspect.signature(SqliteUsageLog.purge_expired).parameters["before"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    sig_res = inspect.signature(SqliteUsageLog.restore)
    assert sig_res.parameters["max_retention_s"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_res.parameters["max_retention_s"].default == 86_400.0

    async with aiosqlite.connect(":memory:") as conn:
        persist = SqliteUsageLog(conn)
        await persist.ensure_schema()

        # L288 limit <= 0 rejects BOTH 0 and -1 (kills <= -1, == 0, < 0)
        for bad_limit in (0, -1):
            with pytest.raises(ValueError, match="positive"):
                await persist.purge_expired(before=1_000.0, limit=bad_limit)

        # L356 tombstone window uses `before - _TOMBSTONE_WINDOW_S` (kills / and //)
        before = 10_000_000.0
        cutoff = before - _TOMBSTONE_WINDOW_S
        await conn.execute(
            "INSERT INTO usage_retired_events (event_id, scope_key, timestamp) VALUES (?, ?, ?)",
            ("old-tomb", "s", cutoff - 1.0),
        )
        await conn.execute(
            "INSERT INTO usage_retired_events (event_id, scope_key, timestamp) VALUES (?, ?, ?)",
            ("keep-tomb", "s", cutoff + 1.0),
        )
        await conn.commit()

        # L387 publish_retention_table_health called with exact min_interval_s=0.0
        pub_kwargs: list[dict[str, Any]] = []
        orig_pub = sqlite_usage_mod.publish_retention_table_health

        def _spy_pub(*a: Any, **kw: Any) -> Any:
            pub_kwargs.append(dict(kw))
            return orig_pub(*a, **kw)

        monkeypatch.setattr(sqlite_usage_mod, "retention_health_probe_due", lambda _k: True)
        monkeypatch.setattr(sqlite_usage_mod, "publish_retention_table_health", _spy_pub)

        await persist.purge_expired(before=before)
        assert pub_kwargs and pub_kwargs[-1]["min_interval_s"] == 0.0
        cur = await conn.execute("SELECT event_id FROM usage_retired_events")
        assert [r[0] for r in await cur.fetchall()] == ["keep-tomb"]

        # L366 exception during purge rolls back cleanly (kills except BaseException replacer)
        rolled_back = {"n": 0}

        class _FailOnDelete:
            def __init__(self, inner: aiosqlite.Connection) -> None:
                self._inner = inner

            async def execute(self, sql: str, params: Any = ()) -> Any:
                if sql.startswith("DELETE FROM usage_events"):
                    raise RuntimeError("disk full")
                return await self._inner.execute(sql, params)

            async def rollback(self) -> None:
                rolled_back["n"] += 1
                await self._inner.rollback()

            def __getattr__(self, name: str) -> Any:
                return getattr(self._inner, name)

        log = InMemoryUsageLog()
        log.record("s", input_tokens=5, now=100.0, event_id="ev-rb")
        await persist.snapshot(log)

        failing = SqliteUsageLog(_FailOnDelete(conn))  # type: ignore[arg-type]
        with pytest.raises(RuntimeError, match="disk full"):
            await failing.purge_expired(before=200.0)
        assert rolled_back["n"] == 1
        cur2 = await conn.execute("SELECT COUNT(*) FROM usage_events WHERE event_id = 'ev-rb'")
        assert (await cur2.fetchone())[0] == 1
