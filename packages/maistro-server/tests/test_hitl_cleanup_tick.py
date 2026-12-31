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
