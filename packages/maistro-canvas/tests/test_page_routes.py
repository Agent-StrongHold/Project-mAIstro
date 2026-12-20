"""HTTP routes for the rig and layered-page surfaces (#2865).

The rig routes ride the existing asset-definition router; the page routes
are gated on a wired ``AssetStorePageService`` and answer 503 when the
composition has not wired one — the honest unavailable state, not a blank.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from test_layered_page import DictImageStore, FakeCanvasStore, FakeImageGenClient

from maistro_canvas.canvas.asset_routes import make_router
from maistro_canvas.canvas.asset_store import InMemoryAssetStore
from maistro_canvas.canvas.compositor import PilCompositorService
from maistro_canvas.layers import (
    AssetDefinition,
    AssetInstance,
    LayerKind,
)
from maistro_canvas.page import AssetStorePageService
from maistro_canvas.types import CanvasRecord

TEST_TOKEN = "test-canvas-token"
#: The standalone token principal's scope (auth.py ``DEFAULT_ORG_ID``) — the
#: same value the routes resolve from auth, so seeded rows are visible to the
#: handlers under test.
ORG = "default"

pytestmark = [pytest.mark.contract("boundary")]


@pytest.fixture
def store() -> InMemoryAssetStore:
    return InMemoryAssetStore()


def _world_style_body() -> dict:
    return {
        "era": "modern",
        "realism": "watercolor",
        "architectural_register": "cottage",
        "vehicle_register": "pickup",
        "palette_anchors": ["sage"],
        "fauna_realism": "cute",
    }


class _PageHarness:
    """Store + wired page service + auth env, shared by the fixtures."""

    def __init__(self, store: InMemoryAssetStore) -> None:
        self.store = store
        self.gen = FakeImageGenClient()
        self.canvas_store = FakeCanvasStore(
            CanvasRecord(id="c1", name="p", width=32, height=32, background_color="#000000")
        )
        self.page_service = AssetStorePageService(
            store,
            self.canvas_store,
            self.gen,
            PilCompositorService(
                DictImageStore({"/sky.png": Image.new("RGBA", (16, 16), (10, 20, 30, 255))})
            ),
            org_id=ORG,
            default_model_id="draft-1",
        )


@pytest.fixture
def harness(store: InMemoryAssetStore) -> _PageHarness:
    return _PageHarness(store)


@pytest.fixture
def client(harness: _PageHarness, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    app = FastAPI()
    app.include_router(make_router(lambda: harness.store, page_service=harness.page_service))
    with TestClient(app, headers={"Authorization": f"Bearer {TEST_TOKEN}"}) as c:
        yield c


@pytest.fixture
def bare_client(store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Router with no page service wired — the page routes answer 503."""
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    app = FastAPI()
    app.include_router(make_router(lambda: store))
    with TestClient(app, headers={"Authorization": f"Bearer {TEST_TOKEN}"}) as c:
        yield c


async def _seed_character_page(store: InMemoryAssetStore) -> None:
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky", history=("/sky.png",)),
        org_id=ORG,
    )


# ── Rig routes ──────────────────────────────────────────────────────


def test_define_and_get_rig_round_trip(client: TestClient) -> None:
    body = {
        "asset_id": "hero",
        "kind": "character",
        "base_prompt": "a hero",
    }
    r = client.post("/v2/canvas/asset-definitions", json=body)
    assert r.status_code == 201

    rig = {
        "rig_id": "rig-hero",
        "asset_id": "hero",
        "geometry": {"kind": "CharacterPose", "bones": {"hip": [0.5, 0.5]}},
        "pose_library": {
            "wave": {"kind": "CharacterPose", "bones": {"hip": [0.5, 0.5], "hand_l": [0.2, 0.3]}}
        },
        "head_region": {"x": 0.3, "y": 0.1, "w": 0.4, "h": 0.3, "face_mask": "/masks/hero.png"},
    }
    r = client.put("/v2/canvas/asset-definitions/hero/rig", json=rig)
    assert r.status_code == 200
    assert r.json()["rig"]["rig_id"] == "rig-hero"
    assert r.json()["rig"]["head_region"]["face_mask"] == "/masks/hero.png"

    r = client.get("/v2/canvas/asset-definitions/hero/rig")
    assert r.status_code == 200
    assert r.json()["pose_library"]["wave"]["bones"]["hand_l"] == [0.2, 0.3]


def test_define_rig_id_mismatch_409(client: TestClient) -> None:
    rig = {
        "rig_id": "rig-hero",
        "asset_id": "other",
        "geometry": {"kind": "CharacterPose", "bones": {"hip": [0.5, 0.5]}},
    }
    r = client.put("/v2/canvas/asset-definitions/hero/rig", json=rig)
    assert r.status_code == 409


def test_rig_routes_404_on_unrigged_and_unknown(client: TestClient) -> None:
    body = {"asset_id": "hero", "kind": "character", "base_prompt": "a hero"}
    assert client.post("/v2/canvas/asset-definitions", json=body).status_code == 201
    r = client.get("/v2/canvas/asset-definitions/hero/rig")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "RIG_NOT_FOUND"
    r = client.get("/v2/canvas/asset-definitions/ghost/rig")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "ASSET_DEFINITION_NOT_FOUND"


def test_instance_rejects_dangling_registry_id(client: TestClient) -> None:
    body = {
        "instance_id": "hero",
        "canvas_id": "c1",
        "definition": "sky-def",
        "ip_adapter_refs": ["/likeness.png"],
        "lora_stack": [{"name": "storybook-xl", "weight": 0.8}],
        "rig_binding": {"rig_id": "rig-hero", "pose": "wave"},
    }
    r = client.post("/v2/canvas/asset-instances", json=body)
    # The store refuses unknown registry ids — conditioning never makes a
    # dangling reference valid.
    assert r.status_code == 404


def test_instance_conditioning_round_trip(client: TestClient) -> None:
    assert (
        client.post(
            "/v2/canvas/asset-definitions",
            json={"asset_id": "sky-def", "kind": "background", "base_prompt": "sky"},
        ).status_code
        == 201
    )
    body = {
        "instance_id": "bg",
        "canvas_id": "c1",
        "definition": "sky-def",
        "ip_adapter_refs": ["/likeness.png"],
        "lora_stack": [{"name": "storybook-xl", "weight": 0.8}],
        "rig_binding": {
            "rig_id": "rig-hero",
            "pose": "wave",
            "bone_overrides": {"hip": [0.4, 0.6]},
        },
    }
    r = client.post("/v2/canvas/asset-instances", json=body)
    assert r.status_code == 200
    data = r.json()
    assert data["ip_adapter_refs"] == ["/likeness.png"]
    assert data["lora_stack"] == [{"name": "storybook-xl", "weight": 0.8}]
    assert data["rig_binding"]["bone_overrides"] == {"hip": [0.4, 0.6]}
    r = client.get("/v2/canvas/asset-instances/bg")
    assert r.status_code == 200
    assert r.json() == data


# ── Page routes ─────────────────────────────────────────────────────


def test_page_route_returns_paint_order(client: TestClient, harness: _PageHarness) -> None:
    asyncio.run(_seed_character_page(harness.store))
    r = client.get("/v2/canvas/canvases/c1/page")
    assert r.status_code == 200
    data = r.json()
    assert data["canvas_id"] == "c1"
    assert data["width"] == 32
    assert [layer["instance_id"] for layer in data["layers"]] == ["bg"]


def test_regenerate_layer_route_appends_history(client: TestClient, harness: _PageHarness) -> None:
    asyncio.run(_seed_character_page(harness.store))
    body = {"world_style": _world_style_body()}
    r = client.post("/v2/canvas/canvases/c1/layers/bg/regenerate", json=body)
    assert r.status_code == 200
    data = r.json()
    assert data["image"] == "/gen-1.png"
    assert data["previous_image"] == "/sky.png"
    assert data["history"] == ["/sky.png", "/gen-1.png"]
    assert data["instance"]["history"] == ["/sky.png", "/gen-1.png"]


def test_regenerate_layer_route_404_for_foreign_canvas(
    client: TestClient, harness: _PageHarness
) -> None:
    asyncio.run(_seed_character_page(harness.store))
    r = client.post(
        "/v2/canvas/canvases/other/layers/bg/regenerate", json={"world_style": _world_style_body()}
    )
    assert r.status_code == 404


def test_set_layer_image_route(client: TestClient, harness: _PageHarness) -> None:
    asyncio.run(_seed_character_page(harness.store))
    r = client.post("/v2/canvas/canvases/c1/layers/bg/image", json={"image_ref": "/picked.png"})
    assert r.status_code == 200
    assert r.json()["history"] == ["/sky.png", "/picked.png"]


def test_composite_and_export_routes_return_png(client: TestClient, harness: _PageHarness) -> None:
    asyncio.run(_seed_character_page(harness.store))
    r = client.post("/v2/canvas/canvases/c1/composite")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(r.content)).size == (32, 32)

    r = client.post("/v2/canvas/canvases/c1/export")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    # The flat composite, persisted exactly once.
    assert len(harness.canvas_store.saved) == 1


def test_page_routes_503_when_service_not_wired(bare_client: TestClient) -> None:
    r = bare_client.get("/v2/canvas/canvases/c1/page")
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "PAGE_SERVICE_UNAVAILABLE"
    for url, body in (
        ("/v2/canvas/canvases/c1/layers/x/regenerate", {"world_style": _world_style_body()}),
        ("/v2/canvas/canvases/c1/layers/x/image", {"image_ref": "/x.png"}),
        ("/v2/canvas/canvases/c1/layers/x/refine", {"prompt": "sharper"}),
        ("/v2/canvas/canvases/c1/composite", None),
        ("/v2/canvas/canvases/c1/export", None),
    ):
        r = bare_client.post(url, json=body)
        assert r.status_code == 503
        assert r.json()["detail"]["code"] == "PAGE_SERVICE_UNAVAILABLE"


def test_define_rig_404_on_unknown_asset(client: TestClient) -> None:
    rig = {
        "rig_id": "rig-ghost",
        "asset_id": "ghost",
        "geometry": {"kind": "CharacterPose", "bones": {"hip": [0.5, 0.5]}},
    }
    r = client.put("/v2/canvas/asset-definitions/ghost/rig", json=rig)
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "ASSET_DEFINITION_NOT_FOUND"


def test_regenerate_layer_400_without_world_style(
    client: TestClient, harness: _PageHarness
) -> None:
    asyncio.run(_seed_character_page(harness.store))
    r = client.post("/v2/canvas/canvases/c1/layers/bg/regenerate", json={})
    assert r.status_code == 400


def test_set_layer_image_404_for_foreign_canvas(client: TestClient, harness: _PageHarness) -> None:
    asyncio.run(_seed_character_page(harness.store))
    r = client.post("/v2/canvas/canvases/other/layers/bg/image", json={"image_ref": "/picked.png"})
    assert r.status_code == 404


def test_refine_layer_route_appends_history_and_guards_identity(
    client: TestClient, harness: _PageHarness
) -> None:
    asyncio.run(_seed_character_page(harness.store))
    # Foreign canvas -> 404 before egress.
    r = client.post(
        "/v2/canvas/canvases/other/layers/bg/refine",
        json={"prompt": "softer clouds", "region": "full", "strength": 0.5},
    )
    assert r.status_code == 404

    # Happy path appends refined image to history.
    r = client.post(
        "/v2/canvas/canvases/c1/layers/bg/refine",
        json={"prompt": "softer clouds", "region": "full", "strength": 0.5},
    )
    assert r.status_code == 200
    assert r.json()["history"] == ["/sky.png", "/refined-1.png"]

    # Rigged character without face_mask -> 409 IDENTITY_PROTECTION.
    assert (
        client.post(
            "/v2/canvas/asset-definitions",
            json={"asset_id": "hero", "kind": "character", "base_prompt": "hero"},
        ).status_code
        == 201
    )
    assert (
        client.put(
            "/v2/canvas/asset-definitions/hero/rig",
            json={
                "rig_id": "rig-hero",
                "asset_id": "hero",
                "geometry": {"kind": "CharacterPose", "bones": {"hip": [0.5, 0.5]}},
                "head_region": {"x": 0.3, "y": 0.1, "w": 0.4, "h": 0.3},
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/v2/canvas/asset-instances",
            json={
                "instance_id": "hero-inst",
                "canvas_id": "c1",
                "definition": "hero",
                "history": ["/hero.png"],
            },
        ).status_code
        == 200
    )
    r = client.post(
        "/v2/canvas/canvases/c1/layers/hero-inst/refine",
        json={"prompt": "sharper smile", "region": "face"},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "IDENTITY_PROTECTION"


def test_page_surface_rejects_foreign_org_scope(
    store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``AssetStorePageService`` runs every store operation under its
    constructor-bound org; a caller scoped to a different org must be
    refused before any page/composite/export/regenerate work (#857, P1
    review finding on the page routes)."""
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    foreign = AssetStorePageService(
        store,
        FakeCanvasStore(
            CanvasRecord(id="c1", name="p", width=32, height=32, background_color="#000000")
        ),
        FakeImageGenClient(),
        PilCompositorService(DictImageStore({})),
        org_id="other-org",
        default_model_id="draft-1",
    )
    app = FastAPI()
    app.include_router(make_router(lambda: store, page_service=foreign))
    with TestClient(app, headers={"Authorization": f"Bearer {TEST_TOKEN}"}) as c:
        for method, path in (
            ("get", "/v2/canvas/canvases/c1/page"),
            ("post", "/v2/canvas/canvases/c1/composite"),
            ("post", "/v2/canvas/canvases/c1/export"),
            ("post", "/v2/canvas/canvases/c1/layers/bg/regenerate"),
        ):
            r = c.request(method, path, json={} if method == "post" else None)
            assert r.status_code == 403, (method, path, r.status_code)
            assert r.json()["detail"]["code"] == "ORG_SCOPE_MISMATCH"
