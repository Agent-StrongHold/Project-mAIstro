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
import time
from typing import Any

from maistro.observability.metrics import (
    non_terminal_runs,
    oldest_non_terminal_run_age_seconds,
)

logger = logging.getLogger("maistro_server.abandoned_attempt_recovery")

_INTERVAL_S = 10.0
_STOP_TIMEOUT_S = 5.0
_LIMIT = 100
_task: asyncio.Task[None] | None = None
_retry_task: asyncio.Task[None] | None = None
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

#: Maximum time without a successful sweep before firing the distinct
#: ``recovery_no_successful_sweep`` alarm (#2677). Separates a legitimately
#: long-running workload (sweeps succeeding, age high) from a stalled or
#: failing recovery cadence (including startup when every sweep fails and
#: ``oldest_non_terminal_run_age_seconds`` still has no gauge sample).
_NO_SWEEP_ALERT_THRESHOLD_S = _INTERVAL_S * 3

#: Edge-trigger state for the staleness alarm: the warning fires when the
#: threshold is crossed and again only after the gauge has come back under.
_stale_alerting = False

#: Sweep-health tracking for #2677 AC-4: distinguishes a long-running workload
#: under healthy sweeps from no successful sweep (startup / DB outage).
_started_monotonic: float | None = None
_last_successful_sweep_monotonic: float | None = None
_consecutive_sweep_failures = 0
_no_sweep_alerting = False


async def tick_abandoned_attempt_recovery(container: Any, *, limit: int = _LIMIT) -> int:
    """Run one reclaim sweep; log failures so the next tick can retry."""
    global _last_successful_sweep_monotonic, _consecutive_sweep_failures
    from maistro_server.api.system_workers import worker_may_run

    if not await worker_may_run("recovery", "recover_abandoned_attempts"):
        return 0
    recover = getattr(container, "recover_abandoned_attempts", None)
    if recover is None:
        return 0
    result = recover(limit=limit)
    if not inspect.isawaitable(result):
        return 0
    try:
        settled = await result
        _schedule_interrupted_retry(container, limit=limit)
    except asyncio.CancelledError:
        raise
    except Exception:
        _consecutive_sweep_failures += 1
        logger.exception("abandoned_attempt_recovery_tick_failed")
        return 0
    _last_successful_sweep_monotonic = time.monotonic()
    _consecutive_sweep_failures = 0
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
    if threshold_s is None:
        threshold_s = _STALE_ALERT_THRESHOLD_S
    age = _gauge_value(oldest_non_terminal_run_age_seconds)
    if age is None or age < threshold_s:
        if _stale_alerting:
            _stale_alerting = False
            logger.info("recovery_stale_non_terminal_run_cleared")
        return False
    open_runs = _gauge_value(non_terminal_runs)
    sweep_health = (
        "healthy"
        if _last_successful_sweep_monotonic is not None and _consecutive_sweep_failures == 0
        else "no_recent_successful_sweep"
    )
    if not _stale_alerting:
        _stale_alerting = True
        logger.warning(
            "recovery_stale_non_terminal_run "
            "oldest_non_terminal_run_age_seconds=%.1f threshold_seconds=%.1f "
            "non_terminal_runs=%s sweep_health=%s — durable work is non-terminal "
            "past the recovery threshold; the reclaim tick is scheduled but "
            "something it cannot settle is holding the store (#2677)",
            age,
            threshold_s,
            "unknown" if open_runs is None else str(int(open_runs)),
            sweep_health,
        )
    return True


def _sweep_health_status(now: float, threshold_s: float) -> tuple[bool, bool, float]:
    """Return ``(unhealthy, has_ever_succeeded, elapsed_seconds)``."""
    if _last_successful_sweep_monotonic is not None:
        since_last = max(0.0, now - _last_successful_sweep_monotonic)
        unhealthy = since_last >= threshold_s or _consecutive_sweep_failures > 0
        return unhealthy, True, since_last
    since_start = max(0.0, now - _started_monotonic) if _started_monotonic is not None else 0.0
    unhealthy = _consecutive_sweep_failures > 0 or (
        _started_monotonic is not None and since_start >= threshold_s
    )
    return unhealthy, False, since_start


def evaluate_recovery_sweep_health(
    *,
    threshold_s: float | None = None,
    now_monotonic: float | None = None,
) -> bool:
    """Alarm when no recovery sweep has succeeded within ``threshold_s`` (#2677).

    Distinct from :func:`evaluate_recovery_staleness`: a legitimately
    long-running workload produces high ``oldest_non_terminal_run_age_seconds``
    while sweeps continue succeeding, whereas a DB credential outage or stuck
    sweeper leaves no successful sweep (and may leave the staleness gauge
    unpopulated after startup). Startup with no gauge sample stays silent until
    either a sweep fails or ``threshold_s`` elapses without any successful
    sweep. Edge-triggered: warns once per outage, clears on the next healthy
    sweep.
    """
    global _no_sweep_alerting
    resolved_threshold = _NO_SWEEP_ALERT_THRESHOLD_S if threshold_s is None else threshold_s
    now = time.monotonic() if now_monotonic is None else now_monotonic
    unhealthy, has_ever_succeeded, since_last = _sweep_health_status(now, resolved_threshold)

    if not unhealthy:
        if _no_sweep_alerting:
            _no_sweep_alerting = False
            logger.info("recovery_no_successful_sweep_cleared")
        return False
    if not _no_sweep_alerting:
        _no_sweep_alerting = True
        logger.warning(
            "recovery_no_successful_sweep consecutive_failures=%d "
            "has_ever_succeeded=%s elapsed_seconds=%.1f threshold_seconds=%.1f "
            "— abandoned-Attempt recovery has not completed a healthy sweep (#2677)",
            _consecutive_sweep_failures,
            str(has_ever_succeeded).lower(),
            since_last,
            resolved_threshold,
        )
    return True


def _schedule_interrupted_retry(container: Any, *, limit: int) -> None:
    """Start one retry pass without holding the reclaim cadence.

    A retried Run can run for a long time. Awaiting it here would stop the
    next lease sweep, so the pass runs beside the cadence and a second pass
    waits until the first one finishes.
    """
    global _retry_task
    retry = getattr(container, "retry_interrupted_runs", None)
    if not callable(retry):
        return
    if _retry_task is not None and not _retry_task.done():
        return
    retried = retry(limit=limit)
    if not inspect.isawaitable(retried):
        return

    async def _run_retry() -> None:
        try:
            await retried
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("interrupted_run_retry_failed")

    _retry_task = asyncio.create_task(_run_retry(), name="maistro-interrupted-run-retry")


async def _run(container: Any, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await tick_abandoned_attempt_recovery(container)
        try:
            evaluate_recovery_staleness()
            evaluate_recovery_sweep_health()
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
    global _task, _stopping, _started_monotonic
    if _task is not None and not _task.done():
        return True
    _started_monotonic = time.monotonic()
    _stopping = asyncio.Event()
    _task = asyncio.create_task(
        _run(container, _stopping), name="maistro-abandoned-attempt-recovery"
    )
    return not _task.done()


async def _stop_interrupted_retry() -> None:
    """Cancel a retry pass that is still running when the cadence stops."""
    global _retry_task
    task = _retry_task
    if task is None:
        return
    if not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    if _retry_task is task:
        _retry_task = None


async def stop_abandoned_attempt_recovery() -> None:
    """Wake the cadence and join it; cancel a tick that exceeds the deadline."""
    global _task, _stopping, _started_monotonic
    task, stopping = _task, _stopping
    if task is None:
        await _stop_interrupted_retry()
        return

    def clear_join_state() -> None:
        global _task, _stopping, _started_monotonic
        if _task is task:
            _task = _stopping = None
            _started_monotonic = None

    if task.done():
        clear_join_state()
        await _stop_interrupted_retry()
        return
    if stopping is not None:
        stopping.set()
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=_STOP_TIMEOUT_S)
    except asyncio.CancelledError:
        if task.cancelled():
            clear_join_state()
            await _stop_interrupted_retry()
        else:
            # The caller's join was cancelled, not the cadence. Preserve the
            # task handle so a later shutdown can still wait for it.
            raise
    except TimeoutError:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        clear_join_state()
        await _stop_interrupted_retry()
    else:
        clear_join_state()
        await _stop_interrupted_retry()


__all__ = [
    "evaluate_recovery_staleness",
    "evaluate_recovery_sweep_health",
    "start_abandoned_attempt_recovery",
    "stop_abandoned_attempt_recovery",
    "tick_abandoned_attempt_recovery",
]
