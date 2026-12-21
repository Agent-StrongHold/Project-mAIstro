"""Run blocking decision work off the asyncio event loop."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


async def run_with_timeout(
    fn: Callable[[], T],
    *,
    timeout_ms: float,
    loop: asyncio.AbstractEventLoop | None = None,
) -> T:
    """Execute ``fn`` in the default executor with a wall-clock timeout."""
    event_loop = loop or asyncio.get_running_loop()
    return await asyncio.wait_for(
        event_loop.run_in_executor(None, fn),
        timeout=timeout_ms / 1000.0,
    )
