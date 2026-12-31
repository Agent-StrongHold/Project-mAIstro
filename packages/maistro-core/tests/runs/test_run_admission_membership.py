"""Run creation refuses a principal without current Workspace membership (#3343)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import aiosqlite
import pytest

from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.sqlite_store import SqliteRunStore
from maistro.runs.store import InMemoryRunStore, RunStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied


async def _memory() -> tuple[RunStore, InMemoryWorkspaceStore, Graph, str]:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    workspace = await workspaces.create(creator_user_id="owner", name="Admit")
    root = await projects.root_for_workspace(workspace.workspace_id)
    graph = Graph(
        workspace_id=workspace.workspace_id,
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    store = InMemoryRunStore(project_store=projects, workspace_store=workspaces)
    return store, workspaces, graph, "owner"


async def _sqlite() -> tuple[RunStore, Any, Graph, str, aiosqlite.Connection]:
    conn = await aiosqlite.connect(":memory:")
    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

    projects = SqliteProjectScopeStore(conn)
    await projects.ensure_schema()
    workspaces = SqliteWorkspaceStore(conn, project_store=projects)
    await workspaces.ensure_schema()
    workspace = await workspaces.create(creator_user_id="owner", name="Admit")
    root = await projects.root_for_workspace(workspace.workspace_id)
    graph = Graph(
        workspace_id=workspace.workspace_id,
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    store = SqliteRunStore(conn, project_store=projects, workspace_store=workspaces)
    await store.ensure_schema()
    return store, workspaces, graph, "owner", conn


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["memory", "sqlite"])
async def test_run_creation_refuses_a_principal_without_membership(kind: str) -> None:
    conn = None
    if kind == "memory":
        store, _workspaces, graph, _owner = await _memory()
    else:
        store, _workspaces, graph, _owner, conn = await _sqlite()
    try:
        with pytest.raises(WorkspaceAuthorizationDenied):
            await store.create_run(graph, actor_principal_id="outsider")
        assert await store.list_recent_runs(graph.workspace_id, limit=10) == []
    finally:
        if conn is not None:
            await conn.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["memory", "sqlite"])
async def test_run_creation_refuses_after_membership_is_removed(kind: str) -> None:
    conn = None
    if kind == "memory":
        store, workspaces, graph, owner = await _memory()
    else:
        store, workspaces, graph, owner, conn = await _sqlite()
    try:
        await workspaces.set_membership(
            graph.workspace_id, user_id="alice", role=WorkspaceRole.CONTRIBUTOR
        )
        admitted = await store.create_run(graph, actor_principal_id="alice")
        assert admitted.actor_principal_id == "alice"
        await workspaces.remove_membership(graph.workspace_id, user_id="alice")
        with pytest.raises(WorkspaceAuthorizationDenied):
            await store.create_run(graph, actor_principal_id="alice")
        remaining = await store.list_recent_runs(graph.workspace_id, limit=10)
        assert [run.run_id for run in remaining] == [admitted.run_id]
        assert owner == "owner"
    finally:
        if conn is not None:
            await conn.close()


@pytest.mark.asyncio
async def test_a_current_member_can_create_a_run() -> None:
    store, workspaces, graph, owner = await _memory()
    await workspaces.set_membership(graph.workspace_id, user_id="member", role=WorkspaceRole.MEMBER)
    run = await store.create_run(graph, actor_principal_id="member")
    assert run.actor_principal_id == "member"
    owned = await store.create_run(graph, actor_principal_id=owner)
    assert owned.actor_principal_id == owner


@pytest.mark.asyncio
async def test_the_workspace_agent_can_create_a_run_in_its_own_workspace() -> None:
    from maistro.workspaces.agent_delegation.identity import AgentId
    from maistro.workspaces.agent_delegation.model import workspace_agent_principal_id

    store, _workspaces, graph, owner = await _memory()
    agent = workspace_agent_principal_id(graph.workspace_id)
    run = await store.create_run(graph, actor_principal_id=agent)
    assert run.actor_principal_id == agent
    owned = AgentId.mint(owner, graph.workspace_id, "persistent")
    delegated = await store.create_run(graph, actor_principal_id=str(owned))
    assert delegated.actor_principal_id == str(owned)
    with pytest.raises(WorkspaceAuthorizationDenied):
        await store.create_run(
            graph, actor_principal_id=workspace_agent_principal_id("other-workspace")
        )


@pytest.mark.asyncio
async def test_sqlite_workspace_agent_admission_uses_the_insert_connection() -> None:
    from maistro.workspaces.agent_delegation.model import workspace_agent_principal_id

    store, _workspaces, graph, _owner, conn = await _sqlite()
    try:
        agent = workspace_agent_principal_id(graph.workspace_id)
        run = await store.create_run(graph, actor_principal_id=agent)
        assert run.actor_principal_id == agent
        with pytest.raises(WorkspaceAuthorizationDenied):
            await store.create_run(
                graph, actor_principal_id=workspace_agent_principal_id("other-workspace")
            )
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_postgres_run_creation_rechecks_membership_in_the_insert(
    pg_pool: Any,
) -> None:
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.runs.pg_store import PgRunStore
    from maistro.workspaces.pg_store import PgWorkspaceStore

    workspace_id = f"ws-admit-{uuid4().hex}"
    projects = PgProjectScopeStore(pg_pool)
    workspaces = PgWorkspaceStore(pg_pool, project_store=projects)
    await workspaces.create(creator_user_id="owner", name=workspace_id, workspace_id=workspace_id)
    root = await projects.root_for_workspace(workspace_id)
    graph = Graph(
        workspace_id=workspace_id,
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    store = PgRunStore(pg_pool, project_store=projects, workspace_store=workspaces)
    with pytest.raises(WorkspaceAuthorizationDenied):
        await store.create_run(graph, actor_principal_id="outsider")
    admitted = await store.create_run(graph, actor_principal_id="owner")
    assert admitted.actor_principal_id == "owner"
    from maistro.workspaces.agent_delegation.model import workspace_agent_principal_id

    agent = await store.create_run(
        graph, actor_principal_id=workspace_agent_principal_id(workspace_id)
    )
    assert agent.actor_principal_id == workspace_agent_principal_id(workspace_id)
