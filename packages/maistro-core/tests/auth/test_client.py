"""Tests for maistro.auth.client — ServiceKeyClient outbound headers."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from maistro.auth._types import Scope, ServiceIdentity
from maistro.auth.client import ServiceKeyClient


def _make_client() -> ServiceKeyClient:
    identity = ServiceIdentity(
        name="conductor-router",
        scopes=frozenset({Scope.CHAT_COMPLETIONS, Scope.EVENTS_EMIT}),
    )
    return ServiceKeyClient(identity=identity, key="sk-svc-conductor-test-key")


class TestServiceKeyClient:
    @pytest.mark.asyncio
    async def test_get_injects_headers(self) -> None:
        client = _make_client()
        mock_response = httpx.Response(200, request=httpx.Request("GET", "http://test"))
        with patch(
            "httpx.AsyncClient.request", new_callable=AsyncMock, return_value=mock_response
        ) as mock_req:
            await client.get("http://example.com/api/test")
            call_kwargs = mock_req.call_args
            headers = call_kwargs.kwargs.get("headers", call_kwargs[1].get("headers", {}))
            assert headers["X-Service-Key"] == "sk-svc-conductor-test-key"
            assert headers["X-Service-Name"] == "conductor-router"

    @pytest.mark.asyncio
    async def test_post_injects_headers(self) -> None:
        client = _make_client()
        mock_response = httpx.Response(200, request=httpx.Request("POST", "http://test"))
        with patch(
            "httpx.AsyncClient.request", new_callable=AsyncMock, return_value=mock_response
        ) as mock_req:
            await client.post("http://example.com/api/test", json={"key": "val"})
            call_kwargs = mock_req.call_args
            headers = call_kwargs.kwargs.get("headers", call_kwargs[1].get("headers", {}))
            assert headers["X-Service-Key"] == "sk-svc-conductor-test-key"

    @pytest.mark.asyncio
    async def test_custom_headers_preserved(self) -> None:
        client = _make_client()
        mock_response = httpx.Response(200, request=httpx.Request("GET", "http://test"))
        with patch(
            "httpx.AsyncClient.request", new_callable=AsyncMock, return_value=mock_response
        ) as mock_req:
            await client.get("http://example.com/api", headers={"X-Custom": "yes"})
            call_kwargs = mock_req.call_args
            headers = call_kwargs.kwargs.get("headers", call_kwargs[1].get("headers", {}))
            assert headers["X-Custom"] == "yes"
            assert headers["X-Service-Key"] == "sk-svc-conductor-test-key"

    @pytest.mark.asyncio
    async def test_scope_header_included(self) -> None:
        client = _make_client()
        mock_response = httpx.Response(200, request=httpx.Request("GET", "http://test"))
        with patch(
            "httpx.AsyncClient.request", new_callable=AsyncMock, return_value=mock_response
        ) as mock_req:
            await client.get("http://example.com/api")
            call_kwargs = mock_req.call_args
            headers = call_kwargs.kwargs.get("headers", call_kwargs[1].get("headers", {}))
            scopes_header = headers.get("X-Service-Scopes", "")
            assert "llm:chat_completions" in scopes_header
            assert "events:emit" in scopes_header

    def test_identity_accessible(self) -> None:
        client = _make_client()
        assert client.identity.name == "conductor-router"

    @pytest.mark.asyncio
    async def test_request_uses_default_timeout_and_override(self) -> None:
        client = _make_client()
        mock_response = httpx.Response(200, request=httpx.Request("GET", "http://test"))
        seen_timeouts: list[float] = []

        class _FakeClient:
            async def __aenter__(self) -> _FakeClient:
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def request(self, *args: object, **kwargs: object) -> httpx.Response:
                return mock_response

        def _fake_shared_client(*, timeout: float) -> _FakeClient:
            seen_timeouts.append(timeout)
            return _FakeClient()

        with patch("maistro.auth.client.shared_client", side_effect=_fake_shared_client):
            await client.request("GET", "http://example.com/default")
            await client.request("GET", "http://example.com/custom", timeout=4.5)

        assert seen_timeouts == [15.0, 4.5]

    @pytest.mark.asyncio
    async def test_request_optional_args_are_keyword_only(self) -> None:
        client = _make_client()
        with pytest.raises(TypeError):
            await client.request("GET", "http://example.com", None)  # type: ignore[misc]
