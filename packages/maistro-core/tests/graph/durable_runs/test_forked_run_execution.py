"""A forked Graph Run is executed, and a crash mid-admission is recoverable (#3338)."""

from __future__ import annotations

from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    InMemoryGraphContinuationStore,
    recover_queued_graph_runs,
    run_durable_graph,
)
from maistro.graph.durable_runs.continuation import GraphContinuation
from maistro.graph.durable_runs.time_travel import fork_provenance
from maistro.graph.nodes.base import BaseNode, NodeContext
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import DURABLE_GRAPH_FORK_PROVENANCE, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, DURABLE_GRAPH_FORK_SOURCE
from maistro.runs.store import InMemoryRunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

_WORKSPACE = "ws-fork-execution"


class _StepIn(BaseModel):
    text: str = ""


class _StepOut(BaseModel):
    text: str = "done"


class _Counting(BaseNode[_StepIn, _StepOut]):
    kind: ClassVar[str] = "test.fork_execution.counting"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _StepIn
    output_schema: ClassVar[type[BaseModel]] = _StepOut
    executions: ClassVar[Counter[str]] = Counter()

    async def _execute(self, inputs: _StepIn, ctx: NodeContext) -> _StepOut:
        type(self).executions[ctx.node_id] += 1
        return _StepOut()


def _resolver(by_node_id: dict[str, BaseNode[Any, Any]]) -> Any:
    return lambda node_id, graph: by_node_id[node_id]


async def _completed_parent() -> tuple[InMemoryRunStore, CanonicalDurableRunStore, str]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(_WORKSPACE)
    project = await projects.create(
        workspace_id=_WORKSPACE, parent_project_id=root.project_id, name="Forks"
    )
    run_store = InMemoryRunStore(project_store=projects)
    store = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())
    graph = Graph(
        workspace_id=_WORKSPACE,
        project_id=project.project_id,
        name="fork chain",
        nodes=[
            Node(node_id="a", node_type=_Counting.kind),
            Node(node_id="b", node_type=_Counting.kind),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    finished = await run_durable_graph(
        graph,
        store=store,
        node_resolver=_resolver({"a": _Counting(), "b": _Counting()}),
        run_id=run.run_id,
        run_store=run_store,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert finished.status is RunStatus.COMPLETED
    return run_store, store, finished.run_id


async def _sequence_with_frontier(
    store: CanonicalDurableRunStore, run_id: str, node_id: str
) -> int:
    continuation = await store._continuations.get(run_id)
    assert continuation is not None
    for epoch in continuation.state_timeline:
        if epoch.state.active_node_ids == (node_id,):
            return epoch.sequence
    raise AssertionError(f"no timeline epoch has frontier {node_id!r}")


async def _recover_forks(run_store: InMemoryRunStore, store: CanonicalDurableRunStore) -> int:
    return await recover_queued_graph_runs(
        store=store,
        run_store=run_store,
        node_resolver_factory=lambda run: _resolver({"a": _Counting(), "b": _Counting()}),
        eligible=lambda run: run.provenance.get(ADMISSION_SOURCE) == DURABLE_GRAPH_FORK_SOURCE,
        admission_source=DURABLE_GRAPH_FORK_SOURCE,
    )


async def test_a_forked_run_is_executed_by_the_queued_graph_consumer() -> None:
    """The production queued-graph consumer executes a fork the caller left QUEUED."""
    _Counting.executions = Counter()
    run_store, store, parent_id = await _completed_parent()
    child = await store.fork_from_state(parent_id, 1, "run the branch")

    assert child.run.status is RunStatus.QUEUED
    assert child.run.provenance.get(ADMISSION_SOURCE) == DURABLE_GRAPH_FORK_SOURCE
    assert child.run.provenance[DURABLE_GRAPH_FORK_PROVENANCE]["parent_run_id"] == parent_id
    assert _Counting.executions == Counter({"a": 1, "b": 1})

    recovered = await _recover_forks(run_store, store)

    assert recovered == 1
    settled = await store.get(child.run.run_id)
    assert settled is not None
    assert settled.run.status is RunStatus.COMPLETED
    assert _Counting.executions == Counter({"a": 2, "b": 2})
    parent = await store.get(parent_id)
    assert parent is not None and parent.run.status is RunStatus.COMPLETED


async def test_a_failed_fork_continuation_leaves_no_child() -> None:
    """A continuation write that fails discards the child Run it followed."""
    run_store, store, parent_id = await _completed_parent()
    original_create = store._continuations.create

    async def fail_once(continuation: Any) -> Any:
        store._continuations.create = original_create  # type: ignore[method-assign]
        raise RuntimeError("continuation store unavailable")

    store._continuations.create = fail_once  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="continuation store unavailable"):
        await store.fork_from_state(parent_id, 1, "survive the failed write")

    leftover = [
        run
        for run in await run_store.list_by_status(RunStatus.QUEUED)
        if run.parent_run_id == parent_id
    ]
    assert leftover == []


async def test_a_continuation_collision_keeps_the_child_recovery_already_wrote() -> None:
    """A create collision after recovery stored the continuation must not delete it."""
    run_store, store, parent_id = await _completed_parent()
    original_create = store._continuations.create

    async def collide_after_write(continuation: Any) -> Any:
        store._continuations.create = original_create  # type: ignore[method-assign]
        await original_create(continuation)
        raise ValueError(f"run_id collision: {continuation.run_id!r}")

    store._continuations.create = collide_after_write  # type: ignore[method-assign]
    child = await store.fork_from_state(parent_id, 1, "keep the recovered child")
    kept = await store.get(child.run.run_id)
    assert kept is not None
    assert kept.run.run_id == child.run.run_id
    assert await run_store.get_run(child.run.run_id) is not None


async def test_a_crash_before_the_fork_continuation_is_recovered_and_executed() -> None:
    """A child Run written without its continuation resumes from the fork snapshot."""
    _Counting.executions = Counter()
    run_store, store, parent_id = await _completed_parent()
    interior = await _sequence_with_frontier(store, parent_id, "b")
    parent = await run_store.get_run(parent_id)
    assert parent is not None
    snapshot = await store.load_state(parent_id, interior)
    provenance = fork_provenance(
        parent=parent,
        source_sequence=snapshot.sequence,
        source_state_hash=snapshot.state_hash,
        reason="survive the crash",
        forked_at=datetime.now(UTC),
    )
    provenance[ADMISSION_SOURCE] = DURABLE_GRAPH_FORK_SOURCE
    child = await run_store.create_run(
        parent.graph.materialize(),
        parent_run_id=parent_id,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance=provenance,
        initial_status=RunStatus.QUEUED,
    )
    assert await store.get(child.run_id) is None

    recovered = await _recover_forks(run_store, store)

    assert recovered == 1
    settled = await store.get(child.run_id)
    assert settled is not None
    assert settled.run.status is RunStatus.COMPLETED
    assert settled.graph_state.run_id == child.run_id
    assert _Counting.executions["a"] == 1, "recovery relaunched the fork from an empty start"
    assert _Counting.executions["b"] == 2


class _SharedPool:
    """One pool both fake PostgreSQL stores acquire."""

    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    @asynccontextmanager
    async def acquire(self) -> Any:
        yield _SharedConnection(self)


class _SharedConnection:
    def __init__(self, pool: _SharedPool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def transaction(self) -> Any:
        try:
            yield self
        except Exception:
            self._pool.rollbacks += 1
            raise
        else:
            self._pool.commits += 1


class _AtomicRunStore:
    """In-memory Run store that can insert a prepared child on a caller connection."""

    def __init__(self, inner: InMemoryRunStore, pool: _SharedPool) -> None:
        self._inner = inner
        self._pool = pool
        self.prepared = 0
        self.inserted = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def prepare_run(self, graph: Graph, **kwargs: Any) -> Any:
        self.prepared += 1
        run = await self._inner.create_run(graph, **kwargs)
        await self._inner.delete_run(run.run_id, force=True)
        return run

    async def insert_prepared_run(self, conn: Any, run: Any) -> None:
        del conn
        self.inserted += 1
        self._inner._runs[run.run_id] = run


class _AtomicContinuations:
    def __init__(self, inner: InMemoryGraphContinuationStore, pool: _SharedPool) -> None:
        self._inner = inner
        self._pool = pool
        self.created_on = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def create_on(self, conn: Any, continuation: GraphContinuation) -> GraphContinuation:
        del conn
        self.created_on += 1
        return await self._inner.create(continuation)


async def test_postgresql_fork_admission_commits_the_run_and_continuation_together() -> None:
    """Shared-pool stores write both halves of a fork in one transaction."""
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(_WORKSPACE)
    project = await projects.create(
        workspace_id=_WORKSPACE, parent_project_id=root.project_id, name="Forks"
    )
    inner = InMemoryRunStore(project_store=projects)
    pool = _SharedPool()
    run_store = _AtomicRunStore(inner, pool)
    continuations = _AtomicContinuations(InMemoryGraphContinuationStore(), pool)
    store = CanonicalDurableRunStore(run_store, continuations)  # type: ignore[arg-type]
    graph = Graph(
        workspace_id=_WORKSPACE,
        project_id=project.project_id,
        name="fork chain",
        nodes=[Node(node_id="a", node_type=_Counting.kind)],
        edges=[],
    )
    parent = await inner.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    finished = await run_durable_graph(
        graph,
        store=store,
        node_resolver=_resolver({"a": _Counting()}),
        run_id=parent.run_id,
        run_store=inner,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert finished.status is RunStatus.COMPLETED

    child = await store.fork_from_state(finished.run_id, 1, "atomic branch")

    assert run_store.prepared == 1
    assert run_store.inserted == 1
    assert continuations.created_on == 1
    assert pool.commits == 1
    assert child.run.status is RunStatus.QUEUED
    assert await store.get(child.run.run_id) is not None
