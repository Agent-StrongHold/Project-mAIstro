"""maistro-server starts queued Runs, wakes due waits, and recovers graphs (#3381).

Hive Conductor currently ticks these seams. With Hive absent, a queued
schedule Run stays QUEUED, an elapsed poll stays parked, and a crashed
durable Graph stays where the walker left it. The server cadence is the
production caller.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.a2a.guest_peers import DelegationResult
from maistro.container import Container, create_container
from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import recover_queued_graph_runs
from maistro.graph.durable_runs.launch import durable_graph_launch_provenance
from maistro.graph.nodes import BaseNode, NodeContext, register_node
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_REMOTE_DELEGATION,
    PAUSE_WAITING_ON_JIRA_SUBTASKS,
    pause_until,
    resumed_pause,
)
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, SCHEDULE_INPUTS_KEY, SCHEDULE_SOURCE
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.config import AgentConfig
from maistro_server import canonical_execution_tick as cadence
from maistro_server.canonical_execution_tick import (
    start_canonical_execution_tick,
    stop_canonical_execution_tick,
    tick_canonical_execution,
)


class _PauseIn(BaseModel):
    marker: str = "m"


class _PauseOut(BaseModel):
    text: str


class _PollingNode(BaseNode[_PauseIn, _PauseOut]):
    """Parks on an elapsed poll, then completes once resumed."""

    kind: ClassVar[str] = "test.server_canonical_execution.polling"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    resumes: ClassVar[int] = 0

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        if resumed_pause(ctx):
            type(self).resumes += 1
            return _PauseOut(text="resumed")
        pause_until(
            PAUSE_WAITING_ON_JIRA_SUBTASKS,
            resume_at=datetime.now(UTC) - timedelta(seconds=1),
        )
        return _PauseOut(text="unreachable")


class _RemoteWaitNode(BaseNode[_PauseIn, _PauseOut]):
    """Parks for a cross-instance peer, then completes from the polled result."""

    kind: ClassVar[str] = "test.server_canonical_execution.remote"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        del inputs
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        resumed = answers.get(ctx.node_id)
        if isinstance(resumed, dict) and resumed.get("status") == "completed":
            return _PauseOut(text=str(resumed.get("result") or ""))
        pause_until(
            PAUSE_AWAITING_REMOTE_DELEGATION,
            resume_at=datetime.now(UTC) + timedelta(hours=1),
            metadata={"peer_name": "hub", "task_id": "remote-1"},
        )
        return _PauseOut(text="unreachable")


class _Peer:
    def __init__(self) -> None:
        self.calls = 0

    async def poll_result(self, peer_name: str, task_id: str) -> DelegationResult:
        self.calls += 1
        assert peer_name == "hub"
        assert task_id == "remote-1"
        return DelegationResult(
            task_id=task_id,
            peer_name=peer_name,
            status="completed",
            result="peer-done",
        )


class _StepNode(BaseNode[_PauseIn, _PauseOut]):
    """Completes immediately so a queued Graph can finish on recovery."""

    kind: ClassVar[str] = "test.server_canonical_execution.step"
    kind_category: ClassVar = "transform"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        del ctx
        return _PauseOut(text=inputs.marker)


with contextlib.suppress(ValueError):
    register_node(_PollingNode)
    register_node(_RemoteWaitNode)
    register_node(_StepNode)


@pytest.fixture(autouse=True)
async def _tick_stopped() -> AsyncIterator[None]:
    await stop_canonical_execution_tick()
    yield
    await stop_canonical_execution_tick()


@pytest.fixture
async def container(tmp_path: Path) -> AsyncIterator[Container]:
    built = await create_container(
        AgentConfig(router_api_key="test-key", database_url=f"sqlite:///{tmp_path / 'server.db'}")
    )
    yield built
    if built.db_pool is not None:
        with contextlib.suppress(Exception):
            await built.db_pool.close()


async def _queued_schedule_run(container: Container) -> str:
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="scheduled poll",
        nodes=[Node(node_id="n1", node_type=_PollingNode.kind)],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={ADMISSION_SOURCE: SCHEDULE_SOURCE, SCHEDULE_INPUTS_KEY: {"marker": "m"}},
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    return run.run_id


async def test_tick_starts_a_queued_run_and_resumes_an_elapsed_pause(
    container: Container,
) -> None:
    run_id = await _queued_schedule_run(container)
    queued = await container.run_store.get_run(run_id)
    assert queued is not None and queued.status is RunStatus.QUEUED
    _PollingNode.resumes = 0

    await tick_canonical_execution(container)

    finished = await container.run_store.get_run(run_id)
    assert finished is not None and finished.status is RunStatus.COMPLETED
    assert finished.result == {"text": "resumed"}
    assert _PollingNode.resumes == 1
    (node_run,) = await container.run_store.list_node_runs(run_id)
    attempts = await container.run_store.list_attempts(node_run.node_run_id)
    assert attempts[0].status is AttemptStatus.YIELDED


async def test_two_ticks_resume_an_elapsed_pause_once(container: Container) -> None:
    run_id = await _queued_schedule_run(container)
    _PollingNode.resumes = 0

    await asyncio.gather(
        tick_canonical_execution(container),
        tick_canonical_execution(container),
    )

    finished = await container.run_store.get_run(run_id)
    assert finished is not None and finished.status is RunStatus.COMPLETED
    assert _PollingNode.resumes == 1


async def test_one_failing_half_does_not_silence_the_others(
    container: Container, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    run_id = await _queued_schedule_run(container)
    calls = {"chat": 0}
    real_chat = container.recover_stranded_chat_admissions

    async def _broken(**_kwargs: Any) -> int:
        raise RuntimeError("store outage")

    async def _chat(**kwargs: Any) -> int:
        calls["chat"] += 1
        return await real_chat(**kwargs)

    monkeypatch.setattr(container, "resume_parked_runs", _broken)
    monkeypatch.setattr(container, "recover_stranded_chat_admissions", _chat)

    await tick_canonical_execution(container)

    started = await container.run_store.get_run(run_id)
    assert started is not None and started.status is not RunStatus.QUEUED
    assert calls["chat"] == 1
    assert "canonical_execution_parked_runs_tick_failed" in caplog.text


async def test_tick_recovers_a_queued_multi_node_graph(container: Container) -> None:
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="two step",
        nodes=[
            Node(node_id="a", node_type=_StepNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: SCHEDULE_SOURCE,
            "executor": "durable_graph",
            **durable_graph_launch_provenance(inputs={"marker": "m"}),
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    await tick_canonical_execution(container)

    finished = await container.run_store.get_run(run.run_id)
    assert finished is not None and finished.status is RunStatus.COMPLETED


async def test_tick_without_a_container_is_a_noop() -> None:
    assert await tick_canonical_execution(object()) == 0


async def test_a_synchronous_tick_result_counts_as_nothing_processed() -> None:
    class _Container:
        def execute_admitted_runs(self, *, limit: int = 100) -> int:
            return 7

    assert await tick_canonical_execution(_Container()) == 0


async def test_graph_recovery_runs_when_the_event_publisher_is_absent(
    container: Container,
) -> None:
    container.canonical_event_publisher = None  # type: ignore[assignment]
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="two step unpublished",
        nodes=[
            Node(node_id="a", node_type=_StepNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: SCHEDULE_SOURCE,
            "executor": "durable_graph",
            **durable_graph_launch_provenance(inputs={"marker": "m"}),
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    await tick_canonical_execution(container)

    finished = await container.run_store.get_run(run.run_id)
    assert finished is not None and finished.status is RunStatus.COMPLETED


async def test_tick_leaves_a_hive_legacy_graph_queued(container: Container) -> None:
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="hive legacy",
        nodes=[
            Node(node_id="a", node_type=_StepNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: "hive_legacy_dag",
            "executor": "durable_graph",
            **durable_graph_launch_provenance(inputs={"marker": "m"}),
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    await tick_canonical_execution(container)

    held = await container.run_store.get_run(run.run_id)
    assert held is not None and held.status is RunStatus.QUEUED


async def test_tick_leaves_a_parameterized_schedule_graph_queued(container: Container) -> None:
    """Schedule inputs are not in the durable launch snapshot.

    Checkpoint reconstruction would start the Graph with empty inputs, so a
    multi-node schedule Run that carries ``schedule_inputs`` stays QUEUED.
    """
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="parameterized schedule",
        nodes=[
            Node(node_id="a", node_type=_StepNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: SCHEDULE_SOURCE,
            "executor": "durable_graph",
            SCHEDULE_INPUTS_KEY: {"marker": "configured"},
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    await tick_canonical_execution(container)

    held = await container.run_store.get_run(run.run_id)
    assert held is not None and held.status is RunStatus.QUEUED
    if container.graph_run_store is not None:
        assert await container.graph_run_store.get(run.run_id) is None


async def test_tick_leaves_an_evolve_graph_queued(container: Container) -> None:
    """Evolve recovery owns ``admission_source=evolve`` and its own resolver."""
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="evolve cycle",
        nodes=[
            Node(node_id="a", node_type=_StepNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: "evolve",
            "executor": "durable_graph",
            **durable_graph_launch_provenance(inputs={"marker": "m"}),
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    await tick_canonical_execution(container)

    held = await container.run_store.get_run(run.run_id)
    assert held is not None and held.status is RunStatus.QUEUED
    if container.graph_run_store is not None:
        assert await container.graph_run_store.get(run.run_id) is None


async def test_running_tick_drives_the_container_without_a_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    reached = asyncio.Event()

    class _Container:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            nonlocal calls
            calls += 1
            if calls >= 2:
                reached.set()
            return 0

        async def resume_parked_runs(self, *, limit: int = 100) -> int:
            return 0

        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            return 0

        async def recover_stranded_chat_admissions(self, *, limit: int = 100) -> int:
            return 0

    monkeypatch.setattr(cadence, "_INTERVAL_S", 0.01)
    assert start_canonical_execution_tick(_Container())
    assert start_canonical_execution_tick(_Container())
    await asyncio.wait_for(reached.wait(), timeout=5)
    await stop_canonical_execution_tick()
    stopped_at = calls
    await asyncio.sleep(0.05)
    assert calls == stopped_at


async def test_stop_without_a_started_cadence_is_noop() -> None:
    assert cadence._task is None
    await stop_canonical_execution_tick()
    assert cadence._task is None


async def test_stop_clears_a_cadence_that_already_finished() -> None:
    async def finished() -> None:
        return None

    cadence._task = asyncio.create_task(finished())
    await cadence._task
    await stop_canonical_execution_tick()
    assert cadence._task is None


async def test_cancelling_stop_call_leaves_cadence_joinable() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    class _Blocked:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            entered.set()
            await release.wait()
            return 0

    start_canonical_execution_tick(_Blocked())
    await entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    stopper = asyncio.create_task(stop_canonical_execution_tick())
    await asyncio.sleep(0)
    stopper.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopper
    assert cadence._task is cadence_task
    release.set()
    await asyncio.wait_for(cadence_task, timeout=1)
    assert not cadence_task.cancelled()


async def test_stop_tolerates_cadence_cancellation() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    class _Blocked:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            entered.set()
            await release.wait()
            return 0

    start_canonical_execution_tick(_Blocked())
    await entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    stopper = asyncio.create_task(stop_canonical_execution_tick())
    await asyncio.sleep(0)
    cadence_task.cancel()
    await asyncio.wait_for(stopper, timeout=1)
    assert cadence_task.cancelled()
    assert cadence._task is None
    release.set()


async def test_stop_joins_when_the_registered_stop_event_is_already_cleared() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    class _Blocked:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            entered.set()
            await release.wait()
            return 0

    start_canonical_execution_tick(_Blocked())
    await entered.wait()
    original = cadence._stopping
    assert original is not None
    cadence._stopping = None
    stopper = asyncio.create_task(stop_canonical_execution_tick())
    await asyncio.sleep(0)
    release.set()
    original.set()
    await asyncio.wait_for(stopper, timeout=2)
    assert cadence._task is None


async def test_stop_leaves_a_replacement_cadence_registered() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    class _Blocked:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            entered.set()
            await release.wait()
            return 0

    start_canonical_execution_tick(_Blocked())
    await entered.wait()
    original = cadence._task
    assert original is not None
    stopper = asyncio.create_task(stop_canonical_execution_tick())
    await asyncio.sleep(0)

    async def replacement() -> None:
        return None

    replacement_task = asyncio.create_task(replacement())
    cadence._task = replacement_task
    release.set()
    await asyncio.wait_for(stopper, timeout=2)
    assert cadence._task is replacement_task
    await replacement_task
    cadence._task = None
    cadence._stopping = None


async def test_stop_cancels_a_tick_that_outlives_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    class _Blocked:
        async def execute_admitted_runs(self, *, limit: int = 100) -> int:
            entered.set()
            await release.wait()
            return 0

    start_canonical_execution_tick(_Blocked())
    await entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    monkeypatch.setattr(cadence, "_STOP_TIMEOUT_S", 0.01)
    await asyncio.wait_for(stop_canonical_execution_tick(), timeout=2)
    assert cadence_task.cancelled()
    assert cadence._task is None
    release.set()


async def test_the_running_cadence_starts_a_queued_graph_without_a_manual_tick(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#62 and #3381: the server cadence, not a test caller, starts the Graph."""
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="cadence graph",
        nodes=[
            Node(node_id="a", node_type=_StepNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: SCHEDULE_SOURCE,
            "executor": "durable_graph",
            **durable_graph_launch_provenance(inputs={"marker": "m"}),
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    queued = await container.run_store.get_run(run.run_id)
    assert queued is not None and queued.status is RunStatus.QUEUED

    monkeypatch.setattr(cadence, "_INTERVAL_S", 0.01)
    assert start_canonical_execution_tick(container)
    deadline = asyncio.get_running_loop().time() + 5
    finished = queued
    while asyncio.get_running_loop().time() < deadline:
        current = await container.run_store.get_run(run.run_id)
        if current is not None and current.status is RunStatus.COMPLETED:
            finished = current
            break
        await asyncio.sleep(0.01)
    await stop_canonical_execution_tick()

    assert finished.status is RunStatus.COMPLETED
    assert finished.result == {"text": "m"}


async def test_tick_polls_a_remote_delegation_and_finishes_the_graph(
    container: Container,
) -> None:
    """A parked remote wait is woken by the server cadence, not by Hive."""
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="remote wait",
        nodes=[
            Node(node_id="a", node_type=_RemoteWaitNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: SCHEDULE_SOURCE,
            "executor": "durable_graph",
            **durable_graph_launch_provenance(inputs={"marker": "m"}),
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    await tick_canonical_execution(container)
    parked = await container.run_store.get_run(run.run_id)
    assert parked is not None and parked.status is RunStatus.PAUSED

    peer = _Peer()
    container.guest_peers = peer
    await tick_canonical_execution(container)

    finished = await container.run_store.get_run(run.run_id)
    assert peer.calls == 1
    assert finished is not None and finished.status is RunStatus.COMPLETED
    assert finished.result == {"text": "m"}


async def test_tick_leaves_a_hive_legacy_remote_wait_parked(container: Container) -> None:
    """Hive legacy Graphs keep their own recovery owner, including remote waits."""
    workspace = "server-canonical-execution"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="hive remote wait",
        nodes=[
            Node(node_id="a", node_type=_RemoteWaitNode.kind, parameters={"marker": "m"}),
            Node(node_id="b", node_type=_StepNode.kind, parameters={"marker": "m"}),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: "hive_legacy_dag",
            "executor": "durable_graph",
            **durable_graph_launch_provenance(inputs={"marker": "m"}),
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert container.graph_run_store is not None
    resolver = container.node_resolver

    def _resolver(_run: object) -> object:
        return resolver()

    await recover_queued_graph_runs(
        store=container.graph_run_store,
        run_store=container.run_store,
        node_resolver_factory=_resolver,
        eligible=lambda run: run.provenance.get(ADMISSION_SOURCE) == "hive_legacy_dag",
        admission_source="hive_legacy_dag",
    )
    parked = await container.run_store.get_run(run.run_id)
    assert parked is not None and parked.status is RunStatus.PAUSED

    peer = _Peer()
    container.guest_peers = peer
    await tick_canonical_execution(container)

    held = await container.run_store.get_run(run.run_id)
    assert peer.calls == 0
    assert held is not None and held.status is RunStatus.PAUSED
