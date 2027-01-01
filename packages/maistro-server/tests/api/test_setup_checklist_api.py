"""Setup checklist reads and dismissals on maistro-server (H-05)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro.workspaces import InMemoryWorkspaceStore
from maistro_server.api import model_access, setup_checklist, workspaces
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")

HIVE_ONLY_IDS = {
    "llm_provider",
    "first_chat",
    "default_model",
    "interview",
    "cred_atlassian_server_jira",
    "cred_atlassian_server_confluence",
    "cred_atlassian_rovo_mcp",
    "cred_airtable",
    "cred_github",
}


class _FakeAccess:
    def __init__(self) -> None:
        self.providers: set[str] = set()
        self.granted: set[str] = set()

    def workspace_has_provider(self, workspace_id: str) -> bool:
        return workspace_id in self.providers

    async def grants(self, workspace_id: str) -> list[str]:
        return ["grant"] if workspace_id in self.granted else []


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    store = InMemoryWorkspaceStore()
    access = _FakeAccess()
    workspaces.configure_workspace_store(store)
    model_access.configure_model_access(access)  # type: ignore[arg-type]
    setup_checklist.configure_setup_checklist_door(tmp_path / "setup-checklist.json")
    app = FastAPI()
    app.include_router(setup_checklist.router, prefix="/v1")
    app.state.store = store
    app.state.access = access

    def login(user: str = "alice", *roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=user, roles=frozenset(roles or ("user",))
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        http.store = store  # type: ignore[attr-defined]
        http.access = access  # type: ignore[attr-defined]
        login()
        yield http
    setup_checklist.configure_setup_checklist_door(None)
    model_access.configure_model_access(None)
    workspaces.configure_workspace_store(None)


def _ids(payload: dict[str, object]) -> list[str]:
    items = payload["items"]
    assert isinstance(items, list)
    return [str(item["id"]) for item in items]


async def test_fresh_caller_sees_replacement_setup_steps(api: httpx.AsyncClient) -> None:
    response = await api.get("/v1/setup-checklist")
    assert response.status_code == 200
    body = response.json()
    assert body["dismiss_ttl_days"] == 7
    assert _ids(body) == ["join_workspace", "connect_provider", "grant_model_access"]
    assert HIVE_ONLY_IDS.isdisjoint(_ids(body))
    assert all(item["status"] == "incomplete" for item in body["items"])


async def test_completed_steps_drop_out_from_live_state(api: httpx.AsyncClient) -> None:
    created = await api.store.create(creator_user_id="alice", name="Studio")  # type: ignore[attr-defined]
    api.access.providers.add(created.workspace_id)  # type: ignore[attr-defined]
    api.access.granted.add(created.workspace_id)  # type: ignore[attr-defined]
    body = (await api.get("/v1/setup-checklist")).json()
    assert body["items"] == []


async def test_gateway_ready_completes_provider_without_a_workspace_key(
    api: httpx.AsyncClient, tmp_path: Path
) -> None:
    setup_checklist.configure_setup_checklist_door(
        tmp_path / "setup-checklist.json", gateway_ready=True
    )
    await api.store.create(creator_user_id="alice", name="Studio")  # type: ignore[attr-defined]
    assert _ids((await api.get("/v1/setup-checklist")).json()) == ["grant_model_access"]


async def test_dismiss_hides_an_item_and_undismiss_restores_it(api: httpx.AsyncClient) -> None:
    dismissed = await api.post("/v1/setup-checklist/connect_provider/dismiss")
    assert dismissed.status_code == 200
    assert dismissed.json()["status"] == "dismissed"
    listed = (await api.get("/v1/setup-checklist")).json()
    hidden = next(item for item in listed["items"] if item["id"] == "connect_provider")
    assert hidden["status"] == "dismissed"
    assert hidden["seconds_until_expiry"] > 0
    restored = await api.post("/v1/setup-checklist/connect_provider/undismiss")
    assert restored.json() == {"id": "connect_provider", "status": "incomplete"}
    again = (await api.get("/v1/setup-checklist")).json()
    visible = next(item for item in again["items"] if item["id"] == "connect_provider")
    assert visible["status"] == "incomplete"


async def test_expired_dismissal_returns_the_item(api: httpx.AsyncClient, tmp_path: Path) -> None:
    path = tmp_path / "setup-checklist.json"
    stale = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "dismissals": {"alice": {"join_workspace": stale}},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    setup_checklist.configure_setup_checklist_door(path)
    listed = (await api.get("/v1/setup-checklist")).json()
    item = next(entry for entry in listed["items"] if entry["id"] == "join_workspace")
    assert item["status"] == "incomplete"


async def test_unknown_item_and_missing_auth_are_refused(api: httpx.AsyncClient) -> None:
    unknown = await api.post("/v1/setup-checklist/cred_github/dismiss")
    assert unknown.status_code == 404
    api.login("", "user")  # type: ignore[attr-defined]
    refused = await api.get("/v1/setup-checklist")
    assert refused.status_code == 401


async def test_another_users_dismissal_does_not_hide_the_item(api: httpx.AsyncClient) -> None:
    api.login("bob")  # type: ignore[attr-defined]
    await api.post("/v1/setup-checklist/join_workspace/dismiss")
    api.login("alice")  # type: ignore[attr-defined]
    listed = (await api.get("/v1/setup-checklist")).json()
    item = next(entry for entry in listed["items"] if entry["id"] == "join_workspace")
    assert item["status"] == "incomplete"


async def test_completed_item_clears_a_stale_dismissal(api: httpx.AsyncClient) -> None:
    await api.post("/v1/setup-checklist/join_workspace/dismiss")
    await api.store.create(creator_user_id="alice", name="Studio")  # type: ignore[attr-defined]
    listed = (await api.get("/v1/setup-checklist")).json()
    assert "join_workspace" not in _ids(listed)
    stored = setup_checklist._current()
    assert "join_workspace" not in stored["dismissals"].get("alice", {})


async def test_unconfirmed_write_returns_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(setup_checklist, "_persist", boom)
    failed = await api.post("/v1/setup-checklist/join_workspace/dismiss")
    assert failed.status_code == 503


async def test_unconfigured_or_unreadable_store_answers_503(
    api: httpx.AsyncClient, tmp_path: Path
) -> None:
    setup_checklist.configure_setup_checklist_door(None)
    offline = await api.get("/v1/setup-checklist")
    assert offline.status_code == 503

    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    setup_checklist.configure_setup_checklist_door(path)
    unreadable = await api.get("/v1/setup-checklist")
    assert unreadable.status_code == 503


async def test_store_decode_refuses_unreadable_shapes() -> None:
    with pytest.raises(ValueError, match="not an object"):
        setup_checklist._decode(["nope"])
    with pytest.raises(ValueError, match="schema version"):
        setup_checklist._decode({"schema_version": 99, "dismissals": {}})
    with pytest.raises(ValueError, match="dismissals are not an object"):
        setup_checklist._decode({"schema_version": 1, "dismissals": []})
    with pytest.raises(ValueError, match="row is not readable"):
        setup_checklist._decode({"schema_version": 1, "dismissals": {"alice": "nope"}})
    with pytest.raises(ValueError, match="stamp is not readable"):
        setup_checklist._decode(
            {"schema_version": 1, "dismissals": {"alice": {"join_workspace": 1}}}
        )
    with pytest.raises(ValueError, match="row is not readable"):
        setup_checklist._decode({"schema_version": 1, "dismissals": {1: {}}})


async def test_naive_dismissal_stamp_and_partial_expiry(
    api: httpx.AsyncClient, tmp_path: Path
) -> None:
    path = tmp_path / "setup-checklist.json"
    live = datetime.now(UTC).replace(tzinfo=None).isoformat()
    stale = (datetime.now(UTC) - timedelta(days=8)).replace(tzinfo=None).isoformat()
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "dismissals": {
                    "alice": {
                        "join_workspace": live,
                        "connect_provider": stale,
                    }
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    setup_checklist.configure_setup_checklist_door(path)
    listed = (await api.get("/v1/setup-checklist")).json()
    join = next(item for item in listed["items"] if item["id"] == "join_workspace")
    provider = next(item for item in listed["items"] if item["id"] == "connect_provider")
    assert join["status"] == "dismissed"
    assert provider["status"] == "incomplete"


async def test_persist_refuses_a_missing_record_and_a_mismatched_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "setup-checklist.json"
    setup_checklist.configure_setup_checklist_door(path)
    setup_checklist._RECORD = None
    with pytest.raises(OSError, match="record is missing"):
        setup_checklist._persist()

    setup_checklist._RECORD = setup_checklist._empty_record()
    monkeypatch.setattr(setup_checklist.json, "loads", lambda _text: {"other": True})
    with pytest.raises(OSError, match="read-back"):
        setup_checklist._persist()


async def test_lock_failure_and_expiry_write_failure_answer_503(
    api: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("x", encoding="utf-8")
    setup_checklist.configure_setup_checklist_door(blocked / "setup-checklist.json")
    locked = await api.get("/v1/setup-checklist")
    assert locked.status_code == 503

    path = tmp_path / "setup-checklist.json"
    stale = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    path.write_text(
        json.dumps({"schema_version": 1, "dismissals": {"alice": {"join_workspace": stale}}})
        + "\n",
        encoding="utf-8",
    )
    setup_checklist.configure_setup_checklist_door(path)

    def boom() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(setup_checklist, "_persist", boom)
    expired = await api.get("/v1/setup-checklist")
    assert expired.status_code == 503


async def test_missing_model_access_still_lists_remaining_steps(
    api: httpx.AsyncClient,
) -> None:
    model_access.configure_model_access(None)
    listed = (await api.get("/v1/setup-checklist")).json()
    assert "grant_model_access" in _ids(listed)
    assert "connect_provider" in _ids(listed)


async def test_runtime_helpers_bind_and_release_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro_server import main as server_main

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(server_main, "_gateway_credential", lambda _settings: "")
    server_main._attach_provider_connections(None, server_main.get_settings())
    assert tmp_path / "setup-checklist.json" == setup_checklist._STATE_PATH
    assert setup_checklist._GATEWAY_READY is False
    server_main._release_setup_checklist_door()
    assert setup_checklist._STATE_PATH is None


def test_absent_settings_bind_the_checklist_without_claiming_a_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro_server import main as server_main

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    server_main._attach_provider_connections(None, None)
    try:
        assert tmp_path / "setup-checklist.json" == setup_checklist._STATE_PATH
        assert setup_checklist._GATEWAY_READY is False
    finally:
        server_main._release_setup_checklist_door()


def test_absent_settings_leave_model_access_unattached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro_server import main as server_main

    class _Access:
        def __init__(self) -> None:
            self.connections = None
            self.gateway = None

        def attach_connections(self, connections: object) -> None:
            self.connections = connections

        def attach_gateway(self, gateway: object) -> None:
            self.gateway = gateway

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    access = _Access()
    server_main._attach_provider_connections(access, None)
    try:
        assert setup_checklist._GATEWAY_READY is False
        assert access.connections is None
        assert access.gateway is None
    finally:
        server_main._release_setup_checklist_door()


async def test_lifespan_releases_the_checklist_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.setenv("REQUIRE_AUTH", "false")
    async with lifespan(app):
        assert tmp_path / "setup-checklist.json" == setup_checklist._STATE_PATH
    assert setup_checklist._STATE_PATH is None


def test_checklist_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in setup_checklist.__dict__
    assert "msvcrt" not in setup_checklist.__dict__


def test_windows_lock_helpers_use_msvcrt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    calls: list[int] = []

    class FakeMsvcrt:
        LK_LOCK = 1
        LK_UNLCK = 2

        @staticmethod
        def locking(_fd: int, mode: int, _nbytes: int) -> None:
            calls.append(mode)

    monkeypatch.setattr(setup_checklist.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        setup_checklist._lock_exclusive(handle)
        setup_checklist._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        setup_checklist._lock_exclusive(handle)
        setup_checklist._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_production_app_mounts_the_checklist() -> None:
    from maistro_server.api.route_table import iter_effective_routes
    from maistro_server.main import app

    paths = {getattr(route, "path", "") for route in iter_effective_routes(app.routes)}
    assert "/v1/setup-checklist" in paths
    schema = app.openapi()
    assert "/v1/setup-checklist" in schema["paths"]
    assert "/v1/setup-checklist/{item_id}/dismiss" in schema["paths"]
    assert "/v1/setup-checklist/{item_id}/undismiss" in schema["paths"]
