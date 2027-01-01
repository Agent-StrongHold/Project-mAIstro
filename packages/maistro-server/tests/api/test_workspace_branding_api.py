"""Workspace branding policy resolved on maistro-server (H-07)."""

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
from maistro_server.api import workspace_branding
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
    workspace_branding.configure_workspace_branding(tmp_path / "branding.json")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        try:
            yield SimpleNamespace(
                app=app,
                client=client,
                container=container,
                workspace_id=workspace.workspace_id,
                store_path=tmp_path / "branding.json",
            )
        finally:
            app.dependency_overrides.clear()
            workspace_api.configure_workspace_store(None)
            workspace_branding.configure_workspace_branding(None)
            await container.aclose()


def _url(api: SimpleNamespace) -> str:
    return f"/workspaces/{api.workspace_id}/branding"


def test_production_server_mounts_workspace_branding_routes() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/branding" in paths
    assert "/v1/workspaces/{workspace_id}/branding" in paths


def test_branding_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in workspace_branding.__dict__
    assert "msvcrt" not in workspace_branding.__dict__


def test_branding_windows_lock_helpers_use_msvcrt(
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

    monkeypatch.setattr(workspace_branding.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        workspace_branding._lock_exclusive(handle)
        workspace_branding._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        workspace_branding._lock_exclusive(handle)
        workspace_branding._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_undeclared_workspace_resolves_the_standard_policy(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    response = await api.client.get(_url(api))
    assert response.status_code == 200
    body = response.json()
    assert body["workspace_id"] == api.workspace_id
    assert body["mode"] == "standard"
    assert body["tenant_display_name"] == "Alpha"
    assert body["shows_platform_mark"] is True
    assert body["adoption_offers_allowed"] is True
    assert body["promotion_on_restricted_surface"] is False


async def test_owner_declaration_returns_the_resolved_policy(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    declared = await api.client.put(
        _url(api),
        json={
            "mode": "white_label",
            "display_name": "North Garden",
            "logo_url": "https://cdn.example/logo.png",
        },
    )
    assert declared.status_code == 200, declared.text
    body = declared.json()
    assert body["mode"] == "white_label"
    assert body["tenant_display_name"] == "North Garden"
    assert body["logo_url"] == "https://cdn.example/logo.png"
    assert body["shows_platform_mark"] is False
    assert body["promotion_on_restricted_surface"] is False
    opened = await api.client.get(_url(api))
    assert opened.json() == body
    stored = json.loads(api.store_path.read_text(encoding="utf-8"))
    assert stored["declarations"][api.workspace_id]["display_name"] == "North Garden"


async def test_standard_mode_keeps_the_canonical_name(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    refused = await api.client.put(_url(api), json={"mode": "standard", "display_name": "Alias"})
    assert refused.status_code == 422
    opened = await api.client.get(_url(api))
    assert opened.json()["tenant_display_name"] == "Alpha"
    assert opened.json()["mode"] == "standard"


async def test_member_cannot_declare_branding(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    refused = await api.client.put(_url(api), json={"mode": "transactional_only"})
    assert refused.status_code == 403
    opened = await api.client.get(_url(api))
    assert opened.status_code == 200
    assert opened.json()["mode"] == "standard"


async def test_outsider_branding_is_missing(api: SimpleNamespace) -> None:
    _as_user(api.app, "stranger")
    missing = await api.client.get(_url(api))
    assert missing.status_code == 404


async def test_unconfigured_and_unreadable_store_answer_503(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    _as_user(api.app, "owner")
    workspace_branding.configure_workspace_branding(None)
    missing = await api.client.get(_url(api))
    assert missing.status_code == 503

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    workspace_branding.configure_workspace_branding(broken)
    unreadable = await api.client.get(_url(api))
    assert unreadable.status_code == 503


async def test_store_that_breaks_after_startup_answers_503(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    api.store_path.write_text("{", encoding="utf-8")
    broken = await api.client.get(_url(api))
    assert broken.status_code == 503


async def test_stored_invalid_declaration_resolves_to_standard(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    api.store_path.write_text(
        json.dumps(
            {"declarations": {api.workspace_id: {"mode": "standard", "display_name": "Alias"}}}
        ),
        encoding="utf-8",
    )
    opened = await api.client.get(_url(api))
    assert opened.status_code == 200
    assert opened.json()["mode"] == "standard"
    assert opened.json()["tenant_display_name"] == "Alpha"


@pytest.mark.parametrize(
    "payload",
    [
        "[]",
        json.dumps({"declarations": []}),
        json.dumps({"declarations": {"ws": "standard"}}),
    ],
)
async def test_malformed_store_shape_answers_503(api: SimpleNamespace, payload: str) -> None:
    _as_user(api.app, "owner")
    api.store_path.write_text(payload, encoding="utf-8")
    broken = await api.client.get(_url(api))
    assert broken.status_code == 503


async def test_null_declarations_resolve_the_standard_policy(api: SimpleNamespace) -> None:
    _as_user(api.app, "owner")
    api.store_path.write_text(json.dumps({"declarations": None}), encoding="utf-8")
    opened = await api.client.get(_url(api))
    assert opened.status_code == 200
    assert opened.json()["mode"] == "standard"


async def test_readback_mismatch_answers_503(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _as_user(api.app, "owner")
    real_read = workspace_branding._read_store

    def _drift(path: Path) -> dict[str, Any]:
        records = real_read(path)
        if path == api.store_path and path.is_file():
            return {"declarations": {}}
        return records

    monkeypatch.setattr(workspace_branding, "_read_store", _drift)
    refused = await api.client.put(_url(api), json={"mode": "white_label"})
    assert refused.status_code == 503


async def test_lock_path_that_cannot_be_opened_answers_503(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    _as_user(api.app, "owner")
    lock_path = api.store_path.with_suffix(api.store_path.suffix + ".lock")
    lock_path.mkdir()
    blocked = await api.client.get(_url(api))
    assert blocked.status_code == 503


async def test_write_that_does_not_read_back_answers_503(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _as_user(api.app, "owner")

    def _mismatch(path: Path, store: dict[str, Any]) -> None:
        del path, store
        raise OSError("branding store did not read back the written records")

    monkeypatch.setattr(workspace_branding, "_write_store", _mismatch)
    refused = await api.client.put(_url(api), json={"mode": "white_label"})
    assert refused.status_code == 503


async def test_directory_store_path_answers_503(api: SimpleNamespace, tmp_path: Path) -> None:
    _as_user(api.app, "owner")
    directory = tmp_path / "branding-dir"
    directory.mkdir()
    workspace_branding.configure_workspace_branding(directory)
    broken = await api.client.get(_url(api))
    assert broken.status_code == 503
    assert broken.json()["detail"] != "standard"


async def test_owner_demoted_before_the_write_does_not_persist(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await api.container.workspace_store.set_membership(
        api.workspace_id,
        user_id="coowner",
        role=WorkspaceRole.OWNER,
        principal_id="owner",
    )
    _as_user(api.app, "owner")
    original = workspace_branding._workspace_name

    async def _demote_during_the_name_read(store: object, workspace_id: str, principal: str) -> str:
        await api.container.workspace_store.set_membership(
            workspace_id,
            user_id="owner",
            role=WorkspaceRole.MEMBER,
            principal_id="coowner",
        )
        return await original(store, workspace_id, principal)

    monkeypatch.setattr(workspace_branding, "_workspace_name", _demote_during_the_name_read)
    refused = await api.client.put(_url(api), json={"mode": "white_label"})
    assert refused.status_code == 403
    assert not api.store_path.exists() or "white_label" not in api.store_path.read_text(
        encoding="utf-8"
    )


async def test_a_held_branding_lock_does_not_block_the_event_loop(
    api: SimpleNamespace,
) -> None:
    import asyncio
    import fcntl
    import threading

    _as_user(api.app, "owner")
    lock_path = api.store_path.with_suffix(api.store_path.suffix + ".lock")
    held = threading.Event()
    release = threading.Event()

    def _hold() -> None:
        with lock_path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            held.set()
            release.wait(2)
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    worker = threading.Thread(target=_hold)
    worker.start()
    assert held.wait(1)
    heartbeat = asyncio.Event()

    async def _beat() -> None:
        await asyncio.sleep(0.05)
        heartbeat.set()

    pending = asyncio.create_task(api.client.get(_url(api)))
    beat = asyncio.create_task(_beat())
    try:
        await asyncio.wait_for(heartbeat.wait(), 0.4)
    finally:
        release.set()
        worker.join(1)
        await pending
        await beat
    assert heartbeat.is_set()


async def test_lifespan_binds_the_branding_store(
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
            assert tmp_path / "branding.json" == workspace_branding._STATE_PATH
    finally:
        workspace_branding.configure_workspace_branding(None)
