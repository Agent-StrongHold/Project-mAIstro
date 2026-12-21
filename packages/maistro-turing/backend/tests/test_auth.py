from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from maistro.auth import Scope, ServiceKeyRegistry
from maistro.identity import Principal

from ..middleware.auth import (
    TuringAuthMiddleware,
    require_admin,
    require_turing_scope,
    require_user,
    require_user_or_turing_scope,
)
from ..routes import auth as auth_routes


def test_health_is_public(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_readiness_reports_the_configured_service_identity(client):
    r = client.get("/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service_identity"] == "turing-internal"


def test_readiness_reports_unavailable_without_a_governed_identity(client):
    from maistro.auth import ServiceKeyRegistry

    from ..main import app

    # Starlette's State is a dict-backed store: monkeypatch.setattr cannot
    # restore State attributes — the locked pytest records their old value
    # from the instance __dict__ (which never holds State keys), so its
    # teardown deletes instead of restoring. Drive the seam with plain
    # assignment and restore the exact prior registry explicitly.
    original = getattr(app.state, "turing_service_registry", None)
    app.state.turing_service_registry = ServiceKeyRegistry()
    try:
        r = client.get("/health/ready")
    finally:
        app.state.turing_service_registry = original
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "unavailable"
    assert "not configured" in body["reason"]
    # The reason names configuration state, never key material.
    assert "test-turing-service-key" not in body["reason"]


def test_retired_default_credential_cannot_authenticate(client):
    # The key this deployment used to ship as a built-in fallback must be
    # rejected on the wire when it is not the explicitly configured key.
    retired = "sk-svc-turing-dev-" + "internal"
    r = client.get("/v1/state/snapshot", headers={"X-Service-Key": retired})
    assert r.status_code == 401
    r = client.get("/v1/state/snapshot", headers={"Authorization": f"Bearer {retired}"})
    assert r.status_code == 401


def test_unauthenticated_v1_rejected(client):
    r = client.get("/v1/state/snapshot")
    assert r.status_code == 401


def test_login_and_whoami(authed_client):
    r = authed_client.get("/v1/auth/whoami")
    assert r.status_code == 200
    body = r.json()
    assert body["authenticated"] is True
    assert body["role"] == "user"


def test_bad_credentials(client):
    r = client.post("/v1/auth/login", json={"username": "testuser", "password": "wrong"})
    assert r.status_code == 401


def test_service_key_authenticates(turing_service_client):
    # Service key is not a human session, so whoami reports unauthenticated user
    # but the request itself is not 401 (it carries a valid service identity).
    r = turing_service_client.get("/v1/auth/whoami")
    assert r.status_code == 200
    assert r.json()["authenticated"] is False


def test_app_uses_injected_canonical_security_composition() -> None:
    from maistro.security.composition import build_canonical_security_dependencies

    from ..main import create_app
    from ..security import TuringInboundSecurity
    from ..state import get_state

    dependencies = build_canonical_security_dependencies()
    security = TuringInboundSecurity(
        warden=dependencies.warden,
        audit_log=dependencies.audit_log,
    )
    isolated_app = create_app(inbound_security=security)

    assert isolated_app.state.turing_security is security
    assert get_state().inbound_security is security


def test_backend_startup_requires_service_key(monkeypatch):
    """An unset key must fail startup instead of enabling a public credential."""
    from ..config import build_registry
    from ..main import create_app

    monkeypatch.delenv("TURING_SERVICE_KEY", raising=False)
    build_registry.cache_clear()

    with pytest.raises(RuntimeError, match="TURING_SERVICE_KEY must be set"):
        create_app()


def test_middleware_options_bypass_public_and_v1_lanes(
    client: Any, authed_client: Any, turing_service_client: Any
) -> None:
    # OPTIONS bypasses auth middleware even on /v1/; GET (< "OPTIONS") and POST (> "OPTIONS") do not
    r_opt = client.options("/v1/state/snapshot")
    assert r_opt.status_code != 401
    assert client.get("/v1/state/snapshot").status_code == 401
    assert client.post("/v1/feed", json={"content": "hi"}).status_code == 401

    # Non-/v1/ route is not blocked with 401 by the middleware
    assert client.get("/nonexistent-public-probe").status_code == 404

    # Both human-only and service-only lanes pass /v1/
    assert authed_client.get("/v1/state/snapshot").status_code == 200
    assert turing_service_client.get("/v1/feed").status_code == 200


def test_middleware_bearer_session_cookie_precedence_and_service_error_logging(
    client: Any,
    authed_client: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_id = authed_client.cookies.get("turing_session")
    assert session_id

    # Bearer <session_id> authenticates as human on protected /v1/ without cookie (kills auth[7:] -> 6/8)
    r_bearer = client.get(
        "/v1/state/snapshot",
        headers={"Authorization": f"Bearer {session_id}"},
    )
    assert r_bearer.status_code == 200

    # Cookie takes precedence over an invalid Authorization header on protected /v1/ (kills if not session_id)
    r_cookie = authed_client.get(
        "/v1/state/snapshot",
        headers={"Authorization": "Bearer totally-invalid-token"},
    )
    assert r_cookie.status_code == 200

    # Non-Bearer header and Bearer sk-svc- header must never be passed to get_current_user
    mw = TuringAuthMiddleware(app=lambda *a, **k: None, registry=ServiceKeyRegistry())
    seen_sessions: list[str] = []
    monkeypatch.setattr(
        auth_routes, "get_current_user", lambda sid: seen_sessions.append(sid) or None
    )
    req_basic = SimpleNamespace(cookies={}, headers={"Authorization": f"Basic  {session_id}"})
    assert mw._get_user(req_basic) is None  # type: ignore[arg-type]
    req_svc = SimpleNamespace(cookies={}, headers={"Authorization": "Bearer sk-svc-anything"})
    assert mw._get_user(req_svc) is None  # type: ignore[arg-type]
    assert seen_sessions == []

    # _get_service logs with exc_info=True and returns None when provider raises
    def _boom(_headers: dict[str, str]) -> None:
        raise RuntimeError("key backend down")

    mw._provider.authenticate = _boom  # type: ignore[method-assign]
    req_err = SimpleNamespace(headers={"X-Service-Key": "sk-svc-test"})
    with caplog.at_level(logging.WARNING, logger="turing.auth_middleware"):
        assert mw._get_service(req_err) is None  # type: ignore[arg-type]
    assert any(
        "service key authentication error" in rec.message and rec.exc_info not in (None, False)
        for rec in caplog.records
    )


def test_auth_dependencies_exact_status_codes_and_scopes() -> None:
    user_p = Principal(user_id="u1", username="u1", roles=("user",))
    admin_p = Principal(user_id="a1", username="a1", roles=("admin",))

    req_none = SimpleNamespace(state=SimpleNamespace(principal=None, service=None))
    req_user = SimpleNamespace(state=SimpleNamespace(principal=user_p, service=None))
    req_admin = SimpleNamespace(state=SimpleNamespace(principal=admin_p, service=None))

    assert require_user(req_user) is user_p  # type: ignore[arg-type]
    with pytest.raises(HTTPException) as exc_u:
        require_user(req_none)  # type: ignore[arg-type]
    assert exc_u.value.status_code == 401

    assert require_admin(req_admin) is admin_p  # type: ignore[arg-type]
    with pytest.raises(HTTPException) as exc_a:
        require_admin(req_user)  # type: ignore[arg-type]
    assert exc_a.value.status_code == 403

    svc_has = SimpleNamespace(has_scope=lambda s: s == Scope.TURING_VAULT_READ)
    svc_lacks = SimpleNamespace(has_scope=lambda _s: False)
    req_svc_ok = SimpleNamespace(state=SimpleNamespace(principal=None, service=svc_has))
    req_svc_bad = SimpleNamespace(state=SimpleNamespace(principal=None, service=svc_lacks))

    dep_either = require_user_or_turing_scope(Scope.TURING_VAULT_READ)
    assert dep_either(req_user) is user_p
    assert dep_either(req_svc_ok) is svc_has
    with pytest.raises(HTTPException) as exc_e401:
        dep_either(req_none)
    assert exc_e401.value.status_code == 401
    with pytest.raises(HTTPException) as exc_e403:
        dep_either(req_svc_bad)
    assert exc_e403.value.status_code == 403

    dep_svc = require_turing_scope(Scope.TURING_VAULT_READ)
    assert dep_svc(req_svc_ok) is svc_has
    with pytest.raises(HTTPException) as exc_s401:
        dep_svc(req_none)
    assert exc_s401.value.status_code == 401
    with pytest.raises(HTTPException) as exc_s403:
        dep_svc(req_svc_bad)
    assert exc_s403.value.status_code == 403


def test_login_cookie_max_age_is_seven_days_and_token_is_256_bit(client: Any) -> None:
    r = client.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    assert r.status_code == 200
    set_cookie = r.headers.get("set-cookie", "")
    assert "Max-Age=604800" in set_cookie
    session_id = r.cookies.get("turing_session")
    assert session_id is not None
    # token_urlsafe(32) encodes 32 random bytes -> exactly 43 base64url chars (31->42, 33->44)
    assert len(session_id) == 43

    # Unauthenticated POST (> "OPTIONS") must be rejected by middleware with 401 before routing (not 404)
    client.cookies.clear()
    unauth = client.post("/v1/nonexistent-protected-path")
    assert unauth.status_code == 401
