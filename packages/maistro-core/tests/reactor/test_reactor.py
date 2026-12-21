"""SPEC-013: 1kHz Reactor Loop — event-driven runtime.

These tests define the contract for the reactor event loop that replaces
the heartbeat system. All tests should FAIL until the reactor module
is implemented.
"""

from __future__ import annotations

import asyncio
import time
import warnings
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from maistro import reactor as reactor_mod
from maistro.reactor import Reactor


class TestReactorWakeLatency:
    """AC: Reactor loop wakes within 5ms p95 of an event becoming ready."""

    @pytest.mark.asyncio()
    async def test_event_delivery_latency(self) -> None:
        import statistics

        from maistro.reactor import Reactor

        reactor = Reactor()
        latencies: list[float] = []
        received: asyncio.Queue[float] = asyncio.Queue()

        async def timed_handler(event: Any) -> None:
            await received.put(time.monotonic())

        reactor.register_source("test-tick", timed_handler)

        await reactor.start()
        try:
            for _ in range(100):
                emit_time = time.monotonic()
                await reactor.emit("test-tick", {"n": _})
                recv_time = await asyncio.wait_for(received.get(), timeout=1.0)
                latencies.append((recv_time - emit_time) * 1000)

            p95 = statistics.quantiles(latencies, n=20)[18]
            assert p95 < 5.0, f"p95 latency {p95:.1f}ms exceeds 5ms target"
        finally:
            await reactor.stop()


class TestHeartbeatCompatibility:
    """AC: All existing heartbeat behavior works as wall-clock-tick:30m event."""

    @pytest.mark.asyncio()
    async def test_wall_clock_tick_source(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor()
        ticks: list[float] = []

        async def on_tick(event: Any) -> None:
            ticks.append(time.monotonic())

        reactor.register_source("wall-clock-tick:30m", on_tick)
        await reactor.start()

        try:
            reactor.inject_interval("wall-clock-tick:30m", interval=0.1)
            await asyncio.sleep(0.5)
            assert len(ticks) >= 3
        finally:
            await reactor.stop()


class TestQuiescentCPU:
    """AC: Quiescent CPU usage < 1% on typical desktop."""

    @pytest.mark.asyncio()
    async def test_idle_cpu_low(self) -> None:

        from maistro.reactor import Reactor

        reactor = Reactor()
        await reactor.start()

        try:
            await asyncio.sleep(1.0)
            usage = reactor.cpu_usage_fraction()
            assert usage < 0.01, f"CPU usage {usage:.2%} exceeds 1% when idle"
        finally:
            await reactor.stop()


class TestConcurrentEventSources:
    """AC: Multiple event sources can fire concurrently without race conditions."""

    @pytest.mark.asyncio()
    async def test_concurrent_sources(self) -> None:
        import asyncio

        from maistro.reactor import Reactor

        reactor = Reactor()
        results: dict[str, int] = {"a": 0, "b": 0}
        lock = asyncio.Lock()

        async def handler_a(event: Any) -> None:
            async with lock:
                results["a"] += 1

        async def handler_b(event: Any) -> None:
            async with lock:
                results["b"] += 1

        reactor.register_source("source-a", handler_a)
        reactor.register_source("source-b", handler_b)

        await reactor.start()
        try:
            for _ in range(50):
                await reactor.emit("source-a", {})
                await reactor.emit("source-b", {})
            await asyncio.sleep(0.5)

            assert results["a"] == 50
            assert results["b"] == 50
        finally:
            await reactor.stop()


class TestBouncerOnEveryEvent:
    """AC: No event source bypasses the Bouncer."""

    @pytest.mark.asyncio()
    async def test_bouncer_screens_all_events(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor()
        screened: list[dict[str, Any]] = []

        async def bouncer_mock(event: Any) -> bool:
            screened.append(event if isinstance(event, dict) else {"name": str(event)})
            return True

        reactor.set_bouncer(bouncer_mock)

        async def handler(event: Any) -> None:
            pass

        reactor.register_source("test-source", handler)
        await reactor.start()
        try:
            await reactor.emit("test-source", {"payload": "data"})
            await asyncio.sleep(0.1)

            assert len(screened) >= 1
        finally:
            await reactor.stop()

    @pytest.mark.asyncio()
    async def test_bouncer_block_drops_event(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor()
        handled: list[Any] = []

        async def blocking_bouncer(event: Any) -> bool:
            return False

        async def handler(event: Any) -> None:
            handled.append(event)

        reactor.set_bouncer(blocking_bouncer)
        reactor.register_source("blocked-source", handler)

        await reactor.start()
        try:
            await reactor.emit("blocked-source", {"should": "drop"})
            await asyncio.sleep(0.1)

            assert len(handled) == 0
        finally:
            await reactor.stop()


async def _eventually(reactor: Any, sql: str) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for _ in range(50):
        rows = reactor.state_query(sql)
        if rows:
            break
        await asyncio.sleep(0.02)
    return rows


class TestStateSubmitIntegration:
    """AC: All state mutations from handlers go through state.submit() (#1178)."""

    @staticmethod
    def _log_handler(reactor: Any) -> Any:
        async def handler(event: Any) -> None:
            reactor.state_submit(
                lambda conn: conn.execute(
                    "INSERT INTO reactor_log (event_name) VALUES (?)",
                    (event.get("name", "unknown"),),
                )
            )

        return handler

    @pytest.mark.asyncio()
    async def test_handler_writes_through_the_shared_state_writer(self, tmp_path: Path) -> None:
        from maistro.reactor import Reactor
        from maistro.state import State

        state = State(db_path=tmp_path / "custom.db")
        state.open_writer()
        reactor = Reactor(state=state)
        reactor.register_source("log-event", self._log_handler(reactor))
        await reactor.start()
        try:
            await reactor.emit("log-event", {"name": "test-event"})
            await asyncio.sleep(0.2)
            state.flush()

            assert reactor.state_query("SELECT event_name FROM reactor_log") == [("test-event",)]
            reader = state.open_reader()
            try:
                applied = reader.execute(
                    "SELECT name FROM schema_migrations WHERE name = 'reactor_log_001'"
                ).fetchall()
            finally:
                reader.close()
            assert applied == [("reactor_log_001",)]
        finally:
            await reactor.stop()
        # The State belongs to its owner: stopping the reactor must not close it.
        state.submit_sync(lambda conn: conn.execute("INSERT INTO reactor_log VALUES ('after')"))
        state.close()
        assert sorted(p.name for p in tmp_path.iterdir() if p.suffix == ".db") == ["custom.db"]

    @pytest.mark.asyncio()
    async def test_state_submit_routes_through_state_submit(self, tmp_path: Path) -> None:
        from maistro.reactor import Reactor
        from maistro.state import State

        state = State(db_path=tmp_path / "state.db")
        submitted: list[Any] = []
        real_submit = state.submit

        def spy(fn: Any) -> None:
            submitted.append(fn)
            real_submit(fn)

        state.submit = spy  # type: ignore[method-assign]
        reactor = Reactor(state=state)
        await reactor.start()
        try:

            def write(conn: Any) -> None:
                conn.execute("INSERT INTO reactor_log VALUES ('x')")

            reactor.state_submit(write)
            assert submitted == [write]
        finally:
            await reactor.stop()
            state.close()

    def test_the_reactor_names_its_persistence_authority(self, tmp_path: Path) -> None:
        """#1178: the authority the Reactor's state writes land in is the
        canonical `State` it was handed, and a Reactor with no State has no
        persistence authority at all — the difference a health report has to
        be able to state out loud."""
        from maistro.reactor import Reactor
        from maistro.state import State

        state = State(db_path=tmp_path / "state.db")
        try:
            reactor = Reactor(state=state)
            assert reactor.persistence_backend is state
        finally:
            state.close()

        assert Reactor().persistence_backend is None

    @pytest.mark.asyncio()
    async def test_concurrent_reactor_and_persisted_store_writes_never_lock(
        self, tmp_path: Path
    ) -> None:
        from pydantic import BaseModel

        from maistro.reactor import Reactor
        from maistro.state import PersistedStore, State

        class Item(BaseModel):
            n: int

        state = State(db_path=tmp_path / "state.db")
        store = PersistedStore(state)
        store.initialize()
        reactor = Reactor(state=state)
        reactor.register_source("log-event", self._log_handler(reactor))
        await reactor.start()
        iterations = 200
        errors: list[Exception] = []

        def put_all() -> None:
            for i in range(iterations):
                try:
                    store.put("items", str(i), Item(n=i))
                except Exception as exc:
                    errors.append(exc)

        try:
            writer = asyncio.get_running_loop().run_in_executor(None, put_all)
            for i in range(iterations):
                await reactor.emit("log-event", {"name": f"e{i}"})
                await asyncio.sleep(0)
            await writer
            await asyncio.sleep(0.3)
            state.flush()
            rows = reactor.state_query("SELECT COUNT(*) FROM reactor_log")
            items = len(store.list_all("items", Item))
        finally:
            await reactor.stop()
            state.close()
        assert errors == []
        assert rows == [(iterations,)]
        assert items == iterations

    @pytest.mark.asyncio()
    async def test_restart_reads_the_same_reactor_log(self, tmp_path: Path) -> None:
        from maistro.reactor import Reactor
        from maistro.state import State

        db = tmp_path / "state.db"
        first_state = State(db_path=db)
        first = Reactor(state=first_state)
        first.register_source("log-event", self._log_handler(first))
        await first.start()
        await first.emit("log-event", {"name": "before-restart"})
        await asyncio.sleep(0.2)
        await first.stop()
        first_state.flush()
        first_state.close()

        second_state = State(db_path=db)
        second = Reactor(state=second_state)
        await second.start()
        try:
            rows = second.state_query("SELECT event_name FROM reactor_log")
        finally:
            await second.stop()
            second_state.close()
        assert rows == [("before-restart",)]

    @pytest.mark.asyncio()
    async def test_without_state_writes_are_dropped_and_queries_empty(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor()
        await reactor.start()
        try:
            reactor.state_submit(lambda conn: conn.execute("SELECT 1"))
            assert reactor.state_query("SELECT 1") == []
        finally:
            await reactor.stop()

    def test_state_db_path_combined_with_state_is_refused(self, tmp_path: Path) -> None:
        from maistro.reactor import Reactor
        from maistro.state import State

        with pytest.raises(ValueError, match="state_db_path"):
            Reactor(state=State(db_path=tmp_path / "a.db"), state_db_path=str(tmp_path / "b.db"))

    @pytest.mark.asyncio()
    async def test_deprecated_state_db_path_owns_a_single_state_writer(
        self, tmp_path: Path
    ) -> None:
        from maistro.reactor import Reactor

        db_path = tmp_path / "state.db"
        with pytest.warns(DeprecationWarning, match="state_db_path"):
            reactor = Reactor(state_db_path=str(db_path))
        reactor.register_source("log-event", self._log_handler(reactor))
        await reactor.start()
        try:
            await reactor.emit("log-event", {"name": "test-event"})
            rows = await _eventually(reactor, "SELECT * FROM reactor_log")
            assert rows == [("test-event",)]
        finally:
            await reactor.stop()
        # stop() released the State it owned, so nothing is left writing.
        assert reactor.state_query("SELECT * FROM reactor_log") == []

    @pytest.mark.asyncio()
    async def test_deprecated_state_db_path_survives_restart(self, tmp_path: Path) -> None:
        from maistro.reactor import Reactor

        with pytest.warns(DeprecationWarning):
            reactor = Reactor(state_db_path=str(tmp_path / "state.db"))
        reactor.register_source("log-event", self._log_handler(reactor))
        for name in ("first", "second"):
            await reactor.start()
            try:
                await reactor.emit("log-event", {"name": name})
                await asyncio.sleep(0.2)
            finally:
                await reactor.stop()
        await reactor.start()
        try:
            rows = reactor.state_query("SELECT event_name FROM reactor_log ORDER BY rowid")
        finally:
            await reactor.stop()
        assert rows == [("first",), ("second",)]

    @pytest.mark.asyncio()
    async def test_failed_migration_leaves_reactor_stopped(self, tmp_path: Path) -> None:
        from maistro.reactor import Reactor

        unopenable = tmp_path / "is-a-directory"
        unopenable.mkdir()
        with pytest.warns(DeprecationWarning):
            reactor = Reactor(state_db_path=str(unopenable))
        with pytest.raises(Exception):  # noqa: B017 — sqlite3's refusal type is incidental
            await reactor.start()
        assert reactor.is_running is False
        assert reactor.state_query("SELECT 1") == []


class TestHandlerTimeout:
    """AC: Handler return must be <=5ms p95; long work offloaded to worker pool."""

    @pytest.mark.asyncio()
    async def test_slow_handler_does_not_block_loop(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor(handler_timeout_ms=50)
        fast_events: list[float] = []

        async def slow_handler(event: Any) -> None:
            await asyncio.sleep(0.2)

        async def fast_handler(event: Any) -> None:
            fast_events.append(time.monotonic())

        reactor.register_source("slow", slow_handler)
        reactor.register_source("fast", fast_handler)

        await reactor.start()
        try:
            await reactor.emit("slow", {})
            await asyncio.sleep(0.05)
            t0 = time.monotonic()
            await reactor.emit("fast", {})
            await asyncio.sleep(0.1)

            assert len(fast_events) >= 1
            assert (fast_events[0] - t0) < 0.1
        finally:
            await reactor.stop()


class TestFailingHandlerDoesNotCrash:
    """AC: Failing handler does not crash the reactor."""

    @pytest.mark.asyncio()
    async def test_exception_in_handler_continues(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor()
        call_count = {"n": 0}

        async def bad_handler(event: Any) -> None:
            raise RuntimeError("boom")

        async def good_handler(event: Any) -> None:
            call_count["n"] += 1

        reactor.register_source("bad", bad_handler)
        reactor.register_source("good", good_handler)

        await reactor.start()
        try:
            await reactor.emit("bad", {})
            await asyncio.sleep(0.05)
            await reactor.emit("good", {})
            await asyncio.sleep(0.05)

            assert call_count["n"] == 1
            assert reactor.is_running
        finally:
            await reactor.stop()


class TestSIGTERMShutdown:
    """AC: Reactor stops accepting, drains in-flight, cancels remaining, WAL checkpoint."""

    @pytest.mark.asyncio()
    async def test_graceful_shutdown_drains_handlers(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor(grace_period_seconds=2)
        results: list[str] = []

        async def slow_handler(event: Any) -> None:
            await asyncio.sleep(0.3)
            results.append("completed")

        reactor.register_source("drain-test", slow_handler)

        await reactor.start()
        await reactor.emit("drain-test", {})
        await asyncio.sleep(0.05)

        await reactor.stop()

        assert "completed" in results

    @pytest.mark.asyncio()
    async def test_shutdown_cancels_past_grace(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor(grace_period_seconds=0.1)
        results: list[str] = []

        async def very_slow_handler(event: Any) -> None:
            try:
                await asyncio.sleep(10)
                results.append("should_not_reach")
            except asyncio.CancelledError:
                results.append("cancelled")

        reactor.register_source("cancel-test", very_slow_handler)

        await reactor.start()
        await reactor.emit("cancel-test", {})
        await asyncio.sleep(0.05)

        await reactor.stop()

        assert "cancelled" in results
        assert "should_not_reach" not in results


class TestBackpressure:
    """AC: Queue depth > limit -> reactor pauses highest-volume sources."""

    @pytest.mark.asyncio()
    async def test_backpressure_on_overload(self) -> None:
        from maistro.reactor import Reactor

        reactor = Reactor(max_queue_depth=10)

        block_event = asyncio.Event()
        processed: list[int] = []

        async def blocking_handler(event: Any) -> None:
            await block_event.wait()
            processed.append(event.get("n", 0))

        reactor.register_source("high-volume", blocking_handler)

        await reactor.start()
        try:
            for i in range(20):
                await reactor.emit("high-volume", {"n": i})

            alerts = reactor.alerts()
            assert any("REACTOR_BACKPRESSURE" in str(a) for a in alerts)

            block_event.set()
            await asyncio.sleep(0.5)
        finally:
            await reactor.stop()


class TestReactorMutationContracts:
    """Direct behavioral contracts for reactor defaults, lifecycle, CPU math, and loop resilience."""

    def test_defaults_and_deprecated_stacklevel(self, tmp_path: Path) -> None:
        default = Reactor()
        assert default._handler_timeout == 5.0
        assert default._grace_period == 5.0
        assert default._max_queue_depth == 10000
        assert default._last_cpu_sample == (0.0, 0.0)
        assert default._tick_count == 0
        assert Reactor(handler_timeout_ms=250)._handler_timeout == pytest.approx(0.25)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            Reactor(state_db_path=str(tmp_path / "legacy.db"))
        assert len(caught) == 1
        assert issubclass(caught[0].category, DeprecationWarning)
        assert caught[0].filename == __file__

    def test_cpu_usage_fraction_boundaries_and_clamping(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reactor = Reactor()

        # Below 0.01s wall_elapsed returns exact 0.0 without advancing sample
        reactor._last_cpu_sample = (10.0, 2.0)
        monkeypatch.setattr(reactor_mod.time, "monotonic", lambda: 10.005)
        monkeypatch.setattr(reactor_mod.os, "times", lambda: SimpleNamespace(user=2.005))
        assert reactor.cpu_usage_fraction() == 0.0

        # Exact 0.01s boundary (exact in IEEE-754) computes ratio rather than returning 0.0
        reactor._last_cpu_sample = (0.0, 2.0)
        monkeypatch.setattr(reactor_mod.time, "monotonic", lambda: 0.01)
        monkeypatch.setattr(reactor_mod.os, "times", lambda: SimpleNamespace(user=2.005))
        assert reactor.cpu_usage_fraction() == pytest.approx(0.5)

        # General ratio distinguishing -, +, //, %, *, / and clamping to 1.0
        reactor._last_cpu_sample = (4.0, 3.0)
        monkeypatch.setattr(reactor_mod.time, "monotonic", lambda: 15.0)
        monkeypatch.setattr(reactor_mod.os, "times", lambda: SimpleNamespace(user=8.5))
        assert reactor.cpu_usage_fraction() == pytest.approx(0.5)

        reactor._last_cpu_sample = (4.0, 1.0)
        monkeypatch.setattr(reactor_mod.time, "monotonic", lambda: 5.0)
        monkeypatch.setattr(reactor_mod.os, "times", lambda: SimpleNamespace(user=3.0))
        assert reactor.cpu_usage_fraction() == 1.0

    @pytest.mark.asyncio()
    async def test_cancel_intervals_drain_in_flight_and_cancel_loop(self) -> None:
        reactor = Reactor(grace_period_seconds=0.01)

        # _cancel_loop handles None safely and cancels an active task
        await reactor._cancel_loop()
        loop_task = asyncio.create_task(asyncio.sleep(60))
        reactor._loop_task = loop_task
        await reactor._cancel_loop()
        assert loop_task.cancelled()

        # _cancel_intervals cancels and awaits all interval tasks before returning
        interval_task = asyncio.create_task(asyncio.sleep(60))
        reactor._intervals["hb"] = interval_task
        await asyncio.wait_for(reactor._cancel_intervals(), timeout=0.5)
        assert interval_task.done() and interval_task.cancelled()
        assert reactor._intervals == {}

        # _drain_in_flight swallows exceptions during grace gather AND post-cancel gather
        reactor._event_queue = asyncio.Queue()

        async def immediate_fail() -> None:
            raise RuntimeError("grace-boom")

        async def slow_then_fail_on_cancel() -> None:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                raise RuntimeError("post-cancel-boom") from None

        t_fail = asyncio.create_task(immediate_fail())
        t_slow = asyncio.create_task(slow_then_fail_on_cancel())
        await asyncio.sleep(0)
        reactor._in_flight.update({t_fail, t_slow})
        await asyncio.wait_for(reactor._drain_in_flight(), timeout=0.5)
        assert t_slow.done()

    async def _assert_run_handler_and_drain_exceptions(
        self,
        reactor: Reactor,
        orig_wait_for: Any,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # _run_handler exception handling: TimeoutError, CancelledError, generic Exception
        monkeypatch.setattr(reactor_mod.asyncio, "wait_for", orig_wait_for)
        caplog.clear()
        with caplog.at_level("WARNING"):

            async def slow(_d: Any) -> None:
                await asyncio.sleep(1.0)

            await reactor._run_handler("slow", slow, {})
        assert "timed out" in caplog.text

        async def cancel_me(_d: Any) -> None:
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await reactor._run_handler("cancel", cancel_me, {})

        caplog.clear()
        with caplog.at_level("ERROR"):

            async def fail_me(_d: Any) -> None:
                raise ValueError("handler-boom")

            await reactor._run_handler("fail", fail_me, {})
        assert "failed" in caplog.text

        # _drain_in_flight must cancel lingering not-done tasks after wait_for TimeoutError (kills L146-147)
        drain_r = Reactor(grace_period_seconds=0.01)
        drain_r._event_queue = asyncio.Queue()
        done_task = asyncio.create_task(asyncio.sleep(0))
        await done_task
        linger_task = asyncio.create_task(asyncio.sleep(10))
        drain_r._in_flight = {done_task, linger_task}

        async def timeout_without_cancel(coro: Any, timeout: float | None = None) -> Any:
            coro.close() if hasattr(coro, "close") else None
            raise TimeoutError

        monkeypatch.setattr(reactor_mod.asyncio, "wait_for", timeout_without_cancel)
        await drain_r._drain_in_flight()
        monkeypatch.setattr(reactor_mod.asyncio, "wait_for", orig_wait_for)
        assert linger_task.cancelled() is True
        assert done_task.cancelled() is False

    async def _assert_exact_tick_count(self, orig_wait_for: Any) -> None:
        # Exact tick count increment (+1, not +0 or +2)
        counter_reactor = Reactor()
        c_done = asyncio.Event()
        c_seen = 0

        async def on_count(_ev: dict[str, Any]) -> None:
            nonlocal c_seen
            c_seen += 1
            if c_seen == 2:
                c_done.set()

        counter_reactor.register_source("c", on_count)
        await counter_reactor.start()
        try:
            await counter_reactor.emit("c", {})
            await counter_reactor.emit("c", {})
            await orig_wait_for(c_done.wait(), timeout=1.0)
        finally:
            await counter_reactor.stop()
        assert counter_reactor._tick_count == 2

    @pytest.mark.asyncio()
    async def test_interval_payload_loop_continues_and_run_handler_exceptions(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        reactor = Reactor(handler_timeout_ms=20)
        seen_timeouts: list[float | None] = []
        orig_wait_for = asyncio.wait_for

        async def spy_wait_for(aw: Any, timeout: float | None = None) -> Any:
            seen_timeouts.append(timeout)
            return await orig_wait_for(aw, timeout=timeout)

        monkeypatch.setattr(reactor_mod.asyncio, "wait_for", spy_wait_for)

        delivered: list[dict[str, Any]] = []
        done = asyncio.Event()

        async def on_known(event: dict[str, Any]) -> None:
            delivered.append(event)
            if event.get("final"):
                done.set()

        async def bouncer(data: dict[str, Any]) -> bool:
            if data.get("mode") == "reject":
                return False
            if data.get("mode") == "raise":
                raise ValueError("bouncer-boom")
            return True

        reactor.set_bouncer(bouncer)
        reactor.register_source("known", on_known)

        await reactor.start()
        try:
            reactor.inject_interval("known", interval=0.01)
            await reactor.emit("known", {"mode": "reject"})
            await reactor.emit("known", {"mode": "raise"})
            await reactor.emit("unregistered", {"mode": "ok"})
            await reactor.emit("known", {"mode": "ok", "final": True})
            await orig_wait_for(done.wait(), timeout=1.0)
            # Wait briefly for at least one tick event
            for _ in range(30):
                if any("tick" in ev for ev in delivered):
                    break
                await asyncio.sleep(0.01)
        finally:
            await reactor.stop()

        assert any(t == pytest.approx(0.1) for t in seen_timeouts if t is not None)
        assert any(ev == {"tick": True} for ev in delivered)
        assert any(ev.get("final") is True for ev in delivered)
        assert reactor._tick_count >= 4
        await self._assert_exact_tick_count(orig_wait_for)
        await self._assert_run_handler_and_drain_exceptions(
            reactor, orig_wait_for, monkeypatch, caplog
        )
