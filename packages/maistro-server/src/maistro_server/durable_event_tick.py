"""Tick ``Container.process_durable_events`` for this process (#3334).

``maistro-core`` exposes the durable-event loop (ADR-086) as a bounded,
idempotent tick that is safe to run from several replicas at once, and never
starts it (ADR-019). Until this cadence existed, no production process called
it: a canonical Event whose bridge append failed never reached the durable
log, and trigger dispatch waited for a caller that did not exist.

The cadence owns no lifecycle of its own. The Container's consumer-cursor
lease decides which replica does the work on each tick, and the log's
source-id dedupe makes a repeated tick harmless.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from typing import Any

logger = logging.getLogger("maistro_server.durable_event_tick")

_INTERVAL_S = 5.0
_STOP_TIMEOUT_S = 5.0
_LIMIT = 100
_task: asyncio.Task[None] | None = None
_stopping: asyncio.Event | None = None


async def tick_durable_events(container: Any, *, limit: int = _LIMIT) -> int:
    """Run one durable-event tick; log failures so the next tick can retry."""
    from maistro_server.api.system_workers import worker_may_run

    if not await worker_may_run("events", "process_durable_events"):
        return 0
    process = getattr(container, "process_durable_events", None)
    if process is None:
        return 0
    result = process(limit=limit)
    if not inspect.isawaitable(result):
        return 0
    try:
        processed = await result
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("durable_event_tick_failed")
        return 0
    return int(processed or 0)


async def _run(container: Any, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await tick_durable_events(container)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=_INTERVAL_S)


def start_durable_event_tick(container: Any) -> bool:
    """Start one process-local cadence. Idempotent. True when it is live."""
    global _task, _stopping
    if _task is not None and not _task.done():
        return True
    _stopping = asyncio.Event()
    _task = asyncio.create_task(_run(container, _stopping), name="maistro-durable-event-tick")
    return not _task.done()


async def stop_durable_event_tick() -> None:
    """Wake the cadence and join it; cancel a tick that exceeds the deadline."""
    global _task, _stopping
    task, stopping = _task, _stopping
    if task is None:
        return

    def clear_join_state() -> None:
        global _task, _stopping
        if _task is task:
            _task = _stopping = None

    if task.done():
        clear_join_state()
        return
    if stopping is not None:
        stopping.set()
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=_STOP_TIMEOUT_S)
    except asyncio.CancelledError:
        if task.cancelled():
            clear_join_state()
        else:
            raise
    except TimeoutError:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        clear_join_state()
    else:
        clear_join_state()


__all__ = [
    "start_durable_event_tick",
    "stop_durable_event_tick",
    "tick_durable_events",
]
