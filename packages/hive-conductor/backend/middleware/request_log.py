"""HTTP request/response logging for debugging (POC / HIVE_LOG_LEVEL=debug)."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import stores
from routes import auth as auth_routes
from starlette.datastructures import Headers, QueryParams
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("hive.request")

_SKIP_PREFIXES = ("/favicon.ico", "/docs", "/openapi.json", "/redoc")
_OAUTH_CALLBACK_RE = re.compile(r"^/v1/auth/oauth/[^/]+/callback$")


def _safe_query_from_scope(path: str, query_string: bytes) -> dict[str, str] | None:
    if _OAUTH_CALLBACK_RE.fullmatch(path):
        return None
    if not query_string:
        return None
    return dict(QueryParams(query_string)) or None


def _session_cookie_from_scope(scope: Scope) -> str | None:
    cookie_header = Headers(scope=scope).get("cookie")
    if not cookie_header:
        return None
    return cookie_parser(cookie_header).get("hive_session")


class RequestLogMiddleware:
    """Pure-ASGI request/response logger that never buffers streaming responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if any(path.startswith(p) for p in _SKIP_PREFIXES):
            await self.app(scope, receive, send)
            return

        if not path.startswith("/v1") and path not in ("/health", "/health/ready"):
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET")
        session_cookie = _session_cookie_from_scope(scope)
        started = time.perf_counter()
        logger.debug(
            "→ %s %s query=%s session_cookie=%s",
            method,
            path,
            _safe_query_from_scope(path, scope.get("query_string", b"")),
            "present" if session_cookie else "-",
        )

        status = 500
        exc: BaseException | None = None

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except BaseException as e:
            exc = e
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            username = _safe_username_from_scope(scope, session_cookie)
            detail: dict[str, Any] = {
                "ms": round(elapsed_ms, 1),
                "status": status,
            }
            if username:
                detail["user"] = username
            if exc is not None:
                detail["error"] = type(exc).__name__
            log_fn = logger.warning if status >= 400 else logger.info
            if logger.isEnabledFor(logging.DEBUG):
                log_fn = logger.debug
            log_fn(
                "← %s %s %s %s",
                method,
                path,
                status,
                detail,
            )


def _safe_username_from_scope(scope: Scope, session_id: str | None) -> str | None:
    """Resolve username for request logs without blocking the event loop on DB locks."""
    state = scope.get("state")
    if isinstance(state, dict):
        principal = state.get("principal")
        username = getattr(principal, "username", None)
        if isinstance(username, str) and username:
            return username
    if getattr(stores._persisted, "bypass_local_cache", False):
        return None
    user = _safe_user_from_cookie(session_id)
    if user:
        raw_name = user.get("username")
        return str(raw_name) if raw_name else None
    return None


def _safe_user_from_cookie(session_id: str | None) -> dict[str, Any] | None:
    try:
        if not session_id:
            return None
        return auth_routes.get_current_user(session_id)
    except Exception:
        return None
