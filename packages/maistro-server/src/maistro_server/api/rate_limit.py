"""Rate limiting middleware.

Wraps the shared `maistro.security.rate_limiter.InMemoryRateLimiter`
(sliding-window-per-key limiter) instead of an ad-hoc per-IP token bucket.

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

Proxy handling: the pre-auth identity is `request.client.host`, i.e. the
address the connection actually came from. Arbitrary `X-Forwarded-*`
headers are ignored — a forwarded address is only ever honoured when the
fronting proxy is trusted (uvicorn `--proxy-headers` +
`--forwarded-allow-ips`, which rewrite `scope["client"]` upstream of this
middleware), which is exactly the trusted-proxy policy.

Returns HTTP 429 with X-RateLimit-* and Retry-After headers when the limit
is exceeded.
"""

from __future__ import annotations

import os
import time

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Match

from maistro.config.settings import get_settings
from maistro.observability.metrics import (
    http_request_duration,
    http_requests_total,
    maistro_request_duration_seconds,
)
from maistro.security._types import RateLimitConfig
from maistro.security.rate_limiter import InMemoryRateLimiter
from maistro.tasks.http_contract import DELEGATION_HEADER, verify_delegation_context
from maistro_server.api.auth import auth_enabled, resolve_principal
from maistro_server.api.route_table import iter_effective_routes


def _pre_auth_client_key(request: Request) -> str:
    """The bounded pre-auth bucket: the connecting client's address.

    A bounded identity no attacker-controlled header content can rotate;
    also the unconditional bucket of the auth-disabled development
    configuration (#1101). The value is an internal rate-limit bucket key
    (never rendered to clients), so it is constructed via ``str.join``
    rather than an f-string.
    """
    client = request.client
    ip = client.host if client else "unknown"
    return ":".join(("ip", ip))


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Per-client rate limiting via the shared sliding-window limiter."""

    def __init__(self, app: object) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        settings = get_settings()
        self._limiter = InMemoryRateLimiter(
            RateLimitConfig(
                requests_per_minute=settings.rate_limit_per_minute,
                burst_limit=settings.rate_limit_burst,
            )
        )

    @staticmethod
    async def _extract_key(request: Request) -> str:
        """Extract the rate-limit bucket key from the request (#842).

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
            return _pre_auth_client_key(request)

        auth = request.headers.get("authorization", "")
        scheme, _, token = auth.partition(" ")
        bearer = token.strip() if scheme.lower() == "bearer" else ""
        # Same inputs and precedence as the endpoint dependency (#2315): the
        # key index classifies its own credentials first, then the provider
        # chain runs with the request headers so the session-cookie backend
        # can resolve cookie-only requests. Rejected credentials (AuthError)
        # are swallowed by ``resolve_principal`` into None, landing the
        # request in the pre-auth bucket below — never in a synthetic one.
        principal = await resolve_principal(bearer, settings, headers=dict(request.headers))
        if principal is not None:
            if bearer:
                delegation = request.headers.get(DELEGATION_HEADER)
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

        return _pre_auth_client_key(request)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Skip rate limiting for health endpoints
        if request.url.path.startswith("/health"):
            return await call_next(request)

        key = await self._extract_key(request)
        started = time.monotonic()
        allowed, headers = await self._limiter.check(key)

        if not allowed:
            retry_after = headers.get("X-RateLimit-Reset", "60")
            route = _route_template(request)
            http_requests_total.inc(method=request.method, route=route, status="429")
            # Rejections are traffic too. Omitting them understated volume and
            # latency during exactly the overload the metric exists to show.
            maistro_request_duration_seconds.observe(
                time.monotonic() - started,
                route=route,
                outcome="4xx",
            )
            return JSONResponse(
                status_code=429,
                content={"error": {"type": "rate_limited", "message": "Too many requests"}},
                headers={**headers, "Retry-After": retry_after},
            )

        await self._limiter.record(key)

        response = await call_next(request)
        duration = time.monotonic() - started
        route = _route_template(request)

        http_requests_total.inc(
            method=request.method, route=route, status=str(response.status_code)
        )
        http_request_duration.observe(duration, method=request.method, route=route)
        maistro_request_duration_seconds.observe(
            duration,
            route=route,
            outcome=f"{response.status_code // 100}xx",
        )
        return response


def _route_template(request: Request) -> str:
    """The matched route's path template (ADR-037's low-cardinality `route`
    label) — never the raw URL, which would explode the label space with ids.

    On the rate-limited path the router has not run yet, so `scope["route"]`
    is unset and every rejection would otherwise collapse into one unattributed
    bucket. Matching against the app's routes recovers the template while
    keeping the label space bounded to routes that actually exist.
    """
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str):
        return template
    return _match_route_template(request)


def _match_route_template(request: Request) -> str:
    try:
        for candidate in iter_effective_routes(request.app.routes):
            match, _ = candidate.matches(request.scope)
            if match is Match.FULL:
                path = getattr(candidate, "path", None)
                if isinstance(path, str):
                    return path
    except Exception:  # never let metric labelling break a request
        return "unrouted"
    return "unrouted"
