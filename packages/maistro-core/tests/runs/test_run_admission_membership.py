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
    claimed = await store.claim_run_by_effect(
        graph,
        effect_key=f"admit-{uuid4().hex}",
        actor_principal_id="owner",
    )
    assert claimed.claimed is True
    assert claimed.run.actor_principal_id == "owner"
    with pytest.raises(WorkspaceAuthorizationDenied):
        await store.claim_run_by_effect(
            graph,
            effect_key=f"admit-outsider-{uuid4().hex}",
            actor_principal_id="outsider",
        )


class _RaisingWorkspaceStore:
    async def get(self, workspace_id: str, *, principal_id: str | None = None) -> None:
        from maistro.workspaces.model import WorkspaceNotFound

        raise WorkspaceNotFound(workspace_id)

    async def get_membership(
        self, workspace_id: str, *, user_id: str, principal_id: str | None = None
    ) -> None:
        from maistro.workspaces.model import WorkspaceNotFound

        raise WorkspaceNotFound(workspace_id)


class _UnknownRole:
    value = "guest"


class _UnknownMembership:
    role = _UnknownRole()


class _UnknownRoleStore:
    async def get_membership(
        self, workspace_id: str, *, user_id: str, principal_id: str | None = None
    ) -> _UnknownMembership:
        return _UnknownMembership()

    async def lock_and_read_membership(
        self, conn: object, workspace_id: str, *, user_id: str
    ) -> _UnknownMembership:
        return _UnknownMembership()


class _FetchvalConn:
    def __init__(self, found: object) -> None:
        self.found = found

    async def fetchval(self, sql: str, workspace_id: str) -> object:
        return self.found


class _SqliteCursor:
    def __init__(self, row: object) -> None:
        self.row = row

    async def fetchone(self) -> object:
        return self.row


class _SqliteConn:
    def __init__(self, row: object) -> None:
        self.row = row

    async def execute(self, sql: str, params: tuple[str]) -> _SqliteCursor:
        return _SqliteCursor(self.row)


@pytest.mark.asyncio
async def test_admission_helpers_refuse_the_unusable_principals_and_roles() -> None:
    from types import SimpleNamespace

    from maistro.runs.admission_membership import (
        membership_user_id,
        require_insert_membership,
        require_membership_role,
        require_pg_membership,
        require_store_membership,
    )
    from maistro.workspaces.agent_delegation.model import workspace_agent_principal_id

    with pytest.raises(WorkspaceAuthorizationDenied):
        membership_user_id("maistro-agent:not-an-id")
    with pytest.raises(WorkspaceAuthorizationDenied):
        require_membership_role("guest")
    with pytest.raises(WorkspaceAuthorizationDenied):
        require_membership_role(None)

    store, workspaces, graph, owner = await _memory()
    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_store_membership(workspaces, workspace_id=graph.workspace_id, principal_id="")
    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_store_membership(
            workspaces, workspace_id="missing-workspace", principal_id=owner
        )
    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_store_membership(
            _RaisingWorkspaceStore(),  # type: ignore[arg-type]
            workspace_id=graph.workspace_id,
            principal_id=owner,
        )
    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_store_membership(
            _UnknownRoleStore(),  # type: ignore[arg-type]
            workspace_id=graph.workspace_id,
            principal_id=owner,
        )
    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_store_membership(
            _RaisingWorkspaceStore(),  # type: ignore[arg-type]
            workspace_id="missing-workspace",
            principal_id=workspace_agent_principal_id("missing-workspace"),
        )
    await require_store_membership(None, workspace_id=graph.workspace_id, principal_id=owner)

    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_insert_membership(
            workspaces, None, workspace_id=graph.workspace_id, principal_id=""
        )
    await require_insert_membership(
        workspaces, None, workspace_id=graph.workspace_id, principal_id=owner
    )
    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_insert_membership(
            _UnknownRoleStore(),  # type: ignore[arg-type]
            object(),
            workspace_id=graph.workspace_id,
            principal_id=owner,
        )
    await require_insert_membership(None, None, workspace_id="ws", principal_id=owner)

    assert await _workspace_present(None, "ws") is None
    assert await _workspace_present(object(), "ws") is None
    assert await _workspace_present(SimpleNamespace(execute=object()), "ws") is None
    assert await _workspace_present(SimpleNamespace(execute=_no_fetchone), "ws") is None
    assert await _workspace_present(_FetchvalConn(1), "ws") is True
    assert await _workspace_present(_FetchvalConn(None), "ws") is False
    assert await _workspace_present(_SqliteConn((1,)), "ws") is True
    assert await _workspace_present(_SqliteConn(None), "ws") is False

    await require_pg_membership(_FetchvalConn("ws"), None, workspace_id="ws", principal_id=owner)
    await require_pg_membership(
        _FetchvalConn(graph.workspace_id),
        workspaces,
        workspace_id=graph.workspace_id,
        principal_id=owner,
    )
    with pytest.raises(WorkspaceAuthorizationDenied):
        await require_pg_membership(
            _FetchvalConn(None),
            workspaces,
            workspace_id="missing-workspace",
            principal_id=owner,
        )
    assert store is not None


async def _workspace_present(conn: object, workspace_id: str) -> bool | None:
    from maistro.runs.admission_membership import _workspace_present_on_conn

    return await _workspace_present_on_conn(conn, workspace_id)


async def _no_fetchone(sql: str, params: tuple[str]) -> object:
    return object()


@pytest.mark.asyncio
async def test_a_run_store_without_a_workspace_binder_is_left_alone() -> None:
    from maistro.container import _bind_run_store_workspace

    bound: list[object] = []

    class _Binder:
        def bind_workspace_store(self, workspace_store: object) -> None:
            bound.append(workspace_store)

    marker = object()
    _bind_run_store_workspace(object(), object())
    _bind_run_store_workspace(_Binder(), marker)
    assert bound == [marker]


@pytest.mark.asyncio
async def test_the_queue_names_the_workspace_a_submission_admits_into() -> None:
    from maistro.tasks.queue import TaskQueue

    queue = TaskQueue()
    assert await queue.effective_admission_workspace("named-workspace") == "named-workspace"
