"""Workspace program interview, brief, and pulse (H-21)."""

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
from maistro_server.api import program_context
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app

pytestmark = pytest.mark.contract("behavioral")

_ANSWERS = (
    "Garden workshop",
    "Finish the raised beds",
    "Shared calendar",
    "No weekend work",
)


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
    program_context.configure_program_context(tmp_path / "program-context.json")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        try:
            yield SimpleNamespace(
                app=app,
                client=client,
                workspace_id=workspace.workspace_id,
                store_path=tmp_path / "program-context.json",
            )
        finally:
            app.dependency_overrides.clear()
            workspace_api.configure_workspace_store(None)
            program_context.configure_program_context(None)
            await container.aclose()


def _url(api: SimpleNamespace, suffix: str) -> str:
    return f"/workspaces/{api.workspace_id}/program{suffix}"


async def _complete_interview(api: SimpleNamespace) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for answer in _ANSWERS:
        response = await api.client.post(_url(api, "/interview/answer"), json={"answer": answer})
        assert response.status_code == 200, response.text
        body = response.json()
    return body


def test_production_server_mounts_workspace_program_routes() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/program/context" in paths
    assert "/v1/workspaces/{workspace_id}/program/brief/draft" in paths
    assert "/workspaces/{workspace_id}/program/cpntext" not in paths
    assert "/v1/program/cpntext" not in paths


def test_program_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in program_context.__dict__
    assert "msvcrt" not in program_context.__dict__


def test_program_windows_lock_helpers_use_msvcrt(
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

    monkeypatch.setattr(program_context.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        program_context._lock_exclusive(handle)
        program_context._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        program_context._lock_exclusive(handle)
        program_context._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_interview_uses_the_neutral_script_and_starts_no_work(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    opened = await api.client.get(_url(api, "/context"))
    assert opened.status_code == 200
    assert opened.json()["interview"]["question"] == "What should we call this workspace?"
    assert opened.json()["interview"]["total_steps"] == 4

    finished = await _complete_interview(api)
    assert finished["interview"]["complete"] is True
    assert finished["context"]["program_name"] == "Garden workshop"
    assert "Jira" not in finished["interview"].get("message", "")

    pulsed = await api.client.post(_url(api, "/pulse"), json={"max_actions": 2})
    assert pulsed.status_code == 200
    assert pulsed.json()["queued"] == []
    assert pulsed.json()["context"]["last_pulse_at"]


async def test_guidance_is_kept_and_queues_nothing(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    await _complete_interview(api)
    guided = await api.client.post(
        _url(api, "/guidance"), json={"text": "Protect the spring planting?"}
    )
    assert guided.status_code == 200
    assert guided.json()["queued_tasks"] == []
    assert "Protect the spring planting?" in guided.json()["context"]["guidance_log"]


async def test_pulse_before_the_interview_starts_nothing(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    pulsed = await api.client.post(_url(api, "/pulse"), json={})
    assert pulsed.status_code == 200
    assert pulsed.json()["queued"] == []
    assert pulsed.json()["skipped"] == "interview_incomplete"


async def test_brief_draft_refuses_until_required_fields_are_answered(
    api: SimpleNamespace,
) -> None:
    _as_user(api.app, "owner")
    started = await api.client.post(
        _url(api, "/brief/start"), json={"opening": "Make a short clip about the beds"}
    )
    assert started.status_code == 201
    blocked = await api.client.post(_url(api, "/brief/draft"))
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["missing"]

    answered = await api.client.post(_url(api, "/brief/answer"), json={"answer": "you decide"})
    assert answered.status_code == 200
    dropped = await api.client.delete(_url(api, "/brief"))
    assert dropped.status_code == 200
    assert dropped.json()["dropped"] is True
    missing = await api.client.post(_url(api, "/brief/draft"))
    assert missing.status_code == 404


async def test_another_member_does_not_see_this_interview(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    await api.client.post(_url(api, "/interview/answer"), json={"answer": "Owner program"})
    _as_user(api.app, "member")
    other = await api.client.get(_url(api, "/context"))
    assert other.status_code == 200
    assert other.json()["context"]["program_name"] == ""
    _as_user(api.app, "stranger")
    outsider = await api.client.get(_url(api, "/context"))
    assert outsider.status_code == 404


async def test_unknown_brief_script_is_missing(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    response = await api.client.post(
        _url(api, "/brief/start"),
        json={"opening": "A clip", "script": "not-a-script"},
    )
    assert response.status_code == 404


async def test_unconfigured_and_unreadable_store_are_503(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    _as_user(api.app, "owner")
    program_context.configure_program_context(None)
    missing = await api.client.get(_url(api, "/context"))
    assert missing.status_code == 503

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    program_context.configure_program_context(broken)
    unreadable = await api.client.get(_url(api, "/context"))
    assert unreadable.status_code == 503
    program_context.configure_program_context(api.store_path)


async def test_unconfirmed_write_is_503(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail(_path: Path, _store: dict[str, Any]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(program_context, "_write_store", _fail)
    _as_user(api.app, "owner")
    failed = await api.client.post(_url(api, "/interview/answer"), json={"answer": "Nope"})
    assert failed.status_code == 503
    assert api.store_path.exists() is False


async def test_empty_brief_and_a_finished_brief_draft(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    empty = await api.client.get(_url(api, "/brief"))
    assert empty.status_code == 200
    assert empty.json()["interview"] is None
    missing = await api.client.post(_url(api, "/brief/answer"), json={"answer": "teach it"})
    assert missing.status_code == 404
    dropped = await api.client.delete(_url(api, "/brief"))
    assert dropped.json()["dropped"] is False

    started = await api.client.post(
        _url(api, "/brief/start"), json={"opening": "Make a short clip about the beds"}
    )
    assert started.status_code == 201
    for answer in ("grouting haze", "teach it", "a reel", "the assembled cut", "no rush"):
        answered = await api.client.post(_url(api, "/brief/answer"), json={"answer": answer})
        assert answered.status_code == 200, answered.text
    drafted = await api.client.post(_url(api, "/brief/draft"))
    assert drafted.status_code == 200
    assert drafted.json()["written"] == []
    assert drafted.json()["question"] is None

    said_drop = await api.client.post(_url(api, "/brief/answer"), json={"answer": "never mind"})
    assert said_drop.status_code == 200
    gone = await api.client.get(_url(api, "/brief"))
    assert gone.json()["interview"] is None


async def test_malformed_program_stores_are_503(api: SimpleNamespace, tmp_path: Path) -> None:
    _as_user(api.app, "owner")
    listed = tmp_path / "list.json"
    listed.write_text("[]", encoding="utf-8")
    program_context.configure_program_context(listed)
    assert (await api.client.get(_url(api, "/context"))).status_code == 503

    bad_bucket = tmp_path / "bucket.json"
    bad_bucket.write_text('{"contexts": []}', encoding="utf-8")
    program_context.configure_program_context(bad_bucket)
    assert (await api.client.get(_url(api, "/context"))).status_code == 503

    partial = tmp_path / "partial.json"
    partial.write_text('{"contexts": {"skip": "nope"}}', encoding="utf-8")
    program_context.configure_program_context(partial)
    opened = await api.client.get(_url(api, "/context"))
    assert opened.status_code == 200
    program_context.configure_program_context(api.store_path)


def test_write_refuses_when_the_store_does_not_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "program-context.json"

    def _other(_path: Path) -> dict[str, dict[str, dict[str, object]]]:
        return {"contexts": {"changed": {}}, "briefs": {}}

    monkeypatch.setattr(program_context, "_read_store", _other)
    with pytest.raises(OSError, match="did not read back"):
        program_context._write_store(path, {"contexts": {}, "briefs": {}})


async def test_a_store_that_breaks_after_startup_is_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    opened = await api.client.get(_url(api, "/context"))
    assert opened.status_code == 200
    api.store_path.write_text("{", encoding="utf-8")
    broken = await api.client.get(_url(api, "/context"))
    assert broken.status_code == 503


async def test_a_malformed_saved_record_is_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    opened = await api.client.get(_url(api, "/context"))
    assert opened.status_code == 200
    key = f"{api.workspace_id}\nowner"
    api.store_path.write_text(
        json.dumps({"contexts": {key: {"user_id": "owner", "goals": 123}}, "briefs": {}}),
        encoding="utf-8",
    )
    broken = await api.client.get(_url(api, "/context"))
    assert broken.status_code == 503

    api.store_path.write_text(
        json.dumps({"contexts": {}, "briefs": {key: {"opening": 1}}}),
        encoding="utf-8",
    )
    brief = await api.client.get(_url(api, "/brief"))
    assert brief.status_code == 503


async def test_lifespan_binds_the_program_store(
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
            assert tmp_path / "program-context.json" == program_context._STATE_PATH
    finally:
        program_context.configure_program_context(None)
