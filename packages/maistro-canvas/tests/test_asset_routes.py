"""HTTP route tests for ADR-042. Uses FastAPI TestClient against an
``InMemoryAssetStore`` factory."""

from __future__ import annotations

import inspect
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.identity import Principal
from maistro_canvas.auth import get_current_user
from maistro_canvas.canvas.asset_routes import (
    AssetInstanceIn,
    AssetSheetIn,
    AssetStore,
    TransformModel,
    _create_book_via,
    _http_error,
    make_router,
)
from maistro_canvas.canvas.asset_store import InMemoryAssetStore

TEST_TOKEN = "test-canvas-token"


@pytest.fixture
def store() -> InMemoryAssetStore:
    return InMemoryAssetStore()


@pytest.fixture
def client(store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    app = FastAPI()
    app.include_router(make_router(get_store=lambda: store))
    with TestClient(
        app,
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
    ) as c:
        yield c


def _world_style() -> dict:
    return {
        "era": "modern",
        "realism": "watercolor",
        "architectural_register": "cottage",
        "vehicle_register": "1970s-pickup",
        "palette_anchors": ["sage", "cream"],
        "fauna_realism": "cute",
    }


# ─────────────────────────────────────────────────────────────────────
# AssetDefinition
# ─────────────────────────────────────────────────────────────────────


def test_register_definition_returns_201(client: TestClient) -> None:
    body = {
        "asset_id": "farmhouse",
        "kind": "structure",
        "base_prompt": "a small red farmhouse",
        "sockets": [{"name": "porch", "x": 0.5, "y": 0.6, "role": None}],
    }
    r = client.post("/v2/canvas/asset-definitions", json=body)
    assert r.status_code == 201
    data = r.json()
    assert data["asset_id"] == "farmhouse"
    assert data["kind"] == "structure"


def test_get_definition_404_when_missing(client: TestClient) -> None:
    r = client.get("/v2/canvas/asset-definitions/nope")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "ASSET_DEFINITION_NOT_FOUND"


# ─────────────────────────────────────────────────────────────────────
# Auth regression (every v2 handler must require a valid canvas token)
# ─────────────────────────────────────────────────────────────────────


def test_missing_token_is_401(store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every v2 route must reject unauthenticated requests, not just the
    v1 surface — this was previously a bare ``store_dep`` with no auth
    dependency at all."""
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    app = FastAPI()
    app.include_router(make_router(get_store=lambda: store))
    with TestClient(app) as c:
        r = c.get("/v2/canvas/asset-definitions/nope")
    assert r.status_code == 401, r.text


def test_wrong_token_is_401(store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    app = FastAPI()
    app.include_router(make_router(get_store=lambda: store))
    with TestClient(app, headers={"Authorization": "Bearer wrong-token"}) as c:
        r = c.get("/v2/canvas/asset-definitions/nope")
    assert r.status_code == 401, r.text


def test_unconfigured_token_fails_closed_503(
    store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANVAS_API_TOKEN", raising=False)
    app = FastAPI()
    app.include_router(make_router(get_store=lambda: store))
    with TestClient(app, headers={"Authorization": "Bearer anything"}) as c:
        r = c.get("/v2/canvas/asset-definitions/nope")
    assert r.status_code == 503, r.text


def test_register_then_get_definition_round_trip(client: TestClient) -> None:
    body = {
        "asset_id": "cap",
        "kind": "prop",
        "base_prompt": "a baseball cap",
    }
    client.post("/v2/canvas/asset-definitions", json=body)
    r = client.get("/v2/canvas/asset-definitions/cap")
    assert r.status_code == 200
    assert r.json()["base_prompt"] == "a baseball cap"


def test_register_definition_idempotent(client: TestClient) -> None:
    body = {"asset_id": "x", "kind": "prop", "base_prompt": "y"}
    a = client.post("/v2/canvas/asset-definitions", json=body)
    b = client.post("/v2/canvas/asset-definitions", json=body)
    assert a.status_code == 201
    assert b.status_code == 201
    assert a.json() == b.json()


def test_register_definition_diverging_returns_400(client: TestClient) -> None:
    a = {"asset_id": "x", "kind": "prop", "base_prompt": "y"}
    b = {"asset_id": "x", "kind": "prop", "base_prompt": "different"}
    client.post("/v2/canvas/asset-definitions", json=a)
    r = client.post("/v2/canvas/asset-definitions", json=b)
    assert r.status_code == 400


def test_list_definitions_filters_by_kind(client: TestClient) -> None:
    client.post(
        "/v2/canvas/asset-definitions",
        json={"asset_id": "h1", "kind": "structure", "base_prompt": "x"},
    )
    client.post(
        "/v2/canvas/asset-definitions",
        json={"asset_id": "v1", "kind": "vehicle", "base_prompt": "x"},
    )
    r = client.get("/v2/canvas/asset-definitions?kind=structure")
    assert r.status_code == 200
    assert {d["asset_id"] for d in r.json()} == {"h1"}


def test_update_definition_404_when_missing(client: TestClient) -> None:
    r = client.put(
        "/v2/canvas/asset-definitions/ghost",
        json={"asset_id": "ghost", "kind": "prop", "base_prompt": "x"},
    )
    assert r.status_code == 404


def test_update_definition_409_on_id_mismatch(client: TestClient) -> None:
    client.post(
        "/v2/canvas/asset-definitions",
        json={"asset_id": "x", "kind": "prop", "base_prompt": "x"},
    )
    r = client.put(
        "/v2/canvas/asset-definitions/x",
        json={"asset_id": "y", "kind": "prop", "base_prompt": "x"},
    )
    assert r.status_code == 409


# ─────────────────────────────────────────────────────────────────────
# AssetSheet
# ─────────────────────────────────────────────────────────────────────


def test_upsert_and_get_sheet(client: TestClient) -> None:
    # Sheets reference asset_definitions; create the definition first.
    client.post(
        "/v2/canvas/asset-definitions",
        json={"asset_id": "char", "kind": "character", "base_prompt": "x"},
    )
    r = client.put(
        "/v2/canvas/asset-sheets/char",
        json={
            "asset_id": "char",
            "refs": ["/r1.png", "/r2.png", "/r3.png"],
            "sheet_image": "/sheet.png",
            "revision": 1,
            "generation_params": {},
        },
    )
    assert r.status_code == 200
    g = client.get("/v2/canvas/asset-sheets/char")
    assert g.status_code == 200
    assert g.json()["sheet_image"] == "/sheet.png"


def test_regenerate_sheet_bumps_revision(client: TestClient) -> None:
    client.post(
        "/v2/canvas/asset-definitions",
        json={"asset_id": "char", "kind": "character", "base_prompt": "x"},
    )
    r1 = client.post(
        "/v2/canvas/asset-sheets/char/regenerate",
        json={
            "sheet_image": "/v1.png",
            "refs": ["/r1.png", "/r2.png", "/r3.png"],
        },
    )
    assert r1.status_code == 200
    assert r1.json()["revision"] == 1
    r2 = client.post(
        "/v2/canvas/asset-sheets/char/regenerate",
        json={"sheet_image": "/v2.png"},
    )
    assert r2.status_code == 200
    assert r2.json()["revision"] == 2


def test_regenerate_sheet_404_when_no_prior_and_no_refs(client: TestClient) -> None:
    client.post(
        "/v2/canvas/asset-definitions",
        json={"asset_id": "char", "kind": "character", "base_prompt": "x"},
    )
    r = client.post(
        "/v2/canvas/asset-sheets/char/regenerate",
        json={"sheet_image": "/v.png"},
    )
    assert r.status_code == 404


# ─────────────────────────────────────────────────────────────────────
# AssetInstance
# ─────────────────────────────────────────────────────────────────────


def _seed_def(client: TestClient, asset_id: str = "a", kind: str = "structure") -> None:
    client.post(
        "/v2/canvas/asset-definitions",
        json={"asset_id": asset_id, "kind": kind, "base_prompt": "x"},
    )


def test_upsert_and_get_instance(client: TestClient) -> None:
    _seed_def(client)
    body = {
        "instance_id": "i1",
        "canvas_id": "c1",
        "definition": "a",
        "anchor": "ground_contact",
    }
    r = client.post("/v2/canvas/asset-instances", json=body)
    assert r.status_code == 200
    g = client.get("/v2/canvas/asset-instances/i1")
    assert g.status_code == 200
    assert g.json()["definition"] == "a"
    assert g.json()["anchor"] == "ground_contact"


def test_upsert_instance_with_inline_definition(client: TestClient) -> None:
    body = {
        "instance_id": "cloud",
        "canvas_id": "c1",
        "definition": {
            "asset_id": "",
            "kind": "fx",
            "base_prompt": "a wispy cloud",
        },
        "anchor": "floating",
    }
    r = client.post("/v2/canvas/asset-instances", json=body)
    assert r.status_code == 200
    out = r.json()
    assert isinstance(out["definition"], dict)
    assert out["definition"]["kind"] == "fx"


def test_list_instances_scopes_to_canvas(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "x", "canvas_id": "c1", "definition": "a"},
    )
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "y", "canvas_id": "c2", "definition": "a"},
    )
    r = client.get("/v2/canvas/canvases/c1/instances")
    assert r.status_code == 200
    assert {i["instance_id"] for i in r.json()} == {"x"}


def test_delete_instance_returns_204(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "x", "canvas_id": "c1", "definition": "a"},
    )
    r = client.delete("/v2/canvas/asset-instances/x")
    assert r.status_code == 204
    g = client.get("/v2/canvas/asset-instances/x")
    assert g.status_code == 404


# ─────────────────────────────────────────────────────────────────────
# ChildProfile
# ─────────────────────────────────────────────────────────────────────


def test_upsert_and_get_profile(client: TestClient) -> None:
    body = {
        "profile_id": "p_sarah",
        "name": "Sarah",
        "pronouns": "she/her",
        "likeness_refs": ["/a.jpg"],
        "accommodations": ["headphones"],
    }
    r = client.put("/v2/canvas/child-profiles/p_sarah", json=body)
    assert r.status_code == 200
    g = client.get("/v2/canvas/child-profiles/p_sarah")
    assert g.status_code == 200
    assert g.json()["name"] == "Sarah"


def test_upsert_profile_409_on_id_mismatch(client: TestClient) -> None:
    r = client.put(
        "/v2/canvas/child-profiles/p_a",
        json={"profile_id": "p_b", "name": "X"},
    )
    assert r.status_code == 409


# ─────────────────────────────────────────────────────────────────────
# Book
# ─────────────────────────────────────────────────────────────────────


def test_create_and_get_book(client: TestClient) -> None:
    body = {
        "book_id": "b1",
        "title": "Test Book",
        "world_style": _world_style(),
    }
    r = client.post("/v2/canvas/books", json=body)
    assert r.status_code == 201
    g = client.get("/v2/canvas/books/b1")
    assert g.status_code == 200
    assert g.json()["title"] == "Test Book"


def test_create_book_rejects_inverted_page_range(client: TestClient) -> None:
    body = {
        "book_id": "b1",
        "title": "Bad",
        "world_style": _world_style(),
        "style_volumes": [
            {"page_range": [9, 7], "partial_world_style": None, "partial_render_style": None}
        ],
    }
    r = client.post("/v2/canvas/books", json=body)
    assert r.status_code == 400


def test_update_book_409_on_id_mismatch(client: TestClient) -> None:
    body_a = {"book_id": "a", "title": "A", "world_style": _world_style()}
    client.post("/v2/canvas/books", json=body_a)
    r = client.put(
        "/v2/canvas/books/a",
        json={"book_id": "b", "title": "B", "world_style": _world_style()},
    )
    assert r.status_code == 409


# ─────────────────────────────────────────────────────────────────────
# WorldStyle.perspective over the API (issue #2398)
# ─────────────────────────────────────────────────────────────────────


def test_book_round_trips_perspective(client: TestClient) -> None:
    ws = _world_style()
    ws["perspective"] = "one_point"
    r = client.post(
        "/v2/canvas/books",
        json={"book_id": "b1", "title": "T", "world_style": ws},
    )
    assert r.status_code == 201
    assert r.json()["world_style"]["perspective"] == "one_point"
    got = client.get("/v2/canvas/books/b1")
    assert got.status_code == 200
    assert got.json()["world_style"]["perspective"] == "one_point"


def test_book_without_perspective_defaults_to_flat(client: TestClient) -> None:
    """Legacy payloads without the field stay valid and read back flat."""
    r = client.post(
        "/v2/canvas/books",
        json={"book_id": "b1", "title": "T", "world_style": _world_style()},
    )
    assert r.status_code == 201
    assert r.json()["world_style"]["perspective"] == "flat"


# ─────────────────────────────────────────────────────────────────────
# Render plan
# ─────────────────────────────────────────────────────────────────────


def test_plan_endpoint_returns_render_plan(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "x", "canvas_id": "c1", "definition": "a"},
    )
    r = client.post(
        "/v2/canvas/canvases/c1/plan",
        json={"world_style": _world_style()},
    )
    assert r.status_code == 200
    plan = r.json()
    assert plan["canvas_id"] == "c1"
    assert len(plan["rendered"]) == 1
    assert plan["rendered"][0]["instance_id"] == "x"


def test_plan_endpoint_uses_book_world_style(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "x", "canvas_id": "c1", "definition": "a"},
    )
    client.post(
        "/v2/canvas/books",
        json={"book_id": "b1", "title": "T", "world_style": _world_style()},
    )
    r = client.post(
        "/v2/canvas/canvases/c1/plan",
        json={"book_id": "b1"},
    )
    assert r.status_code == 200


def test_plan_endpoint_400_when_no_world_style(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "x", "canvas_id": "c1", "definition": "a"},
    )
    r = client.post("/v2/canvas/canvases/c1/plan", json={})
    assert r.status_code == 400


def test_plan_endpoint_422_on_occlusion_cycle(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={
            "instance_id": "A",
            "canvas_id": "c1",
            "definition": "a",
            "occlusion": {"in_front_of": ["B"], "behind": []},
        },
    )
    client.post(
        "/v2/canvas/asset-instances",
        json={
            "instance_id": "B",
            "canvas_id": "c1",
            "definition": "a",
            "occlusion": {"in_front_of": ["A"], "behind": []},
        },
    )
    r = client.post(
        "/v2/canvas/canvases/c1/plan",
        json={"world_style": _world_style()},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "OCCLUSION_CYCLE"


def test_plan_endpoint_is_pure(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "x", "canvas_id": "c1", "definition": "a"},
    )
    body = {"world_style": _world_style()}
    a = client.post("/v2/canvas/canvases/c1/plan", json=body).json()
    b = client.post("/v2/canvas/canvases/c1/plan", json=body).json()
    assert a == b


# ─────────────────────────────────────────────────────────────────────
# Org-scope lane (#857) route-body coverage: book update guard, store
# error mapping, and the render-plan resolution branches.
# ─────────────────────────────────────────────────────────────────────


def test_update_book_mainline(client: TestClient) -> None:
    client.post(
        "/v2/canvas/books", json={"book_id": "b1", "title": "V1", "world_style": _world_style()}
    )
    r = client.put(
        "/v2/canvas/books/b1",
        json={"book_id": "b1", "title": "V2", "world_style": _world_style()},
    )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "V2"


def test_update_book_rejects_foreign_org_claim(client: TestClient) -> None:
    r = client.put(
        "/v2/canvas/books/b1",
        json={
            "book_id": "b1",
            "title": "V1",
            "world_style": _world_style(),
            "org_id": "some-other-org",
        },
    )
    assert r.status_code == 403, r.text


def test_upsert_sheet_maps_store_error_to_404(client: TestClient) -> None:
    """A sheet for an unregistered definition surfaces as a 404, not a 500."""
    r = client.put(
        "/v2/canvas/assets/ghost/sheet",
        json={
            "asset_id": "ghost",
            "refs": ["/x.png"],
            "sheet_image": "/sheet.png",
            "revision": 1,
            "generation_params": {},
        },
    )
    assert r.status_code == 404, r.text


async def test_upsert_profile_maps_store_error_to_4xx(
    client: TestClient, store: InMemoryAssetStore
) -> None:
    """A profile_id owned by another org is refused, not re-scoped."""
    from maistro_canvas.layers import ChildProfile

    await store.upsert_profile(
        ChildProfile(
            profile_id="p1", name="Foreign", pronouns="", likeness_refs=(), accommodations=()
        ),
        org_id="other-org",
    )
    r = client.put(
        "/v2/canvas/child-profiles/p1",
        json={
            "profile_id": "p1",
            "name": "Impostor",
            "pronouns": "",
            "likeness_refs": [],
            "accommodations": [],
        },
    )
    assert 400 <= r.status_code < 500, r.text


def test_plan_resolves_book_profile_and_definitions(client: TestClient) -> None:
    _seed_def(client)
    client.post(
        "/v2/canvas/asset-instances",
        json={"instance_id": "x", "canvas_id": "c1", "definition": "a"},
    )
    pr = client.put(
        "/v2/canvas/child-profiles/p1",
        json={
            "profile_id": "p1",
            "name": "Sarah",
            "pronouns": "she/her",
            "likeness_refs": ["/a.jpg"],
            "accommodations": [],
        },
    )
    assert pr.status_code == 200, pr.text
    br = client.post(
        "/v2/canvas/books",
        json={
            "book_id": "b1",
            "title": "Booked",
            "world_style": _world_style(),
            "profile_id": "p1",
        },
    )
    assert br.status_code == 201, br.text

    # book_id path: world_style + profile resolve from the book row, and the
    # instance's definition id goes through the registry lookup.
    r = client.post("/v2/canvas/canvases/c1/plan", json={"book_id": "b1"})
    assert r.status_code == 200, r.text

    # explicit profile_id override path
    r2 = client.post(
        "/v2/canvas/canvases/c1/plan",
        json={"profile_id": "p1", "world_style": _world_style()},
    )
    assert r2.status_code == 200, r2.text


class TestAssetRoutesMutationContracts:
    """Comprehensive mutation contracts for AssetStore protocol, wire defaults, HTTP error mapping, org scoping, and render_plan."""

    def test_protocol_keyword_only_wire_defaults_and_http_error_500(self) -> None:
        # All AssetStore protocol methods require keyword-only org_id (and create_book book_id)
        for name in (
            "register_definition",
            "get_definition",
            "list_definitions_by_kind",
            "update_definition",
            "upsert_sheet",
            "get_sheet",
            "upsert_instance",
            "get_instance",
            "list_instances",
            "remove_instance",
            "upsert_profile",
            "get_profile",
            "get_book",
            "update_book",
        ):
            sig = inspect.signature(getattr(AssetStore, name))
            assert sig.parameters["org_id"].kind is inspect.Parameter.KEYWORD_ONLY
        assert inspect.signature(AssetStore.create_book).parameters["book_id"].kind is (
            inspect.Parameter.KEYWORD_ONLY
        )
        assert inspect.signature(_create_book_via).parameters["book_id"].kind is (
            inspect.Parameter.KEYWORD_ONLY
        )

        # Pydantic wire defaults
        sheet = AssetSheetIn(asset_id="a1", refs=[], sheet_image="/img.png")
        assert sheet.revision == 1
        tr = TransformModel()
        assert (tr.tx, tr.ty, tr.sx, tr.sy, tr.rotation) == (0.0, 0.0, 1.0, 1.0, 0.0)
        inst = AssetInstanceIn(instance_id="i1", canvas_id="c1", definition="d1")
        assert inst.visible is True
        assert inst.locked is False
        assert inst.z_index == 0

        # Unknown exception maps to exact HTTP 500
        err = _http_error(RuntimeError("unexpected failure"))
        assert err.status_code == 500

    def test_404_409_403_and_store_exception_paths(
        self, client: TestClient, store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Missing 404s
        assert client.get("/v2/canvas/asset-sheets/missing").status_code == 404
        assert client.get("/v2/canvas/child-profiles/missing").status_code == 404
        assert client.get("/v2/canvas/books/missing").status_code == 404
        assert (
            client.post("/v2/canvas/canvases/c1/plan", json={"book_id": "missing"}).status_code
            == 404
        )

        # Path vs body mismatch with BOTH path < body AND path > body -> exact 409
        def_body = {"asset_id": "mid", "kind": "prop", "base_prompt": "p"}
        assert client.put("/v2/canvas/asset-definitions/aaa", json=def_body).status_code == 409
        assert client.put("/v2/canvas/asset-definitions/zzz", json=def_body).status_code == 409

        sheet_body = {"asset_id": "mid", "refs": [], "sheet_image": "/s.png"}
        assert client.put("/v2/canvas/asset-sheets/aaa", json=sheet_body).status_code == 409
        assert client.put("/v2/canvas/asset-sheets/zzz", json=sheet_body).status_code == 409
        # Matching non-interned path/body succeeds (kills != -> is)
        assert client.post("/v2/canvas/asset-definitions", json=def_body).status_code == 201
        assert client.put("/v2/canvas/asset-sheets/mid", json=sheet_body).status_code == 200

        prof_body = {"profile_id": "mid", "name": "Ada"}
        assert client.put("/v2/canvas/child-profiles/aaa", json=prof_body).status_code == 409
        assert client.put("/v2/canvas/child-profiles/zzz", json=prof_body).status_code == 409

        book_body = {"book_id": "mid", "title": "T", "world_style": _world_style()}
        assert client.put("/v2/canvas/books/aaa", json=book_body).status_code == 409
        assert client.put("/v2/canvas/books/zzz", json=book_body).status_code == 409

        # org_id mismatch on create_book and update_book with auth.org_id="org_mid":
        # matching non-interned succeeds; < ("org_aaa") and > ("org_zzz") both return exact 403!
        app = FastAPI()
        app.include_router(make_router(get_store=lambda: store))
        app.dependency_overrides[get_current_user] = lambda: Principal(
            user_id="u1", org_id="org_mid", roles=frozenset({"user"})
        )
        with TestClient(app) as org_client:
            ok_body = {
                "book_id": "b_org",
                "title": "T",
                "world_style": _world_style(),
                "org_id": "org_mid",
            }
            assert org_client.post("/v2/canvas/books", json=ok_body).status_code == 201
            assert org_client.put("/v2/canvas/books/b_org", json=ok_body).status_code == 200
            for bad_org in ("org_aaa", "org_zzz"):
                bad_body = {**ok_body, "book_id": f"b_{bad_org}", "org_id": bad_org}
                assert org_client.post("/v2/canvas/books", json=bad_body).status_code == 403
                assert (
                    org_client.put(
                        "/v2/canvas/books/b_org",
                        json={**ok_body, "org_id": bad_org},
                    ).status_code
                    == 403
                )

        # Store ValueError exceptions caught and mapped to HTTP 400 (kills L557, L618, L781 ExceptionReplacer)
        async def _boom(*_a: object, **_kw: object) -> object:
            raise ValueError("store boom")

        monkeypatch.setattr(store, "upsert_sheet", _boom)
        assert client.put("/v2/canvas/asset-sheets/mid", json=sheet_body).status_code == 400
        monkeypatch.setattr(store, "upsert_instance", _boom)
        assert (
            client.post(
                "/v2/canvas/asset-instances",
                json={"instance_id": "i1", "canvas_id": "c1", "definition": "mid"},
            ).status_code
            == 400
        )
        monkeypatch.setattr(store, "update_book", _boom)
        assert client.put("/v2/canvas/books/mid", json=book_body).status_code == 400

    def test_render_plan_profile_resolution_and_registry_preload(
        self, client: TestClient, store: InMemoryAssetStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Register a definition & instance referencing it by string ID + personalization slot
        assert (
            client.post(
                "/v2/canvas/asset-definitions",
                json={
                    "asset_id": "hero_def",
                    "kind": "character",
                    "base_prompt": "unique-hero-prompt",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v2/canvas/asset-instances",
                json={
                    "instance_id": "inst_hero",
                    "canvas_id": "c_plan",
                    "definition": "hero_def",
                    "personalization": {"kind": "child_name", "binding": "name"},
                },
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/v2/canvas/child-profiles/p_book",
                json={"profile_id": "p_book", "name": "BookKid"},
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/v2/canvas/child-profiles/p_override",
                json={"profile_id": "p_override", "name": "OverrideKid"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/v2/canvas/books",
                json={
                    "book_id": "b_with_prof",
                    "title": "With Prof",
                    "world_style": _world_style(),
                    "profile_id": "p_book",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v2/canvas/books",
                json={
                    "book_id": "b_no_prof",
                    "title": "No Prof",
                    "world_style": _world_style(),
                    "profile_id": None,
                },
            ).status_code
            == 201
        )

        # Spy on store.get_profile to assert exact profile IDs requested (and NEVER called with None!)
        profile_calls: list[object] = []
        orig_get_profile = store.get_profile

        async def spy_get_profile(profile_id: str, *, org_id: str) -> object:
            profile_calls.append(profile_id)
            return await orig_get_profile(profile_id, org_id=org_id)

        monkeypatch.setattr(store, "get_profile", spy_get_profile)

        # 1) Book with profile_id="p_book", body.profile_id=None -> loads "p_book" & preloads "hero_def"
        r1 = client.post("/v2/canvas/canvases/c_plan/plan", json={"book_id": "b_with_prof"})
        assert r1.status_code == 200, r1.text
        assert "unique-hero-prompt" in r1.json()["rendered"][0]["prompt"]
        assert "BookKid" in r1.json()["rendered"][0]["prompt"]
        assert profile_calls == ["p_book"]

        # 2) Book with profile_id=None, body.profile_id=None -> get_profile NOT called at all!
        assert (
            client.post(
                "/v2/canvas/asset-instances",
                json={
                    "instance_id": "inst_plain",
                    "canvas_id": "c_plain",
                    "definition": "hero_def",
                },
            ).status_code
            == 200
        )
        profile_calls.clear()
        r2 = client.post("/v2/canvas/canvases/c_plain/plan", json={"book_id": "b_no_prof"})
        assert r2.status_code == 200, r2.text
        assert profile_calls == []

        # 3) Explicit body.profile_id="p_override" overrides book's profile
        profile_calls.clear()
        r3 = client.post(
            "/v2/canvas/canvases/c_plan/plan",
            json={"book_id": "b_with_prof", "profile_id": "p_override"},
        )
        assert r3.status_code == 200, r3.text
        assert "OverrideKid" in r3.json()["rendered"][0]["prompt"]
        assert "p_override" in profile_calls
