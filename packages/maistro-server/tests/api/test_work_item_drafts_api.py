"""Workspace work-item drafts on the canonical backlog (H-23)."""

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
from maistro.identity import Principal
from maistro.types import AgentConfig
from maistro.workspaces import WorkspaceRole
from maistro.workspaces.backlog import BacklogItem
from maistro_server.api import work_item_drafts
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
    await container.workspace_store.set_membership(
        workspace.workspace_id,
        user_id="contributor",
        role=WorkspaceRole.CONTRIBUTOR,
        principal_id="owner",
    )
    app = FastAPI()
    app.state.container = container
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(container.workspace_store)
    work_item_drafts.configure_work_item_drafts(tmp_path / "work-item-drafts.json")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        try:
            yield SimpleNamespace(
                app=app,
                client=client,
                container=container,
                workspace_id=workspace.workspace_id,
                store_path=tmp_path / "work-item-drafts.json",
            )
        finally:
            app.dependency_overrides.clear()
            workspace_api.configure_workspace_store(None)
            work_item_drafts.configure_work_item_drafts(None)
            await container.aclose()


def _answers() -> dict[str, str]:
    return {
        "summary": "Ship the draft door",
        "description": "Confirm writes one backlog item.",
    }


async def _suggest(api: SimpleNamespace, user: str = "contributor") -> dict[str, Any]:
    _as_user(api.app, user)
    response = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/suggest",
        json={"work_type": "initiative", "hint": "Draft door"},
    )
    assert response.status_code == 200, response.text
    return response.json()["draft"]


def test_production_server_mounts_workspace_work_item_drafts() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/work-items" in paths
    assert "/workspaces/{workspace_id}/work-items/suggest" in paths
    assert "/v1/workspaces/{workspace_id}/work-items/{draft_id}/confirm" in paths


def test_work_item_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in work_item_drafts.__dict__
    assert "msvcrt" not in work_item_drafts.__dict__


def test_work_item_windows_lock_helpers_use_msvcrt(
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

    monkeypatch.setattr(work_item_drafts.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        work_item_drafts._lock_exclusive(handle)
        work_item_drafts._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        work_item_drafts._lock_exclusive(handle)
        work_item_drafts._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_clarify_confirm_writes_one_backlog_item(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    clarified = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": _answers()},
    )
    assert clarified.status_code == 200
    assert clarified.json()["draft"]["status"] == "ready"

    early = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    # Already ready after clarify, so this first confirm succeeds.
    assert early.status_code == 200
    body = early.json()
    assert body["external_tracker"] is None
    assert "jira" not in body
    assert body["backlog_item"]["title"] == "Ship the draft door"
    assert body["draft"]["status"] == "posted"
    assert body["draft"]["backlog_item_id"] == body["backlog_item"]["item_id"]

    again = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert again.status_code == 200
    assert again.json()["backlog_item"]["item_id"] == body["backlog_item"]["item_id"]

    listed = await api.client.get(f"/workspaces/{api.workspace_id}/backlog")
    assert listed.status_code == 200
    titles = [item["title"] for item in listed.json()]
    assert titles.count("Ship the draft door") == 1


async def test_confirm_before_ready_and_member_cannot_confirm(api: SimpleNamespace) -> None:
    draft = await _suggest(api, user="member")
    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert refused.status_code == 403

    _as_user(api.app, "contributor")
    other = await _suggest(api)
    blocked = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{other['id']}/confirm"
    )
    assert blocked.status_code == 400


async def test_outsider_and_foreign_draft_look_missing(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    _as_user(api.app, "member")
    hidden = await api.client.get(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}")
    assert hidden.status_code == 404
    _as_user(api.app, "stranger")
    outsider = await api.client.get(f"/workspaces/{api.workspace_id}/work-items")
    missing = await api.client.get("/workspaces/missing-workspace/work-items")
    assert outsider.status_code == 404
    assert missing.status_code == 404


async def test_patch_discard_and_list_hide_cancelled(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    patched = await api.client.patch(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}",
        json={
            "summary": "Edited title",
            "description": "Edited outcome",
            "project_key": "OPS",
        },
    )
    assert patched.status_code == 200
    assert patched.json()["draft"]["status"] == "ready"
    assert patched.json()["draft"]["fields"]["summary"] == "Edited title"

    discarded = await api.client.delete(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}")
    assert discarded.status_code == 204
    listed = await api.client.get(f"/workspaces/{api.workspace_id}/work-items")
    assert listed.json()["drafts"] == []
    gone = await api.client.get(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}")
    assert gone.status_code == 404


async def test_unconfigured_and_unreadable_store_are_503(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    _as_user(api.app, "contributor")
    work_item_drafts.configure_work_item_drafts(None)
    missing = await api.client.get(f"/workspaces/{api.workspace_id}/work-items")
    assert missing.status_code == 503

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    work_item_drafts.configure_work_item_drafts(broken)
    unreadable = await api.client.get(f"/workspaces/{api.workspace_id}/work-items")
    assert unreadable.status_code == 503
    work_item_drafts.configure_work_item_drafts(api.store_path)


async def test_unconfirmed_write_is_503(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail(_path: Path, _records: dict[str, Any]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(work_item_drafts, "_write_records", _fail)
    _as_user(api.app, "contributor")
    failed = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/suggest",
        json={"work_type": "epic"},
    )
    assert failed.status_code == 503
    assert api.store_path.exists() is False


async def test_confirmed_draft_cannot_be_edited_or_discarded(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": _answers()},
    )
    confirmed = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert confirmed.status_code == 200
    edited = await api.client.patch(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}",
        json={"summary": "Nope"},
    )
    discarded = await api.client.delete(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}")
    assert edited.status_code == 400
    assert discarded.status_code == 400


async def test_lifespan_binds_the_draft_store(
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
            assert tmp_path / "work-item-drafts.json" == work_item_drafts._STATE_PATH
    finally:
        work_item_drafts.configure_work_item_drafts(None)


async def test_confirm_needs_the_backlog_and_project_stores(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": _answers()},
    )
    backlog = api.container.backlog_store
    api.container.backlog_store = None
    missing_backlog = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert missing_backlog.status_code == 503

    api.app.state.container = SimpleNamespace(backlog_store=backlog)
    missing_project = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert missing_project.status_code == 503
    api.app.state.container = api.container
    api.container.backlog_store = backlog


async def test_confirm_reuses_an_existing_backlog_item(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": _answers()},
    )
    root = await api.container.project_scope_store.root_for_workspace(api.workspace_id)
    existing = await api.container.backlog_store.create(
        BacklogItem(
            item_id=f"draft-{draft['id']}",
            workspace_id=api.workspace_id,
            project_id=root.project_id,
            title="Already filed",
            source="work-item-draft",
        )
    )
    confirmed = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["backlog_item"]["item_id"] == existing.item_id
    assert confirmed.json()["backlog_item"]["title"] == "Already filed"


async def test_confirm_answers_503_when_the_posted_item_is_gone(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _suggest(api)
    await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": _answers()},
    )
    confirmed = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert confirmed.status_code == 200

    async def _missing(_item_id: str) -> None:
        return None

    monkeypatch.setattr(api.container.backlog_store, "get", _missing)
    gone = await api.client.post(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm")
    assert gone.status_code == 503


async def test_a_store_that_is_not_a_draft_map_is_503(api: SimpleNamespace, tmp_path: Path) -> None:
    broken = tmp_path / "list.json"
    broken.write_text("[]", encoding="utf-8")
    work_item_drafts.configure_work_item_drafts(broken)
    _as_user(api.app, "contributor")
    response = await api.client.get(f"/workspaces/{api.workspace_id}/work-items")
    assert response.status_code == 503
    work_item_drafts.configure_work_item_drafts(api.store_path)


async def test_partial_patch_stays_open_until_required_answers_exist(
    api: SimpleNamespace,
) -> None:
    draft = await _suggest(api)
    patched = await api.client.patch(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}",
        json={"summary": "Only a title"},
    )
    assert patched.status_code == 200
    assert patched.json()["draft"]["status"] != "ready"


async def test_title_and_description_ready_without_a_tracker_key(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    question_ids = {question["id"] for question in draft["clarifying_questions"]}
    assert "project_key" not in question_ids
    assert "parent_key" not in question_ids
    assert "jira" not in draft["clarifying_questions"][0]["question"].lower()

    clarified = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": _answers()},
    )
    assert clarified.status_code == 200
    assert clarified.json()["draft"]["status"] == "ready"


async def test_clearing_a_required_field_reopens_the_draft(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    ready_answers = {**_answers(), "project_key": "PLAT"}
    await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": ready_answers},
    )
    current = await api.client.get(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}")
    assert current.json()["draft"]["status"] == "ready"
    cleared = await api.client.patch(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}",
        json={"description": ""},
    )
    assert cleared.status_code == 200
    assert cleared.json()["draft"]["status"] != "ready"
    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert refused.status_code == 400


async def test_confirm_keeps_the_draft_priority(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    await api.client.patch(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}",
        json={
            "summary": "Ship the draft door",
            "description": "Confirm writes one backlog item.",
            "priority": "High",
        },
    )
    confirmed = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["backlog_item"]["priority"] == "High"


async def test_a_draft_being_confirmed_cannot_be_edited_or_discarded(
    api: SimpleNamespace,
) -> None:
    draft = await _suggest(api)
    await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/clarify",
        json={"answers": _answers()},
    )
    payload = json.loads(api.store_path.read_text(encoding="utf-8"))
    record = payload["drafts"][draft["id"]]
    record["status"] = "confirming"
    record["confirm_snapshot"] = {
        "draft_id": draft["id"],
        "title": "Ship the draft door",
        "description": "Confirm writes one backlog item.",
        "priority": "Medium",
    }
    api.store_path.write_text(json.dumps(payload), encoding="utf-8")

    edited = await api.client.patch(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}",
        json={"summary": "Changed during confirm"},
    )
    discarded = await api.client.delete(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}")
    assert edited.status_code == 409
    assert discarded.status_code == 409

    confirmed = await api.client.post(
        f"/workspaces/{api.workspace_id}/work-items/{draft['id']}/confirm"
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["backlog_item"]["title"] == "Ship the draft door"
    listed = await api.client.get(f"/workspaces/{api.workspace_id}/backlog")
    titles = [item["title"] for item in listed.json()]
    assert titles.count("Ship the draft door") == 1


async def test_a_malformed_saved_draft_is_503(api: SimpleNamespace) -> None:
    draft = await _suggest(api)
    payload = json.loads(api.store_path.read_text(encoding="utf-8"))
    payload["drafts"][draft["id"]]["draft"] = {"id": draft["id"]}
    api.store_path.write_text(json.dumps(payload), encoding="utf-8")
    broken = await api.client.get(f"/workspaces/{api.workspace_id}/work-items/{draft['id']}")
    assert broken.status_code == 503


async def test_a_store_that_breaks_after_startup_is_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "contributor")
    opened = await api.client.get(f"/workspaces/{api.workspace_id}/work-items")
    assert opened.status_code == 200
    api.store_path.write_text("{", encoding="utf-8")
    broken = await api.client.get(f"/workspaces/{api.workspace_id}/work-items")
    assert broken.status_code == 503
