"""Rate limiting middleware.

Wraps the shared `maistro.security.rate_limiter.InMemoryRateLimiter`
(sliding-window-per-key limiter) instead of an ad-hoc per-IP token bucket.

Implemented as pure ASGI (``__call__(scope, receive, send)``) to avoid
``BaseHTTPMiddleware``'s per-request task/stream overhead and prevent
buffering of streaming/SSE responses.

#842: the bucket identity is the **canonical authenticated principal** when
the request carries a valid credential, and a bounded **pre-auth client
identity** (the connecting client's address) otherwise — never raw
credential text. Consequences:

* rotating a secret, or holding several keys for one principal (the #843
  rotation form), stays inside that principal's one bucket;
* changing/omitting/forging an Authorization string cannot mint a fresh
  bucket — invalid credentials fall into the same pre-auth bucket as no
  credential at all;
* with authentication disabled (``API_KEYS`` empty — the development
  configuration), the Authorization header has no influence at all: no
  principal exists to resolve, so every request from one client address
  — headerless, arbitrary Bearer, or malformed scheme — shares that
  address's one pre-auth bucket (#1101). Header text can neither mint a
  synthetic ``principal:dev`` bucket beside the ``ip:`` bucket nor
  collapse distinct development clients into one global bucket;
* a verified Conductor delegation envelope keys the budget to the originating
  user while retaining the service credential as the authenticated caller;
* key material never becomes a bucket id, label, or header.

The limiter runs before the route's auth dependency, so it resolves the
credential (bearer or session cookie) through the *same* canonical
resolver the endpoints use (``resolve_principal``), with the same inputs
(request headers) and precedence; it does not re-parse or
re-authenticate credentials a second way (#842 stop condition).

**Enforcement scope (per #842 AC):** the limiter state is process-local.
Each replica enforces `rate_limit_per_minute` independently, so the
effective aggregate budget of an N-replica deployment is N x the configured
limit. It is deliberately NOT advertised as cluster-wide; sharing state
across replicas would require a coordinated store (e.g. the Redis the full
stack already runs) and is a separate change.

Proxy handling: the pre-auth identity is `scope["client"][0]`, i.e. the
address the connection actually came from. Arbitrary `X-Forwarded-*`
headers are ignored — a forwarded address is only ever honoured when the
fronting proxy is trusted (uvicorn `--proxy-headers` +
`--forwarded-allow-ips`, which rewrite `scope["client"]` upstream of this
middleware), which is exactly the trusted-proxy policy.

Returns HTTP 429 with X-RateLimit-* and Retry-After headers when the limit
is exceeded.
"""

from __future__ import annotations

import math
import os
import time
from typing import TYPE_CHECKING, Any

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Match

from maistro.config.settings import get_settings
from maistro.observability.metrics import (
    http_request_duration,
    http_requests_total,
    maistro_request_duration_seconds,
)
from maistro.security._types import RateLimitConfig
from maistro.security.rate_limiter import InMemoryRateLimiter, RateLimiterBackend
from maistro.tasks.http_contract import DELEGATION_HEADER, verify_delegation_context
from maistro_server.api.auth import auth_enabled, resolve_principal
from maistro_server.api.route_table import iter_effective_routes

_shared_rate_limit_backend: RateLimiterBackend | None = None


def configure_shared_rate_limit_backend(backend: RateLimiterBackend | None) -> None:
    """Install a multi-pod ``RateLimiterBackend`` for ``RateLimitMiddleware``.

    ``None`` uninstalls it; the middleware then uses its own in-memory limiter.
    """
    global _shared_rate_limit_backend
    _shared_rate_limit_backend = backend


def shared_rate_limit_backend() -> RateLimiterBackend | None:
    """The currently installed shared backend, or ``None``."""
    return _shared_rate_limit_backend


if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from starlette.requests import Request


def _pre_auth_client_key_from_scope(scope: MutableMapping[str, Any]) -> str:
    """The bounded pre-auth bucket: the connecting client's address.

    A bounded identity no attacker-controlled header content can rotate;
    also the unconditional bucket of the auth-disabled development
    configuration (#1101). The value is an internal rate-limit bucket key
    (never rendered to clients), so it is constructed via ``str.join``
    rather than an f-string.
    """
    client = scope.get("client")
    ip = client[0] if client else "unknown"
    return ":".join(("ip", ip))


class RateLimitMiddleware:
    """Pure-ASGI per-client rate limiting via a pluggable ``RateLimiterBackend``."""

    def __init__(self, app: Any, *, backend: RateLimiterBackend | None = None) -> None:
        self.app = app
        settings = get_settings()
        self._rpm = settings.rate_limit_per_minute
        self._burst = settings.rate_limit_burst
        self._backend: RateLimiterBackend | None = backend
        self._limiter = InMemoryRateLimiter(
            RateLimitConfig(
                requests_per_minute=self._rpm,
                burst_limit=self._burst,
            )
        )

    async def _evaluate(self, key: str) -> tuple[bool, dict[str, str], str]:
        """Evaluate rate limits against either an injected backend or default in-memory limiter."""
        backend = self._backend if self._backend is not None else _shared_rate_limit_backend
        if backend is None:
            allowed, headers = await self._limiter.check(key)
            if allowed:
                await self._limiter.record(key)
            retry_after = headers.get("X-RateLimit-Reset", "60")
            return allowed, headers, retry_after

        if self._burst > 0:
            burst_decision = await backend.check_and_increment(
                f"{key}:burst",
                limit=self._burst,
                window_seconds=1.0,
            )
            if not burst_decision.allowed:
                reset_s = str(max(1, math.ceil(burst_decision.reset_after_seconds)))
                retry_s = str(
                    max(
                        1,
                        math.ceil(
                            burst_decision.retry_after_seconds or burst_decision.reset_after_seconds
                        ),
                    )
                )
                return (
                    False,
                    {
                        "X-RateLimit-Limit": str(self._rpm),
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Reset": reset_s,
                    },
                    retry_s,
                )

        decision = await backend.check_and_increment(
            key,
            limit=self._rpm,
            window_seconds=60.0,
        )
        reset_s = str(max(1, math.ceil(decision.reset_after_seconds)))
        headers = {
            "X-RateLimit-Limit": str(self._rpm),
            "X-RateLimit-Remaining": str(decision.remaining),
            "X-RateLimit-Reset": reset_s,
        }
        retry_s = str(
            max(1, math.ceil(decision.retry_after_seconds or decision.reset_after_seconds))
        )
        return decision.allowed, headers, retry_s

    @staticmethod
    async def _extract_key_from_scope(scope: MutableMapping[str, Any]) -> str:
        """Extract the rate-limit bucket key from an ASGI HTTP scope (#842).

        Priority: canonical authenticated principal > pre-auth client IP.

        A valid credential resolves — through the one canonical resolver the
        endpoints also use, with the same inputs and precedence — to the
        principal's stable id, so the bucket survives credential rotation and
        multiple keys per principal. That includes cookie-only requests
        (#2315): the session-cookie backend runs inside the same provider
        chain ``verify_api_key`` uses, so a cookie-authenticated user gets
        their principal's quota instead of sharing an ``ip:`` bucket with
        everyone behind the same proxy. Anything else (no credential,
        unknown/invalid token, rejected session) falls back to the
        connecting client's address: a bounded identity that no
        attacker-controlled header content can rotate.

        With no keys configured, resolution is skipped entirely (#1101):
        ``resolve_principal`` would return the synthetic ``dev``
        principal for *any* token, so a Bearer header would move the request
        from its ``ip:<client>`` bucket into a global ``principal:dev``
        bucket — two quotas for one client, and one shared quota for every
        Bearer-sending development client. In auth-disabled mode there is no
        authenticated identity to key on, so the bounded client identity is
        used unconditionally (the #1101 stop condition: no identity is
        invented merely to support rate limiting).

        The returned value is an internal rate-limit bucket key (never
        rendered to clients), so it is constructed via ``str.join`` rather
        than an f-string.
        """
        settings = get_settings()
        if not auth_enabled(settings):
            # #1101: auth is disabled — no principal can be resolved, so the
            # Authorization header (present or absent, valid or not) must not
            # influence the bucket. The delegation envelope is ignored too:
            # budgeting a delegation requires an authenticated service
            # principal to verify against, and inventing one would rebuild
            # exactly the synthetic bucket this branch removes. Admin-only
            # deployments (API_KEYS empty, ADMIN_API_KEYS non-empty) are
            # auth-enabled: an admin bearer resolves to its principal (#1095).
            return _pre_auth_client_key_from_scope(scope)

        headers = Headers(scope=scope)
        auth = headers.get("authorization", "")
        scheme, _, token = auth.partition(" ")
        bearer = token.strip() if scheme.lower() == "bearer" else ""
        # Same inputs and precedence as the endpoint dependency (#2315): the
        # key index classifies its own credentials first, then the provider
        # chain runs with the request headers so the session-cookie backend
        # can resolve cookie-only requests. Rejected credentials (AuthError)
        # are swallowed by ``resolve_principal`` into None, landing the
        # request in the pre-auth bucket below — never in a synthetic one.
        principal = await resolve_principal(bearer, settings, headers=dict(headers))
        if principal is not None:
            if bearer:
                delegation = headers.get(DELEGATION_HEADER)
                if delegation:
                    try:
                        context = verify_delegation_context(
                            delegation, os.getenv("TASK_DELEGATION_KEY", "")
                        )
                    except ValueError:
                        context = None
                    if context is not None and context.service_principal == principal.user_id:
                        # The service credential remains the authenticated caller;
                        # the signed originating principal gets its own abuse budget.
                        return ":".join(("delegated-principal", context.originating_principal))
            return ":".join(("principal", principal.user_id))

        return _pre_auth_client_key_from_scope(scope)

    @staticmethod
    async def _extract_key(request: Request) -> str:
        """Compatibility wrapper over ``_extract_key_from_scope``."""
        return await RateLimitMiddleware._extract_key_from_scope(request.scope)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Skip rate limiting for health endpoints
        path = str(scope.get("path", ""))
        if path.startswith("/health"):
            await self.app(scope, receive, send)
            return

        key = await self._extract_key_from_scope(scope)
        method = str(scope.get("method", "GET"))
        started = time.monotonic()
        allowed, headers, retry_after = await self._evaluate(key)

        if not allowed:
            route = _route_template_from_scope(scope)
            http_requests_total.inc(method=method, route=route, status="429")
            # Rejections are traffic too. Omitting them understated volume and
            # latency during exactly the overload the metric exists to show.
            maistro_request_duration_seconds.observe(
                time.monotonic() - started,
                route=route,
                outcome="4xx",
            )
            response = JSONResponse(
                status_code=429,
                content={"error": {"type": "rate_limited", "message": "Too many requests"}},
                headers={**headers, "Retry-After": retry_after},
            )
            await response(scope, receive, send)
            return

        status_code = 500

        async def send_and_capture(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        await self.app(scope, receive, send_and_capture)

        duration = time.monotonic() - started
        route = _route_template_from_scope(scope)
        http_requests_total.inc(method=method, route=route, status=str(status_code))
        http_request_duration.observe(duration, method=method, route=route)
        maistro_request_duration_seconds.observe(
            duration,
            route=route,
            outcome=f"{status_code // 100}xx",
        )


def _route_template_from_scope(scope: dict[str, Any]) -> str:
    """The matched route's path template (ADR-037's low-cardinality `route`
    label) — never the raw URL, which would explode the label space with ids.

    On the rate-limited path the router has not run yet, so `scope["route"]`
    is unset and every rejection would otherwise collapse into one unattributed
    bucket. Matching against the app's routes recovers the template while
    keeping the label space bounded to routes that actually exist.
    """
    route = scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str):
        return template
    return _match_route_template_for_scope(scope.get("app"), scope)


def _match_route_template_for_scope(app: Any, scope: MutableMapping[str, Any]) -> str:
    try:
        for candidate in iter_effective_routes(app.routes):
            match, _ = candidate.matches(scope)
            if match is Match.FULL:
                path = getattr(candidate, "path", None)
                if isinstance(path, str):
                    return path
    except Exception:  # never let metric labelling break a request
        return "unrouted"
    return "unrouted"


def _match_route_template(request: Request) -> str:
    """Compatibility wrapper accepting a request-like object with ``.app`` and ``.scope``."""
    return _match_route_template_for_scope(request.app, request.scope)
