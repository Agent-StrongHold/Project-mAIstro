from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph import Edge, Graph, GraphExecutionState, Node
from maistro.graph.durable_runs import (
    DurableRunRecord,
    InMemoryDurableRunStore,
    RunStatus,
    attempt_executor,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.protocol import RecoveryInfrastructureError
from maistro.graph.nodes import (
    BaseNode,
    NodeContext,
    NodeResult,
    ReplaySemantics,
    compose_node,
    get_node,
)
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HARNESS,
    PAUSE_AWAITING_HUMAN_ANSWER,
)
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import (
    Attempt,
    AttemptStatus,
    ExecutionLease,
    GraphSnapshot,
    InMemoryRunStore,
    NodeRun,
    Run,
    RunIntegrityError,
)
from maistro.runtime import (
    PythonExecutionRuntime,
    RuntimeDeadlineExceeded,
)
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


class _Empty(BaseModel):
    pass


class _Seed(BaseModel):
    seed: str


class _BranchOut(BaseModel):
    branch: str


class _Start(BaseNode[_Empty, _Seed]):
    kind: ClassVar[str] = "test.attempt.start"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed
    calls: ClassVar[int] = 0

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        type(self).calls += 1
        return _Seed(seed="go")


class _Barrier:
    started: ClassVar[int] = 0
    ready: ClassVar[asyncio.Event | None] = None

    @classmethod
    def reset(cls) -> None:
        cls.started = 0
        cls.ready = asyncio.Event()

    @classmethod
    async def arrive(cls) -> None:
        assert cls.ready is not None
        cls.started += 1
        if cls.started == 2:
            cls.ready.set()
        await asyncio.wait_for(cls.ready.wait(), timeout=1.0)


class _Left(BaseNode[_Empty, _BranchOut]):
    kind: ClassVar[str] = "test.attempt.left"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _BranchOut

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _BranchOut:
        await _Barrier.arrive()
        return _BranchOut(branch="left")


class _Right(BaseNode[_Empty, _BranchOut]):
    kind: ClassVar[str] = "test.attempt.right"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _BranchOut

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _BranchOut:
        await _Barrier.arrive()
        return _BranchOut(branch="right")


class _Blocking(BaseNode[_Empty, _Seed]):
    kind: ClassVar[str] = "test.attempt.blocking"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed
    started: ClassVar[asyncio.Event | None] = None

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        assert self.started is not None
        self.started.set()
        await asyncio.Event().wait()
        return _Seed(seed="unreachable")


class _UnboundEffect(BaseNode[_Empty, _Seed]):
    """An EFFECT_KEY node whose key builder explicitly reports no key.

    Distinct from a node with no ``logical_effect_key`` at all: the callable
    exists and runs, but the effect contract it returns is unusable, so the
    fold must still refuse a second visit.
    """

    kind: ClassVar[str] = "test.attempt.unbound_effect"
    kind_category: ClassVar[str] = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    calls: ClassVar[int] = 0

    def logical_effect_key(self, inputs: _Empty, ctx: NodeContext) -> str | None:
        del inputs, ctx
        return None

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        type(self).calls += 1
        raise RuntimeError("effect key unavailable")


class _HardNonRetryable(BaseNode[_Empty, _Seed]):
    kind: ClassVar[str] = "test.attempt.hard_non_retryable"
    kind_category: ClassVar[str] = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.NON_RETRYABLE
    calls: ClassVar[int] = 0

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        type(self).calls += 1
        raise RuntimeError("ambiguous effect")


class _NeverRetry(BaseNode[_Empty, _Seed]):
    kind: ClassVar[str] = "test.attempt.never_retry"
    kind_category: ClassVar[str] = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed
    # A label without a concrete key must fail closed rather than retrying an
    # ambiguous external effect.
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    calls: ClassVar[int] = 0

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        type(self).calls += 1
        raise RuntimeError("ambiguous effect")


def _unbound_effect_graph() -> Graph:
    return Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="Unbound effect",
        nodes=[
            Node(
                node_id="unbound",
                node_type=_UnboundEffect.kind,
                policies={"max_attempts": 3},
            )
        ],
        metadata={"entry_node": "unbound"},
    )


def _hard_non_retryable_graph() -> Graph:
    return Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="Hard non-retryable",
        nodes=[
            Node(
                node_id="hard",
                node_type=_HardNonRetryable.kind,
                policies={"max_attempts": 3},
            )
        ],
        metadata={"entry_node": "hard"},
    )


def _never_retry_graph() -> Graph:
    return Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="Non-retryable",
        nodes=[
            Node(
                node_id="never",
                node_type=_NeverRetry.kind,
                policies={"max_attempts": 3},
            )
        ],
        metadata={"entry_node": "never"},
    )


def _remote_work_graph() -> Graph:
    """A graph whose only node is the production `agent.remote_work` kind."""
    return Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="Delegated external work",
        nodes=[
            Node(
                node_id="remote",
                node_type="agent.remote_work",
                policies={"max_attempts": 3},
            )
        ],
        metadata={"entry_node": "remote"},
    )


class _RecordingRuntime(PythonExecutionRuntime):
    def __init__(self) -> None:
        super().__init__()
        self.execution_ids: list[str] = []

    async def execute(
        self,
        work_item: Any,
        execution_context: Any,
        *,
        execution_id: str,
        executor: Any,
        timeout_s: float | None = None,
    ) -> Any:
        self.execution_ids.append(execution_id)
        return await super().execute(
            work_item,
            execution_context,
            execution_id=execution_id,
            executor=executor,
            timeout_s=timeout_s,
        )


def _graph() -> Graph:
    return Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="Attempt frontier",
        nodes=[
            Node(node_id="start", node_type=_Start.kind),
            Node(node_id="left", node_type=_Left.kind),
            Node(node_id="right", node_type=_Right.kind),
        ],
        edges=[
            Edge(edge_id="start-left", from_node="start", to_node="left"),
            Edge(
                edge_id="start-right",
                from_node="start",
                to_node="right",
                metadata={"parallel": True},
            ),
        ],
        metadata={"entry_node": "start"},
    )


def _resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    del graph
    return {"start": _Start, "left": _Left, "right": _Right}[node_id]()


def _blocking_graph() -> Graph:
    return Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="Cancelled Attempt",
        nodes=[Node(node_id="blocking", node_type=_Blocking.kind)],
        metadata={"entry_node": "blocking"},
    )


def _unbound_effect_resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    del graph
    assert node_id == "unbound"
    return _UnboundEffect()


def _hard_non_retryable_resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    del graph
    assert node_id == "hard"
    return _HardNonRetryable()


def _never_retry_resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    del graph
    assert node_id == "never"
    return _NeverRetry()


def _remote_work_resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    """Resolve through the production registry, not a test double."""
    del graph
    assert node_id == "remote"
    return compose_node("agent.remote_work", {})


def _blocking_resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    del graph
    assert node_id == "blocking"
    return _Blocking()


def _single_recovery_record(
    *,
    attempt_status: AttemptStatus,
    attempt_result: object | None = None,
    node_id: str = "start",
) -> DurableRunRecord:
    kinds = {
        "start": _Start.kind,
        "never": _NeverRetry.kind,
        "hard": _HardNonRetryable.kind,
    }
    graph = Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="Recovery",
        nodes=[Node(node_id=node_id, node_type=kinds[node_id])],
        metadata={"entry_node": node_id},
    )
    run = Run(
        run_id="recover-run",
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        status=RunStatus.RUNNING,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    node_run = NodeRun(
        node_run_id="recover-node-run",
        run_id=run.run_id,
        node_id=node_id,
        ordinal=1,
        status=RunStatus.RUNNING,
    )
    values: dict[str, object] = {
        "attempt_id": "recover-attempt",
        "node_run_id": node_run.node_run_id,
        "ordinal": 1,
        "status": attempt_status,
    }
    if attempt_status is AttemptStatus.RUNNING:
        values["started_at"] = run.created_at
    if attempt_status in {
        AttemptStatus.COMPLETED,
        AttemptStatus.FAILED,
        AttemptStatus.CANCELLED,
        AttemptStatus.TIMED_OUT,
    }:
        values["started_at"] = run.created_at
        values["finished_at"] = run.created_at
        values["result"] = attempt_result
    attempt = Attempt.model_validate(values)
    state = GraphExecutionState(run_id=run.run_id, active_node_ids=(node_id,))
    return DurableRunRecord(
        run=run,
        graph_state=state,
        node_runs=(node_run,),
        attempts=(attempt,),
        version=1,
    )


@pytest.mark.asyncio
async def test_public_durable_executor_routes_each_node_run_through_attempt_runtime() -> None:
    _Barrier.reset()
    store = InMemoryDurableRunStore()
    runtime = _RecordingRuntime()

    record = await run_durable_graph(
        _graph(),
        store=store,
        node_resolver=_resolver,
        runtime=runtime,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    assert record.status is RunStatus.COMPLETED
    assert _Barrier.started == 2
    assert [node_run.node_id for node_run in record.node_runs] == [
        "start",
        "left",
        "right",
    ]
    assert len(record.attempts) == 3
    assert [attempt.ordinal for attempt in record.attempts] == [1, 1, 1]
    assert all(attempt.status is AttemptStatus.COMPLETED for attempt in record.attempts)
    assert {attempt.node_run_id for attempt in record.attempts} == {
        node_run.node_run_id for node_run in record.node_runs
    }
    assert set(runtime.execution_ids) == {attempt.attempt_id for attempt in record.attempts}


@pytest.mark.asyncio
async def test_unkeyed_effect_contract_overrides_a_graph_retry_budget() -> None:
    """A node labeled EFFECT_KEY but exposing no key gets exactly one visit."""
    _NeverRetry.calls = 0
    store = InMemoryDurableRunStore()

    record = await run_durable_graph(
        _never_retry_graph(),
        store=store,
        node_resolver=_never_retry_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    assert record.status is RunStatus.FAILED
    assert _NeverRetry.calls == 1
    assert len(record.attempts) == 1


@pytest.mark.asyncio
async def test_effect_key_contract_requires_a_recorded_key_before_retry() -> None:
    """An explicit ``logical_effect_key -> None`` is as unusable as no method."""
    _UnboundEffect.calls = 0
    store = InMemoryDurableRunStore()

    record = await run_durable_graph(
        _unbound_effect_graph(),
        store=store,
        node_resolver=_unbound_effect_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    assert record.status is RunStatus.FAILED
    assert _UnboundEffect.calls == 1
    assert len(record.attempts) == 1


@pytest.mark.asyncio
async def test_non_retryable_contract_overrides_a_graph_retry_budget() -> None:
    _HardNonRetryable.calls = 0
    store = InMemoryDurableRunStore()

    record = await run_durable_graph(
        _hard_non_retryable_graph(),
        store=store,
        node_resolver=_hard_non_retryable_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    assert record.status is RunStatus.FAILED
    assert _HardNonRetryable.calls == 1
    assert len(record.attempts) == 1


@pytest.mark.asyncio
async def test_production_remote_work_kind_is_not_retried_under_a_retry_budget() -> None:
    """The shipped `agent.remote_work` kind declares NON_RETRYABLE (#1194).

    The work executes at an A2A peer, so a failed visit must never be
    re-dispatched locally: whether the remote effect already happened is not
    observable here, and the delegation recovery path owns reconciliation.
    This pins the *catalog* declaration to the executor's behaviour — the
    graph's `max_attempts` budget must not override it.
    """
    assert get_node("agent.remote_work").replay_semantics is ReplaySemantics.NON_RETRYABLE

    store = InMemoryDurableRunStore()

    record = await run_durable_graph(
        _remote_work_graph(),
        store=store,
        node_resolver=_remote_work_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    assert record.status is RunStatus.FAILED
    assert len(record.attempts) == 1
    assert record.graph_state.visit_counts.get("remote") == 1


@pytest.mark.asyncio
async def test_outer_cancellation_terminalizes_attempt_node_run_and_run() -> None:
    _Blocking.started = asyncio.Event()
    store = InMemoryDurableRunStore()
    task = asyncio.create_task(
        run_durable_graph(
            _blocking_graph(),
            store=store,
            node_resolver=_blocking_resolver,
            run_id="cancel-run",
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
    )

    await asyncio.wait_for(_Blocking.started.wait(), timeout=1.0)
    in_flight = await store.get("cancel-run")
    assert in_flight is not None
    assert in_flight.node_runs[0].status is RunStatus.RUNNING
    assert in_flight.attempts[0].status is AttemptStatus.RUNNING

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    persisted = await store.get("cancel-run")
    assert persisted is not None
    assert persisted.status is RunStatus.CANCELLED
    assert persisted.node_runs[0].status is RunStatus.CANCELLED
    assert persisted.attempts[0].status is AttemptStatus.CANCELLED
    # The node names what actually ended it: its own Attempt was cancelled, so
    # the reconciler terminalizes it directly (#230) and the error is the
    # Attempt's. Before #230 it reached this state only by being swept up in the
    # Run's cascade, which reported the Run's terminalization rather than the
    # cancellation that caused it — true, but one remove from the cause.
    assert persisted.node_runs[0].error == "execution cancelled"


@pytest.mark.asyncio
async def test_resume_cancels_orphaned_active_attempt_then_creates_recovery_attempt() -> None:
    _Start.calls = 0
    store = InMemoryDurableRunStore()
    await store.create(_single_recovery_record(attempt_status=AttemptStatus.RUNNING))

    record = await resume_durable_graph("recover-run", store=store, node_resolver=_resolver)

    assert record.status is RunStatus.COMPLETED
    assert [attempt.status for attempt in record.attempts] == [
        AttemptStatus.CANCELLED,
        AttemptStatus.COMPLETED,
    ]
    assert [attempt.ordinal for attempt in record.attempts] == [1, 2]
    assert _Start.calls == 1


class _RecordingSink:
    """Stands in for the canonical recovery Event sink (#62)."""

    def __init__(self) -> None:
        self.facts: list[Any] = []

    async def emit(self, event: Any) -> None:
        self.facts.append(event)


@pytest.mark.asyncio
async def test_resume_reports_crash_dispositions_on_the_recovery_event_sink() -> None:
    """A resume that terminalizes process-lost physical work is a recovery
    disposition (#462), so it must reach the same canonical Event stream the
    abandoned-Attempt sweep reports on -- not silently persist and return
    (#62)."""
    from maistro.runs.recovery_events import RECOVERY_EVENT_TYPE

    _Start.calls = 0
    store = InMemoryDurableRunStore()
    await store.create(_single_recovery_record(attempt_status=AttemptStatus.RUNNING))
    sink = _RecordingSink()

    record = await resume_durable_graph(
        "recover-run", store=store, node_resolver=_resolver, events=sink
    )

    assert record.status is RunStatus.COMPLETED
    assert len(sink.facts) == 1
    fact = sink.facts[0]
    assert fact.attempt_id == "recover-attempt"
    assert fact.disposition == "recovered_and_parked"
    assert fact.cancellation_cause == "recovered"
    legacy = fact.to_legacy_event()
    assert legacy.event_type == RECOVERY_EVENT_TYPE
    assert legacy.correlation_id == "recover-run"


@pytest.mark.asyncio
async def test_resume_without_a_sink_behaves_exactly_as_before() -> None:
    """The sink is observability, not execution: a caller with no listener
    still resumes, because refusing to recover work because nothing is
    listening would invert the dependency."""
    _Start.calls = 0
    store = InMemoryDurableRunStore()
    await store.create(_single_recovery_record(attempt_status=AttemptStatus.RUNNING))

    record = await resume_durable_graph("recover-run", store=store, node_resolver=_resolver)

    assert record.status is RunStatus.COMPLETED
    assert _Start.calls == 1


@pytest.mark.asyncio
async def test_resume_folds_completed_attempt_without_redispatching_node() -> None:
    _Start.calls = 0
    persisted_result = NodeResult(success=True, output={"seed": "already-done"})
    store = InMemoryDurableRunStore()
    await store.create(
        _single_recovery_record(
            attempt_status=AttemptStatus.COMPLETED,
            attempt_result=persisted_result,
        )
    )

    record = await resume_durable_graph("recover-run", store=store, node_resolver=_resolver)

    assert record.status is RunStatus.COMPLETED
    assert len(record.attempts) == 1
    assert record.attempts[0].status is AttemptStatus.COMPLETED
    assert record.node_runs[0].result == {"seed": "already-done"}
    assert _Start.calls == 0


@pytest.mark.asyncio
async def test_resume_never_reexecutes_a_non_retryable_nodes_ambiguous_effect() -> None:
    """Recovery re-dispatch consumes the executable replay contract (#1194).

    ADR-082826-08f0's orphan row still rotates the interrupted Attempt to a
    fresh chronological one, but for NON_RETRYABLE work the fresh Attempt
    records a refusal as its own evidence instead of invoking the node body:
    the effect may already have happened before the process died, and a second
    physical try is exactly the duplication the contract forbids. The fold's
    exhausted-failure rule (which reads the same contract) fails the Run, so
    the ambiguity lands in front of a person instead of on the remote system.
    """
    # One call before the crash: the physical effect's outcome is unknown.
    _HardNonRetryable.calls = 1
    store = InMemoryDurableRunStore()
    await store.create(
        _single_recovery_record(attempt_status=AttemptStatus.RUNNING, node_id="hard")
    )

    record = await resume_durable_graph(
        "recover-run", store=store, node_resolver=_hard_non_retryable_resolver
    )

    # The body never ran again: one ambiguous effect, not two.
    assert _HardNonRetryable.calls == 1
    # The canonical recovery rotation still happened (ADR-082826-08f0): the
    # orphaned Attempt is CANCELLED and a fresh chronological Attempt settles
    # the refusal as its own durable evidence.
    assert [attempt.status for attempt in record.attempts] == [
        AttemptStatus.CANCELLED,
        AttemptStatus.COMPLETED,
    ]
    assert "ReplayRefused" in str(record.attempts[1].result)
    # The fold fails the Run with the refusal, naming the contract.
    assert record.status is RunStatus.FAILED
    assert (record.run.error or "").startswith("ReplayRefused:")
    assert record.node_runs[0].status is RunStatus.FAILED


@pytest.mark.parametrize(
    ("resume_at", "expected"),
    [
        (datetime.now(UTC) - timedelta(seconds=1), True),
        (datetime.now(UTC) + timedelta(hours=1), False),
        (None, False),
    ],
)
async def test_a_timed_pause_needs_a_fresh_try_only_once_its_deadline_elapses(
    resume_at: datetime | None, expected: bool
) -> None:
    """A paused node that is not waiting on a human is waiting on the clock:
    the persisted pause is only evidence of work to redo once it is due."""
    record = DurableRunRecord(
        run=Run(
            run_id="redispatch-run",
            workspace_id="ws-1",
            project_id="project-1",
            graph=GraphSnapshot.from_graph(
                Graph(
                    workspace_id="ws-1",
                    project_id="project-1",
                    name="redispatch",
                    nodes=[Node(node_id="wait-step", node_type="test.attempt.wait")],
                )
            ),
            status=RunStatus.WAITING,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        ),
        graph_state=GraphExecutionState(run_id="redispatch-run"),
        version=1,
    )
    paused = NodeResult(success=True, status="paused", resume_at=resume_at)

    assert (
        attempt_executor._requires_continuation_redispatch(record, "wait-step", paused) is expected
    )


def test_attempt_executor_constants_and_kwonly_signatures() -> None:
    assert timedelta(seconds=30) == attempt_executor.GRAPH_ATTEMPT_LEASE_TTL
    assert timedelta(seconds=60) == attempt_executor.GRAPH_RECOVERY_CLAIM_TTL
    assert attempt_executor.DEFAULT_MAX_STEPS == 256

    for fn, kw_name in (
        (attempt_executor._validated_admitted_run, "run_store"),
        (attempt_executor.run_durable_graph, "store"),
        (attempt_executor.resume_durable_graph, "store"),
        (attempt_executor._require_no_live_attempts, "now"),
        (attempt_executor._reconcile_orphaned_attempts, "store"),
        (attempt_executor._walk, "store"),
        (attempt_executor._walk_until_settled, "graph"),
        (attempt_executor._walk_frontier, "graph"),
        (attempt_executor._reload_record, "store"),
        (attempt_executor._persist_cancelled_run, "store"),
        (attempt_executor._execute_frontier, "node_resolver"),
        (attempt_executor._resolve_committed_result, "cause"),
    ):
        assert inspect.signature(fn).parameters[kw_name].kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.asyncio
async def test_validated_admitted_run_and_canonical_run_store_launch() -> None:
    graph_mid = Graph(
        workspace_id="ws-m",
        project_id="proj-m",
        name="mid-graph",
        nodes=[Node(node_id="start", node_type="test.attempt.start")],
    )

    class _StubRunStore:
        def __init__(self, runs: dict[str, Run]) -> None:
            self._runs = runs

        async def get_run(self, run_id: str) -> Run | None:
            return self._runs.get(run_id)

    # L75: missing run_id -> RunIntegrityError.
    with pytest.raises(RunIntegrityError, match="not on the canonical spine"):
        await attempt_executor._validated_admitted_run(
            graph_mid,
            run_store=_StubRunStore({}),
            run_id="missing",  # type: ignore[arg-type]
        )

    # L80: mismatched content_hash (< and >) -> RunIntegrityError.
    graph_alt = Graph(
        workspace_id="ws-m",
        project_id="proj-m",
        name="alt-graph-different-hash",
        nodes=[Node(node_id="start", node_type="test.attempt.start")],
    )
    g_lo, g_hi = sorted([graph_mid, graph_alt], key=lambda g: g.content_hash)
    stub = _StubRunStore(
        {
            "r-lo": Run(
                run_id="r-lo",
                workspace_id=g_lo.workspace_id,
                project_id=g_lo.project_id,
                graph=GraphSnapshot.from_graph(g_lo),
                status=RunStatus.QUEUED,
                actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            ),
            "r-hi": Run(
                run_id="r-hi",
                workspace_id=g_hi.workspace_id,
                project_id=g_hi.project_id,
                graph=GraphSnapshot.from_graph(g_hi),
                status=RunStatus.QUEUED,
                actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            ),
        }
    )
    with pytest.raises(RunIntegrityError, match="different Graph"):
        await attempt_executor._validated_admitted_run(
            g_hi,
            run_store=stub,
            run_id="r-lo",  # type: ignore[arg-type]
        )
    with pytest.raises(RunIntegrityError, match="different Graph"):
        await attempt_executor._validated_admitted_run(
            g_lo,
            run_store=stub,
            run_id="r-hi",  # type: ignore[arg-type]
        )

    # L85: workspace_id (< and >) and project_id (< and >) mismatches.
    for idx, (ws, proj) in enumerate(
        [("ws-a", "proj-m"), ("ws-z", "proj-m"), ("ws-m", "proj-a"), ("ws-m", "proj-z")]
    ):
        g_bad = Graph(
            workspace_id=ws,
            project_id=proj,
            name="mid-graph",
            nodes=[Node(node_id="start", node_type="test.attempt.start")],
        )
        rid = f"r-scope-{idx}"
        s_scope = _StubRunStore(
            {
                rid: Run.model_construct(
                    run_id=rid,
                    workspace_id="ws-m",
                    project_id="proj-m",
                    graph=GraphSnapshot.from_graph(g_bad),
                    status=RunStatus.QUEUED,
                    actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
                )
            }
        )
        with pytest.raises(RunIntegrityError, match="scoped to"):
            await attempt_executor._validated_admitted_run(
                g_bad,
                run_store=s_scope,
                run_id=rid,  # type: ignore[arg-type]
            )

    # L91: non-QUEUED statuses (< QUEUED: COMPLETED, > QUEUED: RUNNING) both rejected.
    now = datetime.now(UTC)
    for bad_status, fin in ((RunStatus.COMPLETED, now), (RunStatus.RUNNING, None)):
        rid = f"r-status-{bad_status.value}"
        s_stat = _StubRunStore(
            {
                rid: Run(
                    run_id=rid,
                    workspace_id="ws-m",
                    project_id="proj-m",
                    graph=GraphSnapshot.from_graph(graph_mid),
                    status=bad_status,
                    finished_at=fin,
                    actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
                )
            }
        )
        with pytest.raises(RunIntegrityError, match="must still be queued"):
            await attempt_executor._validated_admitted_run(
                graph_mid,
                run_store=s_stat,
                run_id=rid,  # type: ignore[arg-type]
            )

    # Fresh non-interned matching strings succeed, and real run_store launch sets version=1 (L166, L169).
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-m")
    proj = await projects.create(workspace_id="ws-m", parent_project_id=root.project_id, name="mid")
    run_store = InMemoryRunStore(project_store=projects)
    g_real = Graph(
        workspace_id="ws-m",
        project_id=proj.project_id,
        name="mid-graph",
        nodes=[Node(node_id="start", node_type="test.attempt.start")],
    )
    admitted = await run_store.create_run(
        g_real,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    g_fresh = Graph(
        workspace_id="".join(list("ws-m")),
        project_id="".join(list(proj.project_id)),
        name="mid-graph",
        nodes=[Node(node_id="start", node_type="test.attempt.start")],
    )
    seen_versions: list[int] = []

    class _SpyStore(InMemoryDurableRunStore):
        async def create(self, record: DurableRunRecord) -> DurableRunRecord:
            seen_versions.append(record.version)
            return await super().create(record)

    spy_store = _SpyStore()
    completed = await run_durable_graph(
        g_fresh,
        store=spy_store,
        node_resolver=_resolver,
        run_id=admitted.run_id,
        run_store=run_store,
    )
    assert seen_versions == [1]
    assert completed.status is RunStatus.COMPLETED
    canonical = await run_store.get_run(admitted.run_id)
    assert canonical is not None and canonical.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_reconcile_before_resume_claims_reactivation_and_leases() -> None:
    # L207: legacy store with reconcile_persistence gets limit=1.
    limits: list[int] = []

    class _LegacyStore:
        async def reconcile_persistence(self, *, limit: int) -> None:
            limits.append(limit)

    await attempt_executor._reconcile_before_resume("r1", _LegacyStore())  # type: ignore[arg-type]
    assert limits == [1]

    # L235: PAUSED vs FAILED (< PAUSED) error messages.
    store = InMemoryDurableRunStore()
    paused_rec = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED)
    paused_rec = paused_rec.model_copy(
        update={"run": paused_rec.run.model_copy(update={"status": RunStatus.PAUSED})}
    )
    await store.create(paused_rec)
    with pytest.raises(ValueError, match="HITL run must receive an answer"):
        await resume_durable_graph("recover-run", store=store, node_resolver=_resolver)

    store_fail = InMemoryDurableRunStore()
    failed_rec = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED)
    failed_rec = failed_rec.model_copy(
        update={
            "run": failed_rec.run.model_copy(
                update={"status": RunStatus.FAILED, "finished_at": datetime.now(UTC)}
            )
        }
    )
    await store_fail.create(failed_rec)
    with pytest.raises(ValueError, match="cannot resume run in status"):
        await resume_durable_graph("recover-run", store=store_fail, node_resolver=_resolver)

    # L258, L260, L261, L262, L276: recovery claim boundaries & claim_until = claim_now + 60s.
    claim_now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)
    future = claim_now + timedelta(seconds=10)
    # 1) RUNNING + future resume_at (no marker) -> LiveAttemptOwned.
    s_run = InMemoryDurableRunStore()
    rec_run = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED).model_copy(
        update={"resume_at": future}
    )
    await s_run.create(rec_run)
    with pytest.raises(attempt_executor.LiveAttemptOwned):
        await resume_durable_graph(
            "recover-run", store=s_run, node_resolver=_resolver, now=claim_now
        )

    # 2) WAITING (> RUNNING) + matching fresh-string marker -> LiveAttemptOwned.
    s_wait = InMemoryDurableRunStore()
    ok_res = NodeResult(success=True, output={"seed": "go"}).model_dump(mode="json")
    rec_wait = _single_recovery_record(
        attempt_status=AttemptStatus.COMPLETED, attempt_result=ok_res
    )
    rec_wait = rec_wait.model_copy(
        update={
            "run": rec_wait.run.model_copy(update={"status": RunStatus.WAITING}),
            "resume_at": future,
            "graph_state": rec_wait.graph_state.model_copy(
                update={
                    "metadata": {
                        attempt_executor.RECOVERY_CLAIM_UNTIL_KEY: "".join(list(future.isoformat()))
                    }
                }
            ),
        }
    )
    await s_wait.create(rec_wait)
    with pytest.raises(attempt_executor.LiveAttemptOwned):
        await resume_durable_graph(
            "recover-run", store=s_wait, node_resolver=_resolver, now=claim_now
        )

    # 3) WAITING + non-matching marker (< and >) -> allowed, and claim_until == claim_now + 60s.
    for stale_dt in (future - timedelta(seconds=5), future + timedelta(seconds=5)):
        seen_resume_ats: list[datetime | None] = []

        class _ClaimSpyStore(InMemoryDurableRunStore):
            def __init__(self, sink: list[datetime | None]) -> None:
                super().__init__()
                self._sink = sink

            async def update(self, record: DurableRunRecord) -> DurableRunRecord:
                self._sink.append(record.resume_at)
                return await super().update(record)

        s_ok = _ClaimSpyStore(seen_resume_ats)
        rec_ok = rec_wait.model_copy(
            update={
                "graph_state": rec_wait.graph_state.model_copy(
                    update={
                        "metadata": {
                            attempt_executor.RECOVERY_CLAIM_UNTIL_KEY: stale_dt.isoformat()
                        }
                    }
                )
            }
        )
        await s_ok.create(rec_ok)
        done = await resume_durable_graph(
            "recover-run", store=s_ok, node_resolver=_resolver, now=claim_now
        )
        assert done.traversal_commits
        assert seen_resume_ats[0] == claim_now + attempt_executor.GRAPH_RECOVERY_CLAIM_TTL

    # 4) QUEUED (< RUNNING) + future resume_at (no marker) AND exact tie resume_at == claim_now (fresh & same) -> allowed.
    for status, res_at in (
        (RunStatus.QUEUED, future),
        (RunStatus.RUNNING, claim_now),
        (RunStatus.RUNNING, datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)),
        (RunStatus.RUNNING, claim_now - timedelta(seconds=1)),
    ):
        s_steal = InMemoryDurableRunStore()
        rec_s = _single_recovery_record(
            attempt_status=AttemptStatus.COMPLETED, attempt_result=ok_res
        )
        rec_s = rec_s.model_copy(
            update={
                "run": rec_s.run.model_copy(update={"status": status}),
                "resume_at": res_at,
            }
        )
        await s_steal.create(rec_s)
        out = await resume_durable_graph(
            "recover-run", store=s_steal, node_resolver=_resolver, now=claim_now
        )
        assert out.traversal_commits

    # L321/L322: _reactivate_for_walk with spine containing WAITING canonical vs missing canonical.
    projects2 = InMemoryProjectScopeStore()
    root2 = await projects2.create_root("ws-1")
    proj2 = await projects2.create(
        workspace_id="ws-1", parent_project_id=root2.project_id, name="react"
    )
    spine = InMemoryRunStore(project_store=projects2)
    g_react = Graph(
        workspace_id="ws-1",
        project_id=proj2.project_id,
        name="react-g",
        nodes=[Node(node_id="start", node_type="test.attempt.start")],
    )
    admitted_w = await spine.create_run(
        g_react,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    admitted_w = await spine.transition_run(admitted_w.run_id, RunStatus.RUNNING)
    admitted_w = await spine.transition_run(admitted_w.run_id, RunStatus.WAITING)
    wait_rec = DurableRunRecord(
        run=admitted_w,
        graph_state=GraphExecutionState(run_id=admitted_w.run_id),
        version=1,
    )
    reactivated = await attempt_executor._reactivate_for_walk(wait_rec, spine)
    assert reactivated.run.status is RunStatus.RUNNING
    canon_after = await spine.get_run(admitted_w.run_id)
    assert canon_after is not None and canon_after.status is RunStatus.RUNNING

    empty_spine = InMemoryRunStore(project_store=InMemoryProjectScopeStore())
    fallback_react = await attempt_executor._reactivate_for_walk(wait_rec, empty_spine)
    assert fallback_react.run.status is RunStatus.RUNNING

    # L335/L336/L337/L339 & L371/L376: _require_no_live_attempts & _reconcile_orphaned_attempts.
    now = datetime.now(UTC)
    base_rec = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED)
    nr_id = base_rec.node_runs[0].node_run_id
    live_lease = ExecutionLease(
        node_run_id=nr_id,
        attempt_id="a-live",
        holder="worker-live",
        lease_epoch=1,
        expires_at=now + timedelta(seconds=60),
    )
    expired_lease = ExecutionLease(
        node_run_id=nr_id,
        attempt_id="a-exp",
        holder="worker-dead",
        lease_epoch=1,
        issued_at=now - timedelta(seconds=120),
        expires_at=now - timedelta(seconds=10),
    )
    a_done = Attempt(
        attempt_id="a-done",
        node_run_id=nr_id,
        ordinal=1,
        status=AttemptStatus.COMPLETED,
        started_at=now - timedelta(seconds=2),
        finished_at=now - timedelta(seconds=1),
    )
    a_live = Attempt(
        attempt_id="a-live",
        node_run_id=nr_id,
        ordinal=2,
        status=AttemptStatus.RUNNING,
        started_at=now - timedelta(seconds=1),
        execution_lease=live_lease,
    )
    with pytest.raises(attempt_executor.LiveAttemptOwned):
        attempt_executor._require_no_live_attempts(
            base_rec.model_copy(update={"attempts": (a_done, a_live)}), now=now
        )
    a_exp = Attempt(
        attempt_id="a-exp",
        node_run_id=nr_id,
        ordinal=1,
        status=AttemptStatus.RUNNING,
        started_at=now - timedelta(seconds=120),
        execution_lease=expired_lease,
    )
    a_unleased = Attempt(
        attempt_id="a-unleased",
        node_run_id=nr_id,
        ordinal=2,
        status=AttemptStatus.RUNNING,
        started_at=now - timedelta(seconds=60),
        execution_lease=None,
    )
    attempt_executor._require_no_live_attempts(
        base_rec.model_copy(update={"attempts": (a_exp,)}), now=now
    )
    s_orph = InMemoryDurableRunStore()
    await s_orph.create(base_rec.model_copy(update={"attempts": (a_exp, a_unleased)}))
    reconciled = await attempt_executor._reconcile_orphaned_attempts(
        base_rec.model_copy(update={"attempts": (a_exp, a_unleased)}), store=s_orph
    )
    assert all(a.status is AttemptStatus.CANCELLED for a in reconciled.attempts)


async def _assert_committed_result_and_multi_attempt_contracts() -> None:
    # L744/L748/L749/L783/L791: multi-attempt [CANCELLED_0, COMPLETED_1] & [COMPLETED_0, FAILED_1].
    s_multi1 = InMemoryDurableRunStore()
    rec_m1 = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED)
    nr_m1 = rec_m1.node_runs[0]
    res_p = NodeResult(success=True, output={"seed": "from-last"})
    t_now = datetime.now(UTC)
    rec_m1 = rec_m1.model_copy(
        update={
            "attempts": (
                Attempt(
                    attempt_id="a0",
                    node_run_id=nr_m1.node_run_id,
                    ordinal=1,
                    status=AttemptStatus.CANCELLED,
                    started_at=t_now,
                    finished_at=t_now,
                ),
                Attempt(
                    attempt_id="a1",
                    node_run_id=nr_m1.node_run_id,
                    ordinal=2,
                    status=AttemptStatus.COMPLETED,
                    started_at=t_now,
                    finished_at=t_now,
                    result=res_p.model_dump(mode="json"),
                ),
            )
        }
    )
    await s_multi1.create(rec_m1)
    folded = await resume_durable_graph("recover-run", store=s_multi1, node_resolver=_resolver)
    assert folded.status is RunStatus.COMPLETED
    assert folded.node_runs[0].result == {"seed": "from-last"}

    # Continuation redispatch passes prior_completion_accepted=True (L744) on elapsed pause.
    s_cont = InMemoryDurableRunStore()
    rec_cont = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED)
    nr_cont = rec_cont.node_runs[0]
    paused_due = NodeResult(
        success=True,
        status="paused",
        resume_at=datetime.now(UTC) - timedelta(seconds=5),
        metadata={"paused_reason": PAUSE_AWAITING_HARNESS},
    )
    rec_cont = rec_cont.model_copy(
        update={
            "attempts": (
                Attempt(
                    attempt_id="a-paused",
                    node_run_id=nr_cont.node_run_id,
                    ordinal=1,
                    status=AttemptStatus.COMPLETED,
                    started_at=t_now,
                    finished_at=t_now,
                    result=paused_due.model_dump(mode="json"),
                ),
            )
        }
    )
    await s_cont.create(rec_cont)
    resumed_cont = await resume_durable_graph("recover-run", store=s_cont, node_resolver=_resolver)
    assert resumed_cont.status is RunStatus.COMPLETED and len(resumed_cont.attempts) == 2

    # [COMPLETED_0, FAILED_1] (FAILED > COMPLETED) triggers ReplayRefused naming a-fail (L748/L783/L791).
    s_m2 = InMemoryDurableRunStore()
    rec_m2 = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED, node_id="hard")
    nr_m2 = rec_m2.node_runs[0]
    rec_m2 = rec_m2.model_copy(
        update={
            "attempts": (
                Attempt(
                    attempt_id="a-ok-0",
                    node_run_id=nr_m2.node_run_id,
                    ordinal=1,
                    status=AttemptStatus.CANCELLED,
                    started_at=t_now,
                    finished_at=t_now,
                ),
                Attempt(
                    attempt_id="a-fail-1",
                    node_run_id=nr_m2.node_run_id,
                    ordinal=2,
                    status=AttemptStatus.FAILED,
                    started_at=t_now,
                    finished_at=t_now,
                ),
            )
        }
    )
    await s_m2.create(rec_m2)
    refused = await resume_durable_graph(
        "recover-run", store=s_m2, node_resolver=_hard_non_retryable_resolver
    )
    assert refused.status is RunStatus.FAILED
    assert "a-fail-1" in (refused.run.error or "")

    # L820: executor_id fallback chain (node.kind -> spec.node_type -> node_id).
    class _NoKindNode:
        replay_semantics = ReplaySemantics.IDEMPOTENT

        async def run(self, _i: Any, _c: Any) -> NodeResult:
            return NodeResult(success=True, output={"ok": True})

    g_type = Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="exec-id-type",
        nodes=[Node(node_id="n-id", node_type="custom.type")],
    )
    r_type = await run_durable_graph(
        g_type,
        store=InMemoryDurableRunStore(),
        node_resolver=lambda _nid, _g: _NoKindNode(),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert r_type.attempts[0].executor_id == "custom.type"

    g_empty_type = Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="exec-id-node",
        nodes=[Node(node_id="n-fallback", node_type="")],
    )
    r_node = await run_durable_graph(
        g_empty_type,
        store=InMemoryDurableRunStore(),
        node_resolver=lambda _nid, _g: _NoKindNode(),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert r_node.attempts[0].executor_id == "n-fallback"

    # L876/L879: _resolve_committed_result all branches.
    get_calls = 0

    class _FakeExecStore:
        def __init__(self, att: Attempt | None) -> None:
            self._att = att

        async def get_attempt(self, _aid: str) -> Attempt | None:
            nonlocal get_calls
            get_calls += 1
            return self._att

    infra = RecoveryInfrastructureError("down")
    with pytest.raises(RecoveryInfrastructureError):
        await attempt_executor._resolve_committed_result(
            _FakeExecStore(None),
            "a1",
            cause=infra,  # type: ignore[arg-type]
        )
    assert get_calls == 0

    with pytest.raises(RuntimeError, match="boom"):
        await attempt_executor._resolve_committed_result(
            _FakeExecStore(None),
            None,
            cause=RuntimeError("boom"),  # type: ignore[arg-type]
        )
    assert get_calls == 0

    for bad_att in (
        None,
        Attempt(
            attempt_id="a1",
            node_run_id="nr",
            ordinal=1,
            status=AttemptStatus.CANCELLED,
            started_at=t_now,
            finished_at=t_now,
        ),
        Attempt(
            attempt_id="a1",
            node_run_id="nr",
            ordinal=1,
            status=AttemptStatus.FAILED,
            started_at=t_now,
            finished_at=t_now,
        ),
    ):
        with pytest.raises(RuntimeError, match="lost"):
            await attempt_executor._resolve_committed_result(
                _FakeExecStore(bad_att),
                "a1",
                cause=RuntimeError("lost"),  # type: ignore[arg-type]
            )

    good_att = Attempt(
        attempt_id="a1",
        node_run_id="nr",
        ordinal=1,
        status=AttemptStatus.COMPLETED,
        started_at=t_now,
        finished_at=t_now,
        result=NodeResult(success=True, output={"v": 7}).model_dump(mode="json"),
    )
    resolved = await attempt_executor._resolve_committed_result(
        _FakeExecStore(good_att),
        "a1",
        cause=RuntimeError("lost ack"),  # type: ignore[arg-type]
    )
    assert resolved.success is True and resolved.output == {"v": 7}


@pytest.mark.asyncio
async def test_continuation_redispatch_budgets_frontier_errors_and_committed_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L417-L431: _requires_continuation_redispatch all statuses, reasons & exact boundary.
    fixed_now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return fixed_now

    monkeypatch.setattr(attempt_executor, "datetime", _FixedDatetime)
    rec = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED)
    rec = rec.model_copy(
        update={
            "graph_state": rec.graph_state.model_copy(
                update={"metadata": {"hitl_answers": {"start": {"answer": "yes"}}}}
            )
        }
    )
    # Non-paused statuses (< "paused": "completed", > "paused": "running") -> False.
    assert not attempt_executor._requires_continuation_redispatch(
        rec, "start", NodeResult(success=True, status="completed")
    )
    assert not attempt_executor._requires_continuation_redispatch(
        rec,
        "start",
        NodeResult.model_construct(success=True, status="running", resume_at=None, metadata={}),
    )
    fresh_paused = "".join(["p", "a", "u", "s", "e", "d"])
    # RESUME_ON_ANSWER with fresh "paused" and metadata.
    assert attempt_executor._requires_continuation_redispatch(
        rec,
        "start",
        NodeResult(
            success=True,
            status=fresh_paused,
            metadata={"paused_reason": PAUSE_AWAITING_HUMAN_ANSWER},
        ),
    )
    assert not attempt_executor._requires_continuation_redispatch(
        rec,
        "other-node",
        NodeResult(
            success=True,
            status=fresh_paused,
            metadata={"paused_reason": PAUSE_AWAITING_HUMAN_ANSWER},
        ),
    )
    # RESUME_ON_ELAPSED: None -> False, future -> False, exact tie == fixed_now -> True, past -> True.
    for ra, exp in (
        (None, False),
        (fixed_now + timedelta(seconds=1), False),
        (fixed_now, True),
        (datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC), True),
        (fixed_now - timedelta(seconds=1), True),
    ):
        assert (
            attempt_executor._requires_continuation_redispatch(
                rec,
                "start",
                NodeResult(
                    success=True,
                    status=fresh_paused,
                    resume_at=ra,
                    metadata={"paused_reason": PAUSE_AWAITING_HARNESS},
                ),
            )
            is exp
        )
    # Empty reason exact tie == fixed_now -> True (L430 <= -> <); unknown reason -> False (L431).
    assert attempt_executor._requires_continuation_redispatch(
        rec, "start", NodeResult(success=True, status=fresh_paused, resume_at=fixed_now)
    )
    assert not attempt_executor._requires_continuation_redispatch(
        rec,
        "start",
        NodeResult(
            success=True,
            status=fresh_paused,
            resume_at=fixed_now - timedelta(seconds=1),
            metadata={"paused_reason": "unrecognized_reason"},
        ),
    )
    monkeypatch.undo()

    # L452/L509/L510/L522: 3-step chain tests exact max_steps=3 vs max_steps=2 and cycle_budget=2 vs 3.
    chain = Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="chain-3",
        nodes=[
            Node(node_id="n1", node_type="test.attempt.start"),
            Node(node_id="n2", node_type="test.attempt.start"),
            Node(node_id="n3", node_type="test.attempt.start"),
        ],
        edges=[
            Edge(from_node="n1", to_node="n2"),
            Edge(from_node="n2", to_node="n3"),
        ],
    )

    def start_resolver(_nid: Any, _g: Any) -> Any:
        return _Start()

    ok3 = await run_durable_graph(
        chain,
        store=InMemoryDurableRunStore(),
        node_resolver=start_resolver,
        max_steps=3,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert ok3.status is RunStatus.COMPLETED
    fail2 = await run_durable_graph(
        chain,
        store=InMemoryDurableRunStore(),
        node_resolver=start_resolver,
        max_steps=2,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert fail2.status is RunStatus.FAILED and "StepBudgetExhausted" in (fail2.run.error or "")

    chain_cyc2 = chain.model_copy(update={"metadata": {"max_cycles": 2}})
    cyc_fail = await run_durable_graph(
        chain_cyc2,
        store=InMemoryDurableRunStore(),
        node_resolver=start_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert cyc_fail.status is RunStatus.FAILED
    assert "CycleBudgetExhausted" in (cyc_fail.run.error or "")

    # Pre-seeded cycle=3 > max_cycles=2 also fails (kills >= -> == / is / <= / <).
    s_cyc_over = InMemoryDurableRunStore()
    rec_over = DurableRunRecord(
        run=Run(
            run_id="cyc-over",
            workspace_id="ws-1",
            project_id="project-1",
            graph=GraphSnapshot.from_graph(chain_cyc2),
            status=RunStatus.RUNNING,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        ),
        graph_state=GraphExecutionState(run_id="cyc-over", active_node_ids=("n1",), cycle=3),
        version=1,
    )
    await s_cyc_over.create(rec_over)
    over_out = await attempt_executor._walk(
        rec_over,
        store=s_cyc_over,
        node_resolver=start_resolver,
        runtime=PythonExecutionRuntime(),
    )
    assert over_out.status is RunStatus.FAILED
    assert "CycleBudgetExhausted" in (over_out.run.error or "")

    # L533: WAITING (> RUNNING) exits _walk_until_settled immediately without _finish_walk.
    class _PauseNode:
        kind = "test.pause"
        replay_semantics = ReplaySemantics.IDEMPOTENT

        async def run(self, _inputs: Any, _ctx: Any) -> NodeResult:
            return NodeResult(
                success=True,
                status="paused",
                resume_at=datetime.now(UTC) + timedelta(hours=1),
                metadata={"paused_reason": PAUSE_AWAITING_HARNESS},
            )

    single_g = Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="pause-1",
        nodes=[Node(node_id="p1", node_type="test.pause")],
    )
    paused_out = await run_durable_graph(
        single_g,
        store=InMemoryDurableRunStore(),
        node_resolver=lambda _nid, _g: _PauseNode(),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert paused_out.status is RunStatus.WAITING

    # L595/L600/L612/L614/L619: _walk_frontier exception branches.
    async def _run_frontier_with_exc(
        exc: BaseException, *, leave_active: bool = False
    ) -> DurableRunRecord:
        s_err = InMemoryDurableRunStore()
        g1 = Graph(
            workspace_id="ws-1",
            project_id="project-1",
            name="err-g",
            nodes=[Node(node_id="start", node_type="test.attempt.start")],
        )
        r0 = DurableRunRecord(
            run=Run(
                run_id="err-run",
                workspace_id="ws-1",
                project_id="project-1",
                graph=GraphSnapshot.from_graph(g1),
                status=RunStatus.RUNNING,
                actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            ),
            graph_state=GraphExecutionState(run_id="err-run", active_node_ids=("start",)),
            version=1,
        )
        await s_err.create(r0)

        async def _boom(*_a: Any, **_k: Any) -> Any:
            if leave_active:
                cur = await s_err.get("err-run")
                assert cur is not None
                nr = cur.node_runs[0]
                a = Attempt(
                    attempt_id="a-act",
                    node_run_id=nr.node_run_id,
                    ordinal=1,
                    status=AttemptStatus.RUNNING,
                    started_at=datetime.now(UTC),
                )
                await s_err.update(
                    cur.model_copy(update={"attempts": (a,), "version": cur.version + 1})
                )
            raise exc

        monkeypatch.setattr(attempt_executor, "_execute_frontier", _boom)
        es = attempt_executor.DurableRunExecutionStore(s_err, run_id="err-run")
        svc = attempt_executor.AttemptExecutionService(store=es, runtime=PythonExecutionRuntime())
        return await attempt_executor._walk_frontier(
            r0,
            graph=g1,
            store=s_err,
            node_resolver=_resolver,
            execution_service=svc,
            execution_store=es,
        )

    with pytest.raises(RecoveryInfrastructureError):
        await _run_frontier_with_exc(RecoveryInfrastructureError("db down"))
    dl_out = await _run_frontier_with_exc(RuntimeDeadlineExceeded("took too long"))
    assert dl_out.status is RunStatus.FAILED and "AttemptDeadlineExceeded" in (
        dl_out.run.error or ""
    )
    empty_err_out = await _run_frontier_with_exc(RuntimeError(""))
    assert empty_err_out.status is RunStatus.FAILED
    assert "RuntimeError" in (empty_err_out.run.error or "")
    active_err_out = await _run_frontier_with_exc(RuntimeError("lost ack"), leave_active=True)
    assert active_err_out.status is RunStatus.RUNNING
    monkeypatch.undo()

    # L637/L641: _frontier_has_active_attempt across COMPLETED (< RUNNING), WAITING (> RUNNING), RUNNING.
    base_f = _single_recovery_record(attempt_status=AttemptStatus.RUNNING)
    nr_base = base_f.node_runs[0]
    a_run = base_f.attempts[0]
    a_done2 = a_run.model_copy(update={"status": AttemptStatus.COMPLETED})
    assert attempt_executor._frontier_has_active_attempt(base_f) is True
    assert not attempt_executor._frontier_has_active_attempt(
        base_f.model_copy(update={"attempts": (a_done2,)})
    )
    for nr_status in (RunStatus.COMPLETED, RunStatus.WAITING):
        assert not attempt_executor._frontier_has_active_attempt(
            base_f.model_copy(
                update={"node_runs": (nr_base.model_copy(update={"status": nr_status}),)}
            )
        )

    # L654: _reload_record with cause=None vs cause=RuntimeError.
    empty_s = InMemoryDurableRunStore()
    with pytest.raises(KeyError) as ei_none:
        await attempt_executor._reload_record("nope", store=empty_s, cause=None)
    assert ei_none.value.__cause__ is None
    cause_exc = RuntimeError("root")
    with pytest.raises(KeyError) as ei_cause:
        await attempt_executor._reload_record("nope", store=empty_s, cause=cause_exc)
    assert ei_cause.value.__cause__ is cause_exc

    # L671: _persist_cancelled_run on RUNNING vs already-COMPLETED (< RUNNING).
    s_can = InMemoryDurableRunStore()
    done_rec = _single_recovery_record(attempt_status=AttemptStatus.COMPLETED)
    done_rec = done_rec.model_copy(
        update={
            "run": done_rec.run.model_copy(
                update={"status": RunStatus.COMPLETED, "finished_at": datetime.now(UTC)}
            )
        }
    )
    await s_can.create(done_rec)
    kept_done = await attempt_executor._persist_cancelled_run("recover-run", store=s_can)
    assert kept_done.run.status is RunStatus.COMPLETED

    # L705/L708: _node_logical_effect_key non-callable + input_schema validation.
    class _Schema(BaseModel):
        x: int

    class _KeyedNode:
        input_schema = _Schema

        def logical_effect_key(self, validated: _Schema, _ctx: Any) -> str:
            return f"k-{validated.x}"

    assert (
        attempt_executor._node_logical_effect_key(
            SimpleNamespace(logical_effect_key="not-callable"),
            {},
            None,  # type: ignore[arg-type]
        )
        is None
    )
    assert (
        attempt_executor._node_logical_effect_key(_KeyedNode(), {"x": "42"}, None)  # type: ignore[arg-type]
        == "k-42"
    )

    # L728: zip(..., strict=True) raises ValueError on mismatched frontier/node_runs lengths.
    s_zip = InMemoryDurableRunStore()
    await s_zip.create(base_f)
    es_zip = attempt_executor.DurableRunExecutionStore(s_zip, run_id="recover-run")
    svc_zip = attempt_executor.AttemptExecutionService(
        store=es_zip, runtime=PythonExecutionRuntime()
    )
    with pytest.raises(ValueError):
        await attempt_executor._execute_frontier(
            base_f,
            base_f.run.graph.materialize(),
            ("start",),
            (),
            node_resolver=_resolver,
            execution_service=svc_zip,
            execution_store=es_zip,
        )
    await _assert_committed_result_and_multi_attempt_contracts()
