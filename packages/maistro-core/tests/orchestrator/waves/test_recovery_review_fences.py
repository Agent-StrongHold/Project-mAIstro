"""Review fences for canonical Graph crash recovery (#3384).

Ordinary timer wakes must not count as crash recovery. A live Attempt lease
must refuse before the recovery checkpoint. Separate recovery decisions must
keep distinct canonical event identities. Background recovery must compare
the versions the Run recorded against the versions this process is running.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.events.envelope import EventEnvelope
from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    DurableRunRecord,
    InMemoryDurableRunStore,
    InMemoryGraphContinuationStore,
    recover_queued_graph_runs,
    resume_due_graph_runs,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.attempt_executor import LiveAttemptOwned
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes import BaseNode, NodeContext, pause_until
from maistro.graph.nodes.base import PAUSE_WAITING_ON_JIRA_SUBTASKS
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import Attempt, AttemptStatus, GraphSnapshot, InMemoryRunStore, NodeRun, Run
from maistro.runs.model import ExecutionLease, RunStatus
from maistro.runs.recovery_events import CanonicalRecoveryEventSink
from maistro.tasks.recovery import RECOVERY_ATTEMPTS_KEY
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

PAST = datetime(2020, 1, 1, tzinfo=UTC)


class _Empty(BaseModel):
    pass


class _Seed(BaseModel):
    seed: str


class _Start(BaseNode[_Empty, _Seed]):
    kind: ClassVar[str] = "test.recovery.review.start"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        del inputs, ctx
        return _Seed(seed="saved")


class _Hold(BaseNode[_Seed, _Seed]):
    kind: ClassVar[str] = "test.recovery.review.hold"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Seed
    output_schema: ClassVar[type[BaseModel]] = _Seed
    finish: ClassVar[bool] = False
    wakes: ClassVar[int] = 0

    async def _execute(self, inputs: _Seed, ctx: NodeContext) -> _Seed:
        del ctx
        type(self).wakes += 1
        if not type(self).finish:
            pause_until(PAUSE_WAITING_ON_JIRA_SUBTASKS, resume_at=PAST)
        return inputs


class _Work(BaseNode[_Empty, _Seed]):
    kind: ClassVar[str] = "test.recovery.review.work"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        del inputs, ctx
        return _Seed(seed="recovered")


class _RecordingCanonicalSink:
    def __init__(self) -> None:
        self.events: list[EventEnvelope] = []

    async def emit(self, event: EventEnvelope) -> EventEnvelope:
        self.events.append(event)
        return event


class _RunLookup:
    def __init__(self, store: InMemoryDurableRunStore) -> None:
        self._store = store

    async def get_run(self, run_id: str) -> Run | None:
        record = await self._store.get(run_id)
        return None if record is None else record.run


def _graph() -> Graph:
    return Graph(
        workspace_id="ws-recovery",
        project_id="project-recovery",
        name="recovery review",
        nodes=[
            Node(node_id="start", node_type=_Start.kind),
            Node(node_id="hold", node_type=_Hold.kind),
        ],
        edges=[Edge(from_node="start", to_node="hold")],
        metadata={"entry_node": "start"},
    )


def _resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    del graph
    if node_id == "start":
        return _Start()
    if node_id == "hold":
        return _Hold()
    return _Work()


async def _parked(
    *,
    recipe_version: str = "1",
    code_registry_version: str = "a",
) -> tuple[CanonicalDurableRunStore, InMemoryRunStore, str]:
    _Hold.finish = False
    _Hold.wakes = 0
    runs, project_id = await _runs()
    store = CanonicalDurableRunStore(runs, InMemoryGraphContinuationStore())
    graph = _graph()
    graph = graph.model_copy(update={"project_id": project_id})
    admitted = await runs.create_run(
        graph,
        provenance={
            "recipe_version": recipe_version,
            "code_registry_version": code_registry_version,
            "executor": "durable_graph",
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    record = await run_durable_graph(
        graph,
        store=store,
        run_store=runs,
        run_id=admitted.run_id,
        node_resolver=_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={
            "recipe_version": recipe_version,
            "code_registry_version": code_registry_version,
        },
    )
    assert record.run.status is RunStatus.WAITING
    return store, runs, record.run_id


async def _runs() -> tuple[InMemoryRunStore, str]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-recovery")
    return InMemoryRunStore(project_store=projects), root.project_id


def _attempts(record: DurableRunRecord) -> int:
    raw = record.graph_state.metadata.get(RECOVERY_ATTEMPTS_KEY, 0)
    return raw if isinstance(raw, int) else 0


@pytest.mark.asyncio
async def test_ordinary_timer_wakes_do_not_count_as_crash_recovery() -> None:
    store, runs, run_id = await _parked(recipe_version="0", code_registry_version="0")

    for _ in range(6):
        resumed = await resume_due_graph_runs(
            store=store,
            run_store=runs,
            node_resolver=_resolver,
            now=PAST + timedelta(days=1),
        )
        assert resumed == 1

    parked = await store.get(run_id)
    assert parked is not None
    assert parked.run.status is RunStatus.WAITING
    assert _attempts(parked) == 0
    assert _Hold.wakes == 7


@pytest.mark.asyncio
async def test_a_live_attempt_lease_refuses_before_the_recovery_checkpoint() -> None:
    store = InMemoryDurableRunStore()
    record = _live_record("live-crash")
    await store.create(record)
    before = await store.get("live-crash")
    assert before is not None

    with pytest.raises(LiveAttemptOwned):
        await resume_durable_graph(
            "live-crash",
            store=store,
            node_resolver=_resolver,
            crash_recovery=True,
            recipe_version="1",
            code_registry_version="a",
        )

    untouched = await store.get("live-crash")
    assert untouched is not None
    assert untouched.version == before.version
    assert _attempts(untouched) == _attempts(before)
    assert untouched == before


@pytest.mark.asyncio
async def test_separate_crash_recoveries_keep_distinct_event_identities() -> None:
    _Hold.finish = False
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _graph(),
        store=store,
        node_resolver=_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={"recipe_version": "1", "code_registry_version": "a"},
    )
    run_id = record.run_id
    sink = _RecordingCanonicalSink()
    events = CanonicalRecoveryEventSink(_RunLookup(store), sink)

    await resume_durable_graph(
        run_id,
        store=store,
        node_resolver=_resolver,
        crash_recovery=True,
        recipe_version="1",
        code_registry_version="a",
        events=events,
        now=PAST + timedelta(days=1),
    )
    await resume_durable_graph(
        run_id,
        store=store,
        node_resolver=_resolver,
        crash_recovery=True,
        recipe_version="1",
        code_registry_version="a",
        events=events,
        now=PAST + timedelta(days=1),
    )

    resumed = [
        event.event_id for event in sink.events if event.payload.get("disposition") == "resumed"
    ]
    assert len(resumed) == 2
    assert resumed[0] != resumed[1]


@pytest.mark.asyncio
async def test_background_recovery_accepts_the_versions_the_run_recorded() -> None:
    store, runs, run_id = await _parked()
    _Hold.finish = True

    resumed = await resume_due_graph_runs(
        store=store,
        run_store=runs,
        node_resolver=_resolver,
        now=PAST + timedelta(days=1),
        recipe_version="1",
        code_registry_version="a",
    )

    assert resumed == 1
    finished = await store.get(run_id)
    assert finished is not None
    assert finished.run.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_queued_recovery_accepts_the_versions_the_run_recorded() -> None:
    runs, project_id = await _runs()
    store = CanonicalDurableRunStore(runs, InMemoryGraphContinuationStore())
    graph = Graph(
        workspace_id="ws-recovery",
        project_id=project_id,
        name="queued review",
        nodes=[Node(node_id="work", node_type=_Work.kind)],
        metadata={"entry_node": "work"},
    )
    run = await runs.create_run(
        graph,
        provenance={
            "recipe_version": "1",
            "code_registry_version": "a",
            "executor": "durable_graph",
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    recovered = await recover_queued_graph_runs(
        store=store,
        run_store=runs,
        node_resolver_factory=lambda _run: _resolver,
        eligible=lambda _run: True,
        recipe_version="1",
        code_registry_version="a",
    )

    assert recovered == 1
    finished = await store.get(run.run_id)
    assert finished is not None
    assert finished.run.status is RunStatus.COMPLETED


def _live_record(run_id: str) -> DurableRunRecord:
    graph = Graph(
        workspace_id="ws-recovery",
        project_id="project-recovery",
        name="live lease",
        nodes=[Node(node_id="work", node_type=_Work.kind)],
        metadata={"entry_node": "work"},
    )
    run = Run(
        run_id=run_id,
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        status=RunStatus.RUNNING,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={"recipe_version": "1", "code_registry_version": "a"},
    )
    node_run = NodeRun(
        node_run_id=f"{run_id}-node",
        run_id=run.run_id,
        node_id="work",
        ordinal=1,
        status=RunStatus.RUNNING,
    )
    issued = datetime.now(UTC)
    attempt = Attempt(
        attempt_id=f"{run_id}-attempt",
        node_run_id=node_run.node_run_id,
        ordinal=1,
        status=AttemptStatus.RUNNING,
        started_at=run.created_at,
        execution_lease=ExecutionLease(
            node_run_id=node_run.node_run_id,
            attempt_id=f"{run_id}-attempt",
            lease_epoch=1,
            holder="worker-live",
            issued_at=issued,
            expires_at=issued + timedelta(minutes=5),
        ),
    )
    return DurableRunRecord(
        run=run,
        graph_state=GraphExecutionState(run_id=run.run_id, active_node_ids=("work",)),
        node_runs=(node_run,),
        attempts=(attempt,),
        version=1,
    )
