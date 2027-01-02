"""Task admission checks Workspace membership itself (#3343)."""

from __future__ import annotations

import aiosqlite
import pytest
from httpx import ASGITransport, AsyncClient

from maistro.runs.wiring import wire_execution_spine
from maistro.tasks import queue as queue_module
from maistro.tasks.http_contract import WORKSPACE_ID_HEADER
from maistro.tasks.queue import configure_task_queue
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api.runs import configure_run_boundary, configure_run_store
from maistro_server.api.workspace_access import configure_workspace_store
from maistro_server.main import app

TASK_WORKSPACE = "/tmp/maistro-workspace/test"  # nosec B108 -- API contract fixture


@pytest.fixture
async def durable_spine(tmp_path, monkeypatch):
    previous = queue_module._queue
    queue_module._queue = None
    monkeypatch.delenv("WORKSPACE_SCOPE_KEY", raising=False)
    monkeypatch.delenv("TASK_DELEGATION_KEY", raising=False)
    conn = await aiosqlite.connect(tmp_path / "spine.db")
    (
        scope_store,
        run_store,
        admitter,
        _templates,
        _schedules,
        _continuations,
    ) = await wire_execution_spine(conn, workspace_id="default")
    workspaces = InMemoryWorkspaceStore(project_store=scope_store)
    await workspaces.create(creator_user_id="dev", name="default", workspace_id="default")
    await workspaces.set_membership("default", user_id="alice", role=WorkspaceRole.CONTRIBUTOR)
    run_store.bind_workspace_store(workspaces)
    configure_task_queue(admitter=admitter)
    configure_run_store(run_store)
    configure_workspace_store(workspaces)
    from maistro.runs.store_boundary import RunStoreBoundary

    configure_run_boundary(RunStoreBoundary(run_store, workspaces, scope_store))
    try:
        yield scope_store, run_store, workspaces
    finally:
        configure_run_store(None)
        configure_run_boundary(None)
        configure_workspace_store(None)
        queue_module._queue = previous
        await conn.close()


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as test_client:
        yield test_client


async def test_default_install_admits_a_member_without_a_workspace_scope_key(
    durable_spine, client: AsyncClient
) -> None:
    _scope, run_store, _workspaces = durable_spine
    response = await client.post(
        "/tasks",
        headers={WORKSPACE_ID_HEADER: "default"},
        json={"description": "member task", "workspace": TASK_WORKSPACE},
    )
    assert response.status_code == 202, response.text
    run = await run_store.get_run(response.json()["run_id"])
    assert run is not None
    assert run.workspace_id == "default"


async def test_task_admission_refuses_a_principal_without_membership(
    durable_spine, client: AsyncClient, monkeypatch
) -> None:
    _scope, run_store, _workspaces = durable_spine
    monkeypatch.setenv("API_KEYS", '["outsider:outsider-secret"]')
    from maistro.config.settings import get_settings

    get_settings.cache_clear()
    response = await client.post(
        "/tasks",
        headers={
            "Authorization": "Bearer outsider-secret",
            WORKSPACE_ID_HEADER: "default",
        },
        json={"description": "outsider task", "workspace": TASK_WORKSPACE},
    )
    assert response.status_code in {403, 404}
    assert await run_store.list_recent_runs("default", limit=10) == []
