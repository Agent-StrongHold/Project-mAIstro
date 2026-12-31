"""maistro-server ticks the admitted-Run consumer (#3337)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from maistro_server import admitted_run_tick as cadence
from maistro_server.admitted_run_tick import (
    start_admitted_run_tick,
    stop_admitted_run_tick,
    tick_admitted_runs,
)


@pytest.fixture(autouse=True)
async def _tick_stopped() -> Any:
    await stop_admitted_run_tick()
    yield
    await stop_admitted_run_tick()


async def test_tick_calls_the_container_consumer_and_handoff_settle() -> None:
    seen: list[str] = []

    class Container:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            seen.append(f"execute:{limit}")
            return 3

        async def settle_in_process_handoffs(self, *, limit: int = 100) -> int:
            seen.append(f"settle:{limit}")
            return 1

    assert await tick_admitted_runs(Container()) == 3
    assert seen == [f"execute:{cadence._LIMIT}", f"settle:{cadence._LIMIT}"]


async def test_tick_logs_failure_and_is_retryable(caplog: pytest.LogCaptureFixture) -> None:
    class Container:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            raise RuntimeError("database unavailable")

    assert await tick_admitted_runs(Container()) == 0
    assert "admitted_run_tick_failed" in caplog.text


async def test_container_without_the_tick_is_noop() -> None:
    assert await tick_admitted_runs(object()) == 0


async def test_cancelled_tick_propagates_cancellation() -> None:
    class Container:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await tick_admitted_runs(Container())


async def test_running_tick_drives_the_container_without_a_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    reached = asyncio.Event()

    class Container:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            nonlocal calls
            calls += 1
            if calls >= 2:
                reached.set()
            return 0

        async def settle_in_process_handoffs(self, *, limit: int = 100) -> int:
            return 0

    monkeypatch.setattr(cadence, "_INTERVAL_S", 0.01)
    assert start_admitted_run_tick(Container())
    assert start_admitted_run_tick(Container()), "starting twice keeps one live cadence"
    await asyncio.wait_for(reached.wait(), timeout=5)
    await stop_admitted_run_tick()
    stopped_at = calls
    await asyncio.sleep(0.05)
    assert calls == stopped_at, "a stopped cadence makes no further ticks"
