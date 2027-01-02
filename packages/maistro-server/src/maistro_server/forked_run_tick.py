"""Tick ``Container.recover_queued_fork_runs`` for this process (#3338).

A time-travel fork admits a QUEUED child and starts no work. Until this
cadence existed, no maistro-server process executed that child, so the Run
stayed QUEUED and blocked its parent from completing.

The cadence owns no lifecycle of its own. The durable executor's claim
decides which replica runs a child, and a repeated tick is harmless once
the child has left QUEUED.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from typing import Any

logger = logging.getLogger("maistro_server.forked_run_tick")

_INTERVAL_S = 5.0
_STOP_TIMEOUT_S = 5.0
_LIMIT = 100
_task: asyncio.Task[None] | None = None
_stopping: asyncio.Event | None = None


async def tick_forked_runs(container: Any, *, limit: int = _LIMIT) -> int:
    """Run one forked-Run tick; log failures so the next tick can retry."""
    # Name the methods as attributes. A getattr string is invisible to
    # vulture, which then reports the Container methods as unused.
    recover = (
        container.recover_queued_fork_runs
        if hasattr(container, "recover_queued_fork_runs")
        else None
    )
    resume = container.resume_due_fork_runs if hasattr(container, "resume_due_fork_runs") else None
    recovered = await _call_fork_consumer(recover, limit=limit)
    resumed = await _call_fork_consumer(resume, limit=limit)
    return recovered + resumed


async def _call_fork_consumer(consume: Any, *, limit: int) -> int:
    if consume is None:
        return 0
    result = consume(limit=limit)
    if not inspect.isawaitable(result):
        return 0
    try:
        processed = await result
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("forked_run_tick_failed")
        return 0
    return int(processed or 0)


async def _run(container: Any, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await tick_forked_runs(container)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=_INTERVAL_S)


def start_forked_run_tick(container: Any) -> bool:
    """Start one process-local cadence. Idempotent. True when it is live."""
    global _task, _stopping
    if _task is not None and not _task.done():
        return True
    _stopping = asyncio.Event()
    _task = asyncio.create_task(_run(container, _stopping), name="maistro-forked-run-tick")
    return not _task.done()


async def stop_forked_run_tick() -> None:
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
    "start_forked_run_tick",
    "stop_forked_run_tick",
    "tick_forked_runs",
]
