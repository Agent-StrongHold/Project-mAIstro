"""workspaces.get is one operation in process, over REST, and over WebSocket."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.operations import OperationCall, execute_operation, reset_idempotency
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore
from maistro_server.api import operations as operations_api
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal


def _as_user(app: FastAPI, user_id: str) -> None:
    principal = Principal(user_id=user_id, roles=frozenset({"user"}))
    app.dependency_overrides[verify_api_key] = lambda: principal
    operations_api._principal_override = lambda: principal


@pytest.fixture
async def api() -> AsyncIterator[
    tuple[FastAPI, TestClient, InMemoryWorkspaceStore, InMemoryProjectScopeStore]
]:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    app = FastAPI()
    app.state.container = SimpleNamespace(project_scope_store=projects)
    app.include_router(workspace_api.router)
    app.include_router(operations_api.router)
    workspace_api.configure_workspace_store(workspaces)
    operations_api.configure_operation_stores(workspaces, projects)
    reset_idempotency()
    client = TestClient(app)
    try:
        yield app, client, workspaces, projects
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)
        operations_api.configure_operation_stores(None, None)
        operations_api._principal_override = None


async def test_workspaces_get_matches_in_process_rest_and_websocket(api) -> None:
    app, client, workspaces, projects = api
    _as_user(app, "alice")
    created = client.post("/workspaces", json={"name": "Alpha"}).json()
    workspace_id = created["workspace_id"]
    call = OperationCall(
        name="workspaces.get",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace_id},
    )
    in_process = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    rest = client.get(f"/workspaces/{workspace_id}")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "workspace-1",
                "name": "workspaces.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id},
            }
        )
        rpc = socket.receive_json()
    assert in_process.status == 200
    assert rest.status_code == 200
    assert rpc["status"] == 200
    assert (
        in_process.body["workspace_id"]
        == rest.json()["workspace_id"]
        == rpc["body"]["workspace_id"]
    )
    assert rest.json()["name"] == "Alpha"


async def test_workspaces_get_hides_a_foreign_workspace(api) -> None:
    app, client, workspaces, projects = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Alpha"}).json()["workspace_id"]
    _as_user(app, "mallory")
    call = OperationCall(
        name="workspaces.get",
        version="1",
        principal_id="mallory",
        payload={"workspace_id": workspace_id},
    )
    in_process = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    rest = client.get(f"/workspaces/{workspace_id}")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "workspace-2",
                "name": "workspaces.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id},
            }
        )
        rpc = socket.receive_json()
    assert in_process.status == 404
    assert rest.status_code == 404
    assert rpc["status"] == 404
    assert in_process.body == {"detail": "Workspace not found"}
    assert rest.json()["detail"] == "Workspace not found"
    assert rpc["body"] == in_process.body
