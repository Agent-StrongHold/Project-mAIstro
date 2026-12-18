"""The server lifespan drains deferred post-turn work before it flushes and closes.

An agent turn returns its response and leaves its outcome and learning writes
to a background task. The lifespan's shutdown block flushes the usage log and
releases the container, and those writes go through (and record usage on) what
it releases, so the drain has to be a teardown phase of its own, ahead of both:
inside `container.aclose` it would share that phase's single deadline with the
release itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import maistro.agents.base as agents_base
import maistro_server.main as server_main
from maistro_server.main import lifespan

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]


@pytest.fixture(autouse=True)
def _lifespan_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.setattr(server_main, "_start_canvas_job_runner", AsyncMock(return_value=None))
    monkeypatch.setattr(agents_base, "_POST_TURN_SEMAPHORE", asyncio.Semaphore(8))
    agents_base._BACKGROUND_TASKS.clear()
    yield
    agents_base._BACKGROUND_TASKS.clear()


def _stopped_runner() -> MagicMock:
    runner = MagicMock()
    runner.start = AsyncMock()
    runner.stop = AsyncMock()
    return runner


async def _shutdown_with(container: Any) -> None:
    server_logger = MagicMock(ainfo=AsyncMock(), awarning=AsyncMock(), aerror=AsyncMock())
    app = MagicMock()
    app.state = MagicMock()
    with (
        patch("maistro.agents.conductor.run_task"),
        patch("maistro.memory.store.get_engine", return_value=None),
        patch("maistro.memory.store.reset_engine_cache"),
        patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
        patch("maistro_server.main.logger", server_logger),
        patch("maistro_server.main._run_store_pool", AsyncMock(return_value=object())),
        patch(
            "maistro_server.main._build_container",
            AsyncMock(return_value=(container, MagicMock())),
        ),
        patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
    ):
        async with lifespan(app):
            pass


async def test_shutdown_drains_post_turn_work_before_flushing_and_closing() -> None:
    events: list[str] = []

    async def deferred_outcome_write() -> None:
        await asyncio.sleep(0.05)
        events.append("outcome_written")

    await agents_base._schedule_post_turn(deferred_outcome_write())

    container = MagicMock()
    container.run_store = MagicMock(list_by_status=AsyncMock(return_value=[]))
    container.flush_usage_log = AsyncMock(side_effect=lambda: events.append("usage_flushed"))
    container.aclose = AsyncMock(side_effect=lambda: events.append("container_closed"))

    await _shutdown_with(container)

    assert events == ["outcome_written", "usage_flushed", "container_closed"]
