"""projects.memberships is one operation in process, over REST, and over WebSocket."""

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


async def test_projects_memberships_matches_in_process_rest_and_websocket(api) -> None:
    app, client, workspaces, projects = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Alpha"}).json()["workspace_id"]
    root = client.get(f"/workspaces/{workspace_id}/projects/root").json()
    call = OperationCall(
        name="projects.memberships",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace_id, "project_id": root["project_id"]},
    )
    in_process = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    rest = client.get(f"/workspaces/{workspace_id}/projects/{root['project_id']}/memberships")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "memberships-1",
                "name": "projects.memberships",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": root["project_id"]},
            }
        )
        rpc = socket.receive_json()
    assert in_process.status == 200
    assert rest.status_code == 200
    assert rpc["status"] == 200
    rest_ids = [item["principal_id"] for item in rest.json()]
    assert [item["principal_id"] for item in in_process.body["memberships"]] == rest_ids
    assert [item["principal_id"] for item in rpc["body"]["memberships"]] == rest_ids


async def test_projects_memberships_refuses_a_contributor_and_hides_an_outsider(api) -> None:
    app, client, workspaces, projects = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Alpha"}).json()["workspace_id"]
    root = client.get(f"/workspaces/{workspace_id}/projects/root").json()
    client.put(f"/workspaces/{workspace_id}/members/bob", json={"role": "contributor"})
    payload = {"workspace_id": workspace_id, "project_id": root["project_id"]}

    _as_user(app, "bob")
    contributor = await execute_operation(
        OperationCall(
            name="projects.memberships", version="1", principal_id="bob", payload=payload
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    contributor_rest = client.get(
        f"/workspaces/{workspace_id}/projects/{root['project_id']}/memberships"
    )
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "memberships-2",
                "name": "projects.memberships",
                "version": "1",
                "payload": payload,
            }
        )
        contributor_rpc = socket.receive_json()

    _as_user(app, "mallory")
    outsider = await execute_operation(
        OperationCall(
            name="projects.memberships", version="1", principal_id="mallory", payload=payload
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    outsider_rest = client.get(
        f"/workspaces/{workspace_id}/projects/{root['project_id']}/memberships"
    )
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "memberships-3",
                "name": "projects.memberships",
                "version": "1",
                "payload": payload,
            }
        )
        outsider_rpc = socket.receive_json()

    assert contributor.status == 403
    assert contributor.body == {"detail": "Workspace owner permission required"}
    assert contributor_rest.status_code == 403
    assert contributor_rest.json()["detail"] == "Workspace owner permission required"
    assert contributor_rpc["status"] == 403
    assert contributor_rpc["body"] == contributor.body
    assert outsider.status == 404
    assert outsider.body == {"detail": "Workspace not found"}
    assert outsider_rest.status_code == 404
    assert outsider_rpc["status"] == 404
    assert outsider_rpc["body"] == outsider.body
