"""#2315 — the live OIDC auth selector on the server's canonical auth path.

The demo cookie backend is quarantined by construction: no Settings shape can
make ``build_auth_providers`` return one. The JWT backend is selected by
configuration, maps its identity onto the canonical ``Principal``, and the
API-key index classifies its own credentials before the issuer sees them.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request

from maistro.config.settings import Settings
from maistro.protocols.auth import AuthError
from maistro.security.auth_cookie import CookieAuthProvider
from maistro.security.auth_demo_cookie import DemoCookieAuthProvider
from maistro.security.auth_jwt import JWTAuthProvider
from maistro_server.api import auth as auth_module
from maistro_server.api.auth import (
    auth_enabled,
    build_auth_providers,
    resolve_principal,
    verify_api_key,
)


@pytest.fixture(autouse=True)
def _reset_providers() -> None:
    # The chain cache is module-private state; tests clear it directly rather
    # than shipping a production helper no production code calls.
    auth_module._PROVIDER_CHAINS.clear()


def _bare_request(cookie: str | None = None) -> Request:
    from types import SimpleNamespace

    from maistro.users.store import InMemoryUserStore

    headers = [(b"cookie", cookie.encode())] if cookie else []
    request = Request({"type": "http", "headers": headers})
    # Canonical identity resolution reads the container's User store off the
    # app state; the stub mirrors the production wiring.
    request.scope["app"] = SimpleNamespace(state=SimpleNamespace(user_store=InMemoryUserStore()))
    return request


def _jwt_settings(auth_session_cookie: str | None = None) -> Settings:
    kwargs: dict[str, Any] = {
        "api_keys": ["ops:index-secret"],
        "auth_jwks_url": "https://idp.example/jwks",
        "auth_jwt_issuer": "https://idp.example",
        "auth_jwt_audience": "maistro-api",
    }
    if auth_session_cookie is not None:
        kwargs["auth_session_cookie"] = auth_session_cookie
    return Settings(**kwargs)


def _creds(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _fake_decode(claims: dict[str, object]):
    async def decode(token: str) -> dict[str, object]:
        return claims

    return decode


def _fake_decode_per_token(claims_by_token: dict[str, dict[str, object]]):
    """An issuer that vouches for named credentials and rejects every other.

    ``_fake_decode`` answers any token with one identity, which cannot express
    the #2315 precedence probe: the bearer has to be judged — and refused — on
    its own merits while the session cookie still names its holder.
    """

    async def decode(token: str) -> dict[str, object]:
        claims = claims_by_token.get(token)
        if claims is None:
            raise AuthError(f"signature verification failed for {token!r}")
        return claims

    return decode


# --- selection ---------------------------------------------------------------


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-4")
def test_no_oidc_configuration_selects_nothing() -> None:
    assert build_auth_providers(Settings(api_keys=["ops:s"])) == []
    assert build_auth_providers(Settings(auth_jwks_url="https://idp/jwks")) == []
    # An issuer without an audience is not a usable OIDC selection: every JWT
    # must be validated against both.
    assert (
        build_auth_providers(
            Settings(auth_jwks_url="https://idp/jwks", auth_jwt_issuer="https://idp")
        )
        == []
    )


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-4")
def test_jwt_configuration_selects_the_jwt_backend() -> None:
    chain = build_auth_providers(_jwt_settings())
    assert len(chain) == 1
    assert isinstance(chain[0], JWTAuthProvider)


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-4")
def test_cookie_name_wraps_the_jwt_backend_for_bff_deployments() -> None:
    chain = build_auth_providers(_jwt_settings(auth_session_cookie="maistro_session"))
    assert isinstance(chain[0], CookieAuthProvider)
    assert isinstance(chain[1], JWTAuthProvider)


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-4")
def test_demo_cookie_backend_is_never_selected() -> None:
    """Every selector outcome — with and without cookie auth — excludes the
    demo session backend: quarantine is structural, not a convention."""
    for settings in (
        _jwt_settings(),
        _jwt_settings(auth_session_cookie="maistro_session"),
        _jwt_settings(auth_session_cookie="demo_session"),
        Settings(api_keys=[]),
    ):
        chain = build_auth_providers(settings)
        assert not any(isinstance(p, DemoCookieAuthProvider) for p in chain)


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-4")
def test_provider_chain_is_cached_per_configuration() -> None:
    settings = _jwt_settings()
    first = build_auth_providers(settings)
    assert build_auth_providers(settings) is first
    assert build_auth_providers(_jwt_settings(auth_session_cookie="c")) is not first
    auth_module._PROVIDER_CHAINS.clear()
    assert build_auth_providers(settings) is not first


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-4")
def test_auth_enabled_covers_all_production_backends() -> None:
    assert auth_enabled(Settings(api_keys=["ops:s"])) is True
    assert auth_enabled(Settings(admin_api_keys=["ops:s"])) is True
    assert auth_enabled(_jwt_settings()) is True
    assert auth_enabled(Settings(api_keys=[], admin_api_keys=[])) is False


# --- identity mapping --------------------------------------------------------


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-5")
async def test_jwt_claims_map_onto_the_canonical_principal() -> None:
    settings = _jwt_settings()
    (provider,) = build_auth_providers(settings)
    provider._decode_token = _fake_decode(  # type: ignore[method-assign]
        {
            "sub": "alice@idp.example",
            "preferred_username": "alice",
            "realm_access": {"roles": ["admin"]},
        }
    )
    principal = await resolve_principal("jwt-token", settings)
    assert principal is not None
    assert principal.user_id == "alice@idp.example"
    assert principal.username == "alice"
    # The issuer's signed role claim is the authority statement; the implicit
    # user role keeps the every-authenticated-caller baseline.
    assert principal.roles == frozenset({"admin", "user"})


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-5")
async def test_invalid_jwt_credential_fails_without_falling_through() -> None:
    """A credential the issuer rejects must not re-enter the key index it
    already missed — the answer is no identity, not a second opinion."""
    settings = _jwt_settings()
    principal = await resolve_principal("index-secret", settings)
    # The index credential resolves statically (first), never via the issuer.
    assert principal is not None and principal.user_id == "ops"
    unknown = await resolve_principal("garbage-token", settings)
    assert unknown is None


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-5")
async def test_verify_api_key_returns_the_jwt_identity() -> None:
    settings = _jwt_settings()
    (provider,) = build_auth_providers(settings)
    provider._decode_token = _fake_decode(  # type: ignore[method-assign]
        {"sub": "bob", "realm_access": {"roles": ["user"]}}
    )
    principal = await verify_api_key(_bare_request(), _creds("jwt"), settings)
    assert principal is not None
    assert principal.user_id == "bob"


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-5")
async def test_verify_api_key_index_credentials_short_circuit() -> None:
    """Configured keys keep authenticating beside a live issuer — the index
    classifies its own credentials before the provider chain runs."""
    settings = _jwt_settings()
    principal = await verify_api_key(_bare_request(), _creds("index-secret"), settings)
    assert principal is not None
    assert principal.user_id == "ops"
    assert principal.is_admin is False


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-5")
async def test_verify_api_key_rejects_issuer_rejected_credentials_with_401() -> None:
    settings = _jwt_settings()
    with pytest.raises(HTTPException) as raised:
        await verify_api_key(_bare_request(), _creds("not-a-valid-jwt"), settings)
    assert raised.value.status_code == 401


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-5")
async def test_verify_api_key_accepts_session_cookie_credentials() -> None:
    """BFF deployments authenticate the HttpOnly cookie through the same
    canonical dependency — no second auth path."""
    settings = _jwt_settings(auth_session_cookie="maistro_session")
    cookie_provider, jwt_provider = build_auth_providers(settings)
    jwt_provider._decode_token = _fake_decode(  # type: ignore[method-assign]
        {"sub": "carol", "realm_access": {"roles": []}}
    )
    principal = await verify_api_key(
        _bare_request(cookie="maistro_session=cookie-jwt"), None, settings
    )
    assert principal is not None
    assert principal.user_id == "carol"
    assert cookie_provider is not None


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-5")
async def test_jwt_only_deployment_never_yields_the_dev_principal() -> None:
    """A configured issuer means auth is ON: an anonymous caller is refused,
    and the auth-disabled sentinel has no jurisdiction."""
    settings = Settings(
        api_keys=[],
        admin_api_keys=[],
        auth_jwks_url="https://idp.example/jwks",
        auth_jwt_issuer="https://idp.example",
        auth_jwt_audience="maistro-api",
    )
    (provider,) = build_auth_providers(settings)
    provider._decode_token = _fake_decode({"sub": "dan"})  # type: ignore[method-assign]
    principal = await verify_api_key(_bare_request(), _creds("jwt"), settings)
    assert principal is not None and principal.user_id == "dan"
    with pytest.raises(HTTPException) as raised:
        await verify_api_key(_bare_request(), None, settings)
    assert raised.value.status_code == 401
    assert await resolve_principal("", settings) is None


# #2315 — an ambient cookie must not shadow a credential the caller named.
#
# Executed probe from the review round, reproduced here so it stays closed:
# the chain was [CookieAuthProvider, JWTAuthProvider] and the cookie provider
# ignores its ``authorization`` argument, so a POST carrying both an
# ``Authorization`` header and the victim's session cookie authenticated as
# the cookie's principal. ``Bearer <alice jwt>`` answered carol/admin, and
# ``Bearer garbage`` answered carol/admin too — the issuer was never consulted
# on either. That falsified the premise the CSRF gate rests on (auth.py: "a
# caller presenting its own credential is not riding the cookie"): any
# throwaway header opened the gate, and the cookie walked through it.


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-6")
async def test_presented_bearer_is_answered_by_the_issuer_not_the_cookie() -> None:
    settings = _jwt_settings(auth_session_cookie="maistro_session")
    cookie_provider, jwt_provider = build_auth_providers(settings)
    jwt_provider._decode_token = _fake_decode_per_token(  # type: ignore[method-assign]
        {"alice-jwt": {"sub": "alice", "realm_access": {"roles": ["user"]}}}
    )
    assert isinstance(cookie_provider, CookieAuthProvider)

    principal = await verify_api_key(
        _bare_request(cookie="maistro_session=carol-jwt"), _creds("alice-jwt"), settings
    )
    assert principal is not None
    assert principal.user_id == "alice"
    assert principal.is_admin is False


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-113026-c5ef/AC-6")
async def test_issuer_rejected_bearer_does_not_become_the_cookie_identity() -> None:
    """Garbage bearer + ambient admin cookie is a 401, not an admin principal."""
    settings = _jwt_settings(auth_session_cookie="maistro_session")
    (_cookie_provider, jwt_provider) = build_auth_providers(settings)
    jwt_provider._decode_token = _fake_decode_per_token(  # type: ignore[method-assign]
        {
            "alice-jwt": {"sub": "alice", "realm_access": {"roles": ["user"]}},
            # The victim's session is live: the only reason it must not answer
            # here is that the caller named a different credential.
            "carol-admin-jwt": {"sub": "carol", "realm_access": {"roles": ["admin"]}},
        }
    )

    with pytest.raises(HTTPException) as raised:
        await verify_api_key(
            _bare_request(cookie="maistro_session=carol-admin-jwt"), _creds("garbage"), settings
        )
    assert raised.value.status_code == 401
    # The same answer through the resolver the WS handshake and the rate-limit
    # bucket use: no identity, and never the ambient one.
    assert (
        await resolve_principal(
            "garbage", settings, headers={"cookie": "maistro_session=carol-admin-jwt"}
        )
        is None
    )


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-113026-c5ef/AC-6")
async def test_cookie_answers_only_a_caller_that_named_no_bearer() -> None:
    """Suppressing the ambient backend must not disable the BFF surface."""
    settings = _jwt_settings(auth_session_cookie="maistro_session")
    (_cookie_provider, jwt_provider) = build_auth_providers(settings)
    jwt_provider._decode_token = _fake_decode_per_token(  # type: ignore[method-assign]
        {"carol-jwt": {"sub": "carol", "realm_access": {"roles": ["admin"]}}}
    )

    cookie_only = await verify_api_key(
        _bare_request(cookie="maistro_session=carol-jwt"), None, settings
    )
    assert cookie_only is not None and cookie_only.user_id == "carol"
    assert cookie_only.is_admin is True
    # An empty token names no credential, so the session surface still answers.
    resolved = await resolve_principal(
        "", settings, headers={"cookie": "maistro_session=carol-jwt"}
    )
    assert resolved is not None and resolved.user_id == "carol"
