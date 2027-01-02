"""Bounded real-user telemetry on maistro-server (H-61)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro_server.api import rum
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


def _batch(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema": "maistro.rum.v1",
        "build_id": "build-1",
        "session_id": "session-1",
        "events": [
            {
                "type": "web_vital",
                "name": "LCP",
                "value_ms": 120.0,
                "route": "/",
                "ts": 1.0,
            }
        ],
    }
    payload.update(overrides)
    return payload


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    rum._STORE = rum.RumStore(max_events=50)
    app = FastAPI()
    app.include_router(rum.router, prefix="/v1")

    def login(*roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id="admin", roles=frozenset(roles or ("admin", "user"))
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        login("admin", "user")
        yield http
    rum._STORE = rum.RumStore()
    monkeypatch.delenv("RUM_INGEST_ENABLED", raising=False)
    monkeypatch.delenv("RUM_MAX_EVENTS", raising=False)


async def test_disabled_ingest_acks_a_valid_batch_and_stores_nothing(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RUM_INGEST_ENABLED", raising=False)
    accepted = await api.post("/v1/rum/events", json=_batch())
    assert accepted.status_code == 202
    assert accepted.json() == {"accepted": 0, "enabled": False}
    listed = await api.get("/v1/rum/events")
    assert listed.json()["total"] == 0


async def test_invalid_batch_is_refused_while_ingest_is_off(api: httpx.AsyncClient) -> None:
    refused = await api.post("/v1/rum/events", json=_batch(schema="other"))
    assert refused.status_code == 422
    unknown_id = await api.post("/v1/rum/events", json=_batch(build_id="bad id"))
    assert unknown_id.status_code == 422


async def test_enabled_ingest_stores_and_summarizes(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUM_INGEST_ENABLED", "true")
    payload = _batch(
        events=[
            {
                "type": "web_vital",
                "name": "load",
                "value_ms": 40.0,
                "route": "/docs",
                "ts": 2.0,
            },
            {
                "type": "api_request",
                "method": "GET",
                "route": "/v1/tasks",
                "status_class": 2,
                "outcome": "ok",
                "duration_ms": 15.0,
                "request_id": "req-1",
                "ts": 3.0,
            },
            {
                "type": "api_request",
                "method": "GET",
                "route": "/health",
                "status_class": 2,
                "outcome": "ok",
                "duration_ms": 4.0,
                "ts": 4.0,
            },
        ]
    )
    accepted = await api.post("/v1/rum/events", json=payload)
    assert accepted.status_code == 200
    assert accepted.json() == {"accepted": 3, "enabled": True}
    listed = await api.get("/v1/rum/events?limit=2")
    body = listed.json()
    assert body["total"] == 3
    assert body["truncated"] is True
    assert len(body["events"]) == 2
    summary = await api.get("/v1/rum/events/summary")
    assert summary.json()["total"] == 3
    assert {row["type"] for row in summary.json()["groups"]} == {"web_vital", "api_request"}


async def test_oversized_batch_and_foreign_route_are_refused(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUM_INGEST_ENABLED", "true")
    huge = await api.post(
        "/v1/rum/events",
        content=b"{" + (b"a" * (rum.MAX_BATCH_BYTES + 10)),
        headers={"content-type": "application/json"},
    )
    assert huge.status_code == 413
    foreign = await api.post(
        "/v1/rum/events",
        json=_batch(
            events=[
                {
                    "type": "api_request",
                    "method": "GET",
                    "route": "/v1/secret-resource",
                    "status_class": 2,
                    "outcome": "ok",
                    "duration_ms": 1.0,
                    "ts": 1.0,
                }
            ]
        ),
    )
    assert foreign.status_code == 422
    bad_method = await api.post(
        "/v1/rum/events",
        json=_batch(
            events=[
                {
                    "type": "api_request",
                    "method": "get",
                    "route": "/v1/tasks",
                    "status_class": 2,
                    "outcome": "ok",
                    "duration_ms": 1.0,
                    "ts": 1.0,
                }
            ]
        ),
    )
    assert bad_method.status_code == 422
    bad_id = await api.post(
        "/v1/rum/events",
        json=_batch(
            events=[
                {
                    "type": "api_request",
                    "method": "GET",
                    "route": "unknown",
                    "status_class": 0,
                    "outcome": "timeout",
                    "duration_ms": 1.0,
                    "request_id": "...",
                    "ts": 1.0,
                }
            ]
        ),
    )
    assert bad_id.status_code == 422


async def test_non_admin_cannot_read_and_missing_auth_cannot_ingest(
    api: httpx.AsyncClient,
) -> None:
    api.login("user")  # type: ignore[attr-defined]
    denied = await api.get("/v1/rum/events")
    assert denied.status_code == 403
    denied_summary = await api.get("/v1/rum/events/summary")
    assert denied_summary.status_code == 403
    app = FastAPI()
    app.include_router(rum.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: None
    async with _client(app) as anonymous:
        missing = await anonymous.post("/v1/rum/events", json=_batch())
        missing_read = await anonymous.get("/v1/rum/events")
    assert missing.status_code == 401
    assert missing_read.status_code == 401


async def test_ring_evicts_oldest_and_invalid_json_is_refused(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUM_INGEST_ENABLED", "true")
    rum._STORE = rum.RumStore(max_events=50)
    for index in range(51):
        accepted = await api.post(
            "/v1/rum/events",
            json=_batch(
                events=[
                    {
                        "type": "web_vital",
                        "name": "LCP",
                        "value_ms": float(index),
                        "route": "unknown",
                        "ts": float(index),
                    }
                ]
            ),
        )
        assert accepted.status_code == 200
    listed = await api.get("/v1/rum/events")
    assert listed.json()["total"] == 50
    assert listed.json()["events"][0]["value_ms"] == 1.0
    broken = await api.post(
        "/v1/rum/events",
        content=b"{",
        headers={"content-type": "application/json"},
    )
    assert broken.status_code == 422
    canvas = await api.post(
        "/v1/rum/events",
        json=_batch(
            events=[
                {
                    "type": "api_request",
                    "method": "GET",
                    "route": "/v2/canvas/*",
                    "status_class": 2,
                    "outcome": "ok",
                    "duration_ms": 2.0,
                    "ts": 9.0,
                }
            ]
        ),
    )
    assert canvas.status_code == 200
    assert rum.configured_max_events() == rum.DEFAULT_MAX_EVENTS
    monkeypatch.setenv("RUM_MAX_EVENTS", "not-a-number")
    assert rum.configured_max_events() == rum.DEFAULT_MAX_EVENTS
    monkeypatch.setenv("RUM_MAX_EVENTS", "12")
    assert rum.configured_max_events() == rum.MIN_MAX_EVENTS
    monkeypatch.setenv("RUM_MAX_EVENTS", "20000")
    assert rum.configured_max_events() == rum.MAX_MAX_EVENTS
    assert rum.is_allowed_route("/metrics", event_type="api_request")
    assert rum.is_allowed_route("/docs/*", event_type="web_vital")
    assert rum.is_allowed_route("/nope", event_type="other") is False
    spoofed = await api.post(
        "/v1/rum/events",
        content=json.dumps(_batch()).encode(),
        headers={"content-type": "application/json", "content-length": "nope"},
    )
    assert spoofed.status_code == 200
    streamed = await api.post(
        "/v1/rum/events",
        content=b"{" + (b"a" * (rum.MAX_BATCH_BYTES + 10)),
        headers={"content-type": "application/json", "content-length": "12"},
    )
    assert streamed.status_code == 413


def test_production_openapi_declares_the_rum_batch_body() -> None:
    from maistro_server.main import app

    post = app.openapi()["paths"]["/v1/rum/events"]["post"]
    schema = post["requestBody"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/RumBatchIn"}
    assert "RumBatchIn" in app.openapi()["components"]["schemas"]


def test_production_stack_refuses_an_oversized_batch_before_json_parse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from fastapi.testclient import TestClient

    from maistro_server.main import app

    parsed: list[int] = []
    original = json.loads

    def tracking_loads(payload: object, *args: object, **kwargs: object) -> object:
        if isinstance(payload, (bytes, str)):
            parsed.append(len(payload))
        return original(payload, *args, **kwargs)

    monkeypatch.setattr(json, "loads", tracking_loads)
    monkeypatch.setattr("maistro.api_versioning.json.loads", tracking_loads)
    body = b'{"schema":"maistro.rum.v1","pad":"' + (b"a" * 70000) + b'"}'
    response = TestClient(app).post(
        "/v1/rum/events",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert all(size <= rum.MAX_BATCH_BYTES for size in parsed)
