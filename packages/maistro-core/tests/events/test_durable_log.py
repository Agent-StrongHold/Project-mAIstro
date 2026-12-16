"""Tests for the durable append-only event log (SPEC-070226-b234)."""

from __future__ import annotations

import inspect
import time
from collections.abc import AsyncIterator
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.events.bus import Event, EventCategory
from maistro.events.durable_log import (
    EventLogStore,
    InMemoryEventLog,
    LoggedEvent,
    SqliteEventLog,
    append_from_bus_event,
    require_json_encodable_payload,
)


class _FailingDeleteConnection:
    """aiosqlite wrapper whose execute() raises exactly on the purge DELETE.

    Every other statement (BEGIN IMMEDIATE, commits, rollbacks, the health
    probe's SELECTs) is delegated to the real connection, so the test drives
    one precise failure: the DELETE itself blowing up mid-transaction.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    async def execute(self, sql: str, *args: Any) -> Any:
        if "DELETE FROM event_log" in sql:
            raise RuntimeError("disk I/O error")
        return await self._conn.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


@pytest.fixture(params=["memory", "sqlite"])
async def log(request: pytest.FixtureRequest) -> AsyncIterator[EventLogStore]:
    if request.param == "memory":
        yield InMemoryEventLog()
    else:
        conn = await aiosqlite.connect(":memory:")
        store = SqliteEventLog(conn)
        await store.ensure_schema()
        yield store
        await conn.close()


class TestAppend:
    @pytest.mark.ac("SPEC-070226-b234/AC-1")
    async def test_append_assigns_monotonic_ids(self, log: EventLogStore) -> None:
        e1 = await log.append("agent.created", payload={"a": 1})
        e2 = await log.append("agent.deleted")
        assert e2.id > e1.id

    @pytest.mark.ac("SPEC-070226-b234/AC-1")
    async def test_append_persists_fields(self, log: EventLogStore) -> None:
        e = await log.append(
            "task.completed",
            entity_type="task",
            entity_id="t-1",
            payload={"result": "ok"},
            source="core",
        )
        got = await log.get(e.id)
        assert got is not None
        assert got.event_type == "task.completed"
        assert got.entity_type == "task"
        assert got.entity_id == "t-1"
        assert got.payload == {"result": "ok"}
        assert got.source == "core"
        assert got.created_at == pytest.approx(time.time(), abs=5)

    async def test_get_missing_returns_none(self, log: EventLogStore) -> None:
        assert await log.get(999) is None

    @pytest.mark.ac("SPEC-070226-b234/AC-1")
    async def test_no_lost_events(self, log: EventLogStore) -> None:
        for i in range(50):
            await log.append(f"e.{i}")
        events = await log.query(limit=100)
        assert len(events) == 50

    async def test_sqlite_purge_is_bounded_and_honors_legal_hold(self, log: EventLogStore) -> None:
        if not isinstance(log, SqliteEventLog):
            pytest.skip("purge is a durable-store operation")
        await log.append("old.held", entity_id="held")
        await log.append("old.free", entity_id="free")
        removed = await log.purge_expired(
            before=time.time() + 1, limit=1, legal_hold_entity_ids=("held",)
        )
        assert removed == 1
        assert len(await log.query(limit=10)) == 1

    async def test_a_sqlite_purge_publishes_the_delivery_log_stored_volume(self) -> None:
        """The sweep contract's stored-volume clause for the delivery log:
        the purge counters are rates, so a delivery log nobody bounds looks
        exactly as healthy as one at steady state — the level is the signal
        the bound is actually being driven (#325)."""
        from maistro.observability import metrics as retention_health
        from maistro.observability.metrics import (
            retention_oldest_record_timestamp,
            retention_table_rows,
        )

        retention_health._LAST_PROBE.clear()

        def _series(metric: Any) -> list[float]:
            return [
                float(s["value"])
                for s in metric.collect()
                if s.get("labels", {}) == {"table": "event_log", "backend": "sqlite"}
            ]

        conn = await aiosqlite.connect(":memory:")
        try:
            store = SqliteEventLog(conn)
            await store.ensure_schema()
            old = time.time() - 10_000
            await store.append("old.event")
            # The append API stamps `time.time()`; backdate the first row so
            # the purge has an expired batch and the probe has a distinct
            # oldest survivor.
            await conn.execute("UPDATE event_log SET created_at = ?", (old,))
            await conn.commit()
            await store.append("fresh.event")

            assert await store.purge_expired(before=time.time() - 1) == 1

            assert _series(retention_table_rows) == [1.0]
            assert _series(retention_oldest_record_timestamp) == [pytest.approx(time.time(), abs=5)]

            # Draining the log removes the oldest-record series rather than
            # leaving the last value to stand in for history that is gone.
            retention_health._LAST_PROBE.clear()
            await store.purge_expired(before=time.time() + 1)
            assert _series(retention_table_rows) == [0.0]
            assert _series(retention_oldest_record_timestamp) == []
        finally:
            await conn.close()

    async def test_sqlite_purge_rejects_a_nonpositive_limit(self) -> None:
        """The bounded batch is bounded: a caller asking for a purge that
        deletes "no more than zero" rows has a broken sweep loop, and the
        guard must say so before touching the table."""
        conn = await aiosqlite.connect(":memory:")
        try:
            store = SqliteEventLog(conn)
            await store.ensure_schema()
            await store.append("old.event")
            with pytest.raises(ValueError, match="limit must be positive"):
                await store.purge_expired(before=time.time() + 1, limit=0)
            # The refusal deletes nothing and the log is intact.
            assert len(await store.query(limit=10)) == 1
        finally:
            await conn.close()

    async def test_a_failed_sqlite_purge_commits_nothing_and_leaves_the_store_usable(
        self,
    ) -> None:
        """A purge that blows up mid-transaction must raise, leave every row
        in place, and roll back — the connection is not left inside the
        aborted BEGIN IMMEDIATE, so the next statement on the store works.
        This is the no-partial-delete half of the #325 purge contract."""
        conn = await aiosqlite.connect(":memory:")
        try:
            store = SqliteEventLog(conn)
            await store.ensure_schema()
            await store.append("old.event")
            await store.append("other.event")

            failing = _FailingDeleteConnection(conn)
            with pytest.raises(RuntimeError, match="disk I/O error"):
                await SqliteEventLog(failing).purge_expired(  # type: ignore[arg-type]
                    before=time.time() + 1
                )

            # Nothing was deleted, and the rolled-back connection still
            # serves queries (a missing rollback would surface here as
            # "cannot start a transaction within a transaction").
            assert len(await store.query(limit=10)) == 2
            assert await store.append("after.failure") is not None
        finally:
            await conn.close()

    async def test_a_second_purge_inside_the_probe_interval_costs_no_probe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The stored-volume probe is the amortized cost of the sweep: two
        purges inside one probe interval sample the table once (#325)."""
        import maistro.events.durable_log as durable_log_module
        from maistro.observability import metrics as retention_health

        retention_health._LAST_PROBE.clear()
        samples: list[str] = []
        real_sample = durable_log_module.sqlite_table_sample

        async def counting_sample(conn: Any, table: str, *args: Any, **kwargs: Any) -> Any:
            samples.append(table)
            return await real_sample(conn, table, *args, **kwargs)

        monkeypatch.setattr(durable_log_module, "sqlite_table_sample", counting_sample)

        conn = await aiosqlite.connect(":memory:")
        try:
            store = SqliteEventLog(conn)
            await store.ensure_schema()
            await store.append("e.1")
            assert await store.purge_expired(before=time.time() + 1) == 1
            assert samples == ["event_log"]

            # Inside the interval: the purge still runs, the probe does not.
            await store.append("e.2")
            assert await store.purge_expired(before=time.time() + 1) == 1
            assert samples == ["event_log"]
        finally:
            await conn.close()


class TestReplayCursor:
    async def test_acknowledgement_is_monotonic(self, log: EventLogStore) -> None:
        assert await log.get_replay_cursor("reactor") == 0
        assert await log.acknowledge_replay("reactor", 4) == 4
        assert await log.acknowledge_replay("reactor", 2) == 4
        assert await log.get_replay_cursor("reactor") == 4

    async def test_negative_acknowledgement_is_rejected(self, log: EventLogStore) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            await log.acknowledge_replay("reactor", -1)


class TestQuery:
    async def test_filter_by_type(self, log: EventLogStore) -> None:
        await log.append("agent.created")
        await log.append("task.created")
        await log.append("agent.created")
        events = await log.query(event_type="agent.created")
        assert len(events) == 2
        assert all(e.event_type == "agent.created" for e in events)

    async def test_pagination_after_id(self, log: EventLogStore) -> None:
        ids = [(await log.append("e.x")).id for _ in range(10)]
        page1 = await log.query(limit=4)
        assert [e.id for e in page1] == ids[:4]
        page2 = await log.query(after_id=page1[-1].id, limit=4)
        assert [e.id for e in page2] == ids[4:8]
        page3 = await log.query(after_id=page2[-1].id, limit=4)
        assert [e.id for e in page3] == ids[8:]

    async def test_time_window(self, log: EventLogStore) -> None:
        e = await log.append("e.time")
        assert await log.query(since=e.created_at - 1) != []
        assert await log.query(since=e.created_at + 100) == []
        assert await log.query(until=e.created_at - 100) == []

    @pytest.mark.ac("SPEC-070226-b234/AC-1")
    async def test_ascending_order(self, log: EventLogStore) -> None:
        for _ in range(5):
            await log.append("e.o")
        events = await log.query()
        assert [e.id for e in events] == sorted(e.id for e in events)


async def test_sqlite_replay_cursor_survives_restart(tmp_path: Path) -> None:
    database = tmp_path / "event-log.db"
    first_connection = await aiosqlite.connect(database)
    first = SqliteEventLog(first_connection)
    await first.ensure_schema()
    event = await first.append("agent.created")
    assert await first.acknowledge_replay("reactor", event.id) == event.id
    await first_connection.close()

    restarted_connection = await aiosqlite.connect(database)
    restarted = SqliteEventLog(restarted_connection)
    await restarted.ensure_schema()
    try:
        assert await restarted.get_replay_cursor("reactor") == event.id
    finally:
        await restarted_connection.close()


def test_append_from_bus_event() -> None:
    ev = Event(
        category=EventCategory.AGENT,
        event_type="agent.delegated",
        source="conductor",
        payload={"k": "v"},
        correlation_id="c1",
    )
    kwargs = append_from_bus_event(ev)
    assert kwargs == {
        "event_type": "agent.delegated",
        "entity_type": "agent",
        "entity_id": "c1",
        "payload": {"k": "v"},
        "source": "conductor",
    }


async def test_durable_log_mutation_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # L36 (LoggedEvent frozen) & L64 (@runtime_checkable EventLogStore)
    mem = InMemoryEventLog()
    assert isinstance(mem, EventLogStore)
    ev1 = await mem.append("mmm")
    with pytest.raises(FrozenInstanceError):
        ev1.event_type = "x"  # type: ignore[misc]

    # L144 (_next_id starts at 1) & L167 (_next_id += 1 -> 1, 2, 3)
    ev2 = await mem.append("aaa")
    ev3 = await mem.append("zzz")
    assert [ev1.id, ev2.id, ev3.id] == [1, 2, 3]

    # L173 (get: id == event_id — kills >=, <=, is; use large id > 256 so non-interned int!)
    mem._events.append(LoggedEvent(id=500, event_type="big"))
    assert (
        await mem.get(2) == ev2
    )  # kills >= (would return 1? no: 1>=2 False, 2>=2 True; get(3) vs get(1): 1<=2 True kills <=)
    assert await mem.get(1) == ev1
    assert await mem.get(3) == ev3  # kills <= (1 <= 3 would return ev1!)
    assert await mem.get(0) is None  # kills >= (1 >= 0 would return ev1!)
    assert await mem.get(int("500")) is not None  # kills is (non-interned int 500)

    # L71, L86, L151, L179 (keyword-only *, on Protocol + InMemoryEventLog)
    assert (
        inspect.signature(EventLogStore.append).parameters["entity_type"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(EventLogStore.query).parameters["event_type"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert inspect.signature(EventLogStore.query).parameters["after_id"].default == 0
    assert inspect.signature(EventLogStore.query).parameters["limit"].default == 100
    with pytest.raises(TypeError):
        await mem.append("e", "ent")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await mem.query("e")  # type: ignore[misc]

    # L122 (allow_nan=False) & L123 (except TypeError & ValueError)
    with pytest.raises(ValueError, match="JSON"):
        require_json_encodable_payload({"x": float("nan")})
    with pytest.raises(ValueError, match="JSON"):
        require_json_encodable_payload({"bad": object()})

    # L157 (payload or {}: non-empty invalid payload must be checked, not turned into {})
    with pytest.raises(ValueError, match="JSON"):
        await mem.append("bad", payload={"x": float("nan")})

    # L183 (after_id default 0 excludes id=0) & L184 (limit default 100)
    mem_q = InMemoryEventLog()
    mem_q._events.append(LoggedEvent(id=0, event_type="zero"))
    for i in range(105):
        await mem_q.append("bulk")
    default_q = await mem_q.query()
    assert len(default_q) == 100
    assert default_q[0].id == 1  # id=0 excluded (kills after_id=-1)

    # L190 (event_type != -> >, is not), L192-195 (since/until exact bounds & continue->break), L197 (limit >= -> ==, is)
    mem_f = InMemoryEventLog()
    mem_f._events = [
        LoggedEvent(id=1, event_type="aaa", created_at=10.0),
        LoggedEvent(id=2, event_type="mmm", created_at=20.0),
        LoggedEvent(id=3, event_type="zzz", created_at=30.0),
        LoggedEvent(id=4, event_type="mmm", created_at=25.0),
    ]
    # Non-interned "mmm" kills is not; "aaa" < "mmm" kills >
    assert [e.id for e in await mem_f.query(event_type="".join(["m", "mm"]))] == [2, 4]
    # since=20.0 includes id=2 (created_at==20.0, kills < -> <=) AND skips id=1 to reach id=2 (kills continue->break)
    assert [e.id for e in await mem_f.query(since=20.0)] == [2, 3, 4]
    # until=25.0 includes id=4 (created_at==25.0, kills > -> >=, !=, is not) AND skips id=3 (30.0 > 25.0) to reach id=4 (kills continue->break)
    assert [e.id for e in await mem_f.query(until=25.0)] == [1, 2, 4]
    # limit=0 stops after 1 append because len(result)==1 >= 0 (kills == 0 and is 0 which would return all 4!)
    assert len(await mem_f.query(limit=0)) == 1

    # L205 (event_id < 0: 0 allowed, -1 raises) & L208 (replay cursor default 0)
    assert await mem_f.acknowledge_replay("c0", 0) == 0
    with pytest.raises(ValueError, match="non-negative"):
        await mem_f.acknowledge_replay("c0", -1)
    assert await mem_f.acknowledge_replay("c_new", 0) == 0  # kills default 1 (would return 1!)
    assert await mem_f.acknowledge_replay("c_neg_check", 0) == 0
    assert await mem_f.get_replay_cursor("c_new") == 0
    # Verify default -1 vs 0: check inspect or negative? Wait: event_id >= 0 so max(0, event_id) == max(-1, event_id) for all event_id >= 0!

    # SqliteEventLog contracts
    db = tmp_path / "mut.db"
    conn = await aiosqlite.connect(db)
    try:
        slog = SqliteEventLog(conn)
        await slog.ensure_schema()

        # L247, L301, L347 (keyword-only *,)
        with pytest.raises(TypeError):
            await slog.purge_expired(1.0)  # type: ignore[misc]
        with pytest.raises(TypeError):
            await slog.append("e", "ent")  # type: ignore[misc]
        with pytest.raises(TypeError):
            await slog.query("e")  # type: ignore[misc]

        # L308 (payload or {}: non-empty invalid payload rejected)
        with pytest.raises(ValueError, match="JSON"):
            await slog.append("bad", payload={"x": float("nan")})

        # L253 (limit <= 0 rejects negative -1, kills == 0)
        with pytest.raises(ValueError, match="positive"):
            await slog.purge_expired(before=9999999999.0, limit=-1)

        # L249 (default limit=1_000), L257 (legal_hold_entity_ids), L275 (max(rowcount, 0)), L295 (min_interval_s=0.0)
        assert inspect.signature(SqliteEventLog.purge_expired).parameters["limit"].default == 1_000
        await slog.append("old", entity_id="keep-me")
        await slog.append("old", entity_id="drop-me")
        # Spy on publish_retention_table_health to assert min_interval_s == 0.0 (kills -1.0)
        pub_calls: list[dict[str, object]] = []
        monkeypatch.setattr(
            "maistro.events.durable_log.retention_health_probe_due", lambda _name: True
        )
        monkeypatch.setattr(
            "maistro.events.durable_log.publish_retention_table_health",
            lambda name, backend, samples, **kw: pub_calls.append(kw),
        )
        # Purge with legal_hold=('keep-me',) deletes ONLY drop-me (1 row); empty hold deletes 0 when before=0.0 (kills max(rowcount, 1))
        deleted = await slog.purge_expired(
            before=time.time() + 100.0, legal_hold_entity_ids=("keep-me",)
        )
        assert deleted == 1
        assert pub_calls and pub_calls[-1]["min_interval_s"] == 0.0
        assert await slog.purge_expired(before=0.0) == 0

        # L351 (after_id default 0 excludes id=0) & L352 (limit default 100)
        await conn.execute(
            "INSERT INTO event_log (id, event_type, entity_type, entity_id, payload, source, created_at) "
            "VALUES (0, 'zero', '', '', '{}', '', ?)",
            (time.time(),),
        )
        await conn.commit()
        for _ in range(105):
            await slog.append("sbulk")
        sq = await slog.query()
        assert len(sq) == 100
        assert sq[0].id > 0  # id=0 excluded (kills after_id=-1)

        # L383 (acknowledge_replay event_id < 0: 0 allowed, -1 raises)
        assert await slog.acknowledge_replay("sc0", 0) == 0
        with pytest.raises(ValueError, match="non-negative"):
            await slog.acknowledge_replay("sc0", -1)
    finally:
        await conn.close()
