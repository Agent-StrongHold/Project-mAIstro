"""maistro-server ticks the durable-event loop (#3334).

Nothing in production called ``Container.process_durable_events``, so the
canonical-to-durable-log replay from #2506 and trigger dispatch never ran.
The acceptance lives here: one tick calls the Container, a failing tick is
logged and retried on the next cadence, and a running server drives the tick
on its own without any caller.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from maistro_server import durable_event_tick as cadence
from maistro_server.durable_event_tick import (
    start_durable_event_tick,
    stop_durable_event_tick,
    tick_durable_events,
)


@pytest.fixture(autouse=True)
async def _tick_stopped() -> Any:
    await stop_durable_event_tick()
    yield
    await stop_durable_event_tick()


async def test_tick_calls_the_container_durable_event_loop() -> None:
    seen: list[int] = []

    class Container:
        async def process_durable_events(self, *, limit: int = 100) -> int:
            seen.append(limit)
            return 4

    assert await tick_durable_events(Container()) == 4
    assert seen == [cadence._LIMIT]


async def test_tick_logs_failure_and_is_retryable(caplog: pytest.LogCaptureFixture) -> None:
    class Container:
        async def process_durable_events(self, *, limit: int = 100) -> int:
            raise RuntimeError("database unavailable")

    assert await tick_durable_events(Container()) == 0
    assert "durable_event_tick_failed" in caplog.text


async def test_container_without_the_tick_is_noop() -> None:
    assert await tick_durable_events(object()) == 0


async def test_cancelled_tick_propagates_cancellation() -> None:
    class Container:
        async def process_durable_events(self, *, limit: int = 100) -> int:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await tick_durable_events(Container())


async def test_running_tick_drives_the_container_without_a_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    reached = asyncio.Event()

    class Container:
        async def process_durable_events(self, *, limit: int = 100) -> int:
            nonlocal calls
            calls += 1
            if calls >= 2:
                reached.set()
            return 0

    monkeypatch.setattr(cadence, "_INTERVAL_S", 0.01)
    assert start_durable_event_tick(Container())
    assert start_durable_event_tick(Container()), "starting twice keeps one live cadence"
    await asyncio.wait_for(reached.wait(), timeout=5)
    await stop_durable_event_tick()
    stopped_at = calls
    await asyncio.sleep(0.05)
    assert calls == stopped_at, "a stopped cadence makes no further ticks"
