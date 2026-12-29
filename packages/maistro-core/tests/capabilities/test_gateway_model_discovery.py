"""Live model discovery through the approved gateway Provider."""

from __future__ import annotations

import json
import ssl

import httpx
import pytest

from maistro.capabilities.providers.llm_gateway import GatewayEndpoint, discover_gateway_models
from maistro.http import override_transport

pytestmark = pytest.mark.contract("behavioral")
ENDPOINT = GatewayEndpoint(base_url="http://gateway.example", api_key="provider-test-key")
PASTED = "provider-test-key"


def _handler(status: int, body: object) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == "http://gateway.example/v1/models"
        assert request.headers["Authorization"] == f"Bearer {PASTED}"
        payload = body if isinstance(body, (bytes, str)) else json.dumps(body)
        return httpx.Response(status, content=payload)

    return httpx.MockTransport(handle)


async def test_discovery_returns_sorted_unique_model_ids() -> None:
    catalog = {"data": [{"id": "zeta"}, {"id": "alpha"}, {"id": "alpha"}, {"model": "beta"}]}
    with override_transport(_handler(200, catalog)):
        result = await discover_gateway_models(ENDPOINT)
    assert result.discovered is True
    assert result.models == ("alpha", "beta", "zeta")
    assert result.error is None
    assert PASTED not in result.model_dump_json()


async def test_discovery_classifies_auth_and_never_echoes_the_key() -> None:
    with override_transport(_handler(401, {"error": "nope"})):
        result = await discover_gateway_models(ENDPOINT)
    assert result.discovered is False
    assert result.models == ()
    assert result.error is not None
    assert result.error.kind == "auth"
    dumped = result.model_dump_json()
    assert PASTED not in dumped
    assert "gateway.example" not in dumped
    assert "nope" not in dumped


async def test_discovery_refuses_a_malformed_or_empty_catalog() -> None:
    with override_transport(_handler(200, {"models": []})):
        malformed = await discover_gateway_models(ENDPOINT)
    assert malformed.error is not None and malformed.error.kind == "malformed"
    with override_transport(_handler(200, {"data": []})):
        empty = await discover_gateway_models(ENDPOINT)
    assert empty.error is not None and empty.error.kind == "empty"
    assert empty.models == ()


async def test_discovery_classifies_connectivity_without_raising() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    with override_transport(httpx.MockTransport(boom)):
        result = await discover_gateway_models(ENDPOINT)
    assert result.discovered is False
    assert result.error is not None and result.error.kind == "connectivity"


async def test_discovery_classifies_tls_status_and_protocol_failures() -> None:
    def tls(request: httpx.Request) -> httpx.Response:
        error = httpx.ConnectError("tls", request=request)
        error.__cause__ = ssl.SSLError("certificate verify failed")
        raise error

    with override_transport(httpx.MockTransport(tls)):
        secured = await discover_gateway_models(ENDPOINT)
    assert secured.error is not None and secured.error.kind == "tls"

    for status, kind in ((404, "not_found"), (503, "server"), (418, "http")):
        with override_transport(_handler(status, {"error": "no"})):
            failed = await discover_gateway_models(ENDPOINT)
        assert failed.error is not None and failed.error.kind == kind

    def protocol(request: httpx.Request) -> httpx.Response:
        raise httpx.UnsupportedProtocol("scheme", request=request)

    with override_transport(httpx.MockTransport(protocol)):
        blocked = await discover_gateway_models(ENDPOINT)
    assert blocked.error is not None and blocked.error.kind == "policy"

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.HTTPError("broken")

    with override_transport(httpx.MockTransport(broken)):
        unreachable = await discover_gateway_models(ENDPOINT)
    assert unreachable.error is not None and unreachable.error.kind == "connectivity"

    with override_transport(_handler(200, b"not-json")):
        unreadable = await discover_gateway_models(ENDPOINT)
    assert unreadable.error is not None and unreadable.error.kind == "malformed"
    with override_transport(_handler(200, {"data": ["local-small"]})):
        shaped = await discover_gateway_models(ENDPOINT)
    assert shaped.error is not None and shaped.error.kind == "malformed"

    missing = await discover_gateway_models(GatewayEndpoint(base_url="  "))
    assert missing.error is not None and missing.error.kind == "not_configured"
