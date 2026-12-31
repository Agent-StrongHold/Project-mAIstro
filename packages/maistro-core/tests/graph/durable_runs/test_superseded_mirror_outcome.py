"""A superseded Attempt cannot settle a NodeRun through the durable graph mirror (#3346)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import aiosqlite
import pytest

from maistro.graph import Graph, Node
from maistro.graph.durable_runs.spine import mirror_node_run
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import (
    AcceptedNodeOutcome,
    AttemptResult,
    AttemptStatus,
    InMemoryRunStore,
    RunIntegrityError,
    RunStatus,
)
from maistro.runs.sqlite_store import SqliteRunStore
from maistro.runs.store import RunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


@asynccontextmanager
async def _open_store(kind: str) -> AsyncIterator[tuple[RunStore, Graph]]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-1")
    project = await projects.create(
        workspace_id="ws-1",
        parent_project_id=root.project_id,
        name="Mirror",
    )
    graph = Graph(
        workspace_id="ws-1",
        project_id=project.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    if kind == "memory":
        yield InMemoryRunStore(project_store=projects), graph
        return
    conn = await aiosqlite.connect(":memory:")
    store = SqliteRunStore(conn, project_store=projects)
    try:
        await store.ensure_schema()
        yield store, graph
    finally:
        await conn.close()


async def _running_node(store: RunStore, graph: Graph) -> str:
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    return node_run.node_run_id


async def _completed_attempt(store: RunStore, node_run_id: str, holder: str) -> object:
    attempt = await store.create_attempt(node_run_id, lease_holder=holder)
    assert attempt.execution_lease is not None
    token = attempt.execution_lease.fencing_token
    await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING, fencing_token=token)
    return await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.COMPLETED,
        result={"from": holder},
        fencing_token=token,
    )


def _outcome(node_run_id: str, attempt: object, holder: str) -> AcceptedNodeOutcome:
    return AcceptedNodeOutcome(
        node_run_id=node_run_id,
        attempt_result=AttemptResult.from_attempt(attempt),
        logical_status=RunStatus.COMPLETED,
        result={"from": holder},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["memory", "sqlite"])
async def test_mirror_rejects_an_outcome_from_a_superseded_attempt(kind: str) -> None:
    async with _open_store(kind) as (store, graph):
        node_run_id = await _running_node(store, graph)
        stale = await _completed_attempt(store, node_run_id, "worker-A")
        await store.transition_node_run(node_run_id, RunStatus.WAITING, error="orphaned")
        await store.transition_node_run(node_run_id, RunStatus.RUNNING)
        await store.create_attempt(node_run_id, lease_holder="worker-B")

        current = await store.get_node_run(node_run_id)
        assert current is not None
        mirrored = current.model_copy(
            update={
                "status": RunStatus.COMPLETED,
                "result": {"from": "worker-A"},
                "accepted_outcome": _outcome(node_run_id, stale, "worker-A"),
            }
        )

        with pytest.raises(RunIntegrityError, match="superseded"):
            await mirror_node_run(mirrored, run_store=store)

        settled = await store.get_node_run(node_run_id)
        assert settled is not None
        assert settled.status is RunStatus.RUNNING
        assert settled.accepted_outcome is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["memory", "sqlite"])
async def test_store_rejects_a_superseded_accepted_outcome_without_an_explicit_fence(
    kind: str,
) -> None:
    async with _open_store(kind) as (store, graph):
        node_run_id = await _running_node(store, graph)
        stale = await _completed_attempt(store, node_run_id, "worker-A")
        await store.transition_node_run(node_run_id, RunStatus.WAITING, error="orphaned")
        await store.transition_node_run(node_run_id, RunStatus.RUNNING)
        await store.create_attempt(node_run_id, lease_holder="worker-B")

        with pytest.raises(RunIntegrityError, match="superseded"):
            await store.transition_node_run(
                node_run_id,
                RunStatus.COMPLETED,
                result={"from": "worker-A"},
                accepted_outcome=_outcome(node_run_id, stale, "worker-A"),
            )


@pytest.mark.asyncio
async def test_mirror_still_commits_the_current_attempt() -> None:
    async with _open_store("memory") as (store, graph):
        node_run_id = await _running_node(store, graph)
        current_attempt = await _completed_attempt(store, node_run_id, "worker-A")
        node_run = await store.get_node_run(node_run_id)
        assert node_run is not None
        mirrored = node_run.model_copy(
            update={
                "status": RunStatus.COMPLETED,
                "result": {"from": "worker-A"},
                "accepted_outcome": _outcome(node_run_id, current_attempt, "worker-A"),
            }
        )
        await mirror_node_run(mirrored, run_store=store)
        settled = await store.get_node_run(node_run_id)
        assert settled is not None
        assert settled.status is RunStatus.COMPLETED
        assert settled.accepted_outcome is not None
