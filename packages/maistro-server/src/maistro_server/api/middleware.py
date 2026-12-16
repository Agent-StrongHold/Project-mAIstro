"""Global HTTP middleware: payload size limits, security headers, and non-SSE gzip.

Ported from stronghold's ``api/middleware/__init__.py`` (payload-size limit)
and ``api/middleware/security_headers.py`` (security headers), adapted to
the engine's ``ErrorResponse``/``ErrorDetail`` envelope shape and made
HTTPS-aware for HSTS (see ``_scope_is_https``).

All middlewares in this module are pure ASGI (``__call__(scope, receive, send)``)
so they avoid ``BaseHTTPMiddleware``'s extra task/memory-stream overhead and
never buffer streaming or ``text/event-stream`` responses.
"""

from __future__ import annotations

import gzip
import os
import uuid
import zlib
from typing import TYPE_CHECKING, Any

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from maistro.security.transport import parse_trusted_proxies, request_is_https

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from starlette.requests import Request

_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)
_SECURITY_HEADER_NAMES: frozenset[bytes] = frozenset(name for name, _ in _SECURITY_HEADERS)
_HSTS_HEADER = (b"strict-transport-security", b"max-age=63072000; includeSubDomains")

_GZIP_MIN_SIZE_DEFAULT = 1024
_GZIP_LEVEL_DEFAULT = 5
_COMPRESSIBLE_EXACT_TYPES: frozenset[str] = frozenset(
    {
        "application/json",
        "application/javascript",
    }
)


class _PayloadTooLargeError(BaseException):
    """Control-flow signal raised by the streaming receive wrapper on overflow.

    Inherits from ``BaseException`` rather than ``Exception`` so Starlette's
    inner ``ExceptionMiddleware`` does not intercept it and convert a 413
    rejection into a 500 error. Caught directly by ``PayloadSizeLimitMiddleware``.
    """


def _request_id_from_scope(scope: dict[str, Any]) -> str:
    """Best-effort request id for error envelopes built by outermost middleware.

    Outer middlewares dispatch before ``RequestIDMiddleware`` assigns
    ``scope["state"]["request_id"]``. Fall back to a fresh id, mirroring
    ``maistro_server.main``'s own exception-handler fallback.
    """
    state = scope.get("state")
    if isinstance(state, dict):
        existing = state.get("request_id")
        if isinstance(existing, str) and existing:
            return existing
    return uuid.uuid4().hex[:12]


def _header_value(scope: dict[str, Any], name: bytes) -> str | None:
    """Return the first decoded value of ``name`` (lowercase bytes) from ASGI headers."""
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return None


class PayloadSizeLimitMiddleware:
    """Pure-ASGI middleware rejecting requests whose body exceeds ``max_bytes``.

    - 413 Payload Too Large when ``Content-Length`` is negative or exceeds
      ``max_bytes``.
    - 400 Bad Request when ``Content-Length`` is present but not a valid
      integer.
    - For streaming/chunked requests (or spoofed ``Content-Length`` headers),
      wraps ASGI ``receive`` to count incoming body chunks incrementally and
      reject with 413 the moment cumulative bytes exceed ``max_bytes`` without
      buffering the whole body up front.
    """

    def __init__(self, app: Any, max_bytes: int = 1_048_576) -> None:
        self.app = app
        self._max_bytes = max_bytes

    def _too_large_response(self, scope: dict[str, Any]) -> JSONResponse:
        return JSONResponse(
            status_code=413,
            content={
                "error": {
                    "type": "payload_error",
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": f"Payload too large (max {self._max_bytes} bytes)",
                    "request_id": _request_id_from_scope(scope),
                }
            },
        )

    def _invalid_content_length_response(self, scope: dict[str, Any]) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "type": "request_error",
                    "message": "Invalid Content-Length header",
                    "request_id": _request_id_from_scope(scope),
                }
            },
        )

    def _validate_content_length(self, scope: dict[str, Any]) -> JSONResponse | None:
        content_length = _header_value(scope, b"content-length")
        if not content_length:
            return None
        try:
            length = int(content_length)
        except ValueError:
            return self._invalid_content_length_response(scope)
        if length < 0 or length > self._max_bytes:
            return self._too_large_response(scope)
        return None

    def _wrap_receive(self, receive: Any) -> Any:
        received_bytes = 0
        max_bytes = self._max_bytes

        async def size_enforcing_receive() -> dict[str, Any]:
            nonlocal received_bytes
            message: dict[str, Any] = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body", b"")
                if chunk:
                    received_bytes += len(chunk)
                    if received_bytes > max_bytes:
                        raise _PayloadTooLargeError
            return message

        return size_enforcing_receive

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rejection = self._validate_content_length(scope)
        if rejection is not None:
            await rejection(scope, receive, send)
            return

        response_started = False

        async def tracking_send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, self._wrap_receive(receive), tracking_send)
        except _PayloadTooLargeError:
            if not response_started:
                await self._too_large_response(scope)(scope, receive, send)


def _scope_is_https(scope: MutableMapping[str, Any]) -> bool:
    """True if the ASGI HTTP request really arrived over HTTPS.

    The ASGI-reported scheme is fact — it is true when TLS is terminated by the
    app server itself. ``X-Forwarded-Proto`` is only believed when the immediate
    socket peer is named in ``MAISTRO_TRUSTED_PROXY_IPS`` (#369).
    """
    client = scope.get("client")
    client_host = client[0] if client else None
    return request_is_https(
        scheme=str(scope.get("scheme", "http")),
        headers=Headers(scope=scope),
        client_host=client_host,
        trusted_proxies=parse_trusted_proxies(os.environ.get("MAISTRO_TRUSTED_PROXY_IPS", "")),
    )


def _is_https(request: Request) -> bool:
    """Compatibility wrapper over ``_scope_is_https``."""
    return _scope_is_https(request.scope)


class SecurityHeadersMiddleware:
    """Pure-ASGI middleware adding security headers to every HTTP response.

    Sets ``X-Frame-Options``, ``X-Content-Type-Options``, ``Referrer-Policy``,
    and ``Permissions-Policy`` unconditionally. ``Strict-Transport-Security``
    (HSTS) is gated behind ``_scope_is_https``.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        is_https = _scope_is_https(scope)
        replace_names = (
            _SECURITY_HEADER_NAMES | {b"strict-transport-security"}
            if is_https
            else _SECURITY_HEADER_NAMES
        )

        async def send_with_security_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                raw_headers = [
                    (key, value)
                    for key, value in message.get("headers", ())
                    if key.lower() not in replace_names
                ]
                if is_https:
                    raw_headers.append(_HSTS_HEADER)
                raw_headers.extend(_SECURITY_HEADERS)
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


def _accepts_gzip(scope: dict[str, Any]) -> bool:
    """Return True if the request's ``Accept-Encoding`` header permits gzip."""
    for key, value in scope.get("headers", ()):
        if key.lower() != b"accept-encoding":
            continue
        for raw_part in value.decode("latin-1").split(","):
            encoding, _, params = raw_part.partition(";")
            if encoding.strip().lower() != "gzip":
                continue
            q_value = 1.0
            for param in params.split(";"):
                param_key, _, param_val = param.partition("=")
                if param_key.strip().lower() == "q":
                    try:
                        q_value = float(param_val.strip())
                    except ValueError:
                        q_value = 0.0
            if q_value > 0.0:
                return True
    return False


def _is_compressible_content_type(content_type: str) -> bool:
    """Return True for compressible non-SSE response media types."""
    media_type = content_type.split(";", 1)[0].strip().lower()
    if not media_type or media_type == "text/event-stream":
        return False
    return (
        media_type in _COMPRESSIBLE_EXACT_TYPES
        or media_type.endswith("+json")
        or media_type.startswith("text/")
    )


def _headers_with_gzip(
    raw_headers: list[tuple[bytes, bytes]],
    *,
    content_length: int | None,
) -> list[tuple[bytes, bytes]]:
    """Return response headers updated with gzip encoding and ``Vary: Accept-Encoding``."""
    updated: list[tuple[bytes, bytes]] = []
    vary_values: list[str] = []
    for key, value in raw_headers:
        lower = key.lower()
        if lower == b"content-length":
            continue
        if lower == b"vary":
            vary_values.extend(
                part.strip() for part in value.decode("latin-1").split(",") if part.strip()
            )
            continue
        updated.append((key, value))

    updated.append((b"content-encoding", b"gzip"))
    if content_length is not None:
        updated.append((b"content-length", str(content_length).encode("latin-1")))
    if not any(part.lower() == "accept-encoding" for part in vary_values):
        vary_values.append("Accept-Encoding")
    updated.append((b"vary", ", ".join(vary_values).encode("latin-1")))
    return updated


def _should_skip_response_start(message: dict[str, Any], *, minimum_size: int) -> bool:
    """Decide from ``http.response.start`` whether to stream through untouched."""
    status = int(message.get("status", 200))
    if 100 <= status < 200 or status in (204, 304):
        return True
    content_type = ""
    declared_length: int | None = None
    for key, value in message.get("headers", ()):
        lower = key.lower()
        if lower == b"content-encoding":
            return True
        if lower == b"content-type":
            content_type = value.decode("latin-1")
        elif lower == b"content-length":
            try:
                declared_length = int(value.decode("latin-1"))
            except ValueError:
                declared_length = None
    if not _is_compressible_content_type(content_type):
        return True
    return declared_length is not None and declared_length < minimum_size


class _GZipResponder:
    """Per-request ASGI send wrapper implementing non-SSE gzip compression."""

    def __init__(self, send: Any, *, minimum_size: int, compresslevel: int) -> None:
        self._send = send
        self._minimum_size = minimum_size
        self._compresslevel = compresslevel
        self._passthrough = False
        self._start_message: dict[str, Any] | None = None
        self._compressor: Any | None = None

    async def __call__(self, message: dict[str, Any]) -> None:
        if self._passthrough:
            await self._send(message)
            return
        msg_type = message["type"]
        if msg_type == "http.response.start":
            await self._handle_start(message)
        elif msg_type == "http.response.body":
            await self._handle_body(message)
        else:
            await self._send(message)

    async def _handle_start(self, message: dict[str, Any]) -> None:
        if _should_skip_response_start(message, minimum_size=self._minimum_size):
            self._passthrough = True
            await self._send(message)
            return
        self._start_message = message

    async def _handle_body(self, message: dict[str, Any]) -> None:
        body: bytes = message.get("body", b"")
        more_body = bool(message.get("more_body", False))
        if self._start_message is not None:
            await self._handle_first_body(body, more_body=more_body, raw_message=message)
            return
        await self._handle_stream_chunk(body, more_body=more_body)

    async def _handle_first_body(
        self, body: bytes, *, more_body: bool, raw_message: dict[str, Any]
    ) -> None:
        start = self._start_message
        assert start is not None
        self._start_message = None
        raw_headers = list(start.get("headers", ()))

        if not more_body:
            if len(body) < self._minimum_size:
                self._passthrough = True
                await self._send(start)
                await self._send(raw_message)
                return
            compressed = gzip.compress(body, compresslevel=self._compresslevel)
            updated = _headers_with_gzip(raw_headers, content_length=len(compressed))
            await self._send({**start, "headers": updated})
            await self._send({"type": "http.response.body", "body": compressed, "more_body": False})
            return

        self._compressor = zlib.compressobj(
            level=self._compresslevel,
            method=zlib.DEFLATED,
            wbits=16 + zlib.MAX_WBITS,
        )
        updated = _headers_with_gzip(raw_headers, content_length=None)
        await self._send({**start, "headers": updated})
        await self._handle_stream_chunk(body, more_body=True)

    async def _handle_stream_chunk(self, body: bytes, *, more_body: bool) -> None:
        assert self._compressor is not None
        if more_body:
            chunk = (
                self._compressor.compress(body) + self._compressor.flush(zlib.Z_SYNC_FLUSH)
                if body
                else b""
            )
            await self._send({"type": "http.response.body", "body": chunk, "more_body": True})
            return
        final = self._compressor.compress(body) + self._compressor.flush()
        await self._send({"type": "http.response.body", "body": final, "more_body": False})


class NonSSEGZipMiddleware:
    """Pure-ASGI gzip compression middleware that strictly skips SSE streams.

    Compresses HTTP responses >= ``minimum_size`` bytes when the client sends
    ``Accept-Encoding: gzip`` and the ``Content-Type`` is compressible
    (``application/json``, ``*+json``, ``text/*``, ``application/javascript``),
    while unconditionally streaming ``text/event-stream`` and already-encoded
    responses untouched.
    """

    def __init__(
        self,
        app: Any,
        *,
        minimum_size: int = _GZIP_MIN_SIZE_DEFAULT,
        compresslevel: int = _GZIP_LEVEL_DEFAULT,
    ) -> None:
        self.app = app
        self._minimum_size = minimum_size
        self._compresslevel = compresslevel

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method", "").upper() == "HEAD"
            or not _accepts_gzip(scope)
        ):
            await self.app(scope, receive, send)
            return

        responder = _GZipResponder(
            send,
            minimum_size=self._minimum_size,
            compresslevel=self._compresslevel,
        )
        await self.app(scope, receive, responder)
