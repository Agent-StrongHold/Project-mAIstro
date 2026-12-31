"""Canonical Run list, Invocation summaries, and live subscribe (#1036)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import (
    InMemoryInvocationStore,
    Invocation,
    InvocationStatus,
    InvocationUsage,
)
from maistro.graph.definitions import Graph, Node
from maistro.identity import Principal
from maistro.runs.model import RunStatus
from maistro.runs.scoped_reads import RunNotVisible
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.runs.wiring import wire_execution_spine
from maistro.tasks import queue as queue_module
from maistro.tasks.queue import configure_task_queue
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import runs as runs_api
from maistro_server.api.auth import verify_api_key
from maistro_server.main import app

WORKSPACE = "/tmp/maistro-workspace/test"  # nosec B108 — API contract, gated by the route


class _Provider:
    name = "inspection-provider"
    slot = "model.chat"
    trust_tier = "trusted"


@pytest.fixture
async def wired():
    previous = queue_module._queue
    queue_module._queue = None
    (
        scope_store,
        run_store,
        admitter,
        _templates,
        _schedules,
        _continuations,
    ) = await wire_execution_spine(None, workspace_id="test-workspace")
    workspaces = InMemoryWorkspaceStore(project_store=scope_store)
    await workspaces.create(
        creator_user_id="dev", name="test-workspace", workspace_id="test-workspace"
    )
    invocations = InMemoryInvocationStore()
    configure_task_queue(admitter=admitter)
    runs_api.configure_run_store(run_store)
    runs_api.configure_run_boundary(RunStoreBoundary(run_store, workspaces, scope_store))
    runs_api.configure_invocation_store(invocations)
    previous_interval = runs_api._subscribe_interval_s
    runs_api._subscribe_interval_s = 0.01
    try:
        yield {
            "runs": run_store,
            "workspaces": workspaces,
            "projects": scope_store,
            "invocations": invocations,
        }
    finally:
        queue_module._queue = previous
        runs_api.configure_run_store(None)
        runs_api.configure_run_retry(None)
        runs_api.configure_run_boundary(None)
        runs_api.configure_invocation_store(None)
        runs_api._subscribe_interval_s = previous_interval


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _submit(client: TestClient) -> dict[str, Any]:
    response = client.post(
        "/tasks", json={"description": "Add a hello endpoint", "workspace": WORKSPACE}
    )
    assert response.status_code == 202
    return response.json()


async def _invocation_for(run_id: str, project_id: str) -> Invocation:
    binding = Binding(
        binding_id="binding-inspect",
        workspace_id="test-workspace",
        project_id=project_id,
        capability="model.chat",
    )
    now = datetime.now(UTC)
    return Invocation(
        invocation_id="inv-inspect",
        run_id=run_id,
        scope_kind="run",
        workspace_id="test-workspace",
        project_id=project_id,
        actor_id="dev",
        binding=ResolvedBinding.from_provider(binding, _Provider()),
        effect_key="chat",
        effect_scope=f"run:{run_id}:chat",
        status=InvocationStatus.COMPLETED,
        request={"prompt": "secret prompt"},
        result={"text": "secret result"},
        usage=InvocationUsage(model="test-model", cost_cents=12.5, input_units=3, output_units=2),
        created_at=now,
        started_at=now,
        finished_at=now,
    )


async def test_list_returns_this_workspace_and_hides_a_foreign_one(
    wired, client: TestClient
) -> None:
    created = _submit(client)
    listed = client.get("/runs", params={"workspace_id": "test-workspace"})
    assert listed.status_code == 200
    body = listed.json()
    assert [row["run_id"] for row in body] == [created["run_id"]]
    assert body[0]["finished_at"] is None
    assert body[0]["status"] == "queued"

    foreign = client.get("/runs", params={"workspace_id": "other-workspace"})
    assert foreign.status_code == 404
    assert "Run not found" in foreign.json()["error"]["message"]


async def test_list_without_a_store_is_503(client: TestClient) -> None:
    previous = runs_api._run_store
    runs_api.configure_run_store(None)
    try:
        refused = client.get("/runs", params={"workspace_id": "test-workspace"})
        assert refused.status_code == 503
    finally:
        runs_api.configure_run_store(previous)


async def test_invocation_summary_omits_payloads(wired, client: TestClient) -> None:
    created = _submit(client)
    run = await wired["runs"].get_run(created["run_id"])
    assert run is not None
    await wired["invocations"].create(await _invocation_for(run.run_id, run.project_id))

    response = client.get(f"/runs/{run.run_id}/invocations")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["invocation_id"] == "inv-inspect"
    assert row["operation"] == "model.chat"
    assert row["model"] == "test-model"
    assert row["authorizing_principal"] == "dev"
    assert row["acting_principal"] == "dev"
    assert row["status"] == "completed"
    assert row["cost_cents"] == 12.5
    assert row["created_at"]
    assert row["finished_at"]
    assert "request" not in row
    assert "result" not in row
    assert "secret prompt" not in response.text
    assert "secret result" not in response.text


async def test_invocations_for_a_missing_or_foreign_run_are_404(wired, client: TestClient) -> None:
    assert client.get("/runs/no-such-run/invocations").status_code == 404

    await wired["workspaces"].create(
        creator_user_id="someone",
        name="foreign-workspace",
        workspace_id="foreign-workspace",
    )
    foreign_project = await wired["projects"].create_root("foreign-workspace")
    graph = Graph(
        workspace_id="foreign-workspace",
        project_id=foreign_project.project_id,
        name="foreign",
        nodes=[Node(node_type="transform.format_markdown", name="n")],
    )
    foreign = await wired["runs"].create_run(graph, actor_principal_id="someone")
    refused = client.get(f"/runs/{foreign.run_id}/invocations")
    assert refused.status_code == 404
    assert "Run not found" in refused.json()["error"]["message"]


async def test_subscribe_sends_canonical_state_and_stops_when_membership_ends(
    wired, client: TestClient
) -> None:
    created = _submit(client)
    run_id = created["run_id"]

    class _RevokingBoundary:
        def __init__(self, inner: RunStoreBoundary) -> None:
            self._inner = inner
            self.calls = 0

        async def require_run(self, run_id: str, *, principal_id: str) -> Any:
            self.calls += 1
            if self.calls > 1:
                raise RunNotVisible
            return await self._inner.require_run(run_id, principal_id=principal_id)

    runs_api.configure_run_boundary(_RevokingBoundary(runs_api.get_run_boundary()))  # type: ignore[arg-type]

    with client.websocket_connect(f"/runs/{run_id}/subscribe") as socket:
        first = socket.receive_json()
        assert first["run_id"] == run_id
        assert first["status"] == "queued"
        assert first["finished_at"] is None
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


async def test_subscribe_closes_after_the_terminal_snapshot(wired, client: TestClient) -> None:
    created = _submit(client)
    run_id = created["run_id"]
    store = wired["runs"]
    run = await store.get_run(run_id)
    assert run is not None
    for status in (RunStatus.RUNNING, RunStatus.COMPLETED):
        run = await store.transition_run(run_id, status)

    with client.websocket_connect(f"/runs/{run_id}/subscribe") as socket:
        snapshot = socket.receive_json()
        assert snapshot["run_id"] == run_id
        assert snapshot["status"] == "completed"
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


async def test_subscribe_stops_when_the_client_leaves_an_unchanged_run(
    wired, client: TestClient
) -> None:
    created = _submit(client)
    run_id = created["run_id"]

    class _CountingBoundary:
        def __init__(self, inner: RunStoreBoundary) -> None:
            self._inner = inner
            self.calls = 0

        async def require_run(self, run_id: str, *, principal_id: str) -> Any:
            self.calls += 1
            return await self._inner.require_run(run_id, principal_id=principal_id)

    boundary = _CountingBoundary(runs_api.get_run_boundary())  # type: ignore[arg-type]
    runs_api.configure_run_boundary(boundary)  # type: ignore[arg-type]

    with client.websocket_connect(f"/runs/{run_id}/subscribe") as socket:
        first = socket.receive_json()
        assert first["status"] == "queued"
    await asyncio.sleep(0.05)
    settled = boundary.calls
    await asyncio.sleep(0.08)
    assert boundary.calls == settled


async def test_owner_reads_invocation_payloads(wired, client: TestClient) -> None:
    created = _submit(client)
    run = await wired["runs"].get_run(created["run_id"])
    assert run is not None
    await wired["invocations"].create(await _invocation_for(run.run_id, run.project_id))

    response = client.get(f"/runs/{run.run_id}/invocations/inv-inspect")
    assert response.status_code == 200
    body = response.json()
    assert body["invocation_id"] == "inv-inspect"
    assert body["request"] == {"prompt": "secret prompt"}
    assert body["result"] == {"text": "secret result"}


async def test_member_cannot_read_invocation_payloads(wired, client: TestClient) -> None:
    created = _submit(client)
    run = await wired["runs"].get_run(created["run_id"])
    assert run is not None
    await wired["invocations"].create(await _invocation_for(run.run_id, run.project_id))
    await wired["workspaces"].set_membership(
        "test-workspace", user_id="member", role=WorkspaceRole.MEMBER
    )
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="member", roles=frozenset({"user"})
    )
    try:
        summary = client.get(f"/runs/{run.run_id}/invocations")
        assert summary.status_code == 200
        assert "secret prompt" not in summary.text
        denied = client.get(f"/runs/{run.run_id}/invocations/inv-inspect")
        assert denied.status_code == 404
        assert "secret prompt" not in denied.text
        assert "secret result" not in denied.text
    finally:
        app.dependency_overrides.pop(verify_api_key, None)


async def test_invocation_payload_for_a_missing_or_foreign_record_is_404(
    wired, client: TestClient
) -> None:
    created = _submit(client)
    run = await wired["runs"].get_run(created["run_id"])
    assert run is not None
    assert client.get(f"/runs/{run.run_id}/invocations/no-such").status_code == 404

    other = _submit(client)
    other_run = await wired["runs"].get_run(other["run_id"])
    assert other_run is not None
    foreign = await _invocation_for(other_run.run_id, other_run.project_id)
    foreign = foreign.model_copy(update={"invocation_id": "inv-other"})
    await wired["invocations"].create(foreign)
    assert client.get(f"/runs/{run.run_id}/invocations/inv-other").status_code == 404


async def test_subscribe_to_a_missing_run_closes(wired, client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/runs/no-such-run/subscribe"),
    ):
        pass


async def test_invocation_reads_refuse_when_the_store_is_missing(wired, client: TestClient) -> None:
    created = _submit(client)
    runs_api.configure_invocation_store(None)
    response = client.get(f"/runs/{created['run_id']}/invocations")
    assert response.status_code == 503


async def test_subscribe_refuses_when_authorization_or_the_run_wiring_is_missing(
    wired, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _submit(client)
    run_id = created["run_id"]

    async def _deny(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(runs_api, "_authorize_ws", _deny)
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(f"/runs/{run_id}/subscribe"),
    ):
        pass
    monkeypatch.undo()

    runs_api.configure_run_store(None)
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(f"/runs/{run_id}/subscribe"),
    ):
        pass
    runs_api.configure_run_store(wired["runs"])

    runs_api.configure_run_boundary(None)
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(f"/runs/{run_id}/subscribe"),
    ):
        pass


async def test_subscribe_ignores_a_client_frame_and_skips_an_unchanged_snapshot(
    wired, client: TestClient
) -> None:
    created = _submit(client)
    run_id = created["run_id"]

    class _CountingBoundary:
        def __init__(self, inner: RunStoreBoundary) -> None:
            self._inner = inner
            self.calls = 0

        async def require_run(self, run_id: str, *, principal_id: str) -> Any:
            self.calls += 1
            return await self._inner.require_run(run_id, principal_id=principal_id)

    boundary = _CountingBoundary(runs_api.get_run_boundary())  # type: ignore[arg-type]
    runs_api.configure_run_boundary(boundary)  # type: ignore[arg-type]

    with client.websocket_connect(f"/runs/{run_id}/subscribe") as socket:
        first = socket.receive_json()
        assert first["status"] == "queued"
        socket.send_text("ping")
        await asyncio.sleep(0.05)
        assert boundary.calls >= 2


async def test_subscribe_closes_when_the_boundary_disappears_during_the_stream(
    wired, client: TestClient
) -> None:
    created = _submit(client)
    run_id = created["run_id"]
    with client.websocket_connect(f"/runs/{run_id}/subscribe") as socket:
        assert socket.receive_json()["run_id"] == run_id
        runs_api.configure_run_boundary(None)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
