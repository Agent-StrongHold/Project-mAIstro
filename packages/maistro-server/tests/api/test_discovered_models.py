"""GET /v1/models lists the deployment gateway catalog."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from maistro.http import override_transport
from maistro_server.main import app

pytestmark = pytest.mark.contract("behavioral")

KEY = "gateway-catalog-key"


def _catalog(status: int = 200) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            if status != 200:
                return httpx.Response(status, json={"error": "denied"})
            return httpx.Response(
                200,
                json={"data": [{"id": "frontier"}, {"id": "local-small"}]},
            )
        return httpx.Response(404)

    return httpx.MockTransport(handle)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("LITELLM_BASE_URL", "http://gateway.test")
    monkeypatch.setenv("LITELLM_API_KEY", KEY)
    from maistro.config.settings import get_settings

    get_settings.cache_clear()
    return TestClient(app)


def test_models_lists_the_gateway_catalog(client: TestClient) -> None:
    with override_transport(_catalog()):
        response = client.get("/v1/models")
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "list"
    model_ids = [item["id"] for item in body["data"]]
    assert model_ids == ["frontier", "local-small"]
    assert "maistro-tier-1" not in model_ids
    assert KEY not in response.text
    for item in body["data"]:
        assert item["object"] == "model"
        assert item["owned_by"] == "gateway"


def test_models_hides_a_failed_catalog_read(client: TestClient) -> None:
    with override_transport(_catalog(status=401)):
        response = client.get("/v1/models")
    assert response.status_code == 503
    assert KEY not in response.text
    assert "gateway.test" not in response.text
    assert "maistro-tier-1" not in response.text


def test_models_is_empty_when_no_gateway_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LITELLM_BASE_URL", "")
    from maistro.config.settings import get_settings

    get_settings.cache_clear()
    response = TestClient(app).get("/v1/models")
    assert response.status_code == 200
    assert response.json() == {"object": "list", "data": []}
