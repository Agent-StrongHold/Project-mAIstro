"""Pure-ASGI HTTP gzip compression middleware that strictly skips SSE streams."""

from __future__ import annotations

import asyncio
import gzip
import zlib
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_OFFLOAD_GZIP_BYTES = 65_536

_EXACT_COMPRESSIBLE_TYPES = frozenset(
    {
        "application/json",
        "application/javascript",
        "application/x-javascript",
        "application/xml",
        "image/svg+xml",
    }
)


def _accepts_gzip(accept_encoding: str | None) -> bool:
    """Return True when the client's Accept-Encoding permits gzip (q > 0)."""
    if not accept_encoding:
        return False
    for raw_item in accept_encoding.split(","):
        item = raw_item.strip().lower()
        if not item:
            continue
        encoding, *params = [part.strip() for part in item.split(";")]
        if encoding != "gzip":
            continue
        return _parse_qvalue(params) > 0.0
    return False


def _parse_qvalue(params: list[str]) -> float:
    for param in params:
        if param.startswith("q="):
            try:
                return float(param[2:].strip())
            except ValueError:
                return 0.0
    return 1.0


def _is_compressible_content_type(content_type: str | None) -> bool:
    """Return True for compressible media types, strictly excluding text/event-stream."""
    if not content_type:
        return False
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "text/event-stream":
        return False
    if media_type in _EXACT_COMPRESSIBLE_TYPES or media_type.endswith("+json"):
        return True
    return media_type.startswith("text/")


def _append_vary_accept_encoding(headers: MutableHeaders) -> None:
    """Ensure ``Vary`` includes ``Accept-Encoding`` without duplicating it."""
    existing = headers.get("vary")
    if not existing:
        headers["Vary"] = "Accept-Encoding"
        return
    tokens = [token.strip() for token in existing.split(",") if token.strip()]
    if any(token.lower() in {"accept-encoding", "*"} for token in tokens):
        return
    tokens.append("Accept-Encoding")
    headers["Vary"] = ", ".join(tokens)


def _clone_start_message(message: Message) -> tuple[Message, MutableHeaders]:
    patched: Message = {**message, "headers": list(message.get("headers", []))}
    return patched, MutableHeaders(scope=patched)


class _GZipResponder:
    """Per-request stateful ASGI send adapter for non-SSE gzip compression."""

    def __init__(self, send: Send, *, minimum_size: int, compresslevel: int) -> None:
        self._send = send
        self._minimum_size = minimum_size
        self._compresslevel = compresslevel
        self._passthrough = False
        self._started = False
        self._compressor: Any = None
        self._initial_message: Message | None = None
        self._buffered: list[bytes] = []
        self._buffered_size = 0

    async def __call__(self, message: Message) -> None:
        if self._passthrough:
            await self._send(message)
            return
        msg_type = message["type"]
        if msg_type == "http.response.start":
            await self._handle_start(message)
            return
        if msg_type != "http.response.body":
            await self._send(message)
            return
        await self._handle_body(message)

    async def _handle_start(self, message: Message) -> None:
        status = int(message["status"])
        raw_headers = list(message.get("headers", []))
        resp_headers = Headers(raw=raw_headers)
        if (
            status < 200
            or status in (204, 304)
            or "content-encoding" in resp_headers
            or not _is_compressible_content_type(resp_headers.get("content-type"))
        ):
            self._passthrough = True
            await self._send(message)
            return

        content_length_raw = resp_headers.get("content-length")
        if (
            content_length_raw is not None
            and content_length_raw.isdigit()
            and int(content_length_raw) < self._minimum_size
        ):
            self._passthrough = True
            patched, headers = _clone_start_message(message)
            _append_vary_accept_encoding(headers)
            await self._send(patched)
            return

        self._initial_message = message

    async def _handle_body(self, message: Message) -> None:
        body = message.get("body", b"")
        more_body = bool(message.get("more_body", False))

        if self._started:
            await self._send_stream_chunk(body, more_body=more_body)
            return

        if not more_body and not self._buffered:
            await self._send_single_response(body)
            return

        if body:
            self._buffered.append(body)
            self._buffered_size += len(body)

        if not more_body:
            combined = b"".join(self._buffered)
            self._buffered.clear()
            await self._send_single_response(combined)
            return

        if self._buffered_size >= self._minimum_size:
            await self._begin_stream()

    async def _send_single_response(self, body: bytes) -> None:
        assert self._initial_message is not None
        patched, headers = _clone_start_message(self._initial_message)
        _append_vary_accept_encoding(headers)
        payload = body
        if len(body) >= self._minimum_size:
            if len(body) >= _OFFLOAD_GZIP_BYTES:
                payload = await asyncio.to_thread(gzip.compress, body, self._compresslevel)
            else:
                payload = gzip.compress(body, compresslevel=self._compresslevel)
            headers["Content-Encoding"] = "gzip"
            headers["Content-Length"] = str(len(payload))
        self._started = True
        await self._send(patched)
        await self._send({"type": "http.response.body", "body": payload, "more_body": False})

    async def _begin_stream(self) -> None:
        assert self._initial_message is not None
        patched, headers = _clone_start_message(self._initial_message)
        headers["Content-Encoding"] = "gzip"
        _append_vary_accept_encoding(headers)
        if "content-length" in headers:
            del headers["content-length"]
        self._compressor = zlib.compressobj(self._compresslevel, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
        self._started = True
        await self._send(patched)

        combined = b"".join(self._buffered)
        self._buffered.clear()
        compressed = self._compressor.compress(combined)
        if compressed:
            await self._send({"type": "http.response.body", "body": compressed, "more_body": True})

    async def _send_stream_chunk(self, body: bytes, *, more_body: bool) -> None:
        assert self._compressor is not None
        compressed = self._compressor.compress(body) if body else b""
        if not more_body:
            compressed += self._compressor.flush()
        await self._send({"type": "http.response.body", "body": compressed, "more_body": more_body})


class NonSSEGZipMiddleware:
    """Pure-ASGI gzip middleware for non-SSE responses >= ``minimum_size`` bytes.

    - Strictly skips ``text/event-stream`` (zero buffering on SSE frames).
    - Skips already-encoded responses, ``204``/``304``/1xx, and ``HEAD`` requests.
    - Sets ``Vary: Accept-Encoding`` on compressible responses.
    """

    def __init__(
        self,
        app: ASGIApp,
        minimum_size: int = 1024,
        compresslevel: int = 5,
    ) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method", "").upper() == "HEAD"
            or not _accepts_gzip(Headers(scope=scope).get("accept-encoding"))
        ):
            await self.app(scope, receive, send)
            return

        responder = _GZipResponder(
            send,
            minimum_size=self.minimum_size,
            compresslevel=self.compresslevel,
        )
        await self.app(scope, receive, responder)
