"""maistro-server ticks the Cleanup worker that expires HITL pauses (#3335)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from maistro_server import hitl_cleanup_tick as cadence
from maistro_server.hitl_cleanup_tick import (
    start_hitl_cleanup_tick,
    stop_hitl_cleanup_tick,
    tick_hitl_cleanup,
)


@pytest.fixture(autouse=True)
async def _tick_stopped() -> Any:
    await stop_hitl_cleanup_tick()
    yield
    await stop_hitl_cleanup_tick()


async def test_tick_calls_the_container_cleanup_expiry() -> None:
    seen: list[int] = []

    class Container:
        async def expire_due_hitl_pauses(self, *, limit: int = 100) -> int:
            seen.append(limit)
            return 2

    assert await tick_hitl_cleanup(Container()) == 2
    assert seen == [cadence._LIMIT]


async def test_tick_logs_failure_and_is_retryable(caplog: pytest.LogCaptureFixture) -> None:
    class Container:
        async def expire_due_hitl_pauses(self, *, limit: int = 100) -> int:
            raise RuntimeError("database unavailable")

    assert await tick_hitl_cleanup(Container()) == 0
    assert "hitl_cleanup_tick_failed" in caplog.text


async def test_container_without_the_tick_is_noop() -> None:
    assert await tick_hitl_cleanup(object()) == 0


async def test_running_tick_settles_expired_pauses_without_an_api_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    reached = asyncio.Event()

    class Container:
        async def expire_due_hitl_pauses(self, *, limit: int = 100) -> int:
            nonlocal calls
            calls += 1
            if calls >= 2:
                reached.set()
            return 1

    monkeypatch.setattr(cadence, "_INTERVAL_S", 0.01)
    assert start_hitl_cleanup_tick(Container())
    await asyncio.wait_for(reached.wait(), timeout=5)
    await stop_hitl_cleanup_tick()
    stopped_at = calls
    await asyncio.sleep(0.05)
    assert calls == stopped_at


async def test_cancelled_tick_propagates_cancellation() -> None:
    class Container:
        async def expire_due_hitl_pauses(self, *, limit: int = 100) -> int:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await tick_hitl_cleanup(Container())


async def test_starting_twice_keeps_one_live_cadence(monkeypatch: pytest.MonkeyPatch) -> None:
    class Container:
        async def expire_due_hitl_pauses(self, *, limit: int = 100) -> int:
            return 0

    monkeypatch.setattr(cadence, "_INTERVAL_S", 0.01)
    assert start_hitl_cleanup_tick(Container())
    assert start_hitl_cleanup_tick(Container())
    await stop_hitl_cleanup_tick()


async def test_sync_tick_result_counts_as_nothing_settled() -> None:
    class Container:
        def expire_due_hitl_pauses(self, *, limit: int = 100) -> int:
            return 7

    assert await tick_hitl_cleanup(Container()) == 0


async def test_stop_clears_a_cadence_that_already_finished() -> None:
    async def finished() -> None:
        return None

    cadence._task = asyncio.create_task(finished())
    await cadence._task
    await stop_hitl_cleanup_tick()
    assert cadence._task is None


class _BlockedContainer:
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def expire_due_hitl_pauses(self, *, limit: int = 100) -> int:
        self.entered.set()
        await self.release.wait()
        return 0


async def test_cancelling_stop_call_leaves_cadence_joinable() -> None:
    container = _BlockedContainer()
    start_hitl_cleanup_tick(container)
    await container.entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    stopper = asyncio.create_task(stop_hitl_cleanup_tick())
    await asyncio.sleep(0)
    stopper.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopper
    assert cadence._task is cadence_task
    container.release.set()
    await asyncio.wait_for(cadence_task, timeout=1)
    assert not cadence_task.cancelled()


async def test_stop_tolerates_cadence_cancellation() -> None:
    container = _BlockedContainer()
    start_hitl_cleanup_tick(container)
    await container.entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    stopper = asyncio.create_task(stop_hitl_cleanup_tick())
    await asyncio.sleep(0)
    cadence_task.cancel()
    await asyncio.wait_for(stopper, timeout=1)
    assert cadence_task.cancelled()
    assert cadence._task is None


async def test_stop_cancels_a_tick_that_outlives_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container = _BlockedContainer()
    start_hitl_cleanup_tick(container)
    await container.entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    monkeypatch.setattr(cadence, "_STOP_TIMEOUT_S", 0.01)
    await asyncio.wait_for(stop_hitl_cleanup_tick(), timeout=2)
    assert cadence_task.cancelled()
    assert cadence._task is None
