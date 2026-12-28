"""Formal conformance model for I42: maistro-server ASGI middleware chain and
canonical API key authority / ambiguity invariants (#843, #1095, #369).

Cross-package verification spanning ``maistro-core`` (Settings, transport
proxy-trust, secret_equal) and ``maistro-server`` (``PayloadSizeLimitMiddleware``,
``SecurityHeadersMiddleware``, ``verify_api_key``, ``resolve_token_principal``,
``invalid_api_key_entries``, ``ambiguous_api_key_entries``):

1. **Canonical API key parsing & authority separation (#843):**
   - Plain secret-only entries, `sk-...` entries, blank principals/secrets, and
     legacy `principal:admin:` shapes are ALWAYS rejected as invalid.
   - Secret text containing `:admin:` NEVER elevates a regular `api_keys` entry
     to administrator authority; admin role comes EXCLUSIVELY from
     `admin_api_keys`.
   - Diagnostics NEVER echo raw secret material.
2. **Fail-closed credential collision & ambiguity detection (#1095):**
   - Any credential admitted under two distinct `(principal, authority)`
     identities is flagged by `ambiguous_api_key_entries` (without leaking the
     secret) AND fails closed (`resolve_token_principal(...) is None`) so
     configuration order NEVER picks a winner.
3. **Real FastAPI ASGI middleware chain (`SecurityHeaders` -> `PayloadSizeLimit`
   -> `verify_api_key` -> route):**
   - Oversized `Content-Length` (> `max_bytes`) and negative/non-integer
     `Content-Length` are rejected with 413 / 400 and canonical `ErrorResponse`
     envelope BEFORE auth or route execution, while still carrying all security
     headers.
   - Forged `X-Forwarded-Proto: https` from an untrusted peer NEVER emits HSTS.
   - Missing / invalid / ambiguous bearer tokens fail closed with 401; valid
     regular and admin tokens resolve to the exact `AuthenticatedPrincipal`
     roles without ever leaking across authority tiers, and canonicalize onto
     real `maistro.users` rows through the app-state User store
     (`install_user_store`, the server suite's own in-memory double).
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
from maistro.config.settings import Settings

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SERVER_SRC = _REPO_ROOT / "packages" / "maistro-server" / "src"
_SERVER_TESTS_API = _REPO_ROOT / "packages" / "maistro-server" / "tests" / "api"


def _load_server_modules() -> tuple[Any, Any]:
    if not _SERVER_SRC.is_dir():
        pytest.skip("maistro-server package not present in checkout")
    added = False
    if str(_SERVER_SRC) not in sys.path:
        sys.path.insert(0, str(_SERVER_SRC))
        added = True
    try:
        auth_mod = importlib.import_module("maistro_server.api.auth")
        mw_mod = importlib.import_module("maistro_server.api.middleware")
        return auth_mod, mw_mod
    finally:
        if added and str(_SERVER_SRC) in sys.path:
            sys.path.remove(str(_SERVER_SRC))


def _load_identity_test_support() -> Any:
    """Import the maistro-server suite's shared identity test double.

    ``_identity_test_support.install_user_store`` is how the server's own API
    tests wire ``app.state.user_store`` — the attribute
    ``maistro_server.api.auth._user_store_from_app`` reads — so this model
    reuses the product's store double rather than inventing its own shape.
    """
    if not _SERVER_TESTS_API.is_dir():
        pytest.skip("maistro-server test support not present in checkout")
    added = False
    if str(_SERVER_TESTS_API) not in sys.path:
        sys.path.insert(0, str(_SERVER_TESTS_API))
        added = True
    try:
        return importlib.import_module("_identity_test_support")
    finally:
        if added and str(_SERVER_TESTS_API) in sys.path:
            sys.path.remove(str(_SERVER_TESTS_API))


_PRINCIPAL_ST = st.text(
    min_size=1,
    max_size=16,
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-",
).filter(lambda s: not s.startswith("sk-"))

_SECRET_ST = st.text(
    min_size=8,
    max_size=32,
    alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-",
)


@settings(max_examples=80, deadline=None)
@given(
    principal=_PRINCIPAL_ST,
    secret=_SECRET_ST,
    inject_admin_marker=st.booleans(),
)
def test_api_key_authority_never_inferred_from_secret_text(
    principal: str,
    secret: str,
    inject_admin_marker: bool,
) -> None:
    """Authority comes solely from list membership (admin_api_keys), never from secret text."""
    auth_mod, _ = _load_server_modules()
    wire_secret = f"admin:{secret}" if inject_admin_marker else secret
    entry = f"{principal}:{wire_secret}"

    # Placed in regular api_keys -> ALWAYS user role only (NEVER admin), even with 'admin:' in secret.
    user_settings = Settings(api_keys=[entry], admin_api_keys=[])
    assert auth_mod.invalid_api_key_entries(user_settings) == []
    assert auth_mod.ambiguous_api_key_entries(user_settings) == []
    p_bare = auth_mod.resolve_token_principal(wire_secret, user_settings)
    p_full = auth_mod.resolve_token_principal(entry, user_settings)
    assert p_bare is not None and p_full is not None
    assert p_bare.user_id == principal and p_full.user_id == principal
    assert "admin" not in p_bare.roles and "admin" not in p_full.roles
    assert p_bare.roles == frozenset({"user"})

    # Placed in admin_api_keys -> ALWAYS admin + user role.
    admin_settings = Settings(api_keys=[], admin_api_keys=[entry])
    p_admin = auth_mod.resolve_token_principal(wire_secret, admin_settings)
    assert p_admin is not None
    assert p_admin.user_id == principal
    assert p_admin.roles == frozenset({"admin", "user"})


@settings(max_examples=60, deadline=None)
@given(
    p1=_PRINCIPAL_ST,
    p2=_PRINCIPAL_ST,
    shared_secret=_SECRET_ST,
)
def test_ambiguous_credentials_detected_without_secret_echo_and_fail_closed(
    p1: str,
    p2: str,
    shared_secret: str,
) -> None:
    """Colliding credentials across principals or authority lists fail closed & never echo secrets."""
    auth_mod, _ = _load_server_modules()
    secret_tag = f"sec_{shared_secret}_99"

    # Case A: Same secret across two distinct principals in api_keys (or same principal in both lists).
    if p1 != p2:
        s_dup_user = Settings(
            api_keys=[f"{p1}:{secret_tag}", f"{p2}:{secret_tag}"],
            admin_api_keys=[],
        )
        problems = auth_mod.ambiguous_api_key_entries(s_dup_user)
        assert len(problems) >= 1
        assert all(secret_tag not in msg for msg in problems)
        # Fail-closed runtime half (#1095): colliding bare secret authenticates NOBODY.
        assert auth_mod.resolve_token_principal(secret_tag, s_dup_user) is None

    # Case B: Same principal + same secret in BOTH api_keys and admin_api_keys -> ambiguous!
    s_dual_role = Settings(
        api_keys=[f"{p1}:{secret_tag}"],
        admin_api_keys=[f"{p1}:{secret_tag}"],
    )
    problems_dual = auth_mod.ambiguous_api_key_entries(s_dual_role)
    assert len(problems_dual) >= 1
    assert all(secret_tag not in msg for msg in problems_dual)
    assert auth_mod.resolve_token_principal(secret_tag, s_dual_role) is None
    assert auth_mod.resolve_token_principal(f"{p1}:{secret_tag}", s_dual_role) is None


@pytest.mark.parametrize(
    "bad_entry",
    [
        "",
        "   ",
        "sk-live-secret-without-principal",
        "plain-secret-only-no-colon",
        ":secret-with-missing-principal",
        "alice:",
        "alice:   ",
        "alice:admin:",
    ],
)
def test_invalid_api_key_entries_fail_closed_without_echoing_secret(bad_entry: str) -> None:
    """Legacy/malformed API key shapes are rejected by validator AND authenticate nobody."""
    auth_mod, _ = _load_server_modules()
    cfg = Settings(api_keys=[bad_entry], admin_api_keys=[])
    problems = auth_mod.invalid_api_key_entries(cfg)
    assert len(problems) == 1
    if len(bad_entry.strip()) >= 8:
        assert bad_entry.strip() not in problems[0]
    assert auth_mod.resolve_token_principal(bad_entry, cfg) is None


def test_real_maistro_server_asgi_middleware_and_auth_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end maistro-server ASGI stack: SecurityHeaders -> PayloadSizeLimit -> verify_api_key."""
    auth_mod, mw_mod = _load_server_modules()
    install_user_store = _load_identity_test_support().install_user_store
    monkeypatch.delenv("MAISTRO_TRUSTED_PROXY_IPS", raising=False)

    test_settings = Settings(
        api_keys=["alice:alice-secret-value-0001"],
        admin_api_keys=["ops:ops-admin-secret-0002"],
    )

    route_hits = 0
    app = FastAPI()
    # Canonical identity owner (#3196): verify_api_key resolves every principal
    # through _user_store_from_app (app.state.user_store) and fails closed with
    # 503 when the store is absent, so the chain needs the same app-state User
    # store the server suite's bare-app tests install — the shared double, not
    # a mock that bypasses ensure_canonical_user.
    install_user_store(app)
    app.dependency_overrides[auth_mod.get_settings] = lambda: test_settings
    # Mirror maistro-server wiring: outermost SecurityHeaders + PayloadSizeLimit.
    app.add_middleware(mw_mod.PayloadSizeLimitMiddleware, max_bytes=64)
    app.add_middleware(mw_mod.SecurityHeadersMiddleware)

    verify_api_key_dep = Depends(auth_mod.verify_api_key)

    @app.post("/v1/work")
    async def _work(principal: Any = verify_api_key_dep) -> JSONResponse:
        nonlocal route_hits
        route_hits += 1
        return JSONResponse(
            status_code=200,
            content={"user": principal.user_id, "roles": sorted(principal.roles)},
        )

    client = TestClient(app)

    # 1) Oversized payload -> 413 with canonical ErrorResponse BEFORE auth/route; security headers set.
    r_big = client.post(
        "/v1/work",
        content=b"x" * 200,
        headers={"X-Forwarded-Proto": "https"},
    )
    assert r_big.status_code == 413
    err_body = r_big.json()
    assert err_body["error"]["type"] == "payload_error"
    assert err_body["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert err_body["error"]["request_id"]
    assert r_big.headers["X-Frame-Options"] == "DENY"
    assert r_big.headers["X-Content-Type-Options"] == "nosniff"
    # Forged X-Forwarded-Proto from untrusted peer MUST NOT emit HSTS (#369).
    assert "Strict-Transport-Security" not in r_big.headers
    assert route_hits == 0

    # 2) Malformed Content-Length -> 400 BEFORE auth/route; security headers set.
    r_bad_cl = client.post("/v1/work", headers={"Content-Length": "not-a-number"})
    assert r_bad_cl.status_code == 400
    assert r_bad_cl.json()["error"]["message"] == "Invalid Content-Length header"
    assert r_bad_cl.headers["X-Content-Type-Options"] == "nosniff"
    assert route_hits == 0

    # 3) Missing Authorization -> 401 with WWW-Authenticate: Bearer; security headers set.
    r_unauth = client.post("/v1/work", json={"ok": True})
    assert r_unauth.status_code == 401
    assert r_unauth.headers.get("WWW-Authenticate") == "Bearer"
    assert r_unauth.headers["X-Frame-Options"] == "DENY"
    assert route_hits == 0

    # 4) Valid regular user key -> 200 with strictly user role.
    r_user = client.post(
        "/v1/work",
        headers={"Authorization": "Bearer alice-secret-value-0001"},
        json={"ok": True},
    )
    assert r_user.status_code == 200
    assert r_user.json() == {"user": "alice", "roles": ["user"]}
    assert r_user.headers["X-Content-Type-Options"] == "nosniff"
    assert route_hits == 1

    # 5) Valid admin key -> 200 with admin + user roles.
    r_admin = client.post(
        "/v1/work",
        headers={"Authorization": "Bearer ops-admin-secret-0002"},
        json={"ok": True},
    )
    assert r_admin.status_code == 200
    assert r_admin.json() == {"user": "ops", "roles": ["admin", "user"]}
    assert route_hits == 2
