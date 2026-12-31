"""A forked Graph Run is executed, and a failed fork leaves no partial child (#3338)."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from pydantic import BaseModel

from maistro.container import create_container
from maistro.graph import Graph, Node
from maistro.graph.durable_runs import run_durable_graph
from maistro.graph.nodes import BaseNode, NodeContext, pause_until, register_node
from maistro.runs.model import RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.config import AgentConfig

_WORKSPACE = "ws-fork-consumer"


class _ForkWaitIn(BaseModel):
    pass


class _ForkWaitOut(BaseModel):
    done: bool = True


_FORK_WAIT_REACHES: dict[str, int] = {}


class _ForkWaitNode(BaseNode):
    kind: ClassVar[str] = "test.fork_due_wait"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _ForkWaitIn
    output_schema: ClassVar[type[BaseModel]] = _ForkWaitOut

    async def _execute(self, inputs: _ForkWaitIn, ctx: NodeContext) -> _ForkWaitOut:
        reaches = _FORK_WAIT_REACHES.get(ctx.run_id, 0) + 1
        _FORK_WAIT_REACHES[ctx.run_id] = reaches
        if reaches == 1:
            pause_until(
                "waiting_on_jira_subtasks",
                resume_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        return _ForkWaitOut()


with contextlib.suppress(ValueError):
    register_node(_ForkWaitNode)


async def _completed_parent() -> tuple[object, str]:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    if await container.workspace_store.get(_WORKSPACE) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=_WORKSPACE, workspace_id=_WORKSPACE
        )
    root = await container.project_scope_store.create_root(_WORKSPACE)
    graph = Graph(
        workspace_id=_WORKSPACE,
        project_id=root.project_id,
        name="one step",
        nodes=[Node(node_id="step", node_type="transform.alias_keys")],
    )
    run = await container.run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    finished = await run_durable_graph(
        graph,
        store=container.graph_run_store,
        node_resolver=container.node_resolver(),
        run_id=run.run_id,
        run_store=container.run_store,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert finished.status is RunStatus.COMPLETED
    return container, run.run_id


@pytest.mark.asyncio
async def test_a_forked_run_is_executed_by_the_production_recovery_tick() -> None:
    container, parent_id = await _completed_parent()
    child = await container.graph_run_store.fork_from_state(
        parent_id, 1, "replay the completed step"
    )
    assert child.run.status is RunStatus.QUEUED

    await container.recover_abandoned_attempts()
    await container.execute_admitted_runs()

    settled = await container.run_store.get_run(child.run.run_id)
    assert settled is not None
    assert settled.status is not RunStatus.QUEUED
    assert settled.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_a_failed_fork_continuation_does_not_leave_an_open_child() -> None:
    container, parent_id = await _completed_parent()
    continuations = container.graph_run_store._continuations

    async def _refuse(_continuation: object) -> None:
        raise RuntimeError("continuation store unavailable")

    continuations.create = _refuse  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="continuation store unavailable"):
        await container.graph_run_store.fork_from_state(parent_id, 1, "replay the completed step")

    children = [
        run
        for run in await container.run_store.list_by_status(RunStatus.QUEUED)
        if run.parent_run_id == parent_id
    ]
    assert children == []
    parent = await container.run_store.get_run(parent_id)
    assert parent is not None and parent.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_fork_recovery_is_a_noop_without_a_store_or_a_positive_limit() -> None:
    container, _parent_id = await _completed_parent()
    assert await container.recover_forked_graph_runs(limit=0) == 0
    store = container.graph_run_store
    container.graph_run_store = None
    try:
        assert await container.recover_forked_graph_runs() == 0
    finally:
        container.graph_run_store = store


@pytest.mark.asyncio
async def test_recovery_rebuilds_a_fork_whose_continuation_never_landed() -> None:
    from datetime import UTC, datetime

    from maistro.graph.durable_runs.time_travel import fork_provenance
    from maistro.runs.sources import DURABLE_GRAPH_FORK_SOURCE

    container, parent_id = await _completed_parent()
    parent = await container.run_store.get_run(parent_id)
    assert parent is not None
    snapshot = await container.graph_run_store.load_state(parent_id, 1)
    child = await container.run_store.create_run(
        parent.graph.materialize(),
        parent_run_id=parent_id,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance=fork_provenance(
            parent=parent,
            source_sequence=snapshot.sequence,
            source_state_hash=snapshot.state_hash,
            reason="replay the completed step",
            forked_at=datetime.now(UTC),
        ),
        initial_status=RunStatus.QUEUED,
    )
    assert child.provenance.get("admission_source") == DURABLE_GRAPH_FORK_SOURCE
    assert await container.graph_run_store.get(child.run_id) is None

    await container.recover_forked_graph_runs()

    repaired = await container.graph_run_store.get(child.run_id)
    assert repaired is not None
    settled = await container.run_store.get_run(child.run_id)
    assert settled is not None
    assert settled.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_recovery_cancels_a_partial_fork_it_cannot_rebuild() -> None:
    from maistro.runs.model import POST_TERMINAL_CHILD_PROVENANCE
    from maistro.runs.sources import ADMISSION_SOURCE, DURABLE_GRAPH_FORK_SOURCE

    container, parent_id = await _completed_parent()
    parent = await container.run_store.get_run(parent_id)
    assert parent is not None
    # A completed parent accepts a child only when provenance names that
    # parent. The post-terminal fact satisfies admission; repair still
    # cancels because the fork fact itself never landed.
    child = await container.run_store.create_run(
        parent.graph.materialize(),
        parent_run_id=parent_id,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={
            ADMISSION_SOURCE: DURABLE_GRAPH_FORK_SOURCE,
            POST_TERMINAL_CHILD_PROVENANCE: {"parent_run_id": parent_id},
        },
        initial_status=RunStatus.QUEUED,
    )

    await container.recover_forked_graph_runs()

    settled = await container.run_store.get_run(child.run_id)
    assert settled is not None
    assert settled.status is RunStatus.CANCELLED
    assert settled.error == "fork admission did not finish"


@pytest.mark.asyncio
async def test_recovery_cancels_a_partial_fork_when_the_store_cannot_load_state() -> None:
    from datetime import UTC, datetime

    from maistro.graph.durable_runs.time_travel import fork_provenance

    container, parent_id = await _completed_parent()
    parent = await container.run_store.get_run(parent_id)
    assert parent is not None
    snapshot = await container.graph_run_store.load_state(parent_id, 1)
    child = await container.run_store.create_run(
        parent.graph.materialize(),
        parent_run_id=parent_id,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance=fork_provenance(
            parent=parent,
            source_sequence=snapshot.sequence,
            source_state_hash=snapshot.state_hash,
            reason="replay the completed step",
            forked_at=datetime.now(UTC),
        ),
        initial_status=RunStatus.QUEUED,
    )
    store = container.graph_run_store

    class _NoLoad:
        def __init__(self, inner: object) -> None:
            self._inner = inner

        async def get(self, run_id: str) -> object:
            return await self._inner.get(run_id)  # type: ignore[attr-defined]

        async def create(self, record: object) -> object:
            return await self._inner.create(record)  # type: ignore[attr-defined]

        async def list_due(self, **kwargs: object) -> object:
            return await self._inner.list_due(**kwargs)  # type: ignore[attr-defined]

    container.graph_run_store = _NoLoad(store)
    try:
        await container.recover_forked_graph_runs()
    finally:
        container.graph_run_store = store

    settled = await container.run_store.get_run(child.run_id)
    assert settled is not None
    assert settled.status is RunStatus.CANCELLED


@pytest.mark.asyncio
async def test_a_continuation_collision_does_not_cancel_the_fork() -> None:
    container, parent_id = await _completed_parent()
    continuations = container.graph_run_store._continuations
    original = continuations.create

    async def _collide(continuation: object) -> None:
        await original(continuation)
        raise ValueError("run_id collision")

    continuations.create = _collide  # type: ignore[method-assign]
    child = await container.graph_run_store.fork_from_state(
        parent_id, 1, "replay the completed step"
    )
    settled = await container.run_store.get_run(child.run.run_id)
    assert settled is not None
    assert settled.status is RunStatus.QUEUED
    assert await container.graph_run_store.get(child.run.run_id) is not None


@pytest.mark.asyncio
async def test_a_due_forked_wait_is_resumed_by_the_recovery_tick() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    if await container.workspace_store.get(_WORKSPACE) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=_WORKSPACE, workspace_id=_WORKSPACE
        )
    root = await container.project_scope_store.create_root(_WORKSPACE)
    graph = Graph(
        workspace_id=_WORKSPACE,
        project_id=root.project_id,
        name="due wait",
        nodes=[Node(node_id="wait", node_type="test.fork_due_wait")],
    )
    run = await container.run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    waiting = await run_durable_graph(
        graph,
        store=container.graph_run_store,
        node_resolver=container.node_resolver(),
        run_id=run.run_id,
        run_store=container.run_store,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert waiting.status is RunStatus.WAITING
    parent = await container.graph_run_store.get(run.run_id)
    assert parent is not None
    child = await container.graph_run_store.fork_from_state(run.run_id, 4, "replay the wait")
    # The queued child starts, parks on an already-elapsed wait, and the same
    # tick resumes that due continuation. Queued recovery alone would leave it
    # WAITING.
    await container.recover_forked_graph_runs()
    settled = await container.run_store.get_run(child.run.run_id)
    assert settled is not None
    assert settled.status is RunStatus.COMPLETED
