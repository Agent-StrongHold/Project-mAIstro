"""A forked Graph Run is executed, and a failed fork leaves no partial child (#3338)."""

from __future__ import annotations

import pytest

from maistro.container import create_container
from maistro.graph import Graph, Node
from maistro.graph.durable_runs import run_durable_graph
from maistro.runs.model import RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.config import AgentConfig

_WORKSPACE = "ws-fork-consumer"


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
