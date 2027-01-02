"""projects.children is one operation in process, over REST, and over WebSocket."""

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


async def test_projects_children_matches_in_process_rest_and_websocket(api) -> None:
    app, client, workspaces, projects = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Alpha"}).json()["workspace_id"]
    root = client.get(f"/workspaces/{workspace_id}/projects/root").json()
    child = client.post(
        f"/workspaces/{workspace_id}/projects",
        json={"parent_project_id": root["project_id"], "name": "Delivery"},
    ).json()
    call = OperationCall(
        name="projects.children",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace_id, "project_id": root["project_id"]},
    )
    in_process = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    rest = client.get(f"/workspaces/{workspace_id}/projects/{root['project_id']}/children")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "children-1",
                "name": "projects.children",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": root["project_id"]},
            }
        )
        rpc = socket.receive_json()
    assert in_process.status == 200
    assert rest.status_code == 200
    assert rpc["status"] == 200
    child_ids = [item["project_id"] for item in rest.json()]
    assert child["project_id"] in child_ids
    assert [item["project_id"] for item in in_process.body["children"]] == child_ids
    assert [item["project_id"] for item in rpc["body"]["children"]] == child_ids


async def test_projects_children_hides_a_foreign_workspace(api) -> None:
    app, client, workspaces, projects = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Alpha"}).json()["workspace_id"]
    root = client.get(f"/workspaces/{workspace_id}/projects/root").json()
    _as_user(app, "mallory")
    call = OperationCall(
        name="projects.children",
        version="1",
        principal_id="mallory",
        payload={"workspace_id": workspace_id, "project_id": root["project_id"]},
    )
    in_process = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    rest = client.get(f"/workspaces/{workspace_id}/projects/{root['project_id']}/children")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "children-2",
                "name": "projects.children",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": root["project_id"]},
            }
        )
        rpc = socket.receive_json()
    assert in_process.status == 404
    assert rest.status_code == 404
    assert rpc["status"] == 404
    assert in_process.body == {"detail": "Workspace not found"}
    assert rpc["body"] == in_process.body
