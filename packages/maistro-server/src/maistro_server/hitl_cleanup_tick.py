"""Tick the Cleanup worker that expires overdue HITL pauses (#3335).

``maistro-core`` exposes the expiry as a bounded, idempotent tick and never
starts it (ADR-019). Until this cadence existed, the only production caller
was a manual Hive route, so a pause past its stored deadline stayed PAUSED
and could no longer be answered.

The cadence owns no lifecycle of its own. The Cleanup worker identity, the
stored deadline, and the canonical Event identity decide what a tick may do.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from typing import Any

logger = logging.getLogger("maistro_server.hitl_cleanup_tick")

_INTERVAL_S = 5.0
_STOP_TIMEOUT_S = 5.0
_LIMIT = 100
_task: asyncio.Task[None] | None = None
_stopping: asyncio.Event | None = None


async def tick_hitl_cleanup(container: Any, *, limit: int = _LIMIT) -> int:
    """Run one Cleanup expiry tick; log failures so the next tick can retry."""
    expire = getattr(container, "expire_due_hitl_pauses", None)
    if expire is None:
        return 0
    result = expire(limit=limit)
    if not inspect.isawaitable(result):
        return 0
    try:
        settled = await result
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("hitl_cleanup_tick_failed")
        return 0
    return int(settled or 0)


async def _run(container: Any, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await tick_hitl_cleanup(container)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=_INTERVAL_S)


def start_hitl_cleanup_tick(container: Any) -> bool:
    """Start one process-local cadence. Idempotent. True when it is live."""
    global _task, _stopping
    if _task is not None and not _task.done():
        return True
    _stopping = asyncio.Event()
    _task = asyncio.create_task(_run(container, _stopping), name="maistro-hitl-cleanup-tick")
    return not _task.done()


async def stop_hitl_cleanup_tick() -> None:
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
    "start_hitl_cleanup_tick",
    "stop_hitl_cleanup_tick",
    "tick_hitl_cleanup",
]
