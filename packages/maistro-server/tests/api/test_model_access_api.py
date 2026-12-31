"""Workspace model access through the real server (ADR-122926-d90d)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.model_access import WorkspaceModelAccess
from maistro.capabilities.providers.llm_gateway import DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF
from maistro.identity import Principal
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import model_access, workspaces
from maistro_server.api.auth import verify_api_key
from maistro_server.main import lifespan

pytestmark = pytest.mark.contract("behavioral")
CHAT = {"model": "maistro-tier-3", "messages": [{"role": "user", "content": "plan a parser"}]}


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.mark.ac("ADR-122926-d90d/AC-5")
async def test_default_server_serves_chat_and_tasks_once_access_is_granted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maistro_server.main import app

    monkeypatch.setenv("MAISTRO_DRY_RUN", "0")
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.setenv("MAISTRO_LLM_API_KEY", "gateway-key")
    content = json.dumps(
        {"plan": {"summary": "s", "subtasks": []}, "final_answer": "served", "success": True}
    )
    used: list[str] = []

    async def execute(provider: Any, request: Any, **kw: Any) -> dict[str, Any]:
        used.append(kw["endpoint"].api_key)
        return {"model": request.model, "choices": [{"message": {"content": content}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)
    url = "/v1/workspaces/default/model-access"
    async with _client(app) as http, lifespan(app):
        assert app.state.container.model_chat_binding is None
        refused = await http.post("/v1/chat/completions", json=CHAT)
        assert refused.status_code == 403
        assert "provider needs to be connected" in refused.json()["error"]["message"]
        streamed = await http.post("/v1/chat/completions", json={**CHAT, "stream": True})
        assert "model_access_required" in streamed.text and not used
        assert "provider needs to be connected" in streamed.text

        created = await http.post(url, json={"models": ["granted"]})
        assert created.status_code == 201
        assert (await http.get(url)).json() == [created.json()]

        answer = await http.post("/v1/chat/completions", json=CHAT)
        assert answer.status_code == 200, answer.text
        assert answer.json()["choices"][0]["message"]["content"] == "served"

        task = (await http.post("/v1/tasks", json={"description": "write a parser"})).json()
        for _ in range(100):
            state = (await http.get(f"/v1/tasks/{task['task_id']}")).json()
            if state["status"] in ("completed", "failed"):
                break
            await asyncio.sleep(0.05)
        assert state["status"] == "completed", state
        assert used == ["gateway-key", "gateway-key"]

        gone = await http.delete(f"{url}/{created.json()['grant_id']}")
        assert gone.status_code == 204
        assert (await http.post("/v1/chat/completions", json=CHAT)).status_code == 403


async def test_setup_path_connects_a_provider_without_a_deployment_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """M1 setup is the API: connect a provider, grant access, then call a model."""
    from maistro.http import override_transport
    from maistro_server.main import app

    monkeypatch.setenv("MAISTRO_DRY_RUN", "0")
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("MAISTRO_LLM_API_KEY", raising=False)
    monkeypatch.delenv("LITELLM_API_KEY", raising=False)
    monkeypatch.delenv("LITELLM_PROXY_KEY", raising=False)
    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    key = "setup-provider-key"
    base = "http://models.example"
    content = json.dumps(
        {"plan": {"summary": "s", "subtasks": []}, "final_answer": "served", "success": True}
    )
    used: list[str] = []

    async def execute(provider: Any, request: Any, **kw: Any) -> dict[str, Any]:
        used.append(kw["endpoint"].api_key)
        return {"model": request.model, "choices": [{"message": {"content": content}}]}

    def catalog(request: Any) -> Any:
        if str(request.url).endswith("/models"):
            if request.headers.get("Authorization") != f"Bearer {key}":
                return httpx.Response(401, json={"error": "denied"})
            return httpx.Response(200, json={"data": [{"id": "frontier"}]})
        return httpx.Response(404)

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)
    url = "/v1/workspaces/default/model-access"
    async with _client(app) as http, lifespan(app):
        refused = await http.post("/v1/chat/completions", json=CHAT)
        assert refused.status_code == 403
        assert "provider needs to be connected" in refused.json()["error"]["message"]
        with override_transport(httpx.MockTransport(catalog)):
            connected = await http.put(f"{url}/provider", json={"base_url": base, "api_key": key})
            assert connected.status_code == 200, connected.text
            assert key not in connected.text
            granted = await http.post(url, json={"models": ["frontier"]})
            assert granted.status_code == 201, granted.text
            answer = await http.post("/v1/chat/completions", json={**CHAT, "model": "frontier"})
        assert answer.status_code == 200, answer.text
        assert answer.json()["choices"][0]["message"]["content"] == "served"
        assert used == [key]


async def test_granted_model_access_survives_restart_and_revocation_stays_revoked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """A fresh server mints no boot Binding, and a grant's revocation survives restart."""
    from maistro.config.settings import get_settings
    from maistro_server.main import app

    monkeypatch.setenv("MAISTRO_DRY_RUN", "0")
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.setenv("MAISTRO_LLM_API_KEY", "gateway-key")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'model-access.db'}")
    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    content = json.dumps(
        {"plan": {"summary": "s", "subtasks": []}, "final_answer": "served", "success": True}
    )

    async def execute(provider: Any, request: Any, **kw: Any) -> dict[str, Any]:
        return {"model": request.model, "choices": [{"message": {"content": content}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)
    url = "/v1/workspaces/default/model-access"

    async with _client(app) as http, lifespan(app):
        assert app.state.container.model_chat_binding is None
        created = await http.post(url, json={"models": ["granted"]})
        assert created.status_code == 201, created.text
        grant_id = created.json()["grant_id"]
        answer = await http.post("/v1/chat/completions", json=CHAT)
        assert answer.status_code == 200, answer.text

    async with _client(app) as http, lifespan(app):
        assert app.state.container.model_chat_binding is None
        listed = await http.get(url)
        assert listed.status_code == 200, listed.text
        assert [row["grant_id"] for row in listed.json()] == [grant_id]
        answer = await http.post("/v1/chat/completions", json=CHAT)
        assert answer.status_code == 200, answer.text
        gone = await http.delete(f"{url}/{grant_id}")
        assert gone.status_code == 204

    async with _client(app) as http, lifespan(app):
        assert app.state.container.model_chat_binding is None
        assert (await http.get(url)).json() == []
        refused = await http.post("/v1/chat/completions", json=CHAT)
        assert refused.status_code == 403
        assert "provider needs to be connected" in refused.json()["error"]["message"]


@pytest.fixture
async def api() -> AsyncIterator[Any]:
    store = InMemoryWorkspaceStore()
    ws = (await store.create(creator_user_id="owner", name="A")).workspace_id
    await store.set_membership(ws, user_id="member", role=WorkspaceRole.MEMBER)
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    app = FastAPI()
    app.include_router(workspaces.router)
    workspaces.configure_workspace_store(store)
    keys = {DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF: "k"}
    model_access.configure_model_access(WorkspaceModelAccess(effects, store.project_store, keys))
    async with _client(app) as http:

        def login(user: str, role: str = "user") -> None:
            app.dependency_overrides[verify_api_key] = lambda: Principal(
                user_id=user, roles=frozenset({role})
            )

        def keyless() -> None:
            model_access.configure_model_access(
                WorkspaceModelAccess(effects, store.project_store, {})
            )

        yield http, login, keyless, f"/workspaces/{ws}/model-access"
    model_access.configure_model_access(None)
    workspaces.configure_workspace_store(None)


@pytest.mark.ac("ADR-122926-d90d/AC-6")
async def test_only_administrators_grant_and_owners_may_revoke(api: Any) -> None:
    http, login, _, url = api
    login("owner")
    assert (await http.post(url, json={})).status_code == 403
    login("ops", "admin")
    created = (await http.post(url, json={})).json()
    assert created["granted_by"] == "ops"
    one = f"{url}/{created['grant_id']}"
    login("stranger")
    assert (await http.get(url)).status_code == 404
    login("member")
    assert len((await http.get(url)).json()) == 1
    assert (await http.delete(one)).status_code == 403
    login("owner")
    assert (await http.delete(one)).status_code == 204
    assert (await http.delete(one)).status_code == 404


async def test_refusals(api: Any) -> None:
    http, login, keyless, url = api
    login("ops", "admin")
    assert (await http.get("/workspaces/nope/model-access")).status_code == 404
    assert (await http.post(url, json={"project_ids": ["nope"]})).status_code == 422
    keyless()
    assert (await http.post(url, json={})).status_code == 409
    model_access.configure_model_access(None)
    assert (await http.get(url)).status_code == 503
