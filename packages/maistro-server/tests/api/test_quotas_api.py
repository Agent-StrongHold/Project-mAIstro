"""Provider, model, and outcome quota reads on maistro-server (H-40)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from maistro.capabilities.providers.llm_gateway import GatewayEndpoint
from maistro.http import override_transport
from maistro.identity import Principal
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.outcomes import InMemoryOutcomeStore
from maistro.memory.types import Outcome
from maistro.quota.tracker import InMemoryQuotaTracker
from maistro_server.api import quotas
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")

BASE = "http://models.example"


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _catalog() -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "frontier"}, {"id": "local-small"}]})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    tracker = InMemoryQuotaTracker()
    outcomes = InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    app = FastAPI()
    app.include_router(quotas.router, prefix="/v1")
    app.include_router(quotas.settings_router, prefix="/v1")
    quotas.configure_quota_door(
        tracker,
        outcomes,
        GatewayEndpoint(base_url=BASE, api_key="gateway-key"),
    )

    async with _client(app) as http:
        http.tracker = tracker  # type: ignore[attr-defined]
        http.outcomes = outcomes  # type: ignore[attr-defined]
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id="alice", roles=frozenset({"user"})
        )
        yield http
    quotas.configure_quota_door(None, None, None)


async def test_empty_provider_usage_is_no_data(api: httpx.AsyncClient) -> None:
    response = await api.get("/v1/quotas/providers")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "no_data"
    assert body["providers"] == []
    settings = await api.get("/v1/settings/quotas")
    assert settings.json()["state"] == "no_data"


async def test_recorded_usage_is_measured_and_limits_stay_unmeasured(
    api: httpx.AsyncClient,
) -> None:
    await api.tracker.record_usage("openai", "monthly", 10, 5)  # type: ignore[attr-defined]
    response = await api.get("/v1/quotas/providers")
    body = response.json()
    assert body["state"] == "ok"
    row = body["providers"][0]
    assert row["provider"] == "openai"
    assert row["used_tokens"] == 15
    assert row["request_count"] == 1
    assert row["free_tokens"] is None
    assert row["remaining_tokens"] is None
    assert row["limit"] is None
    assert row["usage_pct"] is None


async def test_expired_cycle_usage_is_not_current(api: httpx.AsyncClient) -> None:
    tracker = api.tracker  # type: ignore[attr-defined]
    tracker._usage[("openai", "1999-01")] = {
        "input_tokens": 10,
        "output_tokens": 5,
        "total_tokens": 15,
        "request_count": 1,
    }
    expired = await api.get("/v1/quotas/providers")
    assert expired.json()["state"] == "no_data"
    assert expired.json()["providers"] == []
    await tracker.record_usage("openai", "monthly", 4, 1)
    await tracker.record_usage("openai", "daily", 2, 1)
    current = await api.get("/v1/quotas/providers")
    body = current.json()
    assert body["state"] == "ok"
    assert "1999-01" not in {row["cycle_key"] for row in body["providers"]}
    assert {row["used_tokens"] for row in body["providers"]} == {5, 3}


async def test_unreported_usage_does_not_invent_a_percentage(api: httpx.AsyncClient) -> None:
    await api.tracker.record_unreported("openai", "monthly")  # type: ignore[attr-defined]
    row = (await api.get("/v1/quotas/providers")).json()["providers"][0]
    assert row["usage_complete"] is False
    assert row["usage_pct"] is None
    assert row["used_tokens"] == 0


async def test_models_come_from_the_configured_gateway(api: httpx.AsyncClient) -> None:
    with override_transport(_catalog()):
        response = await api.get("/v1/quotas/models")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "ok"
    assert [row["model"] for row in body["models"]] == ["frontier", "local-small"]
    assert body["models"][0]["quality"] is None
    assert body["models"][0]["tier"] is None
    assert body["models"][0]["speed"] is None


async def test_unconfigured_gateway_is_unavailable(api: httpx.AsyncClient) -> None:
    quotas.configure_quota_door(
        api.tracker,  # type: ignore[attr-defined]
        api.outcomes,  # type: ignore[attr-defined]
        None,
    )
    body = (await api.get("/v1/quotas/models")).json()
    assert body["state"] == "unavailable"
    assert body["models"] == []

    quotas.configure_quota_door(
        api.tracker,  # type: ignore[attr-defined]
        api.outcomes,  # type: ignore[attr-defined]
        GatewayEndpoint(base_url=""),
    )
    empty = (await api.get("/v1/quotas/models")).json()
    assert empty["state"] == "unavailable"
    assert empty["models"] == []


async def test_gateway_failure_is_an_error_not_an_empty_success(
    api: httpx.AsyncClient,
) -> None:
    def denied(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(401, json={"error": "denied"})

    with override_transport(httpx.MockTransport(denied)):
        body = (await api.get("/v1/quotas/models")).json()
    assert body["state"] == "error"
    assert body["models"] == []


async def test_empty_gateway_catalog_is_no_data(api: httpx.AsyncClient) -> None:
    def empty(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, json={"data": []})

    with override_transport(httpx.MockTransport(empty)):
        body = (await api.get("/v1/quotas/models")).json()
    assert body["state"] == "no_data"
    assert body["models"] == []


async def test_tracker_failure_is_error(api: httpx.AsyncClient) -> None:
    class Broken:
        async def get_all_usage(self) -> list[dict[str, object]]:
            raise RuntimeError("tracker down")

    quotas.configure_quota_door(
        Broken(),
        api.outcomes,  # type: ignore[attr-defined]
        GatewayEndpoint(base_url=BASE),
    )
    body = (await api.get("/v1/quotas/providers")).json()
    assert body["state"] == "error"
    assert body["providers"] == []


async def test_empty_outcomes_are_no_data(api: httpx.AsyncClient) -> None:
    body = (await api.get("/v1/quotas/outcomes")).json()
    assert body["state"] == "no_data"
    assert body["total"] == 0
    assert body["by_model"] == {}


async def test_recorded_outcome_changes_the_panel(api: httpx.AsyncClient) -> None:
    await api.outcomes.record(  # type: ignore[attr-defined]
        Outcome(task_type="chat", model_used="frontier", success=True)
    )
    body = (await api.get("/v1/quotas/outcomes")).json()
    assert body["state"] == "ok"
    assert body["total"] == 1
    assert body["succeeded"] == 1
    assert body["failed"] == 0
    assert body["rate"] == 1.0


async def test_outcome_store_failure_is_error(api: httpx.AsyncClient) -> None:
    class Broken:
        async def get_task_completion_rate(self, days: int = 7) -> dict[str, object]:
            del days
            raise RuntimeError("store down")

    quotas.configure_quota_door(
        api.tracker,  # type: ignore[attr-defined]
        Broken(),
        GatewayEndpoint(base_url=BASE),
    )
    body = (await api.get("/v1/quotas/outcomes")).json()
    assert body["state"] == "error"
    assert "outcome store" in body["reason"]


async def test_absent_principal_and_unconfigured_door(api: httpx.AsyncClient) -> None:
    app = FastAPI()
    app.include_router(quotas.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: None
    async with _client(app) as http:
        denied = await http.get("/v1/quotas/providers")
    assert denied.status_code == 401
    quotas.configure_quota_door(None, None, None)
    down = await api.get("/v1/quotas/providers")
    assert down.status_code == 503
    outcomes = await api.get("/v1/quotas/outcomes")
    assert outcomes.status_code == 503


async def test_production_server_mounts_the_quota_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    async with _client(app) as http, lifespan(app):
        providers = await http.get("/v1/quotas/providers")
        outcomes = await http.get("/v1/quotas/outcomes")
        settings = await http.get("/v1/settings/quotas")
    assert providers.status_code == 200
    assert outcomes.status_code == 200
    assert settings.status_code == 200
    assert providers.json()["state"] in {"ok", "no_data"}
    assert outcomes.json()["state"] in {"ok", "no_data"}
