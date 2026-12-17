from __future__ import annotations

import asyncio
import contextlib
import inspect
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import (
    AcceptedNodeOutcome,
    Attempt,
    AttemptExecutionService,
    AttemptResult,
    AttemptStatus,
    InMemoryRunStore,
    RunExecutionService,
    RunIntegrityError,
    RunStatus,
)
from maistro.runs.execution import (
    PAUSE_AWAITS_HUMAN,
    AttemptExecutionStore,
    ExecutionYielded,
    _LeaseLapse,
)
from maistro.runs.lifecycle import InvalidLifecycleTransition
from maistro.runs.model import CancellationCause
from maistro.runtime import PythonExecutionRuntime, RuntimeDeadlineExceeded
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


class RecordingRuntime(PythonExecutionRuntime):
    def __init__(self) -> None:
        super().__init__()
        self.last_execution_id: str | None = None

    async def execute(
        self,
        work_item: Any,
        execution_context: Any,
        *,
        execution_id: str,
        executor: Any,
        timeout_s: float | None = None,
    ) -> Any:
        self.last_execution_id = execution_id
        return await super().execute(
            work_item,
            execution_context,
            execution_id=execution_id,
            executor=executor,
            timeout_s=timeout_s,
        )


async def _node_run() -> tuple[InMemoryRunStore, str, str]:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-1")
    project = await project_store.create(
        workspace_id="ws-1",
        parent_project_id=root.project_id,
        name="Execution",
    )
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-1",
        project_id=project.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    return store, run.run_id, node_run.node_run_id


def _lease_token(attempt: Attempt) -> str:
    """Fencing token of an Attempt created with a lease in these tests."""
    assert attempt.execution_lease is not None
    return attempt.execution_lease.fencing_token


@pytest.mark.asyncio
async def test_attempt_id_is_runtime_execution_id_and_reconciles_after_terminal_persist() -> None:
    store, run_id, node_run_id = await _node_run()
    runtime = RecordingRuntime()
    reconciled: list[Attempt] = []

    async def reconcile(attempt: Attempt) -> None:
        persisted = await store.list_attempts(node_run_id)
        assert persisted[-1].status is AttemptStatus.COMPLETED
        assert persisted[-1].attempt_id == attempt.attempt_id
        logical = await store.get_node_run(node_run_id)
        assert logical is not None
        assert logical.status is RunStatus.COMPLETED
        reconciled.append(attempt)

    service = AttemptExecutionService(store=store, runtime=runtime, reconciler=reconcile)

    async def executor(work_item: Any, context: Any) -> dict[str, Any]:
        return {"work": work_item, "context": context}

    terminal = await service.execute(
        node_run_id,
        "work",
        {"run": "context"},
        executor=executor,
        executor_id="agent",
    )

    assert terminal.status is AttemptStatus.COMPLETED
    assert terminal.result == {"work": "work", "context": {"run": "context"}}
    assert runtime.last_execution_id == terminal.attempt_id
    assert reconciled == [terminal]

    stored_run = await store.get_run(run_id)
    assert stored_run is not None
    assert stored_run.status is RunStatus.COMPLETED
    assert stored_run.result == terminal.result


@pytest.mark.asyncio
async def test_executor_exception_persists_failed_attempt_and_parks_logical_state() -> None:
    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def executor(_work: Any, _context: Any) -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await service.execute(node_run_id, None, None, executor=executor)

    attempts = await store.list_attempts(node_run_id)
    assert attempts[-1].status is AttemptStatus.FAILED
    assert attempts[-1].error == "boom"

    node_run = await store.get_node_run(node_run_id)
    run = await store.get_run(run_id)
    assert node_run is not None and node_run.status is RunStatus.WAITING
    assert run is not None and run.status is RunStatus.WAITING


@pytest.mark.asyncio
async def test_executor_timeout_is_failed_attempt_not_runtime_timeout() -> None:
    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def executor(_work: Any, _context: Any) -> None:
        raise TimeoutError("provider timed out")

    with pytest.raises(TimeoutError, match="provider timed out"):
        await service.execute(
            node_run_id,
            None,
            None,
            executor=executor,
            timeout_s=1,
        )

    attempts = await store.list_attempts(node_run_id)
    assert attempts[-1].status is AttemptStatus.FAILED
    node_run = await store.get_node_run(node_run_id)
    run = await store.get_run(run_id)
    assert node_run is not None and node_run.status is RunStatus.WAITING
    assert run is not None and run.status is RunStatus.WAITING


@pytest.mark.asyncio
async def test_runtime_deadline_persists_timed_out_attempt_and_parks_logical_state() -> None:
    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def executor(_work: Any, _context: Any) -> None:
        await asyncio.sleep(0.1)

    with pytest.raises(RuntimeDeadlineExceeded):
        await service.execute(
            node_run_id,
            None,
            None,
            executor=executor,
            timeout_s=0.001,
        )

    attempts = await store.list_attempts(node_run_id)
    assert attempts[-1].status is AttemptStatus.TIMED_OUT
    assert attempts[-1].deadline_at is not None
    node_run = await store.get_node_run(node_run_id)
    run = await store.get_run(run_id)
    assert node_run is not None and node_run.status is RunStatus.WAITING
    assert run is not None and run.status is RunStatus.WAITING


@pytest.mark.asyncio
async def test_runtime_cancellation_persists_cancelled_attempt_without_phantom_running() -> None:
    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    started = asyncio.Event()

    async def executor(_work: Any, _context: Any) -> None:
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(service.execute(node_run_id, None, None, executor=executor))
    await started.wait()
    running = await store.list_attempts(node_run_id)
    attempt_id = running[-1].attempt_id

    assert await service.cancel(attempt_id) is True
    with pytest.raises(asyncio.CancelledError):
        await task

    attempts = await store.list_attempts(node_run_id)
    assert attempts[-1].status is AttemptStatus.CANCELLED
    node_run = await store.get_node_run(node_run_id)
    run = await store.get_run(run_id)
    # Terminal, not parked (#230). `service.cancel()` is a request to stop, so
    # the retry decision has been made and it was *don't*. Parked here — which
    # is what this asserted before — left a cancelled turn indistinguishable
    # from a provider outage on any record that counts them.
    assert node_run is not None and node_run.status is RunStatus.CANCELLED
    assert run is not None and run.status is RunStatus.CANCELLED


@pytest.mark.asyncio
async def test_run_cancellation_fences_before_provider_launch() -> None:
    class GateStore(InMemoryRunStore):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.running_transition = asyncio.Event()
            self.release_transition = asyncio.Event()

        async def transition_attempt(
            self, attempt_id: str, target: AttemptStatus, **kwargs: Any
        ) -> Attempt:
            if target is AttemptStatus.RUNNING and not self.running_transition.is_set():
                self.running_transition.set()
                await self.release_transition.wait()
            return await super().transition_attempt(attempt_id, target, **kwargs)

    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-1")
    store = GateStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-1",
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())
    started = asyncio.Event()

    async def executor(_work: Any, _context: Any) -> None:
        started.set()

    running = asyncio.create_task(
        service.execute_node(run.run_id, "node-1", None, None, executor=executor)
    )
    await store.running_transition.wait()
    cancelling = asyncio.create_task(service.cancel_run(run.run_id))
    for _ in range(100):
        current = await store.get_run(run.run_id)
        if current is not None and current.status is RunStatus.CANCELLED:
            break
        await asyncio.sleep(0)
    else:
        raise AssertionError("cancellation did not win the durable fence")
    store.release_transition.set()

    assert (await cancelling).status is RunStatus.CANCELLED
    with pytest.raises(asyncio.CancelledError):
        await running
    assert not started.is_set()
    node_run = (await store.list_node_runs(run.run_id))[-1]
    attempt = (await store.list_attempts(node_run.node_run_id))[0]
    assert attempt.status is AttemptStatus.CANCELLED


@pytest.mark.asyncio
async def test_run_cancellation_fences_a_provider_that_returns_after_cancel() -> None:
    store, run_id, node_run_id = await _node_run()
    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())
    started = asyncio.Event()
    returned_after_cancel = asyncio.Event()

    async def executor(_work: Any, _context: Any) -> str:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            # A provider may acknowledge cancellation only after it has
            # produced a final response. The durable Run fence must still win.
            returned_after_cancel.set()
            return "stale success"
        raise AssertionError("unreachable")

    running = asyncio.create_task(
        service.execute_node(
            run_id,
            "node-1",
            None,
            None,
            executor=executor,
            reconcile_logical=False,
        )
    )
    await started.wait()
    cancelled = await service.cancel_run(run_id)
    again = await service.cancel_run(run_id)

    assert cancelled.status is RunStatus.CANCELLED
    assert again.status is RunStatus.CANCELLED
    assert returned_after_cancel.is_set()
    with pytest.raises(asyncio.CancelledError):
        await running
    attempts = await store.list_attempts(node_run_id)
    assert attempts == []  # execute_node owns a fresh NodeRun, not the fixture one

    node_runs = await store.list_node_runs(run_id)
    assert len(node_runs) == 2
    attempt = (await store.list_attempts(node_runs[-1].node_run_id))[0]
    assert attempt.status is AttemptStatus.CANCELLED
    assert (await store.get_node_run(node_runs[-1].node_run_id)).status is RunStatus.CANCELLED


class _CancelBetweenFenceAndWriteStore:
    """Commit the Run cancellation after the fence read, before the write (#1335).

    `_settle_provider_success` checks the durable Run fence, then writes the
    Attempt -- two awaits, and the existing fence test proves the fence wins
    when cancellation commits before the read. This proxy holds the store the
    service talks to and forces the other interleaving deterministically: the
    first COMPLETED write first persists Run=CANCELLED (cascading the open
    NodeRun, exactly as a real cancellation does), then delegates the write.
    Every other call passes through untouched, so the service and reconciler
    see one store throughout.
    """

    def __init__(self, inner: InMemoryRunStore, run_id: str) -> None:
        self._inner = inner
        self._run_id = run_id
        self.cancelled_before_write = False

    async def transition_attempt(
        self, attempt_id: str, target: AttemptStatus, **kwargs: Any
    ) -> Any:
        if target is AttemptStatus.COMPLETED and not self.cancelled_before_write:
            await self._inner.transition_run(
                self._run_id, RunStatus.CANCELLED, error="execution cancelled"
            )
            self.cancelled_before_write = True
        return await self._inner.transition_attempt(attempt_id, target, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.mark.asyncio
async def test_cancellation_landing_between_the_fence_read_and_the_write_is_refused() -> None:
    """No COMPLETED Attempt may land under a Run the fence saw go CANCELLED (#1335).

    With the store-side guard, the refusal happens at the write: the stale
    success never reaches the durable record, and the executor unwinds with
    the integrity error. Before the guard, this interleaving silently
    returned the COMPLETED Attempt (with `reconcile_logical=False`, nothing
    reconciles to detect it) -- so both the raise and the record below are
    the regression.
    """
    store, run_id, _fixture_node_run_id = await _node_run()
    proxy = _CancelBetweenFenceAndWriteStore(store, run_id)
    service = RunExecutionService(store=proxy, runtime=PythonExecutionRuntime())

    async def executor(_work: Any, _context: Any) -> str:
        return "stale success"

    running = asyncio.create_task(
        service.execute_node(
            run_id,
            "node-1",
            None,
            None,
            executor=executor,
            reconcile_logical=False,
        )
    )
    with pytest.raises(InvalidLifecycleTransition, match="terminal Run"):
        await running
    assert proxy.cancelled_before_write

    cancelled_run = await store.get_run(run_id)
    assert cancelled_run is not None
    assert cancelled_run.status is RunStatus.CANCELLED
    executed = (await store.list_node_runs(run_id))[-1]
    # The cancel cascade settled the logical record; only the physical
    # Attempt's disposition was left unwritten, which is the honest state --
    # a COMPLETED row here would claim work the cancelled Run refused.
    assert executed.status is RunStatus.CANCELLED
    attempt = (await store.list_attempts(executed.node_run_id))[0]
    assert attempt.status is not AttemptStatus.COMPLETED
    assert attempt.status is AttemptStatus.RUNNING


@pytest.mark.asyncio
async def test_failed_attempt_can_retry_same_logical_node_run() -> None:
    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def fail(_work: Any, _context: Any) -> None:
        raise RuntimeError("transient")

    with pytest.raises(RuntimeError, match="transient"):
        await service.execute(node_run_id, None, None, executor=fail)

    parked_node_run = await store.get_node_run(node_run_id)
    parked_run = await store.get_run(run_id)
    assert parked_node_run is not None and parked_node_run.status is RunStatus.WAITING
    assert parked_run is not None and parked_run.status is RunStatus.WAITING

    async def succeed(_work: Any, _context: Any) -> str:
        return "ok"

    second = await service.execute(node_run_id, None, None, executor=succeed)
    attempts = await store.list_attempts(node_run_id)

    assert [attempt.ordinal for attempt in attempts] == [1, 2]
    assert attempts[0].status is AttemptStatus.FAILED
    assert second.status is AttemptStatus.COMPLETED
    assert second.result == "ok"
    completed_node_run = await store.get_node_run(node_run_id)
    resumed_run = await store.get_run(run_id)
    assert completed_node_run is not None and completed_node_run.status is RunStatus.COMPLETED
    assert resumed_run is not None and resumed_run.status is RunStatus.COMPLETED
    assert resumed_run.result == "ok"


@pytest.mark.asyncio
async def test_a_yielded_attempt_is_a_pause_in_the_runtime_metrics_too() -> None:
    """The two records of one event agree (#642).

    `AttemptExecutionService` terminalizes the Attempt as YIELDED, and before
    this the same escape was counted as a failed execution in `RuntimeMetrics`,
    so the physical outcome and the migration-trigger measurement said different
    things about the same pause. This is the end-to-end version of the runtime
    unit tests: it goes through the class the consumer actually raises.
    """
    store, _run_id, node_run_id = await _node_run()
    runtime = PythonExecutionRuntime()
    service = AttemptExecutionService(store=store, runtime=runtime)

    async def pause(_work: Any, _context: Any) -> None:
        raise ExecutionYielded(awaits_human=True)

    terminal = await service.execute(node_run_id, None, None, executor=pause)

    assert terminal.status is AttemptStatus.YIELDED
    metrics = runtime.metrics()
    assert metrics.executions_yielded == 1
    assert metrics.executions_failed == 0
    assert metrics.executions_completed == 0


@pytest.mark.asyncio
async def test_execute_claimed_rejects_attempt_without_lease() -> None:
    from maistro.runs.store import RunIntegrityError

    store, _run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    attempt = Attempt(node_run_id=node_run_id, ordinal=1, runtime_id="test")

    async def executor(_work: Any, _context: Any) -> None:
        return None

    with pytest.raises(RunIntegrityError, match="missing its execution lease"):
        await service.execute_claimed(attempt, None, None, executor=executor)


@pytest.mark.asyncio
async def test_execute_claimed_rejects_terminal_attempt() -> None:
    from datetime import UTC, datetime, timedelta

    from maistro.runs.store import RunIntegrityError

    store, _run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    terminal = Attempt.model_validate(
        {
            **attempt.model_dump(mode="python"),
            "status": AttemptStatus.COMPLETED,
            "finished_at": datetime.now(UTC),
        }
    )

    async def executor(_work: Any, _context: Any) -> None:
        return None

    with pytest.raises(RunIntegrityError, match="requires an active Attempt"):
        await service.execute_claimed(terminal, None, None, executor=executor)


# --- external settlement of a claimed Attempt before Runtime launch --------


@pytest.mark.asyncio
async def test_execute_claimed_rejects_an_attempt_that_disappeared_before_launch() -> None:
    """The pre-launch claim survives only if the record is still there.

    A lease that points at an Attempt id the RunStore no longer has means the
    reclaim sweeper settled the epoch underneath the claim. That is torn
    durable state, not a retryable launch: it must surface as an integrity
    error rather than a Runtime execution nothing can settle.
    """
    from datetime import timedelta

    from maistro.runs.store import RunIntegrityError

    store, _run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    vanished = attempt.model_copy(update={"attempt_id": "attempt-never-was"})

    async def executor(_work: Any, _context: Any) -> None:
        return None

    with pytest.raises(RunIntegrityError, match="attempt-never-was"):
        await service.execute_claimed(vanished, None, None, executor=executor)


@pytest.mark.asyncio
async def test_execute_claimed_yields_to_an_attempt_cancelled_elsewhere() -> None:
    """A persisted CANCELLED verdict is honoured, not re-executed.

    The client-side snapshot still says CREATED (it was claimed before the
    external cancel landed), so the guard that rejects terminal snapshots
    cannot catch this. The store re-read is the only line of defence, and it
    must end the claim as a cancellation — quietly, without a Runtime launch.
    """
    from datetime import timedelta

    store, _run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.CANCELLED,
        error="cancelled by an operator",
        fencing_token=_lease_token(attempt),
    )

    async def executor(_work: Any, _context: Any) -> None:
        return None

    with pytest.raises(asyncio.CancelledError):
        await service.execute_claimed(attempt, None, None, executor=executor)

    persisted = await store.get_attempt(attempt.attempt_id)
    assert persisted is not None
    assert persisted.status is AttemptStatus.CANCELLED


@pytest.mark.asyncio
async def test_execute_claimed_refuses_an_attempt_completed_elsewhere() -> None:
    """A persisted terminal verdict that is not CANCELLED is a disagreement.

    Reconciling a CREATED snapshot against a run the store says COMPLETED
    would mean executing an epoch the durable spine already settled. The
    honest outcome is an integrity error naming the persisted status.
    """
    from datetime import timedelta

    from maistro.runs.store import RunIntegrityError

    store, _run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=_lease_token(attempt),
    )
    await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.COMPLETED,
        result="late success",
        fencing_token=_lease_token(attempt),
    )

    async def executor(_work: Any, _context: Any) -> None:
        return None

    with pytest.raises(RunIntegrityError, match="requires an active Attempt"):
        await service.execute_claimed(attempt, None, None, executor=executor)


@pytest.mark.asyncio
async def test_cancelling_the_claiming_task_stops_the_runtime_task() -> None:
    """Losing the claiming task during the launch window must not leak the Runtime.

    `execute_claimed` is itself a task (the spine claims attempts
    concurrently). The window `_launch_claimed` yields for — while holding the
    launch lock, after the Runtime task exists but before the claim returns —
    is exactly where a cancellation of the claiming task can land. The Runtime
    task it spawned has no owner left, so the unwinding must cancel and drain
    it before the Attempt settles CANCELLED.

    The cancellation is queued ahead of the claim's first step so it is
    delivered at that documented yield: ``Task.cancel()`` on a task parked on
    ``await runtime_task`` pre-cancels the Runtime task itself (the awaited
    future), so the mid-execution window is the one this path owns.
    """
    from datetime import timedelta

    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    await store.transition_run(run_id, RunStatus.QUEUED)
    await store.transition_run(run_id, RunStatus.RUNNING)
    runtime = PythonExecutionRuntime()

    async def executor(_work: Any, _context: Any) -> None:
        await asyncio.Event().wait()

    service = AttemptExecutionService(store=store, runtime=runtime)
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    claiming = asyncio.create_task(service.execute_claimed(attempt, None, None, executor=executor))
    # Land the cancellation inside the launch window's yield, not on the
    # later `await runtime_task` (whose cancellation is routed through the
    # Runtime task by the event loop).
    asyncio.get_running_loop().call_soon(claiming.cancel)
    with pytest.raises(asyncio.CancelledError):
        await claiming

    # The spawned Runtime execution was cancelled and drained, not leaked.
    assert runtime.metrics().executions_cancelled == 1
    persisted = await store.get_attempt(attempt.attempt_id)
    assert persisted is not None
    assert persisted.status is AttemptStatus.CANCELLED
    node_run = await store.get_node_run(node_run_id)
    assert node_run is not None
    assert node_run.status is RunStatus.CANCELLED
    run = await store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.CANCELLED


# --- cancelling a registered (in-process) Attempt --------------------------


@pytest.mark.asyncio
async def test_cancel_registered_reports_no_owner_for_an_unknown_attempt() -> None:
    assert await AttemptExecutionService.cancel_registered("attempt-unknown") is False


@pytest.mark.asyncio
async def test_cancel_registered_evidence_reports_no_owner_for_an_unknown_attempt() -> None:
    """`None` is "not this process's Attempt", distinct from a refused cancel.

    The bool return of `cancel_registered` says "the cancel did not take";
    the receipt logic needs to know whether that is because this process has
    no Runtime handle at all — the case where another worker may still be
    running the try (#1242). An id no service registered answers `None`, not
    `False`.
    """
    assert (
        await AttemptExecutionService.cancel_registered_evidence("attempt-unknown-evidence") is None
    )


@pytest.mark.asyncio
async def test_cancel_registered_evidence_answers_when_the_service_is_the_owner() -> None:
    """A registered owner's evidence is the same bool `cancel_registered` gives.

    The receipt classifier only reaches this probe for tries no enumerate
    covered; when the service IS the registered owner it must still answer —
    a `None` here would silently reclassify a live local try as someone
    else's problem and the receipt would under-report a stop it did prove.
    """
    from datetime import timedelta

    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    await store.transition_run(run_id, RunStatus.QUEUED)
    await store.transition_run(run_id, RunStatus.RUNNING)
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    service._active_services[attempt.attempt_id] = service
    try:
        assert await AttemptExecutionService.cancel_registered_evidence(attempt.attempt_id) is True
        persisted = await store.get_attempt(attempt.attempt_id)
        assert persisted is not None
        assert persisted.status is AttemptStatus.CANCELLED
    finally:
        service._active_services.pop(attempt.attempt_id, None)


@pytest.mark.asyncio
async def test_a_launch_refused_by_the_store_settles_the_attempt_as_cancelled() -> None:
    """A store that refuses the RUNNING write leaves an Attempt that never ran.

    The generic failure path used to ask for FAILED, which the lifecycle forbids
    from CREATED, so `InvalidLifecycleTransition` masked the refusal the caller
    needed to see. Nothing ran, so the truthful terminal state is CANCELLED with
    the refusal as its error; the refusal itself still propagates, and the
    NodeRun parks for a retry decision exactly as a FAILED Attempt would.
    """
    store, run_id, node_run_id = await _node_run()
    executed = False

    class _RefusesLaunch:
        def __init__(self, inner: InMemoryRunStore) -> None:
            self._inner = inner
            self._refused = False

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        async def transition_attempt(self, attempt_id: str, target: Any, **kwargs: Any) -> Any:
            if target is AttemptStatus.RUNNING and not self._refused:
                self._refused = True
                raise RunIntegrityError("launch refused")
            return await self._inner.transition_attempt(attempt_id, target, **kwargs)

    service = AttemptExecutionService(
        store=_RefusesLaunch(store),  # type: ignore[arg-type]
        runtime=PythonExecutionRuntime(),
    )

    async def executor(_work: Any, _context: Any) -> None:
        nonlocal executed
        executed = True

    with pytest.raises(RunIntegrityError, match="launch refused"):
        await service.execute(node_run_id, None, None, executor=executor)

    assert executed is False
    attempts = await store.list_attempts(node_run_id)
    assert attempts[-1].status is AttemptStatus.CANCELLED
    assert attempts[-1].error == "launch refused"

    node_run = await store.get_node_run(node_run_id)
    run = await store.get_run(run_id)
    assert node_run is not None and node_run.status is RunStatus.WAITING
    assert run is not None and run.status is RunStatus.WAITING


@pytest.mark.asyncio
async def test_cancelling_a_claimed_but_unlaunched_attempt_settles_it() -> None:
    """Cancel between the claim and the Runtime launch is a clean pre-launch settle.

    A registered Attempt that is still CREATED has no runtime execution to
    stop, so cancellation skips that leg and terminalizes the Attempt with the
    pre-launch cause, then reconciles the NodeRun and Run to CANCELLED.
    """
    from datetime import timedelta

    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    await store.transition_run(run_id, RunStatus.QUEUED)
    await store.transition_run(run_id, RunStatus.RUNNING)
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    service._active_services[attempt.attempt_id] = service
    try:
        assert await service.cancel_registered(attempt.attempt_id) is True
        persisted = await store.get_attempt(attempt.attempt_id)
        assert persisted is not None
        assert persisted.status is AttemptStatus.CANCELLED
        node_run = await store.get_node_run(node_run_id)
        assert node_run is not None
        assert node_run.status is RunStatus.CANCELLED
        run = await store.get_run(run_id)
        assert run is not None
        assert run.status is RunStatus.CANCELLED

        # An already-CANCELLED registration reports success without redoing work.
        assert await service.cancel_registered(attempt.attempt_id) is True
    finally:
        service._active_services.pop(attempt.attempt_id, None)


@pytest.mark.asyncio
async def test_cancelling_a_registration_whose_record_vanished_is_not_a_cancel() -> None:
    """A registration pointing at a gone record is stale, not cancelled."""
    from datetime import timedelta

    store, _run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    service._active_services["attempt-vanished"] = service
    settled = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    await store.transition_attempt(
        settled.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=_lease_token(settled),
    )
    await store.transition_attempt(
        settled.attempt_id,
        AttemptStatus.COMPLETED,
        result="done",
        fencing_token=_lease_token(settled),
    )
    service._active_services[settled.attempt_id] = service
    try:
        assert await service.cancel_registered("attempt-vanished") is False
        # and a terminal-but-not-cancelled record is likewise left alone
        assert await service.cancel_registered(settled.attempt_id) is False
    finally:
        service._active_services.pop("attempt-vanished", None)
        service._active_services.pop(settled.attempt_id, None)


@pytest.mark.asyncio
async def test_cancelling_an_active_attempt_without_a_lease_is_an_integrity_error() -> None:
    """An active Attempt must be cancellable under its own fencing token.

    An active record with no execution lease cannot be terminalized without
    breaking fencing, so cancellation refuses loudly instead of settling the
    record unaccountably.
    """
    from maistro.runs.store import RunIntegrityError

    store, _run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    attempt = await store.create_attempt(node_run_id, runtime_id="test")
    service._active_services[attempt.attempt_id] = service
    try:
        with pytest.raises(RunIntegrityError, match="missing its execution lease"):
            await service.cancel_registered(attempt.attempt_id)
    finally:
        service._active_services.pop(attempt.attempt_id, None)


# --- cancelling a registered Run -------------------------------------------


@pytest.mark.asyncio
async def test_cancelling_a_registered_run_transitions_a_still_open_run() -> None:
    """`cancel_registered_run_evidence` is the owner-visible leg of cancellation.

    When the Run is not fenced CANCELLED yet (the spine asks for cancellation
    before any fence is written), the owning service must transition it, not
    assume someone else did. The evidence tuple is #1242's contract: the
    owner answer and this process's own signal results come back separately.
    """
    from datetime import timedelta

    store, run_id, node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    await store.transition_run(run_id, RunStatus.QUEUED)
    await store.transition_run(run_id, RunStatus.RUNNING)
    attempt = await store.create_attempt(
        node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    service._active_services[attempt.attempt_id] = service
    try:
        owners, signals = await AttemptExecutionService.cancel_registered_run_evidence(run_id)
        assert owners is True
        # The try was created but never launched through the runtime, so the
        # signal could not reach it: the evidence says False rather than
        # claiming a physical stop nobody observed (#1242).
        assert signals == {attempt.attempt_id: False}
        run = await store.get_run(run_id)
        assert run is not None
        assert run.status is RunStatus.CANCELLED
    finally:
        service._active_services.pop(attempt.attempt_id, None)


@pytest.mark.asyncio
async def test_cancelling_a_local_run_for_a_missing_run_is_an_integrity_error() -> None:
    """A Run that vanishes mid-cancel is torn state, not a clean no-op.

    `_active_run_attempts` still sees the Run's rows; `get_run` no longer
    does. That gap must surface as an integrity error rather than an
    assumed CANCELLED.
    """
    from maistro.runs.store import InMemoryRunStore, RunIntegrityError

    class _VanishedRunStore(InMemoryRunStore):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)  # type: ignore[arg-type]
            self._vanished_run_id: str | None = None

        async def get_run(self, run_id: str):
            if run_id == self._vanished_run_id:
                return None
            return await super().get_run(run_id)

    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-1")
    torn = _VanishedRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-1",
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await torn.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    torn._vanished_run_id = run.run_id
    service = AttemptExecutionService(store=torn, runtime=PythonExecutionRuntime())
    with pytest.raises(RunIntegrityError, match="does not exist"):
        await service._cancel_local_run(run.run_id)


@pytest.mark.asyncio
async def test_terminalizing_an_attempt_that_disappeared_mid_execution_is_an_integrity_error() -> (
    None
):
    from maistro.runs.store import RunIntegrityError

    store, _run_id, _node_run_id = await _node_run()
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    with pytest.raises(RunIntegrityError, match="disappeared during execution"):
        await service._terminalize_if_open(
            "attempt-ghost", AttemptStatus.FAILED, fencing_token="token-1"
        )


class _PrelaunchRaceStore(InMemoryRunStore):
    """Another authority wins between the openness check and the compensate call.

    The winner's transition lands inside `compensate_unlaunched_attempt` — the
    exact interleaving the CREATED prelaunch refusal handler exists for. A
    ``vanish`` prime instead models the row disappearing after the refusal,
    which the handler must report as torn state rather than dereference.
    """

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.winner: AttemptStatus | None = None
        self._vanish_after_refusal = False
        self._refused = False

    def prime_vanish_after_refusal(self) -> None:
        self._vanish_after_refusal = True

    async def compensate_unlaunched_attempt(
        self, attempt_id: str, *, fencing_token: str, **kwargs: object
    ) -> Attempt:
        self._refused = True
        if self.winner is not None:
            await super().transition_attempt(attempt_id, self.winner, fencing_token=fencing_token)
        if self._vanish_after_refusal:
            raise InvalidLifecycleTransition("the prelaunch row was pulled underneath us")
        return await super().compensate_unlaunched_attempt(
            attempt_id, fencing_token=fencing_token, **kwargs
        )

    async def get_attempt(self, attempt_id: str, **kwargs: object) -> Any:
        # After the refusal, a vanished row stays vanished: whatever looks the
        # Attempt up now finds nothing, the way a concurrent terminalizer's
        # delete would leave it.
        if self._refused and self._vanish_after_refusal:
            return None
        return await super().get_attempt(attempt_id, **kwargs)


@pytest.mark.asyncio
async def test_a_requested_cancelled_prelaunch_settle_never_routes_through_the_seam() -> None:
    """A requested stop (CancelledError) on a CREATED Attempt stays REQUESTED (#2369).

    The executor feeds `_failure_disposition(CancelledError)` — status CANCELLED
    — into `_terminalize_if_open`. The prelaunch seam must fire only for a
    non-requested failure (status is not CANCELLED); a requested stop of
    never-launched work takes the ordinary terminalize path: CANCELLED with no
    RECOVERED stamp, still CREATED-unstarted, and this caller owns the
    settle. Routing it through `compensate_unlaunched_attempt` would turn an
    operator's decision into a crash-recovery artefact and park the node for
    a retry nobody asked for.
    """
    store, service, attempt, token = await _prelaunch_rig()

    settled, owned = await service._terminalize_if_open(
        attempt.attempt_id, AttemptStatus.CANCELLED, fencing_token=token
    )

    assert owned is True
    assert settled.status is AttemptStatus.CANCELLED
    assert settled.cancellation_cause is not CancellationCause.RECOVERED
    assert settled.started_at is None
    assert settled.finished_at is not None
    reopened = await store.get_attempt(attempt.attempt_id)
    assert reopened is not None
    assert reopened.cancellation_cause is None
    # The overridden store marks every seam call: zero means the guard held.
    assert store._refused is False


async def _prelaunch_rig() -> tuple[_PrelaunchRaceStore, AttemptExecutionService, Attempt, str]:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-1")
    project = await project_store.create(
        workspace_id="ws-1", parent_project_id=root.project_id, name="Execution"
    )
    store = _PrelaunchRaceStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-1",
        project_id=project.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())
    attempt = await store.create_attempt(
        node_run.node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    assert attempt.execution_lease is not None
    return store, service, attempt, attempt.execution_lease.fencing_token


@pytest.mark.asyncio
async def test_prelaunch_compensation_losing_to_a_running_winner_reraises() -> None:
    """A launch that lands mid-failure owns the Attempt.

    Its RUNNING write must not be rewritten into CANCELLED+RECOVERED by this
    caller's late error: the refusal propagates and the row stays RUNNING with
    no cause stamped.
    """
    store, service, attempt, token = await _prelaunch_rig()
    store.winner = AttemptStatus.RUNNING

    with pytest.raises(InvalidLifecycleTransition):
        await service._terminalize_if_open(
            attempt.attempt_id, AttemptStatus.FAILED, fencing_token=token
        )

    reopened = await store.get_attempt(attempt.attempt_id)
    assert reopened is not None
    assert reopened.status is AttemptStatus.RUNNING
    assert reopened.cancellation_cause is None


@pytest.mark.asyncio
async def test_prelaunch_compensation_losing_to_a_terminal_winner_reports_it() -> None:
    """A concurrent canceller won: report its Attempt instead of raising.

    `False` — this caller did not settle the row, so it must not reconcile
    the row either (ADR-082526-b36a); the requested winner keeps its cause.
    """
    store, service, attempt, token = await _prelaunch_rig()
    store.winner = AttemptStatus.CANCELLED

    settled, owned = await service._terminalize_if_open(
        attempt.attempt_id, AttemptStatus.FAILED, fencing_token=token
    )

    assert owned is False
    assert settled.status is AttemptStatus.CANCELLED
    assert settled.cancellation_cause is None


@pytest.mark.asyncio
async def test_prelaunch_compensation_on_a_vanished_attempt_is_an_integrity_error() -> None:
    """Refused, and then the row is gone: torn state, not a clean outcome."""
    store, service, attempt, token = await _prelaunch_rig()
    store.prime_vanish_after_refusal()

    with pytest.raises(RunIntegrityError, match="disappeared during prelaunch compensation"):
        await service._terminalize_if_open(
            attempt.attempt_id, AttemptStatus.FAILED, fencing_token=token
        )


# --- settled NodeRun cleanup when a Run is cancelled ------------------------


@pytest.mark.asyncio
async def test_run_cancellation_settles_queue_only_node_runs() -> None:
    """Cancellation sweeps exactly the NodeRuns that have nothing left running.

    Three shapes under one cancelled Run: a terminal NodeRun (left as is), a
    NodeRun with a live Attempt (left for its owner), and a NodeRun whose only
    Attempt settled while the NodeRun never re-opened (transitions CANCELLED).
    """
    from datetime import timedelta

    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-1")
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-1",
        project_id=root.project_id,
        name="Three nodes",
        nodes=[
            Node(node_id="node-1", node_type="agent"),
            Node(node_id="node-2", node_type="agent"),
            Node(node_id="node-3", node_type="agent"),
        ],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    queue_only = await store.create_node_run(run.run_id, node_id="node-1")
    with_live_attempt = await store.create_node_run(run.run_id, node_id="node-2")
    already_terminal = await store.create_node_run(run.run_id, node_id="node-3")

    settled = await store.create_attempt(
        queue_only.node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    await store.transition_attempt(
        settled.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=_lease_token(settled),
    )
    await store.transition_attempt(
        settled.attempt_id,
        AttemptStatus.COMPLETED,
        result="done",
        fencing_token=_lease_token(settled),
    )

    live = await store.create_attempt(
        with_live_attempt.node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    await store.transition_attempt(
        live.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=_lease_token(live),
    )

    await store.transition_node_run(already_terminal.node_run_id, RunStatus.CANCELLED)

    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())
    cancelled = await service.cancel_run(run.run_id)
    assert cancelled.status is RunStatus.CANCELLED

    # The in-memory Run fence cascades CANCELLED to every non-terminal
    # NodeRun, so all three land CANCELLED; the live Attempt itself is left
    # to the durable reclaim sweeper that owns its epoch.
    for node_run_id in (
        queue_only.node_run_id,
        with_live_attempt.node_run_id,
        already_terminal.node_run_id,
    ):
        after = await store.get_node_run(node_run_id)
        assert after is not None
        assert after.status is RunStatus.CANCELLED
    live_attempt = await store.get_attempt(live.attempt_id)
    assert live_attempt is not None
    assert live_attempt.status is AttemptStatus.RUNNING


@pytest.mark.asyncio
async def test_cancel_settled_node_runs_sweeps_exactly_the_queue_only_nodes() -> None:
    """The sweep's own contract, exercised before any Run fence can cascade.

    `RunExecutionService.cancel_run` fences the Run first and the in-memory
    fence already cascades, so this unit call is what pins the sweep itself:
    skip terminal NodeRuns, skip anything with a live Attempt, settle the
    rest as CANCELLED.
    """
    from datetime import timedelta

    from maistro.runs.execution import _cancel_settled_node_runs

    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-1")
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-1",
        project_id=root.project_id,
        name="Three nodes",
        nodes=[
            Node(node_id="node-1", node_type="agent"),
            Node(node_id="node-2", node_type="agent"),
            Node(node_id="node-3", node_type="agent"),
        ],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    # Order puts already_terminal first, with_live_attempt second, and queue_only last so
    # both `continue` guards in _cancel_settled_node_runs cannot degenerate into `break`.
    already_terminal = await store.create_node_run(run.run_id, node_id="node-1")
    with_live_attempt = await store.create_node_run(run.run_id, node_id="node-2")
    queue_only = await store.create_node_run(run.run_id, node_id="node-3")

    settled = await store.create_attempt(
        queue_only.node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    await store.transition_attempt(
        settled.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=_lease_token(settled),
    )
    await store.transition_attempt(
        settled.attempt_id,
        AttemptStatus.COMPLETED,
        result="done",
        fencing_token=_lease_token(settled),
    )

    live = await store.create_attempt(
        with_live_attempt.node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    await store.transition_attempt(
        live.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=_lease_token(live),
    )

    await store.transition_node_run(already_terminal.node_run_id, RunStatus.CANCELLED)

    await _cancel_settled_node_runs(store, run.run_id)

    queue_only_after = await store.get_node_run(queue_only.node_run_id)
    assert queue_only_after is not None
    assert queue_only_after.status is RunStatus.CANCELLED
    live_after = await store.get_node_run(with_live_attempt.node_run_id)
    assert live_after is not None
    assert live_after.status is not RunStatus.CANCELLED
    terminal_after = await store.get_node_run(already_terminal.node_run_id)
    assert terminal_after is not None
    assert terminal_after.status is RunStatus.CANCELLED


def test_execution_yielded_and_keyword_only_signatures() -> None:
    default_yield = ExecutionYielded()
    assert default_yield.awaits_human is False
    assert default_yield.evidence is None
    assert default_yield.as_result() == {PAUSE_AWAITS_HUMAN: False}

    scalar_yield = ExecutionYielded(awaits_human=True, evidence="waiting")
    assert scalar_yield.as_result() == {PAUSE_AWAITS_HUMAN: True, "evidence": "waiting"}

    with pytest.raises(TypeError):
        ExecutionYielded(True)  # type: ignore[misc]

    kw_targets: list[tuple[Any, str]] = [
        (ExecutionYielded.__init__, "awaits_human"),
        (AttemptExecutionStore.create_attempt, "runtime_id"),
        (AttemptExecutionStore.renew_lease, "fencing_token"),
        (AttemptExecutionStore.transition_attempt, "at"),
        (AttemptExecutionService.__init__, "store"),
        (AttemptExecutionService.execute, "executor"),
        (AttemptExecutionService.execute_claimed, "executor"),
        (AttemptExecutionService._settle_provider_success, "fencing_token"),
        (AttemptExecutionService._claim_active_attempt, "token"),
        (AttemptExecutionService._launch_claimed, "executor"),
        (AttemptExecutionService._reject_unaccepted_completion, "prior_completion_accepted"),
        (AttemptExecutionService._terminalize_if_open, "fencing_token"),
        (AttemptExecutionService._terminalize, "fencing_token"),
        (AttemptExecutionService._reconcile, "cancellation"),
    ]
    for fn, param in kw_targets:
        assert inspect.signature(fn).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY, (
            f"{fn} param {param} must remain keyword-only"
        )


def test_service_lease_ttl_validation_boundaries() -> None:
    store = InMemoryRunStore(project_store=InMemoryProjectScopeStore())
    runtime = PythonExecutionRuntime()
    for bad_ttl in (timedelta(0), timedelta(seconds=-1), timedelta(seconds=-5)):
        with pytest.raises(ValueError, match="lease_ttl must be positive"):
            AttemptExecutionService(store=store, runtime=runtime, lease_ttl=bad_ttl)

    # Smallest positive TTL (< timedelta(1)) is accepted.
    svc_small = AttemptExecutionService(
        store=store, runtime=runtime, lease_ttl=timedelta(microseconds=1)
    )
    assert svc_small._lease_ttl == timedelta(microseconds=1)
    svc_none = AttemptExecutionService(store=store, runtime=runtime, lease_ttl=None)
    assert svc_none._start_heartbeat("att-1", "tok-1", None, _LeaseLapse()) is None  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_heartbeat_stop_never_raises_into_the_caller_and_leaves_the_work_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stopping a heartbeat whose loops fail during cleanup is silent and idempotent.

    Both the renewal loop and the deadline watchdog park in `asyncio.sleep`;
    the patched sleep raises when cancelled, so `stop()` sees two tasks that
    end in an arbitrary exception. The executor calls `_stop_heartbeat` on its
    own settle path, so none of that may reach it, and stopping must neither
    renew, trip the lapse, nor cancel the runtime work it was guarding.
    """
    real_sleep = asyncio.sleep
    parked = 0

    async def _sleep_that_fails_its_cleanup(_delay: float) -> None:
        nonlocal parked
        parked += 1
        try:
            await real_sleep(3600)
        except asyncio.CancelledError:
            raise RuntimeError("cleanup boom") from None

    renewals: list[str] = []

    class _RecordingStore:
        async def renew_lease(self, attempt_id: str, *, fencing_token: str, ttl: timedelta) -> None:
            renewals.append(attempt_id)

    svc = AttemptExecutionService(
        store=_RecordingStore(),  # type: ignore[arg-type]
        runtime=PythonExecutionRuntime(),
        lease_ttl=timedelta(seconds=10),
    )
    runtime_task = asyncio.create_task(real_sleep(3600))
    lapse = _LeaseLapse()
    monkeypatch.setattr(asyncio, "sleep", _sleep_that_fails_its_cleanup)
    try:
        heartbeat = svc._start_heartbeat("att-hb", "tok-hb", runtime_task, lapse)
        assert heartbeat is not None
        for _ in range(100):
            if parked == 2:
                break
            await real_sleep(0)
        assert parked == 2, "the renewal loop and the watchdog must both be waiting"

        await asyncio.wait_for(AttemptExecutionService._stop_heartbeat(heartbeat), timeout=5)
        await asyncio.wait_for(AttemptExecutionService._stop_heartbeat(heartbeat), timeout=5)
        await AttemptExecutionService._stop_heartbeat(None)

        still_running = {task for task in asyncio.all_tasks() if not task.done()}
        assert still_running == {asyncio.current_task(), runtime_task}, (
            "stop() must finish both heartbeat loops and nothing else"
        )
        assert renewals == []
        assert lapse.triggered is False
        assert not runtime_task.done(), "stopping the heartbeat must not cancel the work"
    finally:
        monkeypatch.undo()
        await AttemptExecutionService._cancel_unfinished_runtime(runtime_task)


@pytest.mark.asyncio
async def test_timeout_validation_deadline_and_launch_sleep_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-to")
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-to",
        project_id=root.project_id,
        name="Timeout",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    svc = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def _ok(_wi: Any, _ctx: Any) -> dict[str, Any]:
        return {"ok": True}

    for bad_timeout in (0, -0.5, -2.0):
        with pytest.raises(ValueError, match="timeout_s must be > 0"):
            await svc.execute(node_run.node_run_id, "w", {}, executor=_ok, timeout_s=bad_timeout)

    sleep_args: list[float] = []
    real_sleep = asyncio.sleep

    async def _spy_sleep(delay: float) -> None:
        sleep_args.append(delay)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _spy_sleep)
    before = datetime.now(UTC)
    attempt = await svc.execute(node_run.node_run_id, "w", {}, executor=_ok, timeout_s=5.0)
    assert attempt.deadline_at is not None
    assert attempt.deadline_at > before
    assert 0 in sleep_args


@pytest.mark.asyncio
async def test_unaccepted_completion_cancelled_ignored_accepted_and_override() -> None:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-acc")
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-acc",
        project_id=root.project_id,
        name="Accept",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    svc = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    # A CANCELLED attempt alone must not be mistaken for an unaccepted COMPLETED attempt.
    cancelled_att = await store.create_attempt(
        node_run.node_run_id, runtime_id="test", lease_holder="test"
    )
    await store.transition_attempt(
        cancelled_att.attempt_id,
        AttemptStatus.CANCELLED,
        fencing_token=_lease_token(cancelled_att),
    )
    await svc._reject_unaccepted_completion(node_run.node_run_id)

    async def _ok(_wi: Any, _ctx: Any) -> dict[str, Any]:
        return {"nested": [1]}

    # Deferred completion leaves accepted_outcome None -> default redispatch fails.
    first = await svc.execute(node_run.node_run_id, "w", {}, executor=_ok, reconcile_logical=False)
    assert (await store.get_node_run(node_run.node_run_id)).status is RunStatus.RUNNING  # type: ignore[union-attr]
    with pytest.raises(RunIntegrityError, match="awaits domain acceptance"):
        await svc.execute(node_run.node_run_id, "w", {}, executor=_ok)

    # Escape hatch prior_completion_accepted=True permits redispatch.
    second = await svc.execute(
        node_run.node_run_id,
        "w",
        {},
        executor=_ok,
        reconcile_logical=False,
        prior_completion_accepted=True,
    )
    assert second.attempt_id != first.attempt_id

    # Once accepted_outcome is persisted, default _reject_unaccepted_completion returns cleanly.
    await svc.accept_outcome(
        AcceptedNodeOutcome(
            node_run_id=node_run.node_run_id,
            attempt_result=AttemptResult.from_attempt(second),
            logical_status=RunStatus.COMPLETED,
        )
    )
    await svc._reject_unaccepted_completion(node_run.node_run_id)


@pytest.mark.asyncio
async def test_execute_claimed_running_attempt_yield_settled_false_and_deep_copy_reconciler() -> (
    None
):
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-claim")
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-claim",
        project_id=root.project_id,
        name="Claim",
        nodes=[
            Node(node_id="n1", node_type="agent"),
            Node(node_id="n2", node_type="agent"),
            Node(node_id="n3", node_type="agent"),
        ],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    n1 = await store.create_node_run(run.run_id, node_id="n1")
    n2 = await store.create_node_run(run.run_id, node_id="n2")
    n3 = await store.create_node_run(run.run_id, node_id="n3")

    reconciled_ids: list[str] = []

    async def _reconciler(att: Attempt) -> None:
        reconciled_ids.append(att.attempt_id)
        if isinstance(att.result, dict) and isinstance(att.result.get("nested"), list):
            att.result["nested"].append(999)

    svc = AttemptExecutionService(
        store=store, runtime=PythonExecutionRuntime(), reconciler=_reconciler
    )

    # Already-RUNNING attempt passed to execute_claimed (kills L547 `>= CREATED`) + deep copy check (kills L776).
    running_att = await store.create_attempt(n1.node_run_id, runtime_id="test", lease_holder="test")
    await svc._lifecycle.prepare_execution(n1.node_run_id)
    running_att = await store.transition_attempt(
        running_att.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=_lease_token(running_att),
    )

    async def _nested(_wi: Any, _ctx: Any) -> dict[str, Any]:
        return {"nested": [1]}

    done_att = await svc.execute_claimed(running_att, "w", {}, executor=_nested)
    assert done_att.status is AttemptStatus.COMPLETED
    assert done_att.result == {"nested": [1]}
    assert reconciled_ids == [running_att.attempt_id]
    assert (await store.get_node_run(n1.node_run_id)).status is RunStatus.COMPLETED  # type: ignore[union-attr]

    # Yield when attempt was already externally terminalized (settled=False): reconciler NOT called!
    reconciled_ids.clear()
    ext_att = await store.create_attempt(n2.node_run_id, runtime_id="test", lease_holder="test")

    async def _yield_after_external_cancel(_wi: Any, _ctx: Any) -> Any:
        await store.transition_attempt(
            ext_att.attempt_id,
            AttemptStatus.CANCELLED,
            fencing_token=_lease_token(ext_att),
        )
        raise ExecutionYielded(awaits_human=True)

    yielded = await svc.execute_claimed(ext_att, "w", {}, executor=_yield_after_external_cancel)
    assert yielded.status is AttemptStatus.CANCELLED
    assert reconciled_ids == []

    # Exception when runtime_task is NOT done cancels runtime_task (kills L467 delete not).
    cancelled_runtime_task = False

    class _SlowCancelRuntime(PythonExecutionRuntime):
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            nonlocal cancelled_runtime_task
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled_runtime_task = True
                raise

    slow_svc = AttemptExecutionService(store=store, runtime=_SlowCancelRuntime())
    n3_att = await store.create_attempt(n3.node_run_id, runtime_id="test", lease_holder="test")
    outer = asyncio.create_task(slow_svc.execute_claimed(n3_att, "w", {}, executor=_nested))
    await asyncio.sleep(0.02)
    outer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer
    assert cancelled_runtime_task is True


@pytest.mark.asyncio
async def test_settle_provider_success_fence_settled_and_missing_node_or_run() -> None:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-fence")
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id="ws-fence",
        project_id=root.project_id,
        name="Fence",
        nodes=[
            Node(node_id="n1", node_type="agent"),
            Node(node_id="n2", node_type="agent"),
        ],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    n1 = await store.create_node_run(run.run_id, node_id="n1")
    n2 = await store.create_node_run(run.run_id, node_id="n2")

    reconciled: list[str] = []

    async def _rec(att: Attempt) -> None:
        reconciled.append(att.attempt_id)

    svc = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), reconciler=_rec)

    # Open attempt under CANCELLED Run -> settled=True -> reconciler called & CancelledError raised.
    att1 = await store.create_attempt(n1.node_run_id, runtime_id="test", lease_holder="test")
    att1 = await store.transition_attempt(
        att1.attempt_id, AttemptStatus.RUNNING, fencing_token=_lease_token(att1)
    )
    # Already-terminal attempt under CANCELLED Run -> settled=False -> reconciler NOT called!
    att2 = await store.create_attempt(n2.node_run_id, runtime_id="test", lease_holder="test")
    att2 = await store.transition_attempt(
        att2.attempt_id, AttemptStatus.CANCELLED, fencing_token=_lease_token(att2)
    )
    await store.transition_run(run.run_id, RunStatus.CANCELLED)

    with pytest.raises(asyncio.CancelledError):
        await svc._settle_provider_success(
            att1, fencing_token=_lease_token(att1), result="late", reconcile_logical=True
        )
    assert reconciled == [att1.attempt_id]

    reconciled.clear()
    with pytest.raises(asyncio.CancelledError):
        await svc._settle_provider_success(
            att2, fencing_token=_lease_token(att2), result="late", reconcile_logical=True
        )
    assert reconciled == []

    # Missing node_run (current_node is None) still settles Attempt without crashing on get_run.
    class _MissingNodeStore:
        def __init__(self, inner: InMemoryRunStore) -> None:
            self._inner = inner

        async def get_node_run(self, _node_run_id: str) -> None:
            return None

        async def get_run(self, _run_id: str) -> None:
            raise AssertionError("get_run must not be called when current_node is None")

        async def get_attempt(self, attempt_id: str) -> Attempt | None:
            return await self._inner.get_attempt(attempt_id)

        async def transition_attempt(self, *args: Any, **kwargs: Any) -> Attempt:
            return await self._inner.transition_attempt(*args, **kwargs)

    run2 = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    n_ok = await store.create_node_run(run2.run_id, node_id="n1")
    att3 = await store.create_attempt(n_ok.node_run_id, runtime_id="test", lease_holder="test")
    att3 = await store.transition_attempt(
        att3.attempt_id, AttemptStatus.RUNNING, fencing_token=_lease_token(att3)
    )
    missing_svc = AttemptExecutionService(
        store=_MissingNodeStore(store),  # type: ignore[arg-type]
        runtime=PythonExecutionRuntime(),
    )
    settled_att = await missing_svc._settle_provider_success(
        att3, fencing_token=_lease_token(att3), result="ok", reconcile_logical=False
    )
    assert settled_att.status is AttemptStatus.COMPLETED

    # Missing run (current_run is None) does not trip the cancelled-run fence.
    class _MissingRunStore(_MissingNodeStore):
        async def get_node_run(self, node_run_id: str) -> Any:
            return await self._inner.get_node_run(node_run_id)

        async def get_run(self, _run_id: str) -> None:
            return None

    att4 = await store.create_attempt(n_ok.node_run_id, runtime_id="test", lease_holder="test")
    att4 = await store.transition_attempt(
        att4.attempt_id, AttemptStatus.RUNNING, fencing_token=_lease_token(att4)
    )
    missing_run_svc = AttemptExecutionService(
        store=_MissingRunStore(store),  # type: ignore[arg-type]
        runtime=PythonExecutionRuntime(),
    )
    settled_att4 = await missing_run_svc._settle_provider_success(
        att4, fencing_token=_lease_token(att4), result="ok4", reconcile_logical=False
    )
    assert settled_att4.status is AttemptStatus.COMPLETED


@pytest.mark.asyncio
async def test_execution_final_seven_killables() -> None:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-final")
    store = InMemoryRunStore(project_store=project_store)
    # L139: @runtime_checkable on AttemptExecutionStore
    assert isinstance(store, AttemptExecutionStore)

    graph = Graph(
        workspace_id="ws-final",
        project_id=root.project_id,
        name="Final7",
        nodes=[
            Node(node_id="n1", node_type="agent"),
            Node(node_id="n2", node_type="agent"),
        ],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node1 = await store.create_node_run(run.run_id, node_id="n1")

    reconciled: list[str] = []

    async def _rec(att: Attempt) -> None:
        reconciled.append(att.attempt_id)

    svc = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), reconciler=_rec)

    async def _ok(_wi: Any, _ctx: Any) -> str:
        return "done"

    # L390: timeout_s <= 0 rejects BOTH 0 and negative values (kills == 0 and < 0).
    for bad_timeout in (0, -0.5):
        with pytest.raises(ValueError, match="timeout_s must be > 0"):
            await svc.execute(node1.node_run_id, "wi", {}, executor=_ok, timeout_s=bad_timeout)

    # L361: _execute_attempt defaults reconcile_logical=True -> reconciler is invoked.
    with contextlib.ExitStack() as stack:
        att = await svc._execute_attempt(
            node1.node_run_id,
            "wi",
            {},
            executor=_ok,
            correlation=stack,
        )
    assert att.status is AttemptStatus.COMPLETED
    assert reconciled == [att.attempt_id]

    # L621 & L363: default prior_completion_accepted=False rejects unaccepted completed attempt.
    node_unacc = await store.create_node_run(run.run_id, node_id="n2")
    att_unacc = await svc.execute(
        node_unacc.node_run_id, "wi", {}, executor=_ok, reconcile_logical=False
    )
    assert att_unacc.status is AttemptStatus.COMPLETED
    with pytest.raises(RunIntegrityError, match="completed Attempt awaits domain acceptance"):
        await svc._reject_unaccepted_completion(node_unacc.node_run_id)
    with (
        contextlib.ExitStack() as stack,
        pytest.raises(RunIntegrityError, match="completed Attempt awaits domain acceptance"),
    ):
        await svc._execute_attempt(
            node_unacc.node_run_id,
            "wi",
            {},
            executor=_ok,
            correlation=stack,
        )

    # L467: cancelling outer execute_claimed cancels still-running runtime_task (kills `not` deletion).
    run2 = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node2 = await store.create_node_run(run2.run_id, node_id="n2")
    started = asyncio.Event()
    inner_cancelled = asyncio.Event()

    async def _blocking(_wi: Any, _ctx: Any) -> str:
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            inner_cancelled.set()
            raise

    att2 = await store.create_attempt(node2.node_run_id, runtime_id="test", lease_holder="test")
    outer = asyncio.create_task(
        svc.execute_claimed(att2, "wi", {}, executor=_blocking, reconcile_logical=False)
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)
    outer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer
    assert inner_cancelled.is_set()
