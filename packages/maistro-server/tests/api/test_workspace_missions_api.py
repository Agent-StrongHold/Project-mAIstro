"""Workspace mission queue projected from canonical Runs (H-24)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from maistro.container import create_container
from maistro.graph.definitions import Graph, Node
from maistro.identity import Principal
from maistro.runs.model import RunStatus
from maistro.runs.task_kinds import DELEGATE_NODE_KIND
from maistro.tasks.admission import TASK_QUEUE_SOURCE
from maistro.tasks.queue import configure_task_queue, reset_task_queue
from maistro.types import AgentConfig
from maistro.workspaces import WorkspaceRole
from maistro_server.api import workspace_missions
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app

pytestmark = pytest.mark.contract("behavioral")


def _as_user(app: FastAPI, user: str) -> None:
    principal = Principal(user_id=user, roles=frozenset({"user"}))
    app.dependency_overrides[verify_api_key] = lambda: principal


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[SimpleNamespace]:
    container = await create_container(AgentConfig(router_api_key="k"))
    workspace = await container.workspace_store.create(creator_user_id="owner", name="Alpha")
    await container.workspace_store.set_membership(
        workspace.workspace_id, user_id="member", role=WorkspaceRole.MEMBER, principal_id="owner"
    )
    app = FastAPI()
    app.state.container = container
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(container.workspace_store)
    workspace_missions.configure_workspace_missions(tmp_path / "missions.json")
    configure_task_queue(
        admitter=container.task_admitter,
        idempotency_store=container.task_idempotency,
        acceptance_policy=container.task_acceptance_policy,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        try:
            yield SimpleNamespace(
                app=app,
                client=client,
                container=container,
                workspace_id=workspace.workspace_id,
                store_path=tmp_path / "missions.json",
            )
        finally:
            app.dependency_overrides.clear()
            workspace_api.configure_workspace_store(None)
            workspace_missions.configure_workspace_missions(None)
            reset_task_queue()
            await container.aclose()


def _url(api: SimpleNamespace, suffix: str = "") -> str:
    return f"/workspaces/{api.workspace_id}/missions{suffix}"


async def _create(api: SimpleNamespace, name: str = "Beds") -> dict[str, Any]:
    response = await api.client.post(
        _url(api), json={"name": name, "description": "Finish the beds", "priority": "high"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


async def _node_id(api: SimpleNamespace, run_id: str) -> str:
    stored = await api.container.run_store.get_run(run_id)
    assert stored is not None
    return stored.graph.materialize().nodes[0].node_id


def test_production_server_mounts_workspace_mission_routes() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/missions" in paths
    assert "/v1/workspaces/{workspace_id}/missions/{mission_id}/steps" in paths
    assert "/v1/tasks/missions" not in paths


def test_mission_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in workspace_missions.__dict__
    assert "msvcrt" not in workspace_missions.__dict__


def test_mission_windows_lock_helpers_use_msvcrt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    calls: list[int] = []

    class FakeMsvcrt:
        LK_LOCK = 1
        LK_UNLCK = 2

        @staticmethod
        def locking(_fd: int, mode: int, _nbytes: int) -> None:
            calls.append(mode)

    monkeypatch.setattr(workspace_missions.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        workspace_missions._lock_exclusive(handle)
        workspace_missions._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        workspace_missions._lock_exclusive(handle)
        workspace_missions._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_create_admits_a_run_and_the_mission_id_is_the_run_id(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    assert created["id"] == created["run_id"]
    assert created["name"] == "Beds"
    assert created["priority"] == "high"
    assert created["status"] == "queued"
    assert created["assigned_agents"] == []
    stored = await api.container.run_store.get_run(created["run_id"])
    assert stored is not None
    assert stored.workspace_id == api.workspace_id
    assert stored.provenance["admission_source"] == TASK_QUEUE_SOURCE
    assert stored.graph.materialize().nodes[0].node_type == DELEGATE_NODE_KIND

    listed = await api.client.get(_url(api))
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [created["id"]]

    opened = await api.client.get(_url(api, f"/{created['id']}"))
    assert opened.status_code == 200
    assert opened.json()["run_id"] == created["run_id"]

    steps = await api.client.get(_url(api, f"/{created['id']}/steps"))
    assert steps.status_code == 200
    assert steps.json() == []


async def test_steps_come_from_node_runs_and_name_no_agent(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    node_id = await _node_id(api, created["run_id"])
    await api.container.run_store.create_node_run(created["run_id"], node_id=node_id)
    steps = await api.client.get(_url(api, f"/{created['id']}/steps"))
    assert steps.status_code == 200
    body = steps.json()
    assert len(body) == 1
    assert body[0]["name"] == node_id
    assert body[0]["agent_id"] is None
    assert body[0]["mission_id"] == created["run_id"]


async def test_status_write_is_refused_and_the_run_stays_queued(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    refused = await api.client.patch(
        _url(api, f"/{created['id']}/status"), json={"status": "completed"}
    )
    assert refused.status_code == 409
    stored = await api.container.run_store.get_run(created["run_id"])
    assert stored is not None
    assert stored.status is RunStatus.QUEUED


async def test_guidance_is_kept_and_starts_no_work(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    before = await api.container.run_store.list_recent_runs(api.workspace_id, limit=100)
    guided = await api.client.post(
        _url(api, f"/{created['id']}/guidance"), json={"text": "Use the cedar boards"}
    )
    assert guided.status_code == 200
    assert guided.json()["queued_tasks"] == []
    assert guided.json()["status"] == "queued"
    after = await api.container.run_store.list_recent_runs(api.workspace_id, limit=100)
    assert [run.run_id for run in after] == [run.run_id for run in before]
    stored = json.loads(api.store_path.read_text(encoding="utf-8"))
    rows = stored["guidance"][f"{api.workspace_id}\n{created['run_id']}"]
    assert rows[0]["text"] == "Use the cedar boards"


async def test_clear_hides_a_terminal_run_and_leaves_the_run(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    open_clear = await api.client.post(_url(api, "/clear"), json={})
    assert open_clear.status_code == 200
    assert open_clear.json() == {"removed": 0}

    await api.container.run_store.transition_run(created["run_id"], RunStatus.RUNNING)
    await api.container.run_store.transition_run(
        created["run_id"], RunStatus.COMPLETED, result={"ok": True}
    )
    cleared = await api.client.post(_url(api, "/clear"), json={"status": "completed"})
    assert cleared.status_code == 200
    assert cleared.json() == {"removed": 1}
    listed = await api.client.get(_url(api))
    assert listed.json() == []
    stored = await api.container.run_store.get_run(created["run_id"])
    assert stored is not None
    assert stored.status is RunStatus.COMPLETED
    opened = await api.client.get(_url(api, f"/{created['id']}"))
    assert opened.status_code == 200


async def test_delete_hides_only_a_terminal_mission(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    refused = await api.client.delete(_url(api, f"/{created['id']}"))
    assert refused.status_code == 409
    await api.container.run_store.transition_run(created["run_id"], RunStatus.RUNNING)
    await api.container.run_store.transition_run(
        created["run_id"], RunStatus.FAILED, error="stopped"
    )
    deleted = await api.client.delete(_url(api, f"/{created['id']}"))
    assert deleted.status_code == 204
    listed = await api.client.get(_url(api))
    assert listed.json() == []
    assert await api.container.run_store.get_run(created["run_id"]) is not None


async def test_outsider_and_foreign_mission_are_missing(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    other = await api.container.workspace_store.create(creator_user_id="other", name="Beta")
    _as_user(api.app, "stranger")
    denied = await api.client.get(_url(api))
    assert denied.status_code == 404

    _as_user(api.app, "other")
    foreign = await api.client.get(f"/workspaces/{other.workspace_id}/missions/{created['id']}")
    assert foreign.status_code == 404


async def test_member_sees_the_workspace_queue(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    _as_user(api.app, "member")
    listed = await api.client.get(_url(api))
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == created["id"]


async def test_bad_priority_and_blank_guidance_are_refused(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    bad = await api.client.post(_url(api), json={"name": "Beds", "priority": "urgent"})
    assert bad.status_code == 422
    created = await _create(api)
    blank = await api.client.post(_url(api, f"/{created['id']}/guidance"), json={"text": "   "})
    assert blank.status_code == 422


async def test_unconfigured_and_unreadable_store_answer_503(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    _as_user(api.app, "owner")
    workspace_missions.configure_workspace_missions(None)
    missing = await api.client.get(_url(api))
    assert missing.status_code == 503

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    workspace_missions.configure_workspace_missions(broken)
    unreadable = await api.client.get(_url(api))
    assert unreadable.status_code == 503


async def test_store_that_breaks_after_startup_answers_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    api.store_path.write_text("{", encoding="utf-8")
    broken = await api.client.get(_url(api))
    assert broken.status_code == 503


async def test_malformed_hidden_entry_answers_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    api.store_path.write_text(json.dumps({"hidden": {api.workspace_id: "nope"}, "guidance": {}}))
    broken = await api.client.get(_url(api))
    assert broken.status_code == 503


async def test_write_that_does_not_read_back_answers_503(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)

    def _mismatch(path: Path, store: dict[str, Any]) -> None:
        del path, store
        raise OSError("mission store did not read back the written records")

    monkeypatch.setattr(workspace_missions, "_write_store", _mismatch)
    guided = await api.client.post(
        _url(api, f"/{created['id']}/guidance"), json={"text": "Keep going"}
    )
    assert guided.status_code == 503


async def test_lifespan_binds_the_mission_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ROUTER_API_KEY", "k")
    monkeypatch.setenv("REQUIRE_AUTH", "false")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    try:
        async with lifespan(app):
            assert tmp_path / "missions.json" == workspace_missions._STATE_PATH
    finally:
        workspace_missions.configure_workspace_missions(None)


async def test_default_priority_and_missing_mission(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await api.client.post(_url(api), json={"name": "Plain"})
    assert created.status_code == 201
    assert created.json()["priority"] == "medium"
    missing = await api.client.get(_url(api, "/no-such-run"))
    assert missing.status_code == 404


async def test_completed_progress_and_clear_status_filter(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    await api.container.run_store.create_node_run(
        created["run_id"], node_id=await _node_id(api, created["run_id"])
    )
    await api.container.run_store.transition_run(created["run_id"], RunStatus.RUNNING)
    opened = await api.client.get(_url(api, f"/{created['id']}"))
    assert opened.status_code == 200
    assert opened.json()["started_at"] is not None
    assert opened.json()["progress"] == 0.0
    await api.container.run_store.transition_run(
        created["run_id"], RunStatus.COMPLETED, result={"ok": True}
    )
    done = await api.client.get(_url(api, f"/{created['id']}"))
    assert done.json()["progress"] == 1.0
    skipped = await api.client.post(_url(api, "/clear"), json={"status": "failed"})
    assert skipped.json() == {"removed": 0}
    cleared = await api.client.post(_url(api, "/clear"), json={"status": "completed"})
    assert cleared.json() == {"removed": 1}
    again = await api.client.post(_url(api, "/clear"), json={"status": "completed"})
    assert again.json() == {"removed": 0}


async def test_run_from_another_workspace_is_missing_here(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    created = await _create(api)
    other = await api.container.workspace_store.create(creator_user_id="owner", name="Other")
    foreign = await api.client.get(f"/workspaces/{other.workspace_id}/missions/{created['id']}")
    assert foreign.status_code == 404


async def test_malformed_store_shapes_answer_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    shapes = (
        [],
        {"hidden": [], "guidance": {}},
        {"hidden": {api.workspace_id: [""]}, "guidance": {}},
        {"hidden": {}, "guidance": []},
        {"hidden": {}, "guidance": {"k": "nope"}},
        {"hidden": {}, "guidance": {"k": ["nope"]}},
        {"hidden": {}, "guidance": {"k": [{"text": "x"}]}},
    )
    for shape in shapes:
        api.store_path.write_text(json.dumps(shape), encoding="utf-8")
        broken = await api.client.get(_url(api))
        assert broken.status_code == 503, shape


async def test_missing_run_wiring_answers_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    api.app.state.container = SimpleNamespace()
    listed = await api.client.get(_url(api))
    assert listed.status_code == 503
    created = await api.client.post(_url(api), json={"name": "Beds"})
    assert created.status_code == 503


async def test_lock_failure_answers_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    lock_path = api.store_path.with_suffix(api.store_path.suffix + ".lock")
    lock_path.mkdir()
    broken = await api.client.get(_url(api))
    assert broken.status_code == 503


def test_write_readback_mismatch_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "missions.json"
    monkeypatch.setattr(
        workspace_missions, "_read_store", lambda _path: {"hidden": {}, "guidance": {}}
    )
    with pytest.raises(OSError, match="did not read back"):
        workspace_missions._write_store(path, {"hidden": {"w": ["r"]}, "guidance": {}})


async def test_foreign_graph_is_not_listed_as_this_workspace_mission(
    api: SimpleNamespace,
) -> None:
    _as_user(api.app, "owner")
    other = await api.container.workspace_store.create(creator_user_id="owner", name="Other")
    root = await api.container.project_scope_store.root_for_workspace(other.workspace_id)
    assert root is not None
    graph = Graph(
        workspace_id=other.workspace_id,
        project_id=root.project_id,
        name="Elsewhere",
        nodes=[Node(node_id="n", node_type="agent")],
    )
    foreign = await api.container.run_store.create_run(
        graph, actor_principal_id="owner", initial_status=RunStatus.QUEUED
    )
    listed = await api.client.get(_url(api))
    assert listed.status_code == 200
    assert foreign.run_id not in [row["id"] for row in listed.json()]


async def test_create_refuses_when_the_store_breaks_after_startup(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    before = await api.container.run_store.list_recent_runs(api.workspace_id, limit=100)
    api.store_path.write_text("{", encoding="utf-8")
    refused = await api.client.post(_url(api), json={"name": "Beds"})
    assert refused.status_code == 503
    after = await api.container.run_store.list_recent_runs(api.workspace_id, limit=100)
    assert [run.run_id for run in after] == [run.run_id for run in before]


async def test_full_run_ceiling_answers_429(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    for index in range(8):
        await _create(api, name=f"Slot {index}")
    blocked = await api.client.post(_url(api), json={"name": "Overflow"})
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"]


async def _finish(api: SimpleNamespace, run_id: str) -> None:
    await api.container.run_store.transition_run(run_id, RunStatus.RUNNING)
    await api.container.run_store.transition_run(run_id, RunStatus.COMPLETED, result={"ok": True})


async def test_list_and_clear_walk_past_a_hidden_page(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    older = await _create(api, name="Older")
    await _finish(api, older["run_id"])
    hidden_ids: list[str] = []
    for index in range(100):
        created = await _create(api, name=f"Hidden {index}")
        await _finish(api, created["run_id"])
        hidden_ids.append(created["run_id"])
    api.store_path.write_text(
        json.dumps({"hidden": {api.workspace_id: hidden_ids}, "guidance": {}}) + "\n",
        encoding="utf-8",
    )
    listed = await api.client.get(_url(api))
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [older["run_id"]]
    cleared = await api.client.post(_url(api, "/clear"), json={"status": "completed"})
    assert cleared.status_code == 200
    assert cleared.json() == {"removed": 1}
    stored = await api.container.run_store.get_run(older["run_id"])
    assert stored is not None
    assert stored.status is RunStatus.COMPLETED


async def test_status_guidance_and_clear_are_called_on_their_routes(
    api: SimpleNamespace,
) -> None:
    """Drive the three mission writes with the route path in the client call."""
    _as_user(api.app, "owner")
    created = await _create(api)
    workspace = api.workspace_id
    mission = created["id"]
    refused = await api.client.patch(
        f"/workspaces/{workspace}/missions/{mission}/status",
        json={"status": "completed"},
    )
    assert refused.status_code == 409
    guided = await api.client.post(
        f"/workspaces/{workspace}/missions/{mission}/guidance",
        json={"text": "Keep the original boards"},
    )
    assert guided.status_code == 200
    assert guided.json()["mission_id"] == mission
    cleared = await api.client.post(
        f"/workspaces/{workspace}/missions/clear",
        json={"status": "completed"},
    )
    assert cleared.status_code == 200
    assert cleared.json() == {"removed": 0}
    stored = await api.container.run_store.get_run(created["run_id"])
    assert stored is not None
    assert stored.status is RunStatus.QUEUED
