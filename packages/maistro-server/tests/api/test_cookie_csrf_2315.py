"""#2315 — the cookie-session CSRF gate on the REST auth dependency.

A BFF deployment authenticates REST calls through the HttpOnly session
cookie, which browsers attach to *any* request aimed at the server —
including ones a foreign page scripted. Before this gate, such a request
authenticated and executed (an executed probe returned 200 as an admin
principal with only ``Cookie`` + a hostile ``Origin``). The gate ports the
defense-in-depth variant ADR-070426-e9da chose for hive-conductor to the
new maistro-server cookie surface, per ADR-077's CSRF mandate and the
reconciliation ADR-113026-c5ef: a mutating request whose only credential is
the session cookie must carry ``X-Maistro-Request``, which a cross-site page
cannot attach without surviving the server's CORS preflight.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from _identity_test_support import install_user_store
from fastapi import FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from starlette.requests import Request

from maistro.config.settings import Settings, get_settings
from maistro.protocols.auth import AuthError
from maistro_server.api import auth as auth_module
from maistro_server.api.auth import (
    CSRF_HEADER_NAME,
    RequireAuth,
    build_auth_providers,
    verify_api_key,
)


def _creds(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


@pytest.fixture(autouse=True)
def _reset_providers() -> None:
    # The chain cache is module-private state; tests clear it directly rather
    # than shipping a production helper no production code calls.
    auth_module._PROVIDER_CHAINS.clear()


def _request(
    method: str = "GET",
    cookie: str | None = None,
    authorization: str | None = None,
    csrf: str | None = None,
    origin: str | None = None,
) -> Request:
    """A request scope with exactly the headers named, mirroring an attack.

    ``method`` is set explicitly: the gate is method-sensitive, and the
    default scope starlette builds for a bare test omits it (which reads as
    GET — the safe-method bypass the gate must keep).
    """
    headers: list[tuple[bytes, bytes]] = []
    if cookie:
        headers.append((b"cookie", cookie.encode()))
    if authorization:
        headers.append((b"authorization", authorization.encode()))
    if csrf:
        headers.append((CSRF_HEADER_NAME.lower().encode(), csrf.encode()))
    if origin:
        headers.append((b"origin", origin.encode()))
    scope = {"type": "http", "method": method, "headers": headers}
    # The canonical identity owner rides the app scope in production; a
    # fabricated attack request carries one too, so verify_api_key resolves
    # principals the way a wired deployment would.
    scope["app"] = install_user_store(SimpleNamespace(state=SimpleNamespace()))
    return Request(scope)


def _cookie_settings(**overrides: str) -> Settings:
    values = {
        "auth_jwks_url": "https://idp.example/jwks",
        "auth_jwt_issuer": "https://idp.example",
        "auth_jwt_audience": "maistro-api",
    }
    values.update(overrides)
    return Settings(api_keys=["ops:index-secret"], **values)


def _fake_decode(claims: dict[str, object]):
    async def decode(token: str) -> dict[str, object]:
        return claims

    return decode


def _arm_carol(settings: Settings) -> None:
    """Make the configured issuer vouch for ``carol`` (the victim principal)."""
    # The cookie-configured chain is [CookieAuthProvider, JWTAuthProvider];
    # the JWT provider is always last.
    (jwt_provider,) = [build_auth_providers(settings)[-1]]
    jwt_provider._decode_token = _fake_decode(  # type: ignore[method-assign]
        {"sub": "carol", "realm_access": {"roles": ["admin"]}}
    )


# --- the executed probe, refused --------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-1")
async def test_cookie_only_post_without_csrf_header_is_refused() -> None:
    """The finding's exact shape: POST riding only the session cookie.

    No Authorization header, no CSRF header, hostile Origin — this request
    used to authenticate as the victim and execute. The gate refuses it with
    403 before any provider runs.
    """
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_carol(settings)
    with pytest.raises(HTTPException) as raised:
        await verify_api_key(
            _request(
                method="POST",
                cookie="maistro_session=cookie-jwt",
                origin="https://evil.example",
            ),
            None,
            settings,
        )
    assert raised.value.status_code == 403
    assert CSRF_HEADER_NAME in raised.value.detail


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-2")
async def test_cookie_post_with_csrf_header_authenticates() -> None:
    """A same-site client sends the header by construction and gets through."""
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_carol(settings)
    principal = await verify_api_key(
        _request(
            method="POST",
            cookie="maistro_session=cookie-jwt",
            csrf="1",
            origin="https://app.example",
        ),
        None,
        settings,
    )
    assert principal is not None and principal.user_id == "carol"


# --- the shapes the gate must not touch -------------------------------------


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-3")
async def test_safe_method_with_cookie_is_not_gated() -> None:
    """ADR-077: safe methods do not require a CSRF token."""
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_carol(settings)
    principal = await verify_api_key(
        _request(method="GET", cookie="maistro_session=cookie-jwt"),
        None,
        settings,
    )
    assert principal is not None and principal.user_id == "carol"


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-3")
async def test_bearer_caller_is_never_gated() -> None:
    """A caller presenting its own credential is not riding the cookie."""
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_carol(settings)
    principal = await verify_api_key(
        _request(
            method="POST",
            cookie="maistro_session=cookie-jwt",
            authorization="Bearer index-secret",
        ),
        _creds("index-secret"),
        settings,
    )
    # The Authorization credential resolves through the index, ungated.
    assert principal is not None and principal.user_id == "ops"


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-3")
async def test_bearer_only_deployment_has_no_gate() -> None:
    """No configured cookie means no ambient credential, hence no gate.

    A cookie header on a bearer-only deployment names a cookie this server
    never reads for auth; the gate must stay invisible to deployments that
    did not opt into the session surface.
    """
    settings = _cookie_settings()
    principal = await verify_api_key(
        _request(method="POST", cookie="whatever=1"), _creds("index-secret"), settings
    )
    assert principal is not None and principal.user_id == "ops"


# --- end to end: the dependency inside a real ASGI app ----------------------


def _probe_app(settings: Settings) -> TestClient:
    """Mount the real auth dependency on a minimal mutating route.

    The unit tests above call ``verify_api_key`` directly; this client proves
    the gate fires through the actual Depends wiring an attacker's request
    would traverse, and that the route never sees the refused request.
    """
    app = FastAPI()
    install_user_store(app)

    @app.post("/v1/echo")
    async def echo(auth: RequireAuth) -> dict[str, str | None]:
        return {"authenticated_as": auth.user_id if auth else None}

    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-1")
def test_probe_cookie_post_is_403_through_the_real_dependency() -> None:
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_carol(settings)
    client = _probe_app(settings)
    r = client.post(
        "/v1/echo",
        headers={"Cookie": "maistro_session=cookie-jwt", "Origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert CSRF_HEADER_NAME in r.json()["detail"]


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-2")
def test_probe_cookie_post_with_header_authenticates() -> None:
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_carol(settings)
    client = _probe_app(settings)
    r = client.post(
        "/v1/echo",
        headers={
            "Cookie": "maistro_session=cookie-jwt",
            "Origin": "https://app.example",
            CSRF_HEADER_NAME: "1",
        },
    )
    assert r.status_code == 200
    assert r.json()["authenticated_as"] == "carol"


# --- the header-presence bypass: a throwaway credential must not ride the cookie
#
# The gate stood down whenever an ``Authorization`` header existed, and the
# provider chain then consulted ``CookieAuthProvider`` first — which ignores
# that header. The executed probe therefore authenticated a cookie-riding POST
# as the victim's admin principal with no ``X-Maistro-Request`` at all, just a
# bearer nobody issued. Both halves are pinned closed here: the gate keys on a
# *parsed bearer*, and a parsed bearer is judged by the issuer alone.


def _arm_issuer(settings: Settings, claims_by_token: dict[str, dict[str, object]]) -> None:
    """Vouch for named credentials only, so a refused bearer stays refused."""
    (jwt_provider,) = [build_auth_providers(settings)[-1]]

    async def decode(token: str) -> dict[str, object]:
        claims = claims_by_token.get(token)
        if claims is None:
            raise AuthError(f"signature verification failed for {token!r}")
        return claims

    jwt_provider._decode_token = decode  # type: ignore[method-assign]


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-6")
async def test_garbage_bearer_cannot_borrow_the_ambient_admin_identity() -> None:
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_issuer(settings, {"cookie-jwt": {"sub": "carol", "realm_access": {"roles": ["admin"]}}})
    with pytest.raises(HTTPException) as raised:
        await verify_api_key(
            _request(
                method="POST",
                cookie="maistro_session=cookie-jwt",
                authorization="Bearer garbage",
                origin="https://evil.example",
            ),
            _creds("garbage"),
            settings,
        )
    # 401 from the issuer's refusal, not 403 and — decisively — not carol/admin.
    assert raised.value.status_code == 401


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-6")
async def test_valid_bearer_identity_wins_over_the_cookie() -> None:
    """The caller's own credential is the answer; the cookie is never consulted."""
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_issuer(
        settings,
        {
            "alice-jwt": {"sub": "alice", "realm_access": {"roles": ["user"]}},
            "cookie-jwt": {"sub": "carol", "realm_access": {"roles": ["admin"]}},
        },
    )
    principal = await verify_api_key(
        _request(
            method="POST",
            cookie="maistro_session=cookie-jwt",
            authorization="Bearer alice-jwt",
        ),
        _creds("alice-jwt"),
        settings,
    )
    assert principal is not None and principal.user_id == "alice"
    assert principal.is_admin is False


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-1")
async def test_foreign_authorization_scheme_leaves_the_gate_up() -> None:
    """``Authorization: Basic`` is not a credential this server reads.

    Treating any header value as "the caller presented its own credential"
    was the bypass: the cookie remained the effective credential while the
    gate stepped aside. The gate now keys on the parsed bearer scheme.
    """
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_carol(settings)
    with pytest.raises(HTTPException) as raised:
        await verify_api_key(
            _request(
                method="POST",
                cookie="maistro_session=cookie-jwt",
                authorization="Basic dXNlcjpwYXNz",
                origin="https://evil.example",
            ),
            None,
            settings,
        )
    assert raised.value.status_code == 403
    assert CSRF_HEADER_NAME in raised.value.detail


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-6")
def test_probe_bearer_plus_cookie_post_never_reaches_the_route() -> None:
    """The same probe through the real ASGI dependency: no admin identity.

    ``Origin: https://evil.example`` plus the ambient cookie plus a bearer the
    issuer never signed. Before the fix the route answered 200 as carol/admin.
    """
    settings = _cookie_settings(auth_session_cookie="maistro_session")
    _arm_issuer(settings, {"cookie-jwt": {"sub": "carol", "realm_access": {"roles": ["admin"]}}})
    client = _probe_app(settings)
    r = client.post(
        "/v1/echo",
        headers={
            "Cookie": "maistro_session=cookie-jwt",
            "Authorization": "Bearer garbage",
            "Origin": "https://evil.example",
        },
    )
    assert r.status_code == 401
    assert "authenticated_as" not in r.json()
