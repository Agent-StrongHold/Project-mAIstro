"""Server wiring and HTTP surface for graph hooks and canvas.export (#94)."""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from PIL import Image

from maistro.container import create_container
from maistro.graph.hooks import HookError, HookInputInvalid, HookScopeDenied, HookUnavailable
from maistro.graph.nodes.base import NodeCompositionError
from maistro.graph.templates import GraphTemplateConflict
from maistro.policy.types import Decision, PolicyVerdict
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.types import AgentConfig
from maistro.types.errors import AgentError
from maistro.workspaces import WorkspaceAuthorizationDenied, WorkspaceRole
from maistro_canvas.canvas.pg_export_store import PgExportStore
from maistro_canvas.canvas.publishing import InMemoryExportStore
from maistro_canvas.canvas.store import CanvasBlobRecord
from maistro_canvas.types import CanvasRecord, LayerRecord
from maistro_server.api import canvas as canvas_api
from maistro_server.api import graph_hooks as hooks_api
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal
from maistro_server.graph_hooks import unwire_graph_hooks, wire_graph_hooks


class CanvasStore:
    def __init__(self) -> None:
        self.canvases: dict[str, CanvasRecord] = {}
        self.layers: dict[str, list[LayerRecord]] = {}
        self.blobs: dict[str, CanvasBlobRecord] = {}

    def add(self, owner: str = "alice") -> CanvasRecord:
        record = CanvasRecord(id=uuid.uuid4().hex, name="D", width=20, height=10, org_id=owner)
        self.canvases[record.id] = record
        self.layers[record.id] = []
        return record

    async def get_canvas(self, canvas_id: str, *, org_id: str) -> CanvasRecord | None:
        found = self.canvases.get(canvas_id)
        return found if found and found.org_id == org_id else None

    async def list_layers(self, canvas_id: str, *, org_id: str) -> list[LayerRecord]:
        return list(self.layers[canvas_id])

    async def read_blob(self, blob_id: str) -> CanvasBlobRecord | None:
        return self.blobs.get(blob_id)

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


class Api:
    def __init__(self, app: FastAPI, client: AsyncClient, container: Any, ws: str) -> None:
        self.app, self.client, self.container, self.ws = app, client, container, ws
        self.store: CanvasStore = app.state.canvas_store

    def as_user(self, user: str) -> None:
        principal = Principal(user_id=user, roles=frozenset({"user"}))
        self.app.dependency_overrides[verify_api_key] = lambda: principal

    @property
    def base(self) -> str:
        return f"/workspaces/{self.ws}/hooks"


@pytest.fixture
async def api() -> AsyncIterator[Api]:
    container = await create_container(AgentConfig(router_api_key="k"))
    workspace = await container.workspace_store.create(creator_user_id="alice", name="W")
    for user, role in (("bob", WorkspaceRole.MEMBER), ("cara", WorkspaceRole.CONTRIBUTOR)):
        await container.workspace_store.set_membership(
            workspace.workspace_id, user_id=user, role=role, principal_id="alice"
        )
    app = FastAPI()
    app.include_router(workspace_api.router)
    app.include_router(canvas_api.router)
    app.state.container = container
    app.state.canvas_store = CanvasStore()
    app.state.canvas_exports = InMemoryExportStore()
    workspace_api.configure_workspace_store(container.workspace_store)
    await wire_graph_hooks(app, container)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        value = Api(app, client, container, workspace.workspace_id)
        value.as_user("alice")
        yield value
    unwire_graph_hooks(app)
    workspace_api.configure_workspace_store(None)
    await container.aclose()


async def test_publish_and_export_run_on_canonical_runs(api: Api) -> None:
    design = api.store.add()
    url = f"/v2/canvas/designs/{design.id}"
    published = await api.client.post(
        f"{url}/publish",
        json={"format": "webp", "quality": 70, "preprocessing": {"scale": 2}},
    )
    assert published.status_code == 200, published.text
    body = published.json()
    assert published.headers["x-maistro-run-id"] == body["run_id"]
    assert (body["width"], body["height"], body["workspace_id"]) == (40, 20, api.ws)
    run = await api.container.run_store.get_run(body["run_id"])
    assert run.provenance["graph_hook"] == "canvas.export"

    design.background_color = "#000000"
    exported = await api.client.get(f"{url}/export/png", params={"workspace_id": api.ws})
    assert exported.status_code == 200
    assert exported.headers["x-maistro-run-id"] != body["run_id"]
    assert Image.open(io.BytesIO(exported.content)).convert("RGB").getpixel((0, 0)) == (0, 0, 0)

    stale = await api.client.post(f"{url}/publish", json={"state_digest": body["state_digest"]})
    assert stale.status_code == 409
    history = (await api.client.get(f"{url}/exports")).json()
    assert len(history) == 2
    download = await api.client.get(body["download_url"])
    assert download.headers["x-maistro-run-id"] == body["run_id"]


async def test_export_refusals(api: Api) -> None:
    design = api.store.add()
    url = f"/v2/canvas/designs/{design.id}"
    assert (await api.client.get(f"{url}/export/png?workspace_id=nope")).status_code == 404
    assert (await api.client.get(f"{url}/export/png?project_id=nope")).status_code == 404
    bad = await api.client.post(f"{url}/publish", json={"preprocessing": {"scale": 2, "width": 4}})
    assert bad.status_code == 422

    api.store.layers[design.id].append(
        LayerRecord(id="l", canvas_id=design.id, name="l", image_path="https://x/y.png")
    )
    failed = await api.client.get(f"{url}/export/png")
    assert failed.status_code == 422
    assert failed.json()["detail"]["code"] == "LAYER_IMAGE_UNAVAILABLE"
    assert failed.headers["x-maistro-run-id"]
    api.store.layers[design.id].clear()

    async def deny(binding: Any, request: Any, context: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.DENY, reason="blocked", rule="t")

    runtime = api.app.state.canvas_exporter.runtime
    runtime.effects = runtime.effects.with_policy_evaluator(deny)
    denied = await api.client.post(f"{url}/publish", json={})
    assert denied.status_code == 403


async def test_export_workspace_selection(api: Api) -> None:
    dev = api.store.add(owner="dev")
    api.as_user("dev")
    await api.container.workspace_store.create(creator_user_id="dev", name="second")
    response = await api.client.get(f"/v2/canvas/designs/{dev.id}/export/png")
    run = await api.container.run_store.get_run(response.headers["x-maistro-run-id"])
    assert run.workspace_id == "default"

    api.as_user("alice")
    design = api.store.add()
    await api.container.workspace_store.create(creator_user_id="alice", name="other")
    ambiguous = await api.client.get(f"/v2/canvas/designs/{design.id}/export/png")
    assert ambiguous.status_code == 422
    api.app.state.container = None
    assert (await api.client.get(f"/v2/canvas/designs/{design.id}/export/png")).status_code == 422


async def test_export_maps_admission_errors(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    design = api.store.add()
    exporter = api.app.state.canvas_exporter
    for error, expected in (
        (HookUnavailable("x"), 409),
        (RunConcurrencyExceeded.__new__(RunConcurrencyExceeded), 429),
    ):
        monkeypatch.setattr(exporter, "run_export", AsyncMock(side_effect=error))
        response = await api.client.get(f"/v2/canvas/designs/{design.id}/export/png")
        assert response.status_code == expected


async def test_hook_api_lifecycle(api: Api) -> None:
    design = api.store.add()
    listed = (await api.client.get(api.base)).json()
    assert [hook["name"] for hook in listed] == ["canvas.chat", "canvas.export", "canvas.image"]
    hook = f"{api.base}/canvas.export"
    view = (await api.client.get(hook)).json()
    assert view["active"]["version"] == 1 and len(view["versions"]) == 1

    triggered = await api.client.post(f"{hook}/trigger", json={"inputs": {"canvas_id": design.id}})
    assert triggered.status_code == 200, triggered.text
    result = triggered.json()
    assert result["status"] == "completed" and result["output"]["export_id"]
    assert triggered.headers["x-maistro-run-id"] == result["run_id"]

    candidate_body = {"nodes": [{"node_id": "e", "node_type": "design.export"}], "rationale": "r"}
    api.as_user("bob")
    assert (await api.client.post(f"{hook}/candidates", json=candidate_body)).status_code == 403
    api.as_user("cara")
    proposed = await api.client.post(f"{hook}/candidates", json=candidate_body)
    assert proposed.status_code == 201
    assert proposed.json()["lifecycle"] == "candidate"
    promote = f"{hook}/candidates/2/promote"
    assert (await api.client.post(promote, json={"reason": "ok"})).status_code == 403
    api.as_user("alice")
    promoted = await api.client.post(promote, json={"reason": "ok"})
    assert promoted.json()["lifecycle"] == "active"
    again = await api.client.post(f"{hook}/trigger", json={"inputs": {"canvas_id": design.id}})
    assert again.json()["template_version"] == 2


async def test_hook_api_refusals(api: Api) -> None:
    hook = f"{api.base}/canvas.export"
    assert (await api.client.get(f"{api.base}/no.such")).status_code == 404
    assert (await api.client.post(f"{hook}/trigger", json={"inputs": {}})).status_code == 422
    missing = await api.client.post(f"{hook}/trigger", json={"inputs": {"canvas_id": "zz"}})
    assert missing.status_code == 404
    invalid = await api.client.post(
        f"{hook}/candidates", json={"nodes": [{"node_type": "unknown.kind"}]}
    )
    assert invalid.status_code == 422
    api.as_user("mallory")
    assert (await api.client.get(api.base)).status_code == 404
    api.as_user("alice")
    api.app.state.graph_hooks = None
    assert (await api.client.get(api.base)).status_code == 503


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (WorkspaceAuthorizationDenied(), 404),
        (GraphTemplateConflict("c"), 409),
        (RunConcurrencyExceeded.__new__(RunConcurrencyExceeded), 429),
        (NodeCompositionError("k", missing=["a"]), 503),
    ],
)
def test_refusal_mapping(error: Exception, expected: int) -> None:
    with pytest.raises(HTTPException) as caught, hooks_api._refusals():
        raise error
    assert caught.value.status_code == expected


def test_unmapped_domain_errors_propagate() -> None:
    with pytest.raises(AgentError), hooks_api._refusals():
        raise AgentError("boom")


def test_all_covers_every_route_handler() -> None:
    handlers = {route.endpoint.__name__ for route in hooks_api.router.routes}  # type: ignore[attr-defined]
    assert handlers <= set(hooks_api.__all__)


async def test_wiring_variants(api: Api) -> None:
    bare = FastAPI()
    assert await wire_graph_hooks(bare, SimpleNamespace(template_store=None)) is None
    unwire_graph_hooks(bare)
    assert await wire_graph_hooks(bare, api.container) is not None
    wired = bare.state.graph_hooks
    custody = getattr(api.container, "delegation_custody", None)
    assert wired._boundary._trusted_user_roots is custody
    assert wired._boundary._delegation_custody is custody
    bare.state.canvas_store = CanvasStore()
    await wire_graph_hooks(bare, api.container)
    assert getattr(bare.state, "canvas_exporter", None) is None
    await wire_graph_hooks(bare, api.container, engine=object())
    assert isinstance(bare.state.canvas_exports, PgExportStore)
    assert bare.state.canvas_compositor is bare.state.canvas_exporter.runtime.compositor
    unwire_graph_hooks(bare)
    assert bare.state.canvas_exports is None and bare.state.canvas_exporter is None
    unwire_graph_hooks(api.app)
    assert isinstance(api.app.state.canvas_exports, InMemoryExportStore)


async def test_lifespan_wires_graph_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    from maistro_server.main import lifespan

    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    app = FastAPI()
    app.state.canvas_store = CanvasStore()
    app.state.canvas_exports = InMemoryExportStore()
    with (
        patch("maistro.memory.store.get_engine", return_value=None),
        patch("maistro.memory.store.reset_engine_cache"),
        patch("maistro_server.main._wire_canvas_assetinstance", MagicMock(return_value=False)),
    ):
        async with lifespan(app):
            assert app.state.graph_hooks.definition("canvas.export").name == "canvas.export"
            assert app.state.canvas_exporter.hooks is app.state.graph_hooks
    assert app.state.graph_hooks is None


async def test_stored_composite_is_only_a_fallback() -> None:
    stored = SimpleNamespace(image_bytes=b"old")
    fresh = SimpleNamespace(image_bytes=b"new")
    store = CanvasStore()
    design = store.add()
    store.latest_composite = AsyncMock(return_value=stored)  # type: ignore[attr-defined]
    store.save_composite = AsyncMock()  # type: ignore[attr-defined]
    app = FastAPI()
    request = SimpleNamespace(app=app)
    assert await canvas_api._pinned_composite(request, store, design.id, "alice") is stored  # type: ignore[arg-type]
    app.state.canvas_compositor = SimpleNamespace(composite=AsyncMock(return_value=fresh))
    assert await canvas_api._pinned_composite(request, store, design.id, "alice") is fresh  # type: ignore[arg-type]
    store.save_composite.assert_awaited_once_with(fresh, org_id="alice")  # type: ignore[attr-defined]


async def test_publish_route_respects_graph_defaults(api: Api) -> None:
    hook = f"{api.base}/canvas.export"
    bad = await api.client.post(
        f"{hook}/candidates",
        json={"nodes": [{"node_type": "design.export", "parameters": {"nope": 1}}]},
    )
    assert bad.status_code == 422
    node = {
        "node_id": "e",
        "node_type": "design.export",
        "parameters": {"quality": 55, "preprocessing": {"scale": 2}},
    }
    assert (await api.client.post(f"{hook}/candidates", json={"nodes": [node]})).status_code == 201
    assert (await api.client.post(f"{hook}/candidates/2/promote", json={"reason": "ok"})).is_success
    url = f"/v2/canvas/designs/{api.store.add().id}"
    body = (await api.client.post(f"{url}/publish", json={"format": "webp"})).json()
    assert body["options"]["quality"] == 55 and body["width"] == 40
    explicit = (await api.client.post(f"{url}/publish", json={"quality": 90})).json()
    assert explicit["options"]["quality"] == 90
    exported = await api.client.get(f"{url}/export/webp")
    history = (await api.client.get(f"{url}/exports")).json()
    latest = next(v for v in history if v["export_id"] == exported.headers["x-maistro-export-id"])
    assert latest["options"]["quality"] == 55


async def _wait_generated_asset(api: Api, asset_id: str) -> dict[str, Any]:
    import asyncio

    for _ in range(80):
        response = await api.client.get(
            f"/v2/canvas/generated-assets/{asset_id}",
            params={"workspace_id": api.ws},
        )
        if response.status_code == 200:
            return response.json()
        await asyncio.sleep(0.05)
    raise AssertionError(f"generated asset {asset_id} was not stored")


async def test_canvas_chat_and_image_routes_admit_hook_runs(api: Api) -> None:
    import base64

    import httpx

    from maistro.capabilities.binding import Binding
    from maistro.capabilities.providers.llm_gateway import (
        DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
        MODEL_CHAT_CAPABILITY,
        MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    )
    from maistro.credentials.types import CredentialRecord
    from maistro.http import override_transport
    from maistro.providers.types import ModelMetadata

    root = await api.container.project_scope_store.root_for_workspace(api.ws)
    api.container.provider_registry.register_model(
        ModelMetadata(
            name="fast-model",
            provider="test-gw",
            cost_per_1k_input=0.5,
            cost_per_1k_output=1.0,
            latency_p50_ms=10,
        )
    )
    await api.container.capability_effects.bindings.put(
        Binding(
            binding_id="canvas-chat",
            workspace_id=api.ws,
            project_id=root.project_id,
            capability=MODEL_CHAT_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    api.container.capability_effects.credentials.add(
        workspace_id=api.ws,
        project_id=root.project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="sk-test",
        ),
    )
    from maistro_canvas.canvas.asset_store import InMemoryAssetStore

    runtime = api.app.state.canvas_generation
    runtime.chat_binding_ids = ("canvas-chat",)
    runtime.default_image_model = "flux-dev"
    assets = InMemoryAssetStore()
    runtime.assets = assets
    api.app.state.canvas_asset_store = assets
    png = b"\x89PNG\r\n\x1a\nfake"

    def gateway(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/images/generations"):
            return httpx.Response(
                200, json={"data": [{"b64_json": base64.b64encode(png).decode()}]}
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hello"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    with override_transport(httpx.MockTransport(gateway)):
        chat = await api.client.post(
            "/v2/canvas/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "model": "fast-model"},
        )
        image = await api.client.post(
            "/v2/canvas/image", json={"prompt": "a fox", "model_id": "flux-dev"}
        )
        assert image.status_code == 202, image.text
        asset = await _wait_generated_asset(api, image.json()["asset_id"])
    assert chat.status_code == 200, chat.text
    assert chat.json()["choices"][0]["message"]["content"] == "hello"
    assert chat.headers["x-maistro-run-id"] == chat.json()["run_id"]
    run = await api.container.run_store.get_run(chat.json()["run_id"])
    assert run.provenance["graph_hook"] == "canvas.chat"
    assert image.json()["status"] == "queued"
    assert image.json()["asset_id"] == f"canvas-image:{image.json()['run_id']}"
    image_run = await api.container.run_store.get_run(image.json()["run_id"])
    assert image_run.provenance["graph_hook"] == "canvas.image"
    assert asset["run_id"] == image.json()["run_id"]
    assert asset["revision"] == 1
    assert asset["image_url"].startswith("/v2/canvas/blobs/")
    api.as_user("mallory")
    foreign = await api.client.get(
        f"/v2/canvas/generated-assets/{image.json()['asset_id']}",
        params={"workspace_id": api.ws},
    )
    assert foreign.status_code == 404
    api.as_user("alice")
    await api.container.workspace_store.remove_membership(
        api.ws, user_id="cara", principal_id="alice"
    )
    api.as_user("cara")
    revoked = await api.client.get(
        f"/v2/canvas/generated-assets/{image.json()['asset_id']}",
        params={"workspace_id": api.ws},
    )
    assert revoked.status_code == 404
    api.as_user("alice")
    assert (await api.client.post("/v2/canvas/chat", json={"messages": []})).status_code == 422


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (WorkspaceAuthorizationDenied(), 404),
        (HookScopeDenied("scope"), 404),
        (HookInputInvalid("bad"), 422),
        (RunConcurrencyExceeded.__new__(RunConcurrencyExceeded), 429),
        (HookError("hook"), 409),
    ],
)
async def test_canvas_image_maps_admission_errors(
    api: Api, monkeypatch: pytest.MonkeyPatch, error: Exception, expected: int
) -> None:
    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr("maistro_canvas.canvas.generation_hook.admit_generation", refuse)
    response = await api.client.post("/v2/canvas/image", json={"prompt": "a fox"})
    assert response.status_code == expected


async def test_canvas_image_logs_a_failed_background_run(api: Api) -> None:
    import asyncio

    runtime = api.app.state.canvas_generation
    runtime.assets = None
    api.app.state.canvas_asset_store = None
    response = await api.client.post("/v2/canvas/image", json={"prompt": "a fox"})
    assert response.status_code == 202, response.text
    tasks = list(getattr(api.app.state, "canvas_generation_tasks", ()))
    if tasks:
        await asyncio.wait(tasks, timeout=5)
    missing = await api.client.get(
        f"/v2/canvas/generated-assets/{response.json()['asset_id']}",
        params={"workspace_id": api.ws},
    )
    assert missing.status_code == 503


async def test_canvas_image_returns_before_the_provider_finishes(api: Api) -> None:
    import asyncio
    import base64

    import httpx

    from maistro.capabilities.binding import Binding
    from maistro.capabilities.providers.image_gateway import IMAGE_GENERATE_CAPABILITY
    from maistro.capabilities.providers.llm_gateway import (
        DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
        MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    )
    from maistro.credentials.types import CredentialRecord
    from maistro.http import override_transport
    from maistro_canvas.canvas.asset_store import InMemoryAssetStore
    from maistro_canvas.canvas.generation_hook import canvas_image_binding_id

    root = await api.container.project_scope_store.root_for_workspace(api.ws)
    api.container.capability_effects.credentials.add(
        workspace_id=api.ws,
        project_id=root.project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="sk-test",
        ),
    )
    await api.container.capability_effects.bindings.put(
        Binding(
            binding_id=canvas_image_binding_id(api.ws, root.project_id),
            workspace_id=api.ws,
            project_id=root.project_id,
            capability=IMAGE_GENERATE_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    runtime = api.app.state.canvas_generation
    runtime.default_image_model = "flux-dev"
    assets = InMemoryAssetStore()
    runtime.assets = assets
    api.app.state.canvas_asset_store = assets
    entered = asyncio.Event()
    release = asyncio.Event()
    png = b"\x89PNG\r\n\x1a\nfake"

    async def gateway(request: httpx.Request) -> httpx.Response:
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png).decode()}]})

    with override_transport(httpx.MockTransport(gateway)):
        image = await api.client.post(
            "/v2/canvas/image", json={"prompt": "a fox", "model_id": "flux-dev"}
        )
        assert image.status_code == 202, image.text
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert not release.is_set()
        pending = await api.client.get(
            f"/v2/canvas/generated-assets/{image.json()['asset_id']}",
            params={"workspace_id": api.ws},
        )
        assert pending.status_code == 404
        release.set()
        asset = await _wait_generated_asset(api, image.json()["asset_id"])
    assert asset["run_id"] == image.json()["run_id"]


async def test_cancelling_an_image_run_leaves_no_generated_asset(api: Api) -> None:
    import asyncio
    import base64

    import httpx

    from maistro.capabilities.binding import Binding
    from maistro.capabilities.providers.image_gateway import IMAGE_GENERATE_CAPABILITY
    from maistro.capabilities.providers.llm_gateway import (
        DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
        MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    )
    from maistro.credentials.types import CredentialRecord
    from maistro.http import override_transport
    from maistro.runs.model import RunStatus
    from maistro.runs.store_boundary import RunStoreBoundary
    from maistro_canvas.canvas.asset_store import InMemoryAssetStore
    from maistro_canvas.canvas.generation_hook import canvas_image_binding_id
    from maistro_server.api import runs as runs_api

    root = await api.container.project_scope_store.root_for_workspace(api.ws)
    api.container.capability_effects.credentials.add(
        workspace_id=api.ws,
        project_id=root.project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="sk-test",
        ),
    )
    await api.container.capability_effects.bindings.put(
        Binding(
            binding_id=canvas_image_binding_id(api.ws, root.project_id),
            workspace_id=api.ws,
            project_id=root.project_id,
            capability=IMAGE_GENERATE_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    runtime = api.app.state.canvas_generation
    runtime.default_image_model = "flux-dev"
    assets = InMemoryAssetStore()
    runtime.assets = assets
    api.app.state.canvas_asset_store = assets
    api.app.include_router(runs_api.router)
    runs_api.configure_run_store(api.container.run_store)
    runs_api.configure_run_boundary(
        RunStoreBoundary(
            api.container.run_store,
            api.container.workspace_store,
            api.container.project_scope_store,
        )
    )
    entered = asyncio.Event()
    release = asyncio.Event()
    png = b"\x89PNG\r\n\x1a\nfake"

    async def gateway(request: httpx.Request) -> httpx.Response:
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png).decode()}]})

    try:
        with override_transport(httpx.MockTransport(gateway)):
            image = await api.client.post(
                "/v2/canvas/image", json={"prompt": "a fox", "model_id": "flux-dev"}
            )
            assert image.status_code == 202, image.text
            run_id = image.json()["run_id"]
            await asyncio.wait_for(entered.wait(), timeout=5)
            cancelled = await api.client.post(f"/runs/{run_id}/cancel")
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["status"] == "cancelled"
            release.set()
            tasks = list(getattr(api.app.state, "canvas_generation_tasks", ()))
            if tasks:
                await asyncio.wait(tasks, timeout=5)
        run = await api.container.run_store.get_run(run_id)
        assert run is not None
        assert run.status is RunStatus.CANCELLED
        missing = await api.client.get(
            f"/v2/canvas/generated-assets/{image.json()['asset_id']}",
            params={"workspace_id": api.ws},
        )
        assert missing.status_code == 404
        api.as_user("mallory")
        foreign = await api.client.post(f"/runs/{run_id}/cancel")
        assert foreign.status_code == 404
    finally:
        runs_api.configure_run_store(None)
        runs_api.configure_run_boundary(None)


async def test_a_queued_image_run_recovers_after_admission_without_a_second_generation(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash after admission and before the background task must not strand the Run."""
    import base64

    import httpx

    from maistro.capabilities.binding import Binding
    from maistro.capabilities.providers.image_gateway import IMAGE_GENERATE_CAPABILITY
    from maistro.capabilities.providers.llm_gateway import (
        DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
        MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    )
    from maistro.credentials.types import CredentialRecord
    from maistro.graph.durable_runs.recovery import recover_queued_graph_runs
    from maistro.http import override_transport
    from maistro.runs.model import RunStatus
    from maistro.runs.store_boundary import RunStoreBoundary
    from maistro_canvas.canvas.asset_store import InMemoryAssetStore
    from maistro_canvas.canvas.generation_hook import canvas_image_binding_id
    from maistro_server.api import canvas as canvas_routes

    root = await api.container.project_scope_store.root_for_workspace(api.ws)
    api.container.capability_effects.credentials.add(
        workspace_id=api.ws,
        project_id=root.project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="sk-test",
        ),
    )
    await api.container.capability_effects.bindings.put(
        Binding(
            binding_id=canvas_image_binding_id(api.ws, root.project_id),
            workspace_id=api.ws,
            project_id=root.project_id,
            capability=IMAGE_GENERATE_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    runtime = api.app.state.canvas_generation
    runtime.default_image_model = "flux-dev"
    assets = InMemoryAssetStore()
    runtime.assets = assets
    api.app.state.canvas_asset_store = assets
    calls = {"n": 0}
    png = b"\x89PNG\r\n\x1a\nrecovered"

    def gateway(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png).decode()}]})

    monkeypatch.setattr(canvas_routes, "_schedule_generation", lambda *_args, **_kwargs: None)
    with override_transport(httpx.MockTransport(gateway)):
        image = await api.client.post(
            "/v2/canvas/image", json={"prompt": "a fox", "model_id": "flux-dev"}
        )
        assert image.status_code == 202, image.text
        run_id = image.json()["run_id"]
        queued = await api.container.run_store.get_run(run_id)
        assert queued is not None and queued.status is RunStatus.QUEUED
        assert calls["n"] == 0
        recovered = await recover_queued_graph_runs(
            store=api.container.graph_run_store,
            run_store=api.container.run_store,
            node_resolver_factory=lambda _run: api.container.node_resolver(),
            eligible=lambda candidate: candidate.run_id == run_id,
            run_boundary=RunStoreBoundary(
                api.container.run_store,
                api.container.workspace_store,
                api.container.project_scope_store,
            ),
        )
        assert recovered == 1
        asset = await _wait_generated_asset(api, image.json()["asset_id"])
        again = await recover_queued_graph_runs(
            store=api.container.graph_run_store,
            run_store=api.container.run_store,
            node_resolver_factory=lambda _run: api.container.node_resolver(),
            eligible=lambda candidate: candidate.run_id == run_id,
            run_boundary=RunStoreBoundary(
                api.container.run_store,
                api.container.workspace_store,
                api.container.project_scope_store,
            ),
        )
    assert asset["run_id"] == run_id
    assert calls["n"] == 1
    assert again == 0
    finished = await api.container.run_store.get_run(run_id)
    assert finished is not None and finished.status is RunStatus.COMPLETED
