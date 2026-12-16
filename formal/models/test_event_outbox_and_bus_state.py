"""Formal conformance model for I39: transactional event outbox (#1162) and
EventBus trigger/subscriber fault-isolation invariants (#836).

Models:
1. **SqliteEventOutbox (`RuleBasedStateMachine` with independent oracle):**
   - Transactional staging: committed rows enter pending; rolled-back rows
     never enter pending, published, or dead letters.
   - Strict per-stream FIFO ordering (#1162): published events on each stream
     appear strictly in ascending `outbox_id` order; a retrying head on stream
     `S` blocks later rows on stream `S` until it publishes or dead-letters.
   - Cross-stream isolation: a failing/retrying head on stream `A` NEVER blocks
     pending rows on unrelated stream `B`.
   - Backoff gating: a failed row with remaining attempts is not re-attempted
     before `clock >= next_attempt_at`.
   - Dead-letter release: once a row reaches `max_attempts` failures, it moves
     to `dead_letters()` with `attempts == max_attempts` and `last_error`,
     stops counting toward `pending_count()`, and releases later same-stream
     rows on subsequent passes.
   - Exact conservation: every committed staged event is in strictly one of
     `{pending, published, dead_lettered}` — zero loss, zero duplication.
2. **Crash-recovery idempotence:** a crash after `EventStore.append()` returns
   and before `published_at` is committed republishes the same `event_id` and
   yields exactly one canonical event in `EventStore`.
3. **EventBus fault isolation (#836):**
   - Authoritative `before_handlers` subscriber failure aborts emission before
     any trigger runs or mutates `fire_count`.
   - Failing trigger action handlers do not abort sibling triggers, do not
     advance the failed trigger's `fire_count`/`last_fired`, and surface
     `TriggerActionFailure` with exact failure records.
   - Concurrent multi-publisher fan-out loses zero events.
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from maistro.events.bus import (
    Event,
    EventBus,
    EventCategory,
    EventSubscriberFailure,
    Trigger,
    TriggerActionFailure,
)
from maistro.events.envelope import EventEnvelope, InMemoryEventStore
from maistro.events.outbox import SqliteEventOutbox

_WORKSPACES = ("ws-alpha", "ws-beta", "ws-gamma")
_MAX_ATTEMPTS = 3
_BACKOFF_S = 5.0


@dataclass
class _OracleRow:
    outbox_id: int
    event_id: str
    stream_id: str
    status: str = "pending"  # "pending" | "published" | "dead_lettered"
    attempts: int = 0
    next_attempt_at: float = 0.0


class _FaultyEventStore(InMemoryEventStore):
    """Wraps InMemoryEventStore with per-event controllable fault injection."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_event_ids: set[str] = set()
        self.published_order_by_stream: dict[str, list[str]] = {}
        self.append_calls: list[str] = []

    async def append(self, event: EventEnvelope) -> EventEnvelope:
        self.append_calls.append(event.event_id)
        if event.event_id in self.fail_event_ids:
            raise RuntimeError(f"injected append failure for {event.event_id}")
        stored = await super().append(event)
        stream_list = self.published_order_by_stream.setdefault(event.stream_id, [])
        if event.event_id not in stream_list:
            stream_list.append(event.event_id)
        return stored


class _OutboxStateMachine(RuleBasedStateMachine):
    """Stateful model over real SQLite SqliteEventOutbox with an independent oracle."""

    def __init__(self) -> None:
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "outbox.sqlite3"
        self._conn: aiosqlite.Connection | None = None
        self._outbox: SqliteEventOutbox | None = None
        self._store = _FaultyEventStore()
        self._now = 1000.0
        self._seq = 0
        self._oracle_rows: list[_OracleRow] = []
        self._rolled_back_ids: set[str] = set()

    def _run(self, coro: Any) -> Any:
        return self._loop.run_until_complete(coro)

    def teardown(self) -> None:
        if self._conn is not None:
            self._run(self._conn.close())
            self._conn = None
        self._loop.close()
        self._tmpdir.cleanup()

    @initialize()
    def setup_outbox(self) -> None:
        async def _init() -> tuple[aiosqlite.Connection, SqliteEventOutbox]:
            conn = await aiosqlite.connect(str(self._db_path))
            outbox = SqliteEventOutbox(
                conn,
                max_attempts=_MAX_ATTEMPTS,
                retry_backoff_seconds=_BACKOFF_S,
                clock=lambda: self._now,
            )
            await outbox.ensure_schema()
            return conn, outbox

        self._conn, self._outbox = self._run(_init())

    @rule(
        ws=st.sampled_from(_WORKSPACES),
        commit=st.booleans(),
        initially_failing=st.booleans(),
    )
    def stage_event(self, ws: str, commit: bool, initially_failing: bool) -> None:
        """Stage a canonical EventEnvelope; either commit or roll back the SQLite tx."""
        assert self._conn is not None and self._outbox is not None
        self._seq += 1
        eid = f"evt-{ws}-{self._seq:04d}"
        env = EventEnvelope(
            event_id=eid,
            type="workspace.updated",
            workspace_id=ws,
            payload={"seq": self._seq},
        )
        if initially_failing:
            self._store.fail_event_ids.add(eid)

        async def _do_stage() -> int:
            assert self._conn is not None and self._outbox is not None
            oid = await self._outbox.stage(env)
            if commit:
                await self._conn.commit()
            else:
                await self._conn.rollback()
            return oid

        outbox_id = self._run(_do_stage())
        if commit:
            self._oracle_rows.append(_OracleRow(outbox_id=outbox_id, event_id=eid, stream_id=env.stream_id))
        else:
            self._rolled_back_ids.add(eid)

    @rule(
        ws=st.sampled_from(_WORKSPACES),
        clear_failures=st.booleans(),
    )
    def toggle_stream_faults(self, ws: str, clear_failures: bool) -> None:
        """Clear or inject failures on currently pending rows for one workspace stream."""
        stream = f"workspace:{ws}"
        for row in self._oracle_rows:
            if row.stream_id == stream and row.status == "pending":
                if clear_failures:
                    self._store.fail_event_ids.discard(row.event_id)
                else:
                    self._store.fail_event_ids.add(row.event_id)

    @rule(delta=st.floats(min_value=0.0, max_value=10.0, allow_nan=False, allow_infinity=False))
    def advance_clock(self, delta: float) -> None:
        """Advance injectable clock to exercise backoff gating and retry readiness."""
        self._now += delta

    @rule(limit=st.integers(min_value=1, max_value=8))
    def drain_outbox(self, limit: int) -> None:
        """Run one publish_pending pass and mirror the exact specification in the oracle."""
        assert self._outbox is not None

        # Compute oracle's expected drain outcome BEFORE executing real drain.
        # Mirror SQL selection: unpublished, non-dead-lettered, next_attempt_at <= now,
        # and no earlier row on same stream with status=='pending' and next_attempt_at > now.
        selected: list[_OracleRow] = []
        for row in self._oracle_rows:
            if row.status != "pending" or row.next_attempt_at > self._now:
                continue
            blocked_by_backoff = any(
                earlier.stream_id == row.stream_id
                and earlier.outbox_id < row.outbox_id
                and earlier.status == "pending"
                and earlier.next_attempt_at > self._now
                for earlier in self._oracle_rows
            )
            if blocked_by_backoff:
                continue
            selected.append(row)
            if len(selected) >= limit:
                break

        expected_published = 0
        blocked_streams: set[str] = set()
        for row in selected:
            if row.stream_id in blocked_streams:
                continue
            if row.event_id in self._store.fail_event_ids:
                row.attempts += 1
                if row.attempts >= _MAX_ATTEMPTS:
                    row.status = "dead_lettered"
                else:
                    row.next_attempt_at = self._now + _BACKOFF_S
                    blocked_streams.add(row.stream_id)
            else:
                row.status = "published"
                expected_published += 1

        actual_published = self._run(self._outbox.publish_pending(self._store, limit=limit))
        assert actual_published == expected_published

    @invariant()
    def outbox_matches_oracle_and_preserves_stream_fifo(self) -> None:
        """Check exact state conservation, per-stream FIFO, dead letters, and rollback atomicity."""
        assert self._outbox is not None

        # 1) pending_count matches oracle pending rows exactly (dead letters excluded).
        oracle_pending = [r for r in self._oracle_rows if r.status == "pending"]
        actual_pending = self._run(self._outbox.pending_count())
        assert actual_pending == len(oracle_pending)

        # 2) dead_letters match oracle dead-lettered rows in exact outbox_id order.
        oracle_dl = [r for r in self._oracle_rows if r.status == "dead_lettered"]
        actual_dl = self._run(self._outbox.dead_letters(limit=500))
        assert [d.event_id for d in actual_dl] == [r.event_id for r in oracle_dl]
        for d in actual_dl:
            assert d.attempts == _MAX_ATTEMPTS
            assert "RuntimeError" in d.last_error

        # 3) Per-stream strict FIFO order for published events (no leapfrogging!).
        for ws in _WORKSPACES:
            stream = f"workspace:{ws}"
            expected_pub_order = [
                r.event_id for r in self._oracle_rows if r.stream_id == stream and r.status == "published"
            ]
            actual_pub_order = self._store.published_order_by_stream.get(stream, [])
            assert actual_pub_order == expected_pub_order

            # Verify no published row has a larger outbox_id than an unpublished non-dead-lettered
            # row on the same stream.
            stream_rows = [r for r in self._oracle_rows if r.stream_id == stream]
            saw_pending = False
            for r in stream_rows:
                if r.status == "pending":
                    saw_pending = True
                elif r.status == "published":
                    assert not saw_pending, f"Stream {stream} published {r.event_id} past pending head"

        # 4) Rolled-back events NEVER appear in EventStore or dead letters.
        published_all = {eid for lst in self._store.published_order_by_stream.values() for eid in lst}
        dl_ids = {d.event_id for d in actual_dl}
        assert self._rolled_back_ids.isdisjoint(published_all)
        assert self._rolled_back_ids.isdisjoint(dl_ids)
        # Partition disjointness: published and dead-lettered never overlap.
        assert published_all.isdisjoint(dl_ids)


TestOutboxStateMachine = _OutboxStateMachine.TestCase
TestOutboxStateMachine.settings = settings(
    max_examples=35,
    stateful_step_count=30,
    deadline=None,
)


async def test_outbox_crash_between_append_and_mark_published_is_idempotent(
    tmp_path: Path,
) -> None:
    """Crash after EventStore.append returns and before published_at commit -> zero duplicates."""
    db_path = tmp_path / "crash_outbox.sqlite3"
    conn = await aiosqlite.connect(str(db_path))
    outbox = SqliteEventOutbox(conn, max_attempts=3, retry_backoff_seconds=0.0)
    await outbox.ensure_schema()

    store = InMemoryEventStore()
    env = EventEnvelope(
        event_id="evt-crash-recovery-01",
        type="run.completed",
        workspace_id="ws-crash",
        payload={"ok": True},
    )
    await outbox.stage(env)
    await conn.commit()

    # Simulate process crash: append succeeds in canonical EventStore, but published_at is NOT set.
    first_stored = await store.append(env)
    assert await outbox.pending_count() == 1

    # Publisher restarts and drains the pending row again: EventStore's idempotent append
    # returns the existing event and outbox marks it published cleanly.
    published = await outbox.publish_pending(store, limit=10)
    assert published == 1
    assert await outbox.pending_count() == 0

    replayed = await store.list_stream("workspace:ws-crash")
    assert len(replayed) == 1
    assert replayed[0].event_id == first_stored.event_id
    assert replayed[0].sequence == first_stored.sequence
    await conn.close()


async def test_event_bus_fault_isolation_before_handler_abort_and_concurrent_fanout() -> None:
    """EventBus enforces authoritative before_handlers abort, trigger fault isolation, and fanout."""
    # 1) Authoritative before_handlers failure aborts emission before ANY trigger runs.
    bus_abort = EventBus()
    trigger_ran = False

    async def _bad_auth_sub(_ev: Event) -> None:
        raise RuntimeError("durable log unavailable")

    async def _good_handler(_t: Trigger, _ev: Event) -> None:
        nonlocal trigger_ran
        trigger_ran = True

    bus_abort.subscribe(_bad_auth_sub, before_handlers=True)
    bus_abort.register_handler("ok", _good_handler)
    t_abort = Trigger(name="t-abort", event_types=["ping"], action_type="ok", cooldown_seconds=0.0)
    bus_abort.add_trigger(t_abort)

    with pytest.raises(EventSubscriberFailure):
        await bus_abort.emit(Event(category=EventCategory.SYSTEM, event_type="ping"))
    assert trigger_ran is False
    assert t_abort.fire_count == 0
    assert t_abort.last_fired is None

    # 2) Failing trigger handler does NOT block sibling trigger and NEVER advances its own counts.
    bus_iso = EventBus()
    sibling_calls = 0

    async def _failing_action(_t: Trigger, _ev: Event) -> None:
        raise ValueError("webhook 500")

    async def _sibling_action(_t: Trigger, _ev: Event) -> None:
        nonlocal sibling_calls
        sibling_calls += 1

    bus_iso.register_handler("fail", _failing_action)
    bus_iso.register_handler("succeed", _sibling_action)
    t_fail = Trigger(name="t-fail", event_types=["work"], action_type="fail", cooldown_seconds=0.0)
    t_ok = Trigger(name="t-ok", event_types=["work"], action_type="succeed", cooldown_seconds=0.0)
    t_unhandled = Trigger(name="t-none", event_types=["work"], action_type="missing", cooldown_seconds=0.0)
    bus_iso.add_trigger(t_fail)
    bus_iso.add_trigger(t_ok)
    bus_iso.add_trigger(t_unhandled)

    with pytest.raises(TriggerActionFailure) as exc_info:
        await bus_iso.emit(Event(category=EventCategory.AGENT, event_type="work"))
    assert len(exc_info.value.failures) == 1
    assert exc_info.value.failures[0][0] is t_fail
    assert t_fail.fire_count == 0 and t_fail.last_fired is None
    assert t_unhandled.fire_count == 0 and t_unhandled.last_fired is None
    assert sibling_calls == 1 and t_ok.fire_count == 1 and t_ok.last_fired is not None

    # 3) Concurrent 16-publisher fan-out loses ZERO events across all subscribers.
    bus_conc = EventBus(max_history=200)
    sub_a: list[str] = []
    sub_b: list[str] = []

    async def _rec_a(ev: Event) -> None:
        await asyncio.sleep(0)
        sub_a.append(ev.event_id)

    async def _rec_b(ev: Event) -> None:
        sub_b.append(ev.event_id)

    bus_conc.subscribe(_rec_a)
    bus_conc.subscribe(_rec_b)

    events = [Event(event_id=f"conc-{i:03d}", category=EventCategory.SYSTEM, event_type="tick") for i in range(64)]
    await asyncio.gather(*(bus_conc.emit(ev) for ev in events))
    expected_ids = {ev.event_id for ev in events}
    assert len(sub_a) == 64 and set(sub_a) == expected_ids
    assert len(sub_b) == 64 and set(sub_b) == expected_ids
