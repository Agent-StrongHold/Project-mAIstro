"""Mainline route coverage for the org-scoped canvas v1 API (#857, #816).

``test_routes_auth.py`` proves authentication reaches the handlers; the
org-scope lane (#857) then rewired nearly every handler body to thread
``org_id`` through the store, which left those bodies uncovered. This
module drives each mainline body (and the on-demand export branch) with
an org-scoped fake store so the changed lines execute for real:

    update/archive canvas, update/delete/reorder layers, composite
    save/latest, and the export path that composites on demand when
    nothing is stored. The retired generation-job routes stay absent.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro_canvas.canvas.routes import _make_canvas_router
from maistro_canvas.types import (
    CanvasRecord,
    CompositeResult,
    LayerRecord,
)

TEST_TOKEN = "test-canvas-token"
ORG = "default"  # Principal org_id default for the standalone deployment


class _OrgStore:
    """In-memory CanvasStore stub scoped by org, mirroring the real guard."""

    def __init__(self) -> None:
        self._canvases: dict[str, CanvasRecord] = {}
        self._layers: dict[str, LayerRecord] = {}
        self._composites: dict[str, CompositeResult] = {}
        self._seq = 0

    def _next(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    async def create_canvas(
        self,
        *,
        name: str,
        width: int,
        height: int,
        background_color: str = "#FFFFFF",
        org_id: str = "",
    ) -> CanvasRecord:
        cid = self._next("canvas")
        rec = CanvasRecord(id=cid, name=name, width=width, height=height, org_id=org_id)
        self._canvases[cid] = rec
        return rec

    async def get_canvas(self, canvas_id: str, *, org_id: str = "") -> CanvasRecord | None:
        rec = self._canvases.get(canvas_id)
        if rec is None or rec.org_id != org_id:
            return None
        return rec

    async def update_canvas(self, canvas: CanvasRecord, *, org_id: str = "") -> CanvasRecord:
        canvas.updated_at = datetime.now(UTC)
        self._canvases[canvas.id] = canvas
        return canvas

    async def add_layer(
        self, canvas_id: str, *, org_id: str = "", name: str = "Layer", **kw: Any
    ) -> LayerRecord:
        lid = self._next("layer")
        layer = LayerRecord(id=lid, canvas_id=canvas_id, name=name)
        self._layers[lid] = layer
        return layer

    async def get_layer(self, layer_id: str, *, org_id: str = "") -> LayerRecord | None:
        layer = self._layers.get(layer_id)
        if layer is None:
            return None
        canvas = self._canvases.get(layer.canvas_id)
        if canvas is None or canvas.org_id != org_id:
            return None
        return layer

    async def list_layers(self, canvas_id: str, *, org_id: str = "") -> list[LayerRecord]:
        return [lyr for lyr in self._layers.values() if lyr.canvas_id == canvas_id]

    async def update_layer(self, layer: LayerRecord, *, org_id: str = "") -> LayerRecord:
        layer.updated_at = datetime.now(UTC)
        self._layers[layer.id] = layer
        return layer

    async def remove_layer(self, layer_id: str, *, org_id: str = "") -> None:
        self._layers.pop(layer_id, None)

    async def reorder_layers(
        self, canvas_id: str, assignments: list[dict[str, Any]], *, org_id: str = ""
    ) -> list[LayerRecord]:
        for a in assignments:
            lyr = self._layers.get(str(a.get("id", "")))
            if lyr is not None and "z_index" in a:
                lyr.z_index = int(a["z_index"])
        return [lyr for lyr in self._layers.values() if lyr.canvas_id == canvas_id]

    async def save_composite(self, comp: CompositeResult, *, org_id: str = "") -> CompositeResult:
        self._composites[comp.canvas_id] = comp
        return comp

    async def latest_composite(self, canvas_id: str, *, org_id: str = "") -> CompositeResult | None:
        return self._composites.get(canvas_id)


class _OrgCompositor:
    def __init__(self) -> None:
        self.calls = 0

    async def composite(self, canvas: CanvasRecord, layers: list[LayerRecord]) -> CompositeResult:
        self.calls += 1
        return CompositeResult(
            canvas_id=canvas.id,
            image_bytes=b"\x89PNG-fake",
            width=canvas.width,
            height=canvas.height,
            layer_snapshot=[lyr.id for lyr in layers],
        )


class _Harness:
    def __init__(self) -> None:
        self.store = _OrgStore()
        self.compositor = _OrgCompositor()

    def app(self) -> FastAPI:
        app = FastAPI()
        app.include_router(
            _make_canvas_router(
                store=self.store,  # type: ignore[arg-type]
                compositor=self.compositor,  # type: ignore[arg-type]
            ),
            prefix="/api/canvas",
        )
        return app

    async def seed_canvas(self, *, org: str = ORG) -> CanvasRecord:
        return await self.store.create_canvas(name="Seed", width=1024, height=1024, org_id=org)

    async def seed_layer(self, canvas: CanvasRecord) -> LayerRecord:
        return await self.store.add_layer(canvas.id, org_id=canvas.org_id, name="L1")


@pytest.fixture
def harness(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, _Harness]]:
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    h = _Harness()
    with TestClient(
        h.app(),
        raise_server_exceptions=True,
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
    ) as c:
        yield c, h


async def test_generation_route_is_retired(
    harness: tuple[TestClient, _Harness],
) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    layer = await h.seed_layer(canvas)

    response = client.post(f"/api/canvas/{canvas.id}/layers/{layer.id}/generate", json={})

    assert response.status_code == 404, response.text


async def test_get_canvas_returns_layers(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    await h.seed_layer(canvas)
    r = client.get(f"/api/canvas/{canvas.id}")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == canvas.id
    assert len(r.json()["layers"]) == 1


async def test_update_canvas_mainline(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    r = client.patch(f"/api/canvas/{canvas.id}", json={"name": "Renamed"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Renamed"


async def test_delete_canvas_archives_without_the_job_queue(
    harness: tuple[TestClient, _Harness],
) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    r = client.delete(f"/api/canvas/{canvas.id}")
    assert r.status_code == 200, r.text
    assert r.json()["archived"] is True


async def test_update_layer_mainline(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    layer = await h.seed_layer(canvas)
    r = client.patch(f"/api/canvas/{canvas.id}/layers/{layer.id}", json={"name": "Renamed layer"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Renamed layer"


async def test_delete_layer_mainline(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    layer = await h.seed_layer(canvas)
    r = client.delete(f"/api/canvas/{canvas.id}/layers/{layer.id}")
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] is True


async def test_reorder_layers_mainline(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    layer = await h.seed_layer(canvas)
    r = client.post(
        f"/api/canvas/{canvas.id}/layers/reorder", json=[{"id": layer.id, "z_index": 3}]
    )
    assert r.status_code == 200, r.text
    assert r.json()[0]["z_index"] == 3


async def test_job_routes_are_retired(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    layer = await h.seed_layer(canvas)
    assert client.get(f"/api/canvas/{canvas.id}/layers/{layer.id}/jobs").status_code == 404
    assert client.get("/api/canvas/jobs/job-1").status_code == 404
    assert client.delete("/api/canvas/jobs/job-1").status_code == 404
    assert client.post("/api/canvas/jobs/job-1/accept/0").status_code == 404


async def test_composite_canvas_mainline(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    r = client.post(f"/api/canvas/{canvas.id}/composite")
    assert r.status_code == 200, r.text
    assert h.compositor.calls == 1
    assert r.json()["canvas_id"] == canvas.id


async def test_latest_composite_mainline(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    layers = await h.store.list_layers(canvas.id, org_id=canvas.org_id)
    comp = await h.compositor.composite(canvas, layers)
    await h.store.save_composite(comp, org_id=canvas.org_id)
    r = client.get(f"/api/canvas/{canvas.id}/composite/latest")
    assert r.status_code == 200, r.text
    assert r.json()["canvas_id"] == canvas.id


async def test_latest_composite_without_any_is_404(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    r = client.get(f"/api/canvas/{canvas.id}/composite/latest")
    assert r.status_code == 404, r.text


async def test_export_composites_on_demand_when_nothing_stored(
    harness: tuple[TestClient, _Harness],
) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    r = client.get(f"/api/canvas/{canvas.id}/export")
    assert r.status_code == 200, r.text
    assert h.compositor.calls == 1, "export must composite on demand when nothing is stored"
    assert r.headers["content-type"].startswith("image/png")
    assert "attachment" in r.headers["content-disposition"]


async def test_export_of_archived_canvas_is_404(harness: tuple[TestClient, _Harness]) -> None:
    client, h = harness
    canvas = await h.seed_canvas()
    canvas.archived_at = datetime.now(UTC)
    await h.store.update_canvas(canvas, org_id=canvas.org_id)
    r = client.get(f"/api/canvas/{canvas.id}/export")
    assert r.status_code == 404, r.text


async def _seed_foreign_org_canvas_visible_to_default(
    h: _Harness,
) -> CanvasRecord:
    """Return a canvas whose stored org differs from the default principal.

    A conforming store never surfaces a foreign-org row under the caller's
    scope; the route still re-checks ``canvas.org_id`` after the fetch. This
    helper forces that second predicate by making ``get_canvas`` hand back
    the foreign row when queried under the default org.
    """
    foreign = await h.seed_canvas(org="other-org")
    real_get = h.store.get_canvas

    async def leak_foreign(canvas_id: str, *, org_id: str = "") -> CanvasRecord | None:
        if canvas_id == foreign.id and org_id == ORG:
            return foreign
        return await real_get(canvas_id, org_id=org_id)

    h.store.get_canvas = leak_foreign  # type: ignore[method-assign]
    return foreign


async def test_delete_rejects_foreign_org_canvas_even_if_store_leaks(
    harness: tuple[TestClient, _Harness],
) -> None:
    client, h = harness
    foreign = await _seed_foreign_org_canvas_visible_to_default(h)
    r = client.delete(f"/api/canvas/{foreign.id}")
    assert r.status_code == 404, r.text
    assert h.store._canvases[foreign.id].archived_at is None


async def test_latest_composite_rejects_foreign_org_canvas_even_if_store_leaks(
    harness: tuple[TestClient, _Harness],
) -> None:
    client, h = harness
    foreign = await _seed_foreign_org_canvas_visible_to_default(h)
    r = client.get(f"/api/canvas/{foreign.id}/composite/latest")
    assert r.status_code == 404, r.text


async def test_export_rejects_foreign_org_canvas_even_if_store_leaks(
    harness: tuple[TestClient, _Harness],
) -> None:
    client, h = harness
    foreign = await _seed_foreign_org_canvas_visible_to_default(h)
    r = client.get(f"/api/canvas/{foreign.id}/export")
    assert r.status_code == 404, r.text
    assert h.compositor.calls == 0
