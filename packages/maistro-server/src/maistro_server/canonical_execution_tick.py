"""Tick canonical execution and recovery for this process (#3381).

``maistro-core`` exposes admitted-Run consumption, parked-Run wakeup, stranded
chat compensation, and durable Graph recovery as bounded, idempotent,
operator-scheduled ticks and never starts them (ADR-019). Hive Conductor is
the process that currently calls them. This cadence is the same caller on
``maistro-server``, so queued Runs start, elapsed waits resume, remote and
harness completions are polled, and crashed Graphs recover with Hive absent.

The cadence owns no lifecycle of its own. The Container's Run, Attempt lease
and fence decide what each tick may do. One failing half does not silence the
others.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from maistro.graph.durable_runs import (
    ScanContinuation,
    poll_external_results,
    recover_queued_graph_runs,
    resume_due_graph_runs,
)
from maistro.runs.model import Run
from maistro.runs.recovery_events import CanonicalRecoveryEventSink
from maistro.runs.sources import SCHEDULE_INPUTS_KEY

logger = logging.getLogger("maistro_server.canonical_execution_tick")

_INTERVAL_S = 10.0
_STOP_TIMEOUT_S = 5.0
_LIMIT = 100
_task: asyncio.Task[None] | None = None
_stopping: asyncio.Event | None = None
_scans: dict[tuple[str, int], ScanContinuation[tuple[str, str]]] = {}


def _scan(seam: str, store: Any) -> ScanContinuation[tuple[str, str]]:
    return _scans.setdefault((seam, id(store)), ScanContinuation())


def _graph_traversal(run: Run) -> bool:
    """Multi-node Graphs and durable-graph Runs. Single-node consumer Runs stay with the admitted-Run tick.

    Hive legacy Graphs and Evolve cycles keep their own recovery owners and
    resolvers. A schedule Run whose configured inputs live outside the durable
    launch snapshot stays QUEUED: checkpoint reconstruction would otherwise
    start different work than was admitted.
    """
    source = run.provenance.get("admission_source")
    if source in {"hive_legacy_dag", "evolve"}:
        return False
    if run.provenance.get(SCHEDULE_INPUTS_KEY):
        return False
    nodes = run.graph.materialize().nodes
    return len(nodes) > 1 or run.provenance.get("executor") == "durable_graph"


def _recovery_events(container: Any) -> CanonicalRecoveryEventSink | None:
    publisher = getattr(container, "canonical_event_publisher", None)
    run_store = getattr(container, "run_store", None)
    if publisher is None or run_store is None:
        return None
    return CanonicalRecoveryEventSink(run_store, publisher)


async def _call(method: Any, *, limit: int) -> int:
    if method is None:
        return 0
    result = method(limit=limit)
    if not inspect.isawaitable(result):
        return 0
    settled = await result
    return int(settled or 0)


async def _may_run(worker_id: str, operation: str) -> bool:
    """Skip this half when the named System worker is paused or unreadable."""
    from maistro_server.api.system_workers import worker_may_run

    return await worker_may_run(worker_id, operation)


async def _recover_graphs(container: Any, *, limit: int) -> int:
    store = getattr(container, "graph_run_store", None)
    run_store = getattr(container, "run_store", None)
    resolver = getattr(container, "node_resolver", None)
    if store is None or run_store is None or resolver is None:
        return 0

    def _resolver(_run: Run) -> Any:
        return resolver()

    events = _recovery_events(container)
    guest_peers = getattr(container, "guest_peers", None)
    harness_adapters = getattr(container, "harness_adapters", None) or {}
    effects = getattr(container, "capability_effects", None)
    polled = 0
    recovered = 0
    resumed = 0
    # Remote and harness completions are recovery ingress for a crashed or
    # parked Graph. A paused Recovery worker leaves those results for a later tick.
    if (guest_peers is not None or harness_adapters) and await _may_run(
        "recovery", "resume_crashed_graphs"
    ):
        polled = await poll_external_results(
            store=store,
            guest_peers=guest_peers,
            harness_adapters=harness_adapters,
            eligible=_graph_traversal,
            limit=limit,
            scan=_scan("poll_external_results", store),
            invocation_store=getattr(effects, "invocation_store", None),
            binding_store=getattr(effects, "bindings", None),
        )
    if await _may_run("recovery", "resume_crashed_graphs"):
        recovered = await recover_queued_graph_runs(
            store=store,
            run_store=run_store,
            node_resolver_factory=_resolver,
            eligible=_graph_traversal,
            events=events,
            limit=limit,
            scan=_scan("recover_queued_graph_runs", run_store),
        )
    if await _may_run("dispatch", "wake_due_graphs"):
        resumed = await resume_due_graph_runs(
            store=store,
            run_store=run_store,
            node_resolver_factory=_resolver,
            eligible=_graph_traversal,
            events=events,
            limit=limit,
            scan=_scan("resume_due_graph_runs", store),
        )
    return polled + recovered + resumed


def _bound(container: Any, name: str) -> Any:
    """Return a named Container tick, or None when this object does not expose it."""
    if not hasattr(container, name):
        return None
    if name == "execute_admitted_runs":
        return container.execute_admitted_runs
    if name == "resume_parked_runs":
        return container.resume_parked_runs
    if name == "recover_stranded_chat_admissions":
        return container.recover_stranded_chat_admissions
    return None


async def _guarded(
    worker_id: str,
    operation: str,
    call: Callable[[], Awaitable[int]],
) -> int:
    if not await _may_run(worker_id, operation):
        return 0
    return await call()


def _halves(container: Any, *, limit: int) -> tuple[tuple[str, Callable[[], Awaitable[int]]], ...]:
    return (
        (
            "admitted_runs",
            lambda: _guarded(
                "dispatch",
                "execute_admitted_runs",
                lambda: _call(_bound(container, "execute_admitted_runs"), limit=limit),
            ),
        ),
        (
            "parked_runs",
            lambda: _guarded(
                "dispatch",
                "resume_parked_runs",
                lambda: _call(_bound(container, "resume_parked_runs"), limit=limit),
            ),
        ),
        (
            "stranded_chat_admissions",
            lambda: _guarded(
                "cleanup",
                "clear_abandoned_admissions",
                lambda: _call(_bound(container, "recover_stranded_chat_admissions"), limit=limit),
            ),
        ),
        ("graph_runs", lambda: _recover_graphs(container, limit=limit)),
    )


async def tick_canonical_execution(container: Any, *, limit: int = _LIMIT) -> int:
    """Run each execution half once. A failing half is logged and the rest continue."""
    settled = 0
    for name, half in _halves(container, limit=limit):
        try:
            settled += await half()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("canonical_execution_%s_tick_failed", name)
    return settled


async def _run(container: Any, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await tick_canonical_execution(container)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=_INTERVAL_S)


def start_canonical_execution_tick(container: Any) -> bool:
    """Start one process-local cadence. Idempotent. True when it is live."""
    global _task, _stopping
    if _task is not None and not _task.done():
        return True
    _stopping = asyncio.Event()
    _task = asyncio.create_task(_run(container, _stopping), name="maistro-canonical-execution-tick")
    return not _task.done()


async def stop_canonical_execution_tick() -> None:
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
    "start_canonical_execution_tick",
    "stop_canonical_execution_tick",
    "tick_canonical_execution",
]
