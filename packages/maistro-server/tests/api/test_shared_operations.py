"""projects.get is one operation in process, over REST, and over WebSocket (#3378)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from maistro.config.settings import Settings, get_settings
from maistro.operations import OperationCall, execute_operation, reset_idempotency
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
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


async def _owned_project(client: TestClient, app: FastAPI) -> tuple[str, str, str]:
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Alpha"}).json()["workspace_id"]
    root = client.get(f"/workspaces/{workspace_id}/projects/root").json()
    created = client.post(
        f"/workspaces/{workspace_id}/projects",
        json={"parent_project_id": root["project_id"], "name": "Delivery"},
    ).json()
    return workspace_id, created["project_id"], created["name"]


async def test_projects_get_matches_in_process_rest_and_websocket(api) -> None:
    app, client, workspaces, projects = api
    workspace_id, project_id, name = await _owned_project(client, app)
    call = OperationCall(
        name="projects.get",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace_id, "project_id": project_id},
        idempotency_key="read-1",
    )
    in_process = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    rest = client.get(f"/workspaces/{workspace_id}/projects/{project_id}")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "rpc-1",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
                "idempotency_key": "read-1",
            }
        )
        rpc = socket.receive_json()

    assert in_process.status == 200
    assert rest.status_code == 200
    assert rpc["status"] == 200
    assert in_process.body["name"] == name
    assert rest.json()["project_id"] == project_id
    assert rpc["body"]["project_id"] == project_id
    assert in_process.body["project_id"] == rest.json()["project_id"] == rpc["body"]["project_id"]


async def test_projects_get_hides_a_foreign_project_on_every_transport(api) -> None:
    app, client, workspaces, projects = api
    workspace_id, project_id, _name = await _owned_project(client, app)
    _as_user(app, "mallory")
    call = OperationCall(
        name="projects.get",
        version="1",
        principal_id="mallory",
        payload={"workspace_id": workspace_id, "project_id": project_id},
    )
    in_process = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    rest = client.get(f"/workspaces/{workspace_id}/projects/{project_id}")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "rpc-2",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        rpc = socket.receive_json()

    assert in_process.status == 404
    assert rest.status_code == 404
    assert rpc["status"] == 404
    assert in_process.body == rest.json() == rpc["body"]
    assert in_process.body["detail"] == "Workspace not found"


async def test_projects_get_refuses_a_blank_id_and_an_unknown_version(api) -> None:
    app, client, workspaces, projects = api
    workspace_id, _project_id, _name = await _owned_project(client, app)
    blank = OperationCall(
        name="projects.get",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace_id, "project_id": " "},
    )
    unknown = OperationCall(
        name="projects.get",
        version="9",
        principal_id="alice",
        payload={"workspace_id": workspace_id, "project_id": "missing"},
    )
    blank_result = await execute_operation(
        blank, workspace_store=workspaces, project_store=projects
    )
    version_result = await execute_operation(
        unknown, workspace_store=workspaces, project_store=projects
    )
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "rpc-3",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": " "},
            }
        )
        blank_rpc = socket.receive_json()
        socket.send_json(
            {
                "id": "rpc-4",
                "name": "projects.get",
                "version": "9",
                "payload": {"workspace_id": workspace_id, "project_id": "missing"},
            }
        )
        version_rpc = socket.receive_json()

    assert blank_result.status == 422
    assert blank_rpc["status"] == 422
    assert version_result.status == 422
    assert version_rpc["status"] == 422


async def test_projects_get_replays_an_idempotency_key_and_refuses_a_different_payload(
    api,
) -> None:
    app, client, workspaces, projects = api
    workspace_id, project_id, _name = await _owned_project(client, app)
    root = client.get(f"/workspaces/{workspace_id}/projects/root").json()
    first = OperationCall(
        name="projects.get",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace_id, "project_id": project_id},
        idempotency_key="same-read",
    )
    replay = await execute_operation(first, workspace_store=workspaces, project_store=projects)
    again = await execute_operation(first, workspace_store=workspaces, project_store=projects)
    conflict = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": root["project_id"]},
            idempotency_key="same-read",
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "rpc-5",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": root["project_id"]},
                "idempotency_key": "same-read",
            }
        )
        rpc = socket.receive_json()

    assert replay.status == 200
    assert again.body == replay.body
    assert conflict.status == 409
    assert rpc["status"] == 409


async def test_operations_socket_refuses_a_missing_principal_and_missing_stores(api) -> None:
    app, client, _workspaces, _projects = api
    operations_api._principal_override = None
    app.dependency_overrides[get_settings] = lambda: Settings(api_keys=["ops:secret"])
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/operations"):
        pass
    assert refused.value.code == 1008
    app.dependency_overrides.pop(get_settings, None)

    _as_user(app, "alice")
    operations_api.configure_operation_stores(None, None)
    with pytest.raises(WebSocketDisconnect) as unavailable, client.websocket_connect("/operations"):
        pass
    assert unavailable.value.code == 1011


async def test_operations_socket_refuses_a_call_that_is_not_an_object(api) -> None:
    app, client, _workspaces, _projects = api
    _as_user(app, "alice")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(["projects.get"])
        refused = socket.receive_json()
        socket.send_json(
            {
                "id": "rpc-6",
                "name": "projects.get",
                "version": "1",
                "payload": "nope",
            }
        )
        bad_payload = socket.receive_json()
        socket.send_json(
            {
                "id": "rpc-7",
                "name": "projects.get",
                "version": "1",
                "idempotency_key": 7,
            }
        )
        blank_key = socket.receive_json()
    assert refused["status"] == 422
    assert bad_payload["status"] == 422
    assert blank_key["status"] == 422


async def test_losing_membership_ends_the_open_operations_socket(api) -> None:
    app, client, workspaces, _projects = api
    workspace_id, project_id, _name = await _owned_project(client, app)
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.CONTRIBUTOR)
    _as_user(app, "bob")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "before",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        assert socket.receive_json()["status"] == 200
        await workspaces.remove_membership(workspace_id, user_id="bob")
        socket.send_json(
            {
                "id": "after",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        refused = socket.receive_json()
    assert refused["id"] == "after"
    assert refused["status"] == 404
    assert refused["body"] == {"detail": "Workspace not found"}


async def test_parallel_operation_sockets_keep_their_own_answers(api) -> None:
    app, client, _workspaces, _projects = api
    workspace_id, project_id, _name = await _owned_project(client, app)
    with (
        client.websocket_connect("/operations") as first,
        client.websocket_connect("/operations") as second,
    ):
        first.send_json(
            {
                "id": "one",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        second.send_json(
            {
                "id": "two",
                "name": "projects.get",
                "version": "9",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        first_reply = first.receive_json()
        second_reply = second.receive_json()
    assert first_reply["id"] == "one"
    assert first_reply["status"] == 200
    assert second_reply["id"] == "two"
    assert second_reply["status"] == 422


async def test_reconnect_resumes_from_the_cursor_without_a_second_effect(api) -> None:
    app, client, _workspaces, _projects = api
    workspace_id, project_id, _name = await _owned_project(client, app)
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "first",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
                "idempotency_key": "resume-1",
            }
        )
        first = socket.receive_json()
    assert first["status"] == 200
    assert first["cursor"] == 1

    with client.websocket_connect("/operations?cursor=0") as socket:
        replay = socket.receive_json()
        socket.send_json(
            {
                "id": "second",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
                "idempotency_key": "resume-2",
            }
        )
        second = socket.receive_json()
    assert replay["id"] == "first"
    assert replay["cursor"] == 1
    assert replay["status"] == 200
    assert replay["body"]["project_id"] == project_id
    assert second["id"] == "second"
    assert second["cursor"] == 2
    assert second["status"] == 200

    with client.websocket_connect("/operations?cursor=2") as socket:
        socket.send_json(
            {
                "id": "third",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        third = socket.receive_json()
    assert third["id"] == "third"
    assert third["cursor"] == 3


async def test_reconnect_after_membership_loss_does_not_replay_the_project(api) -> None:
    app, client, workspaces, _projects = api
    workspace_id, project_id, _name = await _owned_project(client, app)
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.CONTRIBUTOR)
    _as_user(app, "bob")
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "seen",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
                "idempotency_key": "bob-read",
            }
        )
        assert socket.receive_json()["status"] == 200
    await workspaces.remove_membership(workspace_id, user_id="bob")
    with client.websocket_connect("/operations?cursor=0") as socket:
        replay = socket.receive_json()
    assert replay["status"] == 404
    assert replay["body"] == {"detail": "Workspace not found"}
    assert "project_id" not in replay["body"]


async def test_reconnect_replays_a_refused_call(api) -> None:
    app, client, _workspaces, _projects = api
    await _owned_project(client, app)
    with client.websocket_connect("/operations") as socket:
        socket.send_json(["not", "an", "object"])
        refused = socket.receive_json()
    assert refused["status"] == 422
    with client.websocket_connect("/operations?cursor=0") as socket:
        replay = socket.receive_json()
    assert replay["cursor"] == refused["cursor"]
    assert replay["status"] == 422
    assert replay["body"] == {"detail": "Operation call must be an object"}


async def test_operation_socket_charges_the_principal_rate_budget(
    api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    monkeypatch.setenv("RATE_LIMIT_BURST", "0")
    get_settings.cache_clear()
    app, client, _workspaces, _projects = api
    workspace_id, project_id, _name = await _owned_project(client, app)
    with client.websocket_connect("/operations") as socket:
        socket.send_json(
            {
                "id": "one",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        first = socket.receive_json()
        socket.send_json(
            {
                "id": "two",
                "name": "projects.get",
                "version": "1",
                "payload": {"workspace_id": workspace_id, "project_id": project_id},
            }
        )
        second = socket.receive_json()
    assert first["status"] == 200
    assert second["status"] == 429
    assert second["body"] == {"detail": "Too many requests"}
