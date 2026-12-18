"""Behavioral tests for pure-ASGI NonSSEGZipMiddleware."""

from __future__ import annotations

import asyncio
import gzip
import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.middleware.base import BaseHTTPMiddleware

from maistro_server.api.middleware import NonSSEGZipMiddleware
from maistro_server.main import app as server_app


async def _asgi_get(
    app: Any,
    path: str,
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
    method: str = "GET",
) -> tuple[int, dict[bytes, bytes], bytes]:
    """Execute one raw ASGI HTTP request without httpx auto-decompression."""
    sent: list[dict[str, Any]] = []

    async def _receive() -> dict[str, Any]:
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("latin-1"),
            "query_string": b"",
            "headers": headers or [],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        },
        _receive,
        _send,
    )

    start = next(m for m in sent if m["type"] == "http.response.start")
    resp_headers = {k.lower(): v for k, v in start["headers"]}
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), resp_headers, body


def _large_json() -> JSONResponse:
    return JSONResponse({"items": ["hello-world-repeated-payload"] * 100})


def _vendor_json() -> Response:
    payload = json.dumps({"items": ["vendor-payload"] * 100}).encode("utf-8")
    return Response(content=payload, media_type="application/vnd.maistro.v1+json")


def _small_json() -> JSONResponse:
    return JSONResponse({"ok": True})


def _large_css() -> Response:
    return Response(content=("body { color: black; }\n" * 100), media_type="text/css")


def _large_js() -> Response:
    return Response(
        content=("console.log('maistro');\n" * 100),
        media_type="application/javascript",
    )


def _binary() -> Response:
    return Response(content=(b"\x89PNG" * 1000), media_type="image/png")


def _already_encoded() -> Response:
    return Response(
        content=b"already-compressed-payload" * 100,
        media_type="application/json",
        headers={"Content-Encoding": "br"},
    )


def _with_vary() -> PlainTextResponse:
    return PlainTextResponse("repeated text " * 200, headers={"Vary": "Origin"})


async def _stream_json() -> StreamingResponse:
    async def gen() -> Any:
        yield b'{"a": "' + b"x" * 1200 + b'", '
        yield b'"b": "' + b"y" * 1200 + b'"}'

    return StreamingResponse(gen(), media_type="application/json")


def _make_app() -> FastAPI:
    app = FastAPI()
    app.add_api_route("/large-json", _large_json, methods=["GET"])
    app.add_api_route("/vendor-json", _vendor_json, methods=["GET"])
    app.add_api_route("/small-json", _small_json, methods=["GET"])
    app.add_api_route("/large-css", _large_css, methods=["GET"])
    app.add_api_route("/large-js", _large_js, methods=["GET"])
    app.add_api_route("/binary", _binary, methods=["GET"])
    app.add_api_route("/already-encoded", _already_encoded, methods=["GET"])
    app.add_api_route("/with-vary", _with_vary, methods=["GET"])
    app.add_api_route("/stream-json", _stream_json, methods=["GET"])
    app.add_middleware(NonSSEGZipMiddleware)
    return app


class TestNonSSEGZipMiddleware:
    def test_is_pure_asgi_and_wired_into_server_app(self) -> None:
        assert not issubclass(NonSSEGZipMiddleware, BaseHTTPMiddleware)
        middleware_classes = [m.cls for m in server_app.user_middleware]
        assert NonSSEGZipMiddleware in middleware_classes

    @pytest.mark.parametrize("path", ["/large-json", "/vendor-json", "/large-css", "/large-js"])
    async def test_compresses_compressible_responses_at_or_above_threshold(self, path: str) -> None:
        app = _make_app()
        status_plain, headers_plain, raw_plain = await _asgi_get(app, path)
        status_gz, headers_gz, raw_gz = await _asgi_get(
            app, path, headers=[(b"accept-encoding", b"gzip, deflate")]
        )

        assert status_plain == 200
        assert status_gz == 200
        assert b"content-encoding" not in headers_plain
        assert headers_gz[b"content-encoding"] == b"gzip"
        assert b"Accept-Encoding" in headers_gz[b"vary"]
        assert int(headers_gz[b"content-length"]) == len(raw_gz)
        assert len(raw_gz) < len(raw_plain)
        assert gzip.decompress(raw_gz) == raw_plain

    async def test_skips_small_responses_under_1024_bytes(self) -> None:
        app = _make_app()
        status, headers, body = await _asgi_get(
            app, "/small-json", headers=[(b"accept-encoding", b"gzip")]
        )
        assert status == 200
        assert b"content-encoding" not in headers
        assert json.loads(body) == {"ok": True}

    async def test_strictly_skips_sse_and_delivers_chunks_without_buffering(self) -> None:
        first_chunk_seen = asyncio.Event()
        app = FastAPI()

        @app.get("/live-sse")
        async def live_sse() -> StreamingResponse:
            async def gen() -> Any:
                yield ("data: " + "a" * 1500 + "\n\n").encode("utf-8")
                await asyncio.wait_for(first_chunk_seen.wait(), timeout=2.0)
                yield ("data: " + "b" * 1500 + "\n\n").encode("utf-8")

            return StreamingResponse(gen(), media_type="text/event-stream")

        app.add_middleware(NonSSEGZipMiddleware)
        sent: list[dict[str, Any]] = []

        async def _receive() -> dict[str, Any]:
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        async def _send(message: dict[str, Any]) -> None:
            sent.append(message)
            if message["type"] == "http.response.body" and b"aaaa" in message.get("body", b""):
                first_chunk_seen.set()

        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/live-sse",
                "raw_path": b"/live-sse",
                "query_string": b"",
                "headers": [(b"accept-encoding", b"gzip")],
                "client": ("127.0.0.1", 12345),
                "server": ("testserver", 80),
            },
            _receive,
            _send,
        )

        start = next(m for m in sent if m["type"] == "http.response.start")
        headers = {k.lower(): v for k, v in start["headers"]}
        assert b"content-encoding" not in headers
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        assert len(body) > 3000
        assert b"a" * 1500 in body and b"b" * 1500 in body

    async def test_skips_already_encoded_binary_and_q0_requests(self) -> None:
        app = _make_app()

        _, bin_headers, _ = await _asgi_get(app, "/binary", headers=[(b"accept-encoding", b"gzip")])
        assert b"content-encoding" not in bin_headers

        _, enc_headers, _ = await _asgi_get(
            app, "/already-encoded", headers=[(b"accept-encoding", b"gzip")]
        )
        assert enc_headers[b"content-encoding"] == b"br"

        _, q0_headers, _ = await _asgi_get(
            app, "/large-json", headers=[(b"accept-encoding", b"gzip;q=0")]
        )
        assert b"content-encoding" not in q0_headers

    async def test_preserves_existing_vary_header_and_streams_multi_chunk_json(self) -> None:
        app = _make_app()

        _, vary_headers, _ = await _asgi_get(
            app, "/with-vary", headers=[(b"accept-encoding", b"gzip")]
        )
        assert vary_headers[b"content-encoding"] == b"gzip"
        vary_parts = [p.strip() for p in vary_headers[b"vary"].decode("latin-1").split(",")]
        assert "Origin" in vary_parts
        assert "Accept-Encoding" in vary_parts

        _, stream_headers, stream_gz = await _asgi_get(
            app, "/stream-json", headers=[(b"accept-encoding", b"gzip")]
        )
        assert stream_headers[b"content-encoding"] == b"gzip"
        assert b"content-length" not in stream_headers
        decoded = json.loads(gzip.decompress(stream_gz))
        assert decoded == {"a": "x" * 1200, "b": "y" * 1200}
