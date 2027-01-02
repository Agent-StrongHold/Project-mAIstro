"""Canvas chat and image routes refuse out-of-scope callers before the provider.

#3127 asks that the standalone generation routes deny scope before any network
call, return correlated Invocation evidence on success, and report a provider
timeout without generating a second time.
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from maistro.capabilities.binding import Binding
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_CHAT_CAPABILITY,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
)
from maistro.container import create_container
from maistro.credentials.types import CredentialRecord
from maistro.http import override_transport
from maistro.providers.types import ModelMetadata
from maistro.types import AgentConfig
from maistro.workspaces import WorkspaceRole
from maistro_canvas.canvas.publishing import InMemoryExportStore
from maistro_canvas.canvas.store import CanvasBlobRecord
from maistro_server.api import canvas as canvas_api
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal
from maistro_server.graph_hooks import unwire_graph_hooks, wire_graph_hooks

_PNG = b"\x89PNG\r\n\x1a\nfake"


class _BlobStore:
    def __init__(self) -> None:
        self.blobs: dict[str, CanvasBlobRecord] = {}

    async def store_blob(
        self, data: bytes, *, format: str, metadata: dict[str, Any] | None = None
    ) -> str:
        ref = uuid.uuid4().hex
        self.blobs[ref] = CanvasBlobRecord(
            id=ref, data=data, format=format, metadata=dict(metadata or {})
        )
        return ref

    async def get_blob(self, blob_id: str) -> bytes | None:
        found = self.blobs.get(blob_id)
        return None if found is None else found.data


class _Api:
    def __init__(self, app: FastAPI, client: AsyncClient, container: Any, ws: str) -> None:
        self.app, self.client, self.container, self.ws = app, client, container, ws

    def as_user(self, user: str) -> None:
        principal = Principal(user_id=user, roles=frozenset({"user"}))
        self.app.dependency_overrides[verify_api_key] = lambda: principal


@pytest.fixture
async def api() -> AsyncIterator[_Api]:
    container = await create_container(AgentConfig(router_api_key="k"))
    workspace = await container.workspace_store.create(creator_user_id="alice", name="W")
    await container.workspace_store.set_membership(
        workspace.workspace_id, user_id="bob", role=WorkspaceRole.MEMBER, principal_id="alice"
    )
    app = FastAPI()
    app.include_router(workspace_api.router)
    app.include_router(canvas_api.router)
    app.state.container = container
    app.state.canvas_store = _BlobStore()
    app.state.canvas_exports = InMemoryExportStore()
    workspace_api.configure_workspace_store(container.workspace_store)
    await wire_graph_hooks(app, container)
    root = await container.project_scope_store.root_for_workspace(workspace.workspace_id)
    container.provider_registry.register_model(
        ModelMetadata(
            name="fast-model",
            provider="test-gw",
            cost_per_1k_input=0.5,
            cost_per_1k_output=1.0,
            latency_p50_ms=10,
        )
    )
    await container.capability_effects.bindings.put(
        Binding(
            binding_id="canvas-chat",
            workspace_id=workspace.workspace_id,
            project_id=root.project_id,
            capability=MODEL_CHAT_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    container.capability_effects.credentials.add(
        workspace_id=workspace.workspace_id,
        project_id=root.project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="sk-test",
        ),
    )
    runtime = app.state.canvas_generation
    runtime.chat_binding_ids = ("canvas-chat",)
    runtime.default_image_model = "flux-dev"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        value = _Api(app, client, container, workspace.workspace_id)
        value.as_user("alice")
        yield value
    unwire_graph_hooks(app)
    workspace_api.configure_workspace_store(None)
    await container.aclose()


def _gateway(calls: list[str], *, timeout: bool = False) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if timeout:
            raise httpx.ReadTimeout("provider timed out", request=request)
        if request.url.path.endswith("/images/generations"):
            return httpx.Response(
                200, json={"data": [{"b64_json": base64.b64encode(_PNG).decode()}]}
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hello"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    return httpx.MockTransport(handle)


async def _chat(api: _Api, **extra: Any) -> httpx.Response:
    body = {"messages": [{"role": "user", "content": "hi"}], "model": "fast-model", **extra}
    return await api.client.post("/v2/canvas/chat", json=body)


async def _image(api: _Api, **extra: Any) -> httpx.Response:
    return await api.client.post(
        "/v2/canvas/image", json={"prompt": "a fox", "model_id": "flux-dev", **extra}
    )


@pytest.mark.asyncio
async def test_foreign_workspace_is_denied_before_the_provider(api: _Api) -> None:
    foreign = await api.container.workspace_store.create(creator_user_id="dana", name="Other")
    calls: list[str] = []
    with override_transport(_gateway(calls)):
        chat = await _chat(api, workspace_id=foreign.workspace_id)
        image = await _image(api, workspace_id=foreign.workspace_id)
    assert chat.status_code in {403, 404}, chat.text
    assert image.status_code in {403, 404}, image.text
    assert calls == []


@pytest.mark.asyncio
async def test_non_member_is_denied_before_the_provider(api: _Api) -> None:
    api.as_user("dana")
    calls: list[str] = []
    with override_transport(_gateway(calls)):
        chat = await _chat(api, workspace_id=api.ws)
        image = await _image(api, workspace_id=api.ws)
    assert chat.status_code in {403, 404}, chat.text
    assert image.status_code in {403, 404}, image.text
    assert calls == []


@pytest.mark.asyncio
async def test_success_names_the_invocation_that_ran(api: _Api) -> None:
    calls: list[str] = []
    with override_transport(_gateway(calls)):
        chat = await _chat(api)
        image = await _image(api)
    assert chat.status_code == 200, chat.text
    assert image.status_code == 200, image.text
    assert calls == ["/v1/chat/completions", "/v1/images/generations"]
    store = api.container.capability_effects.invocation_store
    for response in (chat, image):
        invocation_id = response.json()["invocation_id"]
        assert invocation_id
        recorded = await store.get(invocation_id)
        assert recorded is not None
        assert recorded.run_id == response.json()["run_id"]
        assert response.headers["x-maistro-run-id"] == response.json()["run_id"]


@pytest.mark.asyncio
async def test_provider_timeout_does_not_generate_twice(api: _Api) -> None:
    calls: list[str] = []
    with override_transport(_gateway(calls, timeout=True)):
        chat = await _chat(api)
        image = await _image(api)
    assert chat.status_code == 502, chat.text
    assert image.status_code == 502, image.text
    assert calls == ["/v1/chat/completions", "/v1/images/generations"]
    assert chat.json()["detail"]["run_id"]
    assert image.json()["detail"]["run_id"]
