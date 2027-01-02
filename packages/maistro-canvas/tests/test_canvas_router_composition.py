"""The transitional canvas router is built through the composition seam."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro_canvas.canvas.composition import build_canvas_router, build_canvas_runtime
from maistro_canvas.types import ModelInfo

TEST_TOKEN = "test-canvas-token"


class _Store:
    async def list_canvases(self, org_id: str, include_archived: bool = False) -> list[object]:
        return []


class _Compositor:
    pass


class _ImageClient:
    async def list_image_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                id="draft-1",
                display_name="Draft",
                provider="local",
            )
        ]


def _client(image_client: object | None) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(
        build_canvas_router(
            store=_Store(),  # type: ignore[arg-type]
            compositor=_Compositor(),  # type: ignore[arg-type]
            image_client=image_client,  # type: ignore[arg-type]
        ),
        prefix="/api/canvas",
    )
    with TestClient(
        app,
        raise_server_exceptions=True,
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
    ) as client:
        yield client


@pytest.fixture
def bare_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    yield from _client(None)


@pytest.fixture
def model_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CANVAS_API_TOKEN", TEST_TOKEN)
    yield from _client(_ImageClient())


def test_build_canvas_runtime_keeps_the_optional_image_client() -> None:
    store = _Store()
    runtime = build_canvas_runtime(store=store)  # type: ignore[arg-type]
    assert runtime.store is store
    assert runtime.image_client is None


def test_models_are_empty_when_no_image_client_is_wired(bare_client: TestClient) -> None:
    response = bare_client.get("/api/canvas/models")
    assert response.status_code == 200
    assert response.json() == []


def test_models_come_from_the_wired_image_client(model_client: TestClient) -> None:
    response = model_client.get("/api/canvas/models")
    assert response.status_code == 200
    assert response.json() == [
        {
            "id": "draft-1",
            "display_name": "Draft",
            "provider": "local",
            "supports_generate": True,
            "supports_refine": False,
            "tier_class": "draft",
            "cost_per_image_usd": 0.0,
            "is_free": True,
        }
    ]
