"""Auth middleware — session cookies, role-based access, task-scoped elevation.

Public paths (login, health, static) bypass auth; the setup wizard API is
public only inside the pre-setup window (#313), and the bootstrap status
and preset reads the SPA needs on both sides of that line stay public.
Admin role is blocked from /v1/chat/ routes (break-glass only).
Protected ops require elevation bound to a task — permissions die with the task.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import stores
from config import get_settings, is_valid_oauth_provider_name
from fastapi import Request
from routes import auth as auth_routes
from routes import setup as setup_routes
from routes.audit import log_audit
from services import authorization, voice_identity
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from maistro.identity import Principal

logger = logging.getLogger("hive.auth_middleware")

_TASK_PATH_RE = re.compile(r"^/v1/(?:missions|tasks)/(?P<task_id>[^/]+)(?:/|$)")

_PUBLIC_PREFIXES = ("/health",)

#: Wizard APIs that are public only inside the pre-setup window (#313): the
#: wizard runs when no account exists yet to authenticate with, and normal
#: auth applies once setup goes terminal. Same fail-closed boundary for both.
_PRE_SETUP_PUBLIC_PREFIXES = (
    "/v1/install/",
    "/v1/setup/",
)

#: Authenticated like everything else, but by a device credential rather than a
#: session — see `services/voice_identity.py`. This is not an exemption: with
#: no credential configured the prefix answers 401 like any other `/v1/` path.
_VOICE_PREFIX = "/v1/voice/"

# FastAPI's default docs/openapi paths don't end in "/" (the real route is
# /openapi.json), so they can't use the boundary-safe prefix check below —
# keep them on a plain startswith() match.
_PUBLIC_PREFIXES_LOOSE = (
    "/docs",
    "/openapi",
    "/redoc",
)
_OAUTH_PUBLIC_RE = re.compile(
    r"^/v1/auth/oauth/(?P<provider>[^/]{1,128})/(?P<route>start|callback|convert)$"
)
# Each public OAuth route answers exactly one method. GET start/callback begin
# and finish a login; POST convert is the explicit progressive-conversion
# consent step (M7/B1 #2714), authenticated by the server-side conversion
# ticket the callback issued rather than by a session the principal lacks.
_OAUTH_PUBLIC_METHODS = {"start": "GET", "callback": "GET", "convert": "POST"}

_PUBLIC_EXACT = frozenset(
    {
        "/",
        "/v1/setup/status",
        "/v1/setup/presets",
        "/v1/auth/login",
        "/v1/auth/register",
        "/v1/auth/whoami",
        "/favicon.ico",
    }
)

# Admin break-glass separation (#336): the admin account is deliberately
# blocked from chat so it can never become the daily driver.
_ADMIN_CHAT_BLOCKED = ("/v1/chat/",)

# Compatibility export for tests and callers that inspect the policy table.
# scripts/check_enumerations.py imports this alias; the single table lives in
# services/authorization.py beside the UI contract it feeds. Issue #336's
# services/permission_policy.py must generate this exact table —
# scripts/check-conductor-permission-matrix.py fails when the two drift.
_PROTECTED_OPS = authorization.PROTECTED_OPS


def _public_pre_setup_route(method: str, path: str) -> bool:
    """Routes that must work before first-run provisioning (#287)."""
    if method != "GET":
        return False
    return path == "/v1/settings/models" or _matches_public_prefix(path, "/v1/install/")


def _matches_public_prefix(path: str, prefix: str) -> bool:
    """True if path is exactly prefix, or prefix followed by '/'.

    Plain str.startswith() would also match unrelated sibling routes that
    merely share the prefix as a string (e.g. "/healthcheck-internal"
    starting with "/health"). Mirrors the boundary fix in
    tools/sandbox/workspace.py's path-prefix allowlist.
    """
    stripped = prefix.rstrip("/")
    return path == stripped or path.startswith(stripped + "/")


def _is_public_oauth_route(method: str, path: str) -> bool:
    """Expose only exact OAuth routes for providers enabled in typed settings."""
    match = _OAUTH_PUBLIC_RE.fullmatch(path)
    if match is None or _OAUTH_PUBLIC_METHODS.get(match.group("route")) != method:
        return False
    provider = match.group("provider")
    if not is_valid_oauth_provider_name(provider):
        return False
    # SECURITY-REVIEW: This is the anonymous authentication boundary. A path
    # parameter is public only after exact syntax and configured-provider checks.
    return provider in get_settings().oauth_providers


def _session_id(cookies: Mapping[str, str], authorization: str | None) -> str | None:
    session_id = cookies.get("hive_session")
    if not session_id:
        auth_header = authorization or ""
        if auth_header.startswith("Bearer "):
            session_id = auth_header[7:]
    return session_id or None


def resolve_principal(
    cookies: Mapping[str, str],
    authorization: str | None,
    *,
    refresh_activity: bool = False,
) -> dict[str, Any] | None:
    session_id = _session_id(cookies, authorization)
    if not session_id:
        return None
    try:
        return auth_routes.get_current_user(session_id, refresh_activity=refresh_activity)
    except Exception:
        return None


async def resolve_principal_async(
    cookies: Mapping[str, str],
    authorization: str | None,
    *,
    refresh_activity: bool = False,
) -> dict[str, Any] | None:
    session_id = _session_id(cookies, authorization)
    if not session_id:
        return None
    try:
        return await auth_routes.get_current_user_async(
            session_id, refresh_activity=refresh_activity
        )
    except Exception:
        return None


principal_has_permission = authorization.principal_has_permission


def origin_allowed(origin: str | None, host: str | None = None) -> bool:
    """Is `origin` permitted to open a credentialed connection to this server?

    Three ways to pass, in order of how often they matter:

    1. **Same-origin.** The page that opened the socket is served by this very
       server (`Origin`'s authority == the request's own `Host`). CORS never
       applies to same-origin requests, so a deployment reached at a
       same-host URL — where the SPA and the API share an origin — has never
       had any reason to list itself in `CORS_ORIGINS`, and most don't.
       Checking the configured list alone would reject the app's own front
       end on every non-loopback deployment, because the defaults in
       `config.py` only cover loopback origins.
    2. **No Origin at all.** curl and other non-browser callers send none.
       Origin-based rules only bind browsers; such a caller still needs a valid
       session.
    3. **Explicitly configured**, including the `"*"` wildcard that
       `CORSMiddleware` already honours for HTTP. Not honouring it here would
       mean a deployment that deliberately opened CORS still had its sockets
       refused.
    """
    if not origin:
        return True
    allowed = get_settings().cors_origins
    if "*" in allowed or origin in allowed:
        return True

    if host:
        _, _, origin_authority = origin.partition("://")
        if origin_authority and origin_authority == host:
            return True

    return False


class AuthMiddleware:
    """Pure-ASGI auth & authorization middleware (zero BaseHTTPMiddleware overhead)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # SECURITY-REVIEW: Every HTTP request passes through the canonical
        # session/role/elevation check before reaching any /v1/ handler.
        request = Request(scope)
        if getattr(stores._persisted, "bypass_local_cache", False):
            rejection = await self._authorize_request_async(request)
        else:
            rejection = self._authorize_request(request)
        if rejection is not None:
            await rejection(scope, receive, send)
            return

        await self.app(scope, receive, send)

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Direct Request/call_next entry point retained for unit tests."""
        rejection = self._authorize_request(request)
        if rejection is not None:
            return rejection
        return await call_next(request)

    async def _authorize_request_async(self, request: Request) -> Response | None:
        path = request.url.path

        if (
            path in _PUBLIC_EXACT
            or _is_public_oauth_route(request.method, path)
            or any(_matches_public_prefix(path, p) for p in _PUBLIC_PREFIXES)
            or any(path.startswith(p) for p in _PUBLIC_PREFIXES_LOOSE)
        ):
            return None

        if await self._is_pre_setup_public_async(request.method, path):
            return None

        if request.method == "OPTIONS":
            return None

        if path.startswith("/v1/"):
            user = await self._get_user_async(request)
            if user is None:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required"},
                )

            principal = Principal.from_legacy_dict(user)
            request.state.principal = principal

            if principal.is_admin and self._is_chat(path):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": "Admin account cannot use chat. Use your daily user account."
                    },
                )

            if (
                request.method == "GET"
                and path.startswith("/v1/workspaces/persona-templates/")
                and path.endswith("/feedback")
                and not principal.is_admin
            ):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Admin permission required for persona-wide feedback"},
                )

            denial_detail = await asyncio.to_thread(
                self._permission_denial, request, user, principal
            )
            if denial_detail is not None:
                return JSONResponse(
                    status_code=403,
                    content={"detail": denial_detail},
                )

            session_id = getattr(request.state, "session_id", None)
            if (
                self._is_eligible_activity(request)
                and session_id is not None
                and not await auth_routes.refresh_session_activity_async(session_id)
            ):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required"},
                )

        return None

    def _authorize_request(self, request: Request) -> Response | None:
        path = request.url.path

        if (
            path in _PUBLIC_EXACT
            or _is_public_oauth_route(request.method, path)
            or any(_matches_public_prefix(path, p) for p in _PUBLIC_PREFIXES)
            or any(path.startswith(p) for p in _PUBLIC_PREFIXES_LOOSE)
        ):
            return None

        # The install wizard, setup wizard, and pre-setup model catalog APIs
        # are only public inside the pre-setup window (#287, #313): the wizard
        # runs when no account exists yet to authenticate with, and normal auth
        # applies once setup goes terminal (same one-shot boundary as
        # /v1/setup/complete's 409 guard). The status and preset reads the SPA
        # needs on both sides of that line stay public via _PUBLIC_EXACT, and
        # _setup_complete fails closed, so an unreadable setup state requires
        # auth.
        if self._is_pre_setup_public(request.method, path):
            return None

        if request.method == "OPTIONS":
            return None

        if path.startswith("/v1/"):
            # Resolve first without touching the session. A permission-denied
            # request is authenticated but is not eligible activity: refreshing
            # here would let rejected polling keep a session alive.
            user = self._get_user(request)
            if user is None:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required"},
                )

            principal = Principal.from_legacy_dict(user)
            request.state.principal = principal

            if principal.is_admin and self._is_chat(path):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": "Admin account cannot use chat. Use your daily user account."
                    },
                )

            # Persona-level feedback aggregates raw entries across all
            # workspaces using that persona. A normal workspace member may not
            # inspect other workspaces' user ids, comments, or identifiers.
            # Keep the aggregate endpoint available to operators only.
            if (
                request.method == "GET"
                and path.startswith("/v1/workspaces/persona-templates/")
                and path.endswith("/feedback")
                and not principal.is_admin
            ):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Admin permission required for persona-wide feedback"},
                )

            denial_detail = self._permission_denial(request, user, principal)
            if denial_detail is not None:
                return JSONResponse(
                    status_code=403,
                    content={"detail": denial_detail},
                )

            # Touch only after the request has passed the authentication and
            # middleware authorization boundary. WebSocket handshakes use the
            # same server-side decision directly in routes.ws.
            session_id = getattr(request.state, "session_id", None)
            if (
                self._is_eligible_activity(request)
                and session_id is not None
                and not auth_routes.refresh_session_activity(session_id)
            ):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required"},
                )

        return None

    @staticmethod
    def _is_pre_setup_route(method: str, path: str) -> bool:
        return any(
            _matches_public_prefix(path, p) for p in _PRE_SETUP_PUBLIC_PREFIXES
        ) or _public_pre_setup_route(method, path)

    def _is_pre_setup_public(self, method: str, path: str) -> bool:
        return self._is_pre_setup_route(method, path) and not self._setup_complete()

    async def _is_pre_setup_public_async(self, method: str, path: str) -> bool:
        """``_is_pre_setup_public`` for the PostgreSQL tier's async path.

        Reading whether setup is done is store work, so it runs off the event
        loop; only the paths that can be public before setup pay for it.
        """
        if not self._is_pre_setup_route(method, path):
            return False
        return not await stores.run_blocking_store_call(self._setup_complete)

    def _setup_complete(self) -> bool:
        try:
            return bool(setup_routes._is_setup_complete())
        except Exception:
            # Fail closed: if setup state can't be read, require auth.
            logger.warning("setup state unreadable; treating setup as complete", exc_info=True)
            return True

    async def _get_user_async(
        self, request: Request, *, refresh_activity: bool = False
    ) -> dict[str, Any] | None:
        authorization = request.headers.get("Authorization")
        session_id = _session_id(request.cookies, authorization)
        user = await resolve_principal_async(
            request.cookies,
            authorization,
            refresh_activity=refresh_activity,
        )
        if user is not None:
            request.state.session_id = session_id
            return user
        request.state.session_id = None
        if _matches_public_prefix(request.url.path, _VOICE_PREFIX):
            try:
                return await stores.run_blocking_store_call(
                    lambda: voice_identity.principal_for(authorization)
                )
            except Exception:
                # Same as a session that cannot be resolved: refuse, don't 500.
                logger.warning("voice device credential check failed", exc_info=True)
                return None
        return None

    def _get_user(
        self, request: Request, *, refresh_activity: bool = False
    ) -> dict[str, Any] | None:
        authorization = request.headers.get("Authorization")
        session_id = _session_id(request.cookies, authorization)
        user = resolve_principal(
            request.cookies,
            authorization,
            refresh_activity=refresh_activity,
        )
        if user is not None:
            # Keep the source explicit so a voice credential on /v1/voice/*
            # is not mistaken for an opaque session that must be touched.
            request.state.session_id = session_id
            return user
        request.state.session_id = None
        # Scoped to the voice prefix on purpose. Resolving the device
        # credential for every path would make one key a second way into the
        # whole API; here it opens the surface it was issued for and nothing
        # else, and a caller holding it still gets that account's own
        # authorization for everything downstream.
        if _matches_public_prefix(request.url.path, _VOICE_PREFIX):
            return voice_identity.principal_for(authorization)
        return None

    def _is_eligible_activity(self, request: Request) -> bool:
        """Only an authenticated API request, not a health probe, slides idle expiry.

        ``whoami`` is used by SPA startup and restoration and is deliberately
        observational. CORS preflight is bypassed before this point, while
        WebSocket handshakes opt in explicitly in ``routes.ws``.
        """
        return (
            request.method not in {"OPTIONS", "HEAD"}
            and request.url.path not in auth_routes._SESSION_ACTIVITY_EXCLUDED_PATHS
        )

    def _is_chat(self, path: str) -> bool:
        return any(path.startswith(p) for p in _ADMIN_CHAT_BLOCKED)

    def _required_permission(self, request: Request) -> str | None:
        # The single policy table and its reviewed carve-outs live in
        # services/authorization.py beside the browser contract; the
        # middleware and /v1/auth/capabilities must never drift apart (#373).
        return authorization.required_permission(request.method, request.url.path)

    def _extract_task_selector(self, request: Request) -> tuple[bool, str | None, str | None]:
        """Extract an explicit task selector from header, query, or task path.

        Returns ``(has_selector, task_id, error_reason)``. Conflicting or empty
        selectors fail closed rather than falling back to session-wide grants.
        """
        candidates: list[str] = []
        has_selector = False

        if "x-task-id" in request.headers:
            has_selector = True
            header_val = request.headers.get("x-task-id", "").strip()
            if not header_val:
                return True, None, "empty_task_id"
            candidates.append(header_val)

        if "task_id" in request.query_params:
            has_selector = True
            query_vals = request.query_params.getlist("task_id")
            if len(query_vals) != 1 or not query_vals[0].strip():
                return True, None, "empty_task_id"
            candidates.append(query_vals[0].strip())

        path_match = _TASK_PATH_RE.match(request.url.path)
        if path_match is not None:
            has_selector = True
            path_task = path_match.group("task_id").strip()
            if not path_task:
                return True, None, "empty_task_id"
            candidates.append(path_task)

        if not has_selector:
            return False, None, None
        unique = set(candidates)
        if len(unique) != 1:
            return True, None, "conflicting_task_id"
        return True, candidates[0], None

    def _permission_denial(
        self,
        request: Request,
        user: Mapping[str, Any],
        principal: Principal,
    ) -> str | None:
        """Return a 403 detail string when permission/task-elevation fails, else None (#1239)."""
        # SECURITY-REVIEW: Break-glass admin bypasses elevation; all other
        # principals must satisfy assigned + task-scoped elevation checks.
        required_perm = self._required_permission(request)
        if not required_perm or principal.is_admin:
            return None
        default_detail = f"Permission '{required_perm}' required. Elevate to proceed."

        has_selector, req_task_id, selector_error = self._extract_task_selector(request)
        if has_selector:
            if selector_error is not None or req_task_id is None:
                log_audit(
                    "elevation_scope_denied",
                    principal.audit_label(),
                    target="invalid-task-selector",
                    detail={"permission": required_perm, "reason": selector_error or "invalid"},
                    severity="warning",
                )
                return default_detail

            verified, reason = auth_routes.verify_task_elevation(user, req_task_id, required_perm)
            if not (verified and principal.has_permission(required_perm, task_id=req_task_id)):
                log_audit(
                    "elevation_scope_denied",
                    principal.audit_label(),
                    target=req_task_id,
                    detail={"permission": required_perm, "reason": reason},
                    severity="warning",
                )
                return default_detail
            return None

        if self._check_permission(principal, required_perm):
            return None

        # If the principal holds a canonical task-bound grant covering this
        # permission, record the missing task selector in the audit trail.
        task_grants = user.get("elevated_task_grants", {})
        if isinstance(task_grants, Mapping) and any(
            required_perm in perms for perms in task_grants.values() if isinstance(perms, list)
        ):
            log_audit(
                "elevation_scope_denied",
                principal.audit_label(),
                target="missing-task-id",
                detail={"permission": required_perm, "reason": "missing_task_id"},
                severity="warning",
            )
        return default_detail

    def _check_permission(
        self,
        user: Principal | Mapping[str, Any],
        perm: str,
        *,
        task_id: str | None = None,
    ) -> bool:
        return principal_has_permission(user, perm, task_id=task_id)
