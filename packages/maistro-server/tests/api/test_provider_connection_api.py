"""Workspace provider connection and model discovery API (ADR-122926-4d81)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.model_access import WorkspaceModelAccess
from maistro.capabilities.provider_connection import WorkspaceProviderConnections
from maistro.credentials.store import UserCredentialStore
from maistro.http import override_transport
from maistro.identity import Principal
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import model_access, workspaces
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")
KEY = "provider-test-key"
BASE = "http://models.example"


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _catalog() -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            if request.headers.get("Authorization") != f"Bearer {KEY}":
                return httpx.Response(401, json={"error": "denied"})
            return httpx.Response(200, json={"data": [{"id": "frontier"}, {"id": "local-small"}]})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[Any]:
    store = InMemoryWorkspaceStore()
    ws = (await store.create(creator_user_id="owner", name="A")).workspace_id
    await store.set_membership(ws, user_id="member", role=WorkspaceRole.MEMBER)
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    connections = WorkspaceProviderConnections(
        UserCredentialStore(tmp_path, master_key=Fernet.generate_key()),
        tmp_path / "provider-connections.json",
    )
    access = WorkspaceModelAccess(effects, store.project_store, {})
    access.attach_connections(connections)
    app = FastAPI()
    app.include_router(workspaces.router)
    workspaces.configure_workspace_store(store)
    model_access.configure_model_access(access)
    async with _client(app) as http:

        def login(user: str, role: str = "user") -> None:
            app.dependency_overrides[verify_api_key] = lambda: Principal(
                user_id=user, roles=frozenset({role})
            )

        yield http, login, f"/workspaces/{ws}/model-access"
    model_access.configure_model_access(None)
    workspaces.configure_workspace_store(None)


@pytest.mark.ac("ADR-122926-4d81/AC-6")
async def test_owner_connects_provider_and_members_list_models(api: Any) -> None:
    http, login, url = api
    login("member")
    assert (
        await http.put(f"{url}/provider", json={"base_url": BASE, "api_key": KEY})
    ).status_code == 403
    login("owner")
    with override_transport(_catalog()):
        connected = await http.put(f"{url}/provider", json={"base_url": BASE, "api_key": KEY})
        assert connected.status_code == 200, connected.text
        assert KEY not in connected.text
        assert connected.json()["connected"] is True
        login("member")
        listed = await http.get(f"{url}/models")
        assert listed.status_code == 200, listed.text
        assert listed.json()["models"] == ["frontier", "local-small"]
        assert listed.json()["discovered"] is True
        assert KEY not in listed.text
        granted = await http.post(url, json={"models": ["frontier"]})
        assert granted.status_code == 403
        login("owner")
        created = await http.post(url, json={"models": ["frontier"]})
        assert created.status_code == 201, created.text


async def test_probe_does_not_store_and_failed_connect_is_refused(api: Any) -> None:
    http, login, url = api
    login("owner")
    with override_transport(_catalog()):
        probe = await http.post(f"{url}/provider/test", json={"base_url": BASE, "api_key": KEY})
        assert probe.status_code == 200
        assert probe.json()["models"] == ["frontier", "local-small"]
        assert (await http.get(f"{url}/provider")).json()["connected"] is False
        bad = await http.put(f"{url}/provider", json={"base_url": BASE, "api_key": "wrong-key"})
        assert bad.status_code == 401
        assert "wrong-key" not in bad.text
        assert (await http.get(f"{url}/provider")).json()["connected"] is False


async def test_stranger_cannot_see_provider_or_models(api: Any) -> None:
    http, login, url = api
    login("stranger")
    assert (await http.get(f"{url}/provider")).status_code == 404
    assert (await http.get(f"{url}/models")).status_code == 404


async def test_admin_probe_refusal_and_disconnect(api: Any) -> None:
    http, login, url = api
    login("admin", "admin")
    missing = "/workspaces/nope/model-access"
    assert (await http.get(f"{missing}/provider")).status_code == 404
    assert (
        await http.put(f"{missing}/provider", json={"base_url": BASE, "api_key": KEY})
    ).status_code == 404
    login("owner")
    with override_transport(_catalog()):
        refused = await http.post(
            f"{url}/provider/test", json={"base_url": BASE, "api_key": "wrong-key"}
        )
        assert refused.status_code == 401
        assert "wrong-key" not in refused.text
        bad_url = await http.post(
            f"{url}/provider/test",
            json={"base_url": "http://user:pass@models.example", "api_key": KEY},
        )
        assert bad_url.status_code == 422
        bad_connect = await http.put(
            f"{url}/provider",
            json={"base_url": "http://user:pass@models.example", "api_key": KEY},
        )
        assert bad_connect.status_code == 422
        assert (await http.delete(f"{url}/provider")).status_code == 404
        connected = await http.put(f"{url}/provider", json={"base_url": BASE, "api_key": KEY})
        assert connected.status_code == 200, connected.text
        assert (await http.delete(f"{url}/provider")).status_code == 204
        assert (await http.get(f"{url}/provider")).json()["connected"] is False


async def test_provider_routes_fail_closed_without_a_connection_store(api: Any) -> None:
    from maistro.capabilities.effect_context import (
        binding_scope_policy,
        new_in_memory_effect_context,
    )

    http, login, url = api
    login("owner")
    bare = WorkspaceModelAccess(
        new_in_memory_effect_context(policy_evaluator=binding_scope_policy),
        None,
        {},
    )
    model_access.configure_model_access(bare)
    try:
        blocked = await http.get(f"{url}/provider")
    finally:
        model_access.configure_model_access(None)
    assert blocked.status_code == 503


def test_provider_store_is_skipped_when_model_access_is_absent() -> None:
    from maistro_server.main import _attach_provider_connections

    _attach_provider_connections(None, None)  # type: ignore[arg-type]
