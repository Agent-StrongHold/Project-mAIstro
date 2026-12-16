from __future__ import annotations

import json
import time

from maistro_bootstrap.builders import model_selector


def test_best_model_reads_persisted_operator_choice(tmp_path, monkeypatch) -> None:
    cache_path = tmp_path / "model_cache.json"
    cache_path.write_text(json.dumps({"timestamp": time.time(), "capable_model": "cached-capable"}))
    monkeypatch.setattr(model_selector, "CACHE_PATH", cache_path)

    assert model_selector.best_model("capable") == "cached-capable"


def test_best_model_never_refreshes_operator_probe_implicitly(tmp_path, monkeypatch) -> None:
    cache_path = tmp_path / "model_cache.json"
    cache_path.write_text(json.dumps({"timestamp": 0, "capable_model": "stale-capable"}))
    monkeypatch.setattr(model_selector, "CACHE_PATH", cache_path)
    monkeypatch.setenv("LITELLM_URL", "http://gateway")
    monkeypatch.setenv("LITELLM_MASTER_KEY", "operator-key")
    monkeypatch.setenv("DEFAULT_MODEL", "configured-default")

    assert model_selector.best_model("capable") == "configured-default"


def test_discover_models_keeps_gateway_listing(monkeypatch) -> None:
    import httpx

    monkeypatch.setenv("LITELLM_URL", "https://gateway.example")
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": [{"id": "chat"}, {"id": "embed-model"}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert model_selector.discover_models(client) == ["chat"]
    assert str(requests[0].url) == "https://gateway.example/v1/models"
