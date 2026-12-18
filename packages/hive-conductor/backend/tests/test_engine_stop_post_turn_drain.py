"""Conductor shutdown drains deferred post-turn work before the engine stops.

A chat turn returns its response and leaves its outcome and learning writes to
a background task. The lifespan's `stop_engine()` is the shutdown path that owns
the embedded maistro-core runtime, so it is where those writes are awaited: a
stop right after a response must not lose them, and a write that will not
finish must not hold exit open.
"""

from __future__ import annotations

import asyncio
import logging
import pathlib
import sys
from collections.abc import Iterator

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


@pytest.fixture(autouse=True)
def _clean_scheduler(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    import maistro.agents.base as agents_base

    monkeypatch.setattr(agents_base, "_POST_TURN_SEMAPHORE", asyncio.Semaphore(8))
    agents_base._BACKGROUND_TASKS.clear()
    yield
    agents_base._BACKGROUND_TASKS.clear()


async def test_stop_waits_for_a_deferred_write_to_land() -> None:
    from services.engine import EngineService

    from maistro.agents.base import _schedule_post_turn

    events: list[str] = []

    async def deferred_outcome_write() -> None:
        await asyncio.sleep(0.05)
        events.append("outcome_written")

    await _schedule_post_turn(deferred_outcome_write())
    await EngineService().stop()
    events.append("engine_stopped")

    assert events == ["outcome_written", "engine_stopped"]


async def test_stop_is_bounded_when_a_write_never_finishes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import services.engine as engine_module

    from maistro.agents.base import _schedule_post_turn

    monkeypatch.setattr(engine_module, "_POST_TURN_DRAIN_TIMEOUT_S", 0.05)
    events: list[str] = []

    async def stuck_write() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events.append("write_cancelled")
            raise

    await _schedule_post_turn(stuck_write())
    await asyncio.sleep(0)
    with caplog.at_level(logging.WARNING, logger="maistro.agent"):
        await asyncio.wait_for(engine_module.EngineService().stop(), timeout=5)

    assert events == ["write_cancelled"]
    assert any("post_turn_drain_timeout" in r.getMessage() for r in caplog.records)
