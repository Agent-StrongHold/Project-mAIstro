"""Cancellation of a Run stops a remote owner's lease renewal (#3348)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import aiosqlite
import pytest

from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import AttemptStatus, InMemoryRunStore, RunStatus
from maistro.runs.lifecycle import InvalidLifecycleTransition
from maistro.runs.sqlite_store import SqliteRunStore
from maistro.runs.store import AttemptNotFound, RunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


@asynccontextmanager
async def _open_store(kind: str) -> AsyncIterator[tuple[RunStore, Graph]]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-1")
    project = await projects.create(
        workspace_id="ws-1",
        parent_project_id=root.project_id,
        name="Cancel",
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


async def _leased_attempt(store: RunStore, graph: Graph) -> tuple[str, str, str]:
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    attempt = await store.create_attempt(node_run.node_run_id, lease_holder="remote-owner")
    assert attempt.execution_lease is not None
    token = attempt.execution_lease.fencing_token
    await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING, fencing_token=token)
    return run.run_id, attempt.attempt_id, token


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["memory", "sqlite"])
async def test_renewal_stops_after_the_run_is_cancelled(kind: str) -> None:
    async with _open_store(kind) as (store, graph):
        run_id, attempt_id, token = await _leased_attempt(store, graph)
        await store.transition_run(run_id, RunStatus.CANCELLED, error="cancelled elsewhere")

        before = await store.get_attempt(attempt_id)
        assert before is not None and before.execution_lease is not None
        assert before.status is AttemptStatus.RUNNING
        expiry = before.execution_lease.expires_at

        with pytest.raises(InvalidLifecycleTransition, match="Run was cancelled"):
            await store.renew_lease(attempt_id, fencing_token=token, ttl=timedelta(seconds=30))

        attempt = await store.get_attempt(attempt_id)
        assert attempt is not None and attempt.execution_lease is not None
        assert attempt.execution_lease.expires_at == expiry


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["memory", "sqlite"])
async def test_renewal_still_extends_a_live_run(kind: str) -> None:
    async with _open_store(kind) as (store, graph):
        _run_id, attempt_id, token = await _leased_attempt(store, graph)
        before = await store.get_attempt(attempt_id)
        assert before is not None and before.execution_lease is not None

        renewal_at = before.execution_lease.expires_at or datetime.now(UTC)
        renewed = await store.renew_lease(
            attempt_id, fencing_token=token, ttl=timedelta(seconds=30), at=renewal_at
        )
        expected = renewal_at + timedelta(seconds=30)
        assert renewed.execution_lease is not None
        assert renewed.execution_lease.expires_at == expected

        persisted = await store.get_attempt(attempt_id)
        assert persisted is not None and persisted.execution_lease is not None
        assert persisted.execution_lease.expires_at == expected


@pytest.mark.asyncio
async def test_renewal_refuses_an_attempt_that_does_not_exist(
    spine: tuple[RunStore, str, str],
) -> None:
    store, _workspace, _project_id = spine
    with pytest.raises(AttemptNotFound):
        await store.renew_lease("missing-attempt", fencing_token="token", ttl=timedelta(seconds=30))
