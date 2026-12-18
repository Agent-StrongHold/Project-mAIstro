"""Request correlation ID middleware.

Adopts a client ``X-Request-ID`` only when exactly one header satisfies the
public request-ID contract. Missing, invalid, or duplicate values receive a
fresh server ID, which is then bound onto the canonical execution context so
every log line, span, and event under the request carries the effective ID.
The external telemetry boundary does not export ambient IDs because this
context does not prove whether a value was server- or client-generated.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import structlog

from maistro.observability.correlation import bind_execution_context

logger = structlog.get_logger()

REQUEST_ID_HEADER = "X-Request-ID"
"""The one request-correlation header name, for this middleware and its callers."""

_REQUEST_ID_HEADER_BYTES = REQUEST_ID_HEADER.lower().encode("latin-1")

REQUEST_ID_MAX_LENGTH = 128
"""Maximum accepted length of a client-supplied request ID."""

_REQUEST_ID_PATTERN = re.compile(rf"[A-Za-z0-9._-]{{1,{REQUEST_ID_MAX_LENGTH}}}")
_REQUEST_ID_ALPHANUMERIC_PATTERN = re.compile(r"[A-Za-z0-9]")


def _effective_request_id(candidates: list[str]) -> str:
    """Adopt one valid client ID or return a fresh server-generated ID.

    Accepted client IDs contain only ASCII letters, digits, dots, underscores,
    and hyphens, contain at least one letter or digit, and are bounded by
    ``REQUEST_ID_MAX_LENGTH``. Missing or duplicate fields are ambiguous and
    therefore generate a server ID.
    """
    if len(candidates) == 1:
        candidate = candidates[0]
        valid_characters = _REQUEST_ID_PATTERN.fullmatch(candidate)
        has_alphanumeric = _REQUEST_ID_ALPHANUMERIC_PATTERN.search(candidate)
        if valid_characters and has_alphanumeric:
            return candidate
    return uuid.uuid4().hex[:12]


class RequestIDMiddleware:
    """Pure-ASGI middleware attaching a safe request ID and response metadata.

    Client IDs are preserved only when exactly one header contains 1-128 ASCII
    letters, digits, dots, underscores, or hyphens, including at least one
    letter or digit. Missing, duplicate, or invalid values are replaced with a
    server-generated ID before request state or execution context is bound.

    Implemented as plain ASGI (no ``BaseHTTPMiddleware`` event-loop hop or
    response-body buffering) so streaming/SSE responses flow straight through
    and non-HTTP scopes (WebSocket, lifespan) pass through untouched.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # SECURITY-REVIEW: This client-controlled header must be validated before
        # it can reach request state, logs, spans, events, or the response.
        candidates = [
            value.decode("latin-1")
            for key, value in scope.get("headers", ())
            if key.lower() == _REQUEST_ID_HEADER_BYTES
        ]
        request_id = _effective_request_id(candidates)

        # Store on Starlette request state dict for downstream handlers and
        # exception handlers (`request.state.request_id`).
        state = scope.setdefault("state", {})
        state["request_id"] = request_id

        request_id_bytes = request_id.encode("latin-1")

        async def send_with_request_id(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                raw_headers = [
                    (key, value)
                    for key, value in message.get("headers", ())
                    if key.lower() != _REQUEST_ID_HEADER_BYTES
                ]
                raw_headers.append((_REQUEST_ID_HEADER_BYTES, request_id_bytes))
                message = {**message, "headers": raw_headers}
            await send(message)

        # One vocabulary. Binding through the execution context reaches local
        # logs and events, and `execution_context_processor` still puts
        # `request_id` on every log line (#707). External spans intentionally
        # require stronger provenance than this ambient string context has.
        with bind_execution_context(request_id=request_id):
            await self.app(scope, receive, send_with_request_id)
