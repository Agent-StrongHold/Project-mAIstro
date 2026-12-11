"""Tick ``Container.recover_abandoned_attempts`` for this process (#232, #2677).

``maistro-core`` exposes the sweep as a bounded, idempotent, operator-scheduled
tick and never starts it (ADR-019). Hive already ticks the Container it boots.
This process is the task worker: its ``TaskAttemptExecutor`` writes leased
Attempts, and a lease nobody collects is worse than no lease. The cadence owns
no lifecycle of its own — the Container's Run, Attempt lease and fence decide
what a tick may do.

The interval is deliberately a fraction of the lease TTLs the executors write
(``GRAPH_ATTEMPT_LEASE_TTL`` / ``DEFAULT_TASK_LEASE_TTL``): a worker that dies
mid-Attempt lapses within one TTL, and this loop must reclaim it well inside
that window so a crash never orphans durable RUNNING state (#2677).
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from typing import Any

logger = logging.getLogger("maistro_server.abandoned_attempt_recovery")

_INTERVAL_S = 10.0
_STOP_TIMEOUT_S = 5.0
_LIMIT = 100
_task: asyncio.Task[None] | None = None
_stopping: asyncio.Event | None = None

#: The recovery-visibility alarm (#338, #2677). ``recover_abandoned_attempts``
#: refreshes ``oldest_non_terminal_run_age_seconds`` on every tick; when the
#: oldest non-terminal Run stays older than this threshold while the tick is
#: being scheduled, something the tick cannot settle is holding the store —
#: exactly the 2026-12-04 outage shape (3,220 heartbeats stuck >20m) that
#: nobody was told about because nothing watched the number. The default is
#: the stuck window that incident was measured against. Tuning it down is an
#: operator decision: a legitimately long-lived Run keeps the gauge high, so
#: the threshold must sit above the deployment's normal longest Run.
_STALE_ALERT_THRESHOLD_S = 1200.0

#: Edge-trigger state for the staleness alarm: the warning fires when the
#: threshold is crossed and again only after the gauge has come back under.
_stale_alerting = False


async def tick_abandoned_attempt_recovery(container: Any, *, limit: int = _LIMIT) -> int:
    """Run one reclaim sweep; log failures so the next tick can retry."""
    recover = getattr(container, "recover_abandoned_attempts", None)
    if recover is None:
        return 0
    result = recover(limit=limit)
    if not inspect.isawaitable(result):
        return 0
    try:
        settled = await result
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("abandoned_attempt_recovery_tick_failed")
        return 0
    count = int(settled or 0)
    if count:
        logger.info("abandoned_attempt_recovery settled=%d", count)
    return count


def _gauge_value(gauge: Any) -> float | None:
    """The gauge's single unlabeled sample, or None when nothing set it yet.

    ``None`` is distinct from ``0.0`` on purpose (#325): before the first tick
    no sample exists, and fabricating a zero would publish a health signal the
    process has not measured.
    """
    samples = gauge.collect()
    if not samples:
        return None
    return float(samples[0]["value"])


def evaluate_recovery_staleness(*, threshold_s: float | None = None) -> bool:
    """Alarm when the oldest non-terminal Run ages past ``threshold_s``.

    Reads the gauges ``recover_abandoned_attempts`` refreshes (#338) — never
    the store — so the check is free and cannot fail the tick that fed it.
    Edge-triggered: one warning per crossing, re-armed only when the age comes
    back under the threshold. Returns whether the alarm is active afterwards.
    Missing samples (no tick has run yet) keep the alarm silent rather than
    raising it — an unmeasured deployment is not a stuck one. The threshold
    resolves to the module constant at call time, so an operator or test can
    retune the loop without rebuilding it.
    """
    global _stale_alerting
    from maistro.observability.metrics import (
        non_terminal_runs,
        oldest_non_terminal_run_age_seconds,
    )

    if threshold_s is None:
        threshold_s = _STALE_ALERT_THRESHOLD_S
    age = _gauge_value(oldest_non_terminal_run_age_seconds)
    if age is None or age < threshold_s:
        if _stale_alerting:
            _stale_alerting = False
            logger.info("recovery_stale_non_terminal_run_cleared")
        return False
    open_runs = _gauge_value(non_terminal_runs)
    if not _stale_alerting:
        _stale_alerting = True
        logger.warning(
            "recovery_stale_non_terminal_run "
            "oldest_non_terminal_run_age_seconds=%.1f threshold_seconds=%.1f "
            "non_terminal_runs=%s — durable work is non-terminal past the "
            "recovery threshold; the reclaim tick is scheduled but something "
            "it cannot settle is holding the store (#2677)",
            age,
            threshold_s,
            "unknown" if open_runs is None else str(int(open_runs)),
        )
    return True


async def _run(container: Any, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await tick_abandoned_attempt_recovery(container)
        try:
            evaluate_recovery_staleness()
        except Exception:  # pragma: no cover — the alarm guards, never breaks
            logger.exception("recovery_staleness_check_failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=_INTERVAL_S)


def start_abandoned_attempt_recovery(container: Any) -> bool:
    """Start one process-local sweep. Idempotent. True when the cadence is live.

    The boolean is the composition root's fail-fast (#2677): the caller asserts
    on it, so a future wiring that drops or loses the recovery loop stops
    startup instead of leaving lapsed leases unswept — the deployment-side
    assertion ADR-019 forbids the library from making about itself.
    """
    global _task, _stopping
    if _task is not None and not _task.done():
        return True
    _stopping = asyncio.Event()
    _task = asyncio.create_task(
        _run(container, _stopping), name="maistro-abandoned-attempt-recovery"
    )
    return not _task.done()


async def stop_abandoned_attempt_recovery() -> None:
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
            # The caller's join was cancelled, not the cadence. Preserve the
            # task handle so a later shutdown can still wait for it.
            raise
    except TimeoutError:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        clear_join_state()
    else:
        clear_join_state()


__all__ = [
    "evaluate_recovery_staleness",
    "start_abandoned_attempt_recovery",
    "stop_abandoned_attempt_recovery",
    "tick_abandoned_attempt_recovery",
]
