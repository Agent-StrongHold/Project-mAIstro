"""Adversarial path-matching tests for AuthMiddleware (middleware/auth.py).

Two sibling-prefix-confusion bugs were found and fixed here:

1. ``_PUBLIC_PREFIXES`` used unguarded ``str.startswith()`` for
   ``"/v1/auth/login"`` and ``"/v1/auth/register"`` (no trailing "/"
   boundary). A sibling path that merely shared the prefix string (e.g.
   ``"/v1/auth/login-history"``) would silently bypass authentication
   entirely. Fixed via ``_matches_public_prefix`` (mirrors the analogous
   fix already applied to ``tools/sandbox/workspace.py``).
2. ``_required_permission`` exempted agent invoke from permission gating
   via a URL-name check — first ``"/invoke" in path`` (substring anywhere),
   then ``path.endswith("/invoke")``. Any future route choosing that suffix
   would have inherited a silent privilege bypass, and the route the
   exemption was written for (POST /v1/agents/{id}/invoke) no longer
   exists. The carve-out is now gone entirely (#403): elevation binds only
   to the capability identifiers in ``_PROTECTED_OPS``, never to URL
   naming, and the enumeration ratchet (scripts/check_enumerations.py)
   fails on any new mutating route that is neither scoped nor explicitly
   exempt.

These tests drive the real ``main:app`` + ``AuthMiddleware`` stack via
``TestClient``, matching this file's established convention (see
test_api.py, test_capabilities_settings.py) rather than an isolated
synthetic app.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import middleware.auth as auth_middleware
import pytest
from fastapi.testclient import TestClient
from main import app
from middleware.auth import (
    _PUBLIC_EXACT,
    _PUBLIC_PREFIXES,
    _PUBLIC_PREFIXES_LOOSE,
    AuthMiddleware,
    _is_public_oauth_route,
    _matches_public_prefix,
    _public_pre_setup_route,
    _session_id,
    origin_allowed,
)
from services.authorization import (
    _per_member_presentation_carveout,
    required_permission,
)
from starlette.responses import JSONResponse


def _login(username: str = "testuser", password: str = "testpass") -> TestClient:
    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, f"login failed: {r.text}"
    return c


def _user_client(tag: str, perms: list[str]) -> TestClient:
    """A logged-in TestClient for a fresh role="user" account holding exactly
    ``perms`` — no elevation. Module-level so both the permission matrix and
    the invoke-suffix regression locks share one seeding path."""
    from datetime import UTC, datetime

    import stores

    from maistro.security.passwords import hash_password

    uid = f"opsmatrix-{tag}"
    stores.users[uid] = stores.users._model_class(
        id=uid,
        username=uid,
        password_hash=hash_password("pw"),
        role="user",
        is_active=True,
        permissions=perms,
        created_at=datetime.now(UTC),
    )
    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"username": uid, "password": "pw"})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def temp_route() -> Iterator[object]:
    """Register a synthetic route on the live app, removed after the test.

    Lets tests exercise AuthMiddleware.dispatch's real routing decision for
    sibling paths that don't correspond to any real handler, without
    permanently polluting the shared `app` singleton other test modules
    also import. ``methods`` opts into non-GET registrations, e.g. to prove
    a hypothetical mutating route's suffix earns no middleware carve-out.
    """
    added: list[str] = []

    def _add(path: str, methods: tuple[str, ...] = ("GET",)) -> None:
        async def _handler() -> dict[str, bool]:
            return {"reached": True}

        app.add_api_route(path, _handler, methods=list(methods))
        # Ensure synthetic routes precede any SPA catch-all route when frontend/dist exists.
        route = app.router.routes.pop()
        app.router.routes.insert(0, route)
        added.append(path)

    yield _add

    app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) not in added]


class TestMatchesPublicPrefixBoundary:
    """Unit-level boundary grid for the helper itself."""

    @pytest.mark.parametrize(
        ("path", "prefix", "expected"),
        [
            ("/v1/setup/status", "/v1/setup/", True),
            ("/v1/setup/", "/v1/setup/", True),
            # The bare prefix itself (sans trailing slash) also matches —
            # mirrors workspace.py's _is_within_prefix, where the directory
            # root is "within" itself. No route is registered at exactly
            # this path, so it's not a security-relevant case either way.
            ("/v1/setup", "/v1/setup/", True),
            ("/v1/setupextra", "/v1/setup/", False),
            ("/health", "/health", True),
            ("/health/ready", "/health", True),
            ("/healthcheck-internal", "/health", False),
            ("/healthy", "/health", False),
            ("/v1/voice/intent", "/v1/voice/", True),
            ("/v1/voicemail", "/v1/voice/", False),
        ],
    )
    def test_boundary_grid(self, path: str, prefix: str, expected: bool) -> None:
        assert _matches_public_prefix(path, prefix) is expected


class TestSiblingPrefixConfusionRegressionLock:
    """Sibling routes that merely share a public-prefix string must still
    require auth — this is the live, exploitable half of the bug (only
    paths under /v1/ are auth-gated at all, so the bypass only mattered for
    /v1/auth/* siblings; /health siblings never reach the auth-gated branch
    since they aren't under /v1/, covered separately above)."""

    @pytest.mark.parametrize(
        "sibling_path",
        [
            "/v1/auth/login-history",
            "/v1/auth/loginXYZ",
            "/v1/auth/registerSomethingElse",
            "/v1/auth/registered",
        ],
    )
    def test_v1_auth_sibling_route_requires_auth(self, temp_route, sibling_path: str) -> None:
        temp_route(sibling_path)
        c = TestClient(app)
        r = c.get(sibling_path)
        assert r.status_code == 401
        assert r.json()["detail"] == "Authentication required"

    def test_legitimate_exact_login_path_still_bypasses(self) -> None:
        c = TestClient(app)
        # Public exact path bypasses auth — the middleware does not return 401.
        # We assert != 401 rather than == 405 because FastAPI's 404 vs 405
        # distinction for a wrong-method hit on a real route depends on
        # whether the router has finished building its internal method-not-
        # allowed table (an implementation detail; varies with initialisation
        # order in a shared-app test session).
        r = c.get("/v1/auth/login")
        assert r.status_code != 401

    def test_legitimate_exact_register_path_still_bypasses(self) -> None:
        c = TestClient(app)
        r = c.get("/v1/auth/register")
        assert r.status_code != 401


class TestPublicPathsStillWork:
    """No-regression grid: every entry that should remain public still does."""

    @pytest.mark.parametrize(
        "path",
        [
            "/",
            "/favicon.ico",
            "/v1/setup/status",
            "/v1/setup/presets",
            "/v1/auth/whoami",
            "/health",
            "/health/ready",
        ],
    )
    def test_public_path_does_not_401(self, path: str) -> None:
        c = TestClient(app)
        r = c.get(path)
        assert r.status_code != 401

    @pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc"])
    def test_loose_docs_paths_remain_public(self, path: str) -> None:
        c = TestClient(app)
        r = c.get(path)
        assert r.status_code == 200

    def test_v1_setup_checklist_not_confused_with_v1_setup_prefix(self) -> None:
        """ "/v1/setup-checklist" must NOT match the "/v1/setup/" prefix —
        confirms the boundary check doesn't over-match a real sibling route
        that happens to share a string prefix in the other direction."""
        c = TestClient(app)
        r = c.get("/v1/setup-checklist")
        assert r.status_code == 401


class TestUnauthenticatedProtectedPaths:
    def test_unprotected_v1_path_requires_auth(self) -> None:
        c = TestClient(app)
        r = c.get("/v1/tasks")
        assert r.status_code == 401

    def test_non_v1_unregistered_path_is_not_auth_gated(self, temp_route) -> None:
        """Paths outside /v1/ are never auth-gated by this middleware at
        all (by design — only /v1/* is gated), regression-locking that
        scope so a future change to the gating condition is caught."""
        temp_route("/not-versioned-at-all")
        c = TestClient(app)
        r = c.get("/not-versioned-at-all")
        assert r.status_code == 200


class TestInvokeSuffixExemptionRemoved:
    """#403 regression lock: no "/invoke" carve-out remains to guard.

    The original bug was a substring-anywhere exemption; the intermediate
    fix narrowed it to ``endswith("/invoke")``; both shapes granted any
    future route with that suffix a silent privilege bypass. The exemption
    is now deleted outright — a route's authority comes only from the
    capability identifiers its prefix resolves to in ``_PROTECTED_OPS``.
    """

    def test_invoke_path_gated_through_capability_table_not_name(self) -> None:
        """POST /v1/agents/{id}/invoke resolves through the same prefix table
        as every other path: 403 from the gate without the agents.write
        capability, where the old suffix exemption let it through silently
        (the old lock asserted != 403 here)."""
        c = _user_client("invoke-gate-1", perms=[])
        r = c.post("/v1/agents/some-agent/invoke", json={})
        assert r.status_code == 403
        assert "agents.write" in r.json()["detail"]

    def test_invoke_path_cleared_by_capability_plus_elevation_not_name(self) -> None:
        """What clears the gate is the registered capability with elevation,
        never the path's spelling."""
        c = _user_client("invoke-gate-2", perms=["agents.write"])
        e = c.post(
            "/v1/auth/elevate",
            json={"password": "pw", "permissions": ["agents.write"], "task_id": "t-invoke"},
        )
        assert e.status_code == 200, e.text
        r = c.post("/v1/agents/some-agent/invoke", json={})
        # Past the permission gate (so != 403); the route itself may 404 —
        # the live POST /{id}/invoke handler went with the PM POC mode that
        # pinned it (see test_agents_routes.py).
        assert r.status_code != 403

    def test_future_invoke_route_gets_no_implicit_authority_or_exemption(self, temp_route) -> None:
        """A hypothetical future .../invoke route under an unscoped prefix
        gets nothing from the middleware: no implicit exemption (the old
        endswith carve-out would have skipped gating) and no implicit gate —
        the suffix is simply never consulted. Classification is the
        enumeration ratchet's job: such a route is a build-failing gap in
        scripts/check_enumerations.py until it is scoped or explicitly
        exempt (pinned in tests/test_check_enumerations.py)."""
        temp_route("/v1/dashboard/invoke", methods=("POST",))
        c = _user_client("invoke-gate-3", perms=[])
        r = c.post("/v1/dashboard/invoke", json={})
        assert r.status_code == 200

    def test_invoke_containing_sibling_still_capability_gated(self, temp_route) -> None:
        """A path that merely *contains* "/invoke" resolves through the
        capability table like everything else (/v1/agents prefix ->
        agents.write), with no special invoke handling in either direction."""
        temp_route("/v1/agents/invoke-history")
        c = _user_client("invoke-gate-4", perms=[])
        r = c.post("/v1/agents/invoke-history")
        assert r.status_code == 403

    def test_invoke_suffix_without_separator_not_special(self, temp_route) -> None:
        """ "/v1/agentsinvoke" ends with "invoke" but not "/invoke" — no
        invoke-shaped matching of any width may return: it resolves through
        the raw /v1/agents prefix (the posture the enumeration checker
        models) and is 403 for a capability-less user."""
        temp_route("/v1/agentsinvoke")
        c = _user_client("invoke-gate-5", perms=[])
        r = c.post("/v1/agentsinvoke")
        assert r.status_code == 403


class TestProtectedOpsPermissionMatrix:
    """(method, prefix) x (no perm, perm w/o elevation, perm w/ elevation,
    admin bypass) grid against a representative slice of _PROTECTED_OPS."""

    def _writer(self, task_id: str, perms: list[str]) -> TestClient:
        return _user_client(task_id, perms)

    def test_delete_agents_without_permission_is_403(self) -> None:
        c = self._writer("del-agents-1", perms=[])
        r = c.delete("/v1/agents/foo")
        assert r.status_code == 403

    def test_delete_agents_with_permission_but_no_elevation_is_403(self) -> None:
        c = self._writer("del-agents-2", perms=["agents.delete"])
        r = c.delete("/v1/agents/foo")
        assert r.status_code == 403

    def test_delete_agents_with_permission_and_elevation_passes_gate(self) -> None:
        c = self._writer("del-agents-3", perms=["agents.delete"])
        e = c.post(
            "/v1/auth/elevate",
            json={"password": "pw", "permissions": ["agents.delete"], "task_id": "t-del"},
        )
        assert e.status_code == 200, e.text
        r = c.delete("/v1/agents/foo")
        assert r.status_code != 403

    def test_admin_bypasses_permission_gate_entirely(self) -> None:
        c = TestClient(app)
        r = c.post("/v1/auth/login", json={"username": "testadmin", "password": "adminpass"})
        assert r.status_code == 200, r.text
        r2 = c.delete("/v1/agents/foo")
        assert r2.status_code != 403

    def test_post_mcp_servers_requires_mcp_write_not_agents_write(self) -> None:
        """ "/v1/mcp/servers" is a longer, more specific POST entry than any
        "/v1/mcp" prefix — confirms dict iteration order/matching picks a
        sane permission rather than the wrong sibling key."""
        c = self._writer("mcp-srv-1", perms=["agents.write"])
        r = c.post("/v1/mcp/servers", json={})
        assert r.status_code == 403

    def test_patch_capabilities_requires_config_write(self) -> None:
        c = self._writer("cap-patch-1", perms=[])
        r = c.patch("/v1/capabilities/foo", json={})
        assert r.status_code == 403


class TestPerMemberPresentationCarveout:
    """Regression lock for the per-member presentation surfaces' app-gate
    carve-out (#1048 Home, #1049 Attention dismiss, #2556 Project
    composition).

    The carve-out defers only the app-level ``workspaces.write`` gate for
    PUT/POST on the exact presentation-surface path shapes; enforcement is
    the routes' own re-resolved membership + viewer-write + canonical scope
    (proven in test_project_widget_routes.py). What this lock pins is the
    boundary itself: every real composition write shape is deferred, and
    every path shape that is NOT one of those writes still hits the app
    gate, so the carve-out cannot widen into a general Project-write
    bypass.
    """

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            # Home (#1048): the pre-existing posture, now via the helper.
            ("PUT", "/v1/workspaces/ws-1/home"),
            ("POST", "/v1/workspaces/ws-1/home/adaptive"),
            # Project composition (#2556): every write route the router has.
            ("PUT", "/v1/workspaces/ws-1/projects/p-1/composition"),
            ("POST", "/v1/workspaces/ws-1/projects/p-1/composition/adaptive"),
            ("POST", "/v1/workspaces/ws-1/projects/p-1/composition/regions/r-1/pin"),
            ("POST", "/v1/workspaces/ws-1/projects/p-1/composition/preferences"),
        ],
    )
    def test_presentation_writes_are_carved_out(self, method: str, path: str) -> None:
        assert _per_member_presentation_carveout(method, path.split("/")) is True

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            # Reads and deletes are never carved: the helper is PUT/POST only.
            ("GET", "/v1/workspaces/ws-1/projects/p-1/composition"),
            ("GET", "/v1/workspaces/ws-1/home"),
            ("DELETE", "/v1/workspaces/ws-1/projects/p-1/composition"),
            # A sibling Project write must keep the app gate.
            ("POST", "/v1/workspaces/ws-1/projects/p-1/backlog"),
            # A sibling directory of the composition surface must keep it.
            ("PUT", "/v1/workspaces/ws-1/projects/p-1/compositionX"),
            ("POST", "/v1/workspaces/ws-1/projects/p-1/compositionary"),
            # Too short to name a presentation surface.
            ("PUT", "/v1/workspaces/ws-1"),
            ("POST", "/v1/agents/agent-1/invoke"),
        ],
    )
    def test_everything_else_keeps_the_app_gate(self, method: str, path: str) -> None:
        assert _per_member_presentation_carveout(method, path.split("/")) is False

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("DELETE", "/v1/workspaces/ws-1/projects/p-1/composition"),
            ("POST", "/v1/workspaces/ws-1/projects/p-1/backlog"),
            ("PUT", "/v1/workspaces/ws-1/projects/p-1/compositionX"),
            ("PUT", "/v1/workspaces/ws-1/agent"),
        ],
    )
    def test_non_carved_writes_still_require_workspaces_write(self, method: str, path: str) -> None:
        """End-to-end through ``required_permission``: the paths the helper
        refuses fall through to the ``/v1/workspaces`` prefix gate, so the
        carve-out defer is the *only* thing that removed the gate for the
        presentation writes above."""
        assert required_permission(method, path) == "workspaces.write"


class TestRumReadBackScope:
    """#1420: the RUM ring's read-back GETs follow the persona-wide-feedback
    posture — an instance-wide aggregate of every principal's navigation
    telemetry is an operator read, gated on the `rum.read` capability —
    while the beacon (POST ingest) stays authenticated-only, because a
    reporter that needed task-scoped elevation would starve the ring of
    exactly the ordinary traffic it exists to measure."""

    def test_read_back_without_the_scope_is_403(self) -> None:
        c = _user_client("rum-scope-1", perms=[])
        for path in ("/v1/rum/events", "/v1/rum/events/summary"):
            r = c.get(path)
            assert r.status_code == 403, path
            assert "rum.read" in r.json()["detail"], path

    def test_read_back_with_scope_but_no_elevation_is_403(self) -> None:
        """Assignment alone is not authority — the same two-step rule every
        other protected op follows (see TestProtectedOpsPermissionMatrix)."""
        c = _user_client("rum-scope-2", perms=["rum.read"])
        assert c.get("/v1/rum/events").status_code == 403

    def test_read_back_with_scope_and_elevation_passes_the_gate(self) -> None:
        c = _user_client("rum-scope-3", perms=["rum.read"])
        e = c.post(
            "/v1/auth/elevate",
            json={"password": "pw", "permissions": ["rum.read"], "task_id": "t-rum"},
        )
        assert e.status_code == 200, e.text
        r = c.get("/v1/rum/events")
        assert r.status_code != 403

    def test_ingest_needs_no_scope_for_an_authenticated_session(self) -> None:
        """The beacon side of the prefix: a capability-less session's POST
        passes the middleware (the route's own 202/422/413 answers are the
        collector contract, pinned in test_rum_routes.py)."""
        c = _user_client("rum-scope-4", perms=[])
        r = c.post("/v1/rum/events", json={})
        assert r.status_code != 403


class TestAdminBlockedFromChat:
    def test_admin_cannot_use_chat(self) -> None:
        c = TestClient(app)
        r = c.post("/v1/auth/login", json={"username": "testadmin", "password": "adminpass"})
        assert r.status_code == 200, r.text
        r2 = c.post("/v1/chat/message", json={"message": "hi"})
        assert r2.status_code == 403

    def test_regular_user_not_blocked_from_chat_path(self) -> None:
        c = _login()
        r = c.post("/v1/chat/message", json={"message": "hi"})
        assert r.status_code != 403


class TestMalformedAuthHeaders:
    def test_bearer_header_case_sensitive_prefix_not_matched(self) -> None:
        c = TestClient(app)
        r = c.get("/v1/tasks", headers={"Authorization": "bearer sometoken"})
        assert r.status_code == 401

    def test_bearer_header_with_garbage_token_returns_401_not_500(self) -> None:
        c = TestClient(app)
        r = c.get("/v1/tasks", headers={"Authorization": "Bearer " + "x" * 5000})
        assert r.status_code == 401

    def test_bearer_header_empty_token_returns_401(self) -> None:
        c = TestClient(app)
        r = c.get("/v1/tasks", headers={"Authorization": "Bearer "})
        assert r.status_code == 401

    def test_cookie_session_overrides_absent_header(self) -> None:
        c = _login()
        r = c.get("/v1/tasks", headers={"Authorization": "Bearer not-a-real-session"})
        # Cookie wins (checked first in _get_user); request still succeeds.
        assert r.status_code == 200

    def test_unknown_session_id_in_cookie_is_401(self) -> None:
        c = TestClient(app)
        c.cookies.set("hive_session", "not-a-real-session-id")
        r = c.get("/v1/tasks")
        assert r.status_code == 401


class TestOptionsMethodBypass:
    def test_options_request_bypasses_auth_on_protected_path(self) -> None:
        c = TestClient(app)
        r = c.options("/v1/tasks")
        assert r.status_code != 401


def test_public_prefixes_and_loose_prefixes_are_disjoint() -> None:
    """Sanity: the two prefix tuples shouldn't overlap entries, since they
    use different matching semantics — overlap would be ambiguous/dead code."""
    assert not set(_PUBLIC_PREFIXES) & set(_PUBLIC_PREFIXES_LOOSE)


def test_public_exact_entries_not_redundantly_in_boundary_prefixes() -> None:
    """ "/v1/auth/login" and "/v1/auth/register" were removed from
    _PUBLIC_PREFIXES (now redundant with _PUBLIC_EXACT) as part of the fix —
    lock that removal in so it isn't silently reintroduced."""
    assert "/v1/auth/login" not in _PUBLIC_PREFIXES
    assert "/v1/auth/register" not in _PUBLIC_PREFIXES
    assert "/v1/auth/login" in _PUBLIC_EXACT
    assert "/v1/auth/register" in _PUBLIC_EXACT


class TestInstallPreSetupWindow:
    """/v1/install/* is public only before first-run provisioning — the wizard
    runs when no account exists yet — and reverts to normal auth afterwards
    (same one-shot boundary as /v1/setup/complete's 409 guard)."""

    def test_install_requires_auth_once_setup_complete(self) -> None:
        # conftest seeds users, so setup is complete in the test app.
        c = TestClient(app)
        r = c.get("/v1/install/session")
        assert r.status_code == 401

    def test_install_public_before_setup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import routes.setup as setup_routes

        monkeypatch.setattr(setup_routes, "_is_setup_complete", lambda: False)
        c = TestClient(app)
        r = c.get("/v1/install/session")
        # 200 in a monorepo checkout; 503 only when maistro-bootstrap is not
        # adjacent. Never 401 — that's the regression this test pins.
        assert r.status_code in (200, 503)
        if r.status_code == 200:
            assert r.json()["kind"] == "maistro_install_session_template"

    def test_install_sibling_prefix_not_public_pre_setup(
        self, monkeypatch: pytest.MonkeyPatch, temp_route
    ) -> None:
        import routes.setup as setup_routes

        monkeypatch.setattr(setup_routes, "_is_setup_complete", lambda: False)
        temp_route("/v1/installers-catalog")
        c = TestClient(app)
        r = c.get("/v1/installers-catalog")
        assert r.status_code == 401


class TestSetupPreSetupWindow:
    """#313: the /v1/setup/ wizard prefix is public only inside the pre-setup
    window — the wizard runs when no account exists yet to authenticate with
    — and reverts to normal auth once setup goes terminal. The same fail-closed
    boundary the /v1/install/ prefix uses; the status and preset reads the SPA
    needs on both sides of the line stay public via _PUBLIC_EXACT.
    """

    def test_setup_prefix_requires_auth_once_setup_complete(self) -> None:
        # conftest seeds users, so setup is complete in the test app.
        c = TestClient(app)
        r = c.get("/v1/setup/questions")
        assert r.status_code == 401
        # The one-shot completion endpoint too — pre-narrowing, the handler's
        # 409 guard was the only thing between a stranger and re-provisioning.
        r = c.post("/v1/setup/complete", json={})
        assert r.status_code == 401

    def test_setup_prefix_public_before_setup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import routes.setup as setup_routes

        monkeypatch.setattr(setup_routes, "_is_setup_complete", lambda: False)
        c = TestClient(app)
        r = c.get("/v1/setup/questions")
        assert r.status_code == 200
        assert r.json()["kind"] == "first_run_questions"

    def test_setup_status_and_presets_survive_the_narrowing(self) -> None:
        """The SPA reads these before login even on a provisioned instance —
        they decide between wizard and login form. Never 401, pre- or
        post-setup."""
        c = TestClient(app)
        for path in ("/v1/setup/status", "/v1/setup/presets"):
            r = c.get(path)
            assert r.status_code != 401, f"{path} must stay public: {r.status_code}"

    def test_setup_prefix_fails_closed_when_setup_state_unreadable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If setup state cannot be read at all, require auth — the boundary
        must not default to open."""
        import routes.setup as setup_routes

        def _unreadable() -> bool:
            raise RuntimeError("setup state unavailable")

        monkeypatch.setattr(setup_routes, "_is_setup_complete", _unreadable)
        c = TestClient(app)
        r = c.get("/v1/setup/questions")
        assert r.status_code == 401

    def test_setup_sibling_prefix_not_public_pre_setup(
        self, monkeypatch: pytest.MonkeyPatch, temp_route
    ) -> None:
        """Boundary-safe matching: a sibling route that merely shares the
        "/v1/setup" spelling gets nothing from the pre-setup window."""
        import routes.setup as setup_routes

        monkeypatch.setattr(setup_routes, "_is_setup_complete", lambda: False)
        temp_route("/v1/setuptools")
        c = TestClient(app)
        r = c.get("/v1/setuptools")
        assert r.status_code == 401

    def test_setup_prefix_not_in_boundary_prefix_list(self) -> None:
        """Lock the narrowing in: no unguarded _PUBLIC_PREFIXES entry may
        silently reintroduce the always-public setup window."""
        assert "/v1/setup/" not in _PUBLIC_PREFIXES
        assert "/v1/setup/status" in _PUBLIC_EXACT
        assert "/v1/setup/presets" in _PUBLIC_EXACT


class TestAuthMiddlewareMutationHardening:
    def test_pre_setup_oauth_session_id_and_origin_helpers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # _public_pre_setup_route: GET only (including non-interned), exact path or /v1/install/
        non_interned_get = "".join(["G", "ET"])
        assert id(non_interned_get) != id("GET")
        assert _public_pre_setup_route(non_interned_get, "/v1/settings/models") is True
        assert _public_pre_setup_route("DELETE", "/v1/settings/models") is False
        assert _public_pre_setup_route("POST", "/v1/settings/models") is False
        assert _public_pre_setup_route("GET", "/v1/settings/z") is False

        # _is_public_oauth_route: exact method per route, valid provider name, configured provider
        fake_settings = SimpleNamespace(
            oauth_providers={"github": {}, "bad..name": {}},
            cors_origins=["https://allowed.example"],
        )
        monkeypatch.setattr(auth_middleware, "get_settings", lambda: fake_settings)
        assert _is_public_oauth_route("GET", "/v1/auth/oauth/github/start") is True
        assert _is_public_oauth_route("POST", "/v1/auth/oauth/github/convert") is True
        assert _is_public_oauth_route("DELETE", "/v1/auth/oauth/github/start") is False
        assert _is_public_oauth_route("POST", "/v1/auth/oauth/github/start") is False
        assert _is_public_oauth_route("GET", "/v1/auth/oauth/bad..name/start") is False

        # _session_id strips exact 7-char "Bearer " prefix
        assert _session_id({}, "Bearer tok123") == "tok123"

        # origin_allowed: explicit allowlist, wildcard, same-origin host equality, and rejection
        assert origin_allowed("https://allowed.example", "other.local") is True
        assert origin_allowed("https://denied.example", "other.local") is False
        assert origin_allowed("https://same.local", "same.local") is True
        assert origin_allowed("https://z.local", "a.local") is False
        assert origin_allowed("https://same.local", None) is False

        wildcard_settings = SimpleNamespace(oauth_providers={}, cors_origins=["*"])
        monkeypatch.setattr(auth_middleware, "get_settings", lambda: wildcard_settings)
        assert origin_allowed("https://anything.example", "other.local") is True

    @pytest.mark.asyncio
    async def test_persona_feedback_guard_voice_prefix_refresh_and_eligibility(
        self, monkeypatch: pytest.MonkeyPatch, temp_route
    ) -> None:
        temp_route(
            "/v1/workspaces/persona-templates/pm/feedback",
            methods=("GET", "POST", "DELETE"),
        )
        temp_route("/v1/other/feedback", methods=("GET",))
        temp_route("/v1/voice/ping", methods=("GET",))

        user_client = _user_client("mut-feedback-1", perms=[])
        assert user_client.get("/v1/workspaces/persona-templates/pm/feedback").status_code == 403
        assert user_client.post("/v1/workspaces/persona-templates/pm/feedback").status_code == 200
        assert user_client.delete("/v1/workspaces/persona-templates/pm/feedback").status_code == 200
        assert user_client.get("/v1/other/feedback").status_code == 200

        # Non-interned "GET" method still triggers the persona-wide feedback 403 guard
        mw = AuthMiddleware(app)
        non_interned_get = "".join(["G", "ET"])
        assert id(non_interned_get) != id("GET")
        fake_req: Any = SimpleNamespace(
            method=non_interned_get,
            url=SimpleNamespace(path="/v1/workspaces/persona-templates/pm/feedback"),
            headers={},
            cookies={},
            state=SimpleNamespace(),
        )
        monkeypatch.setattr(
            mw,
            "_get_user",
            lambda _r: {"id": "u1", "username": "u1", "role": "user", "permissions": []},
        )

        async def _next(_r: Any) -> Any:
            return JSONResponse(status_code=200, content={"ok": True})

        resp = await mw.dispatch(fake_req, _next)
        assert resp.status_code == 403

        # _get_user keyword-only & default refresh_activity=False
        mw_raw = AuthMiddleware(app)
        seen_refresh: list[bool] = []
        real_resolve = auth_middleware.resolve_principal

        def _spy_resolve(_cookies: Any, _auth: Any, *, refresh_activity: bool = False) -> Any:
            seen_refresh.append(refresh_activity)
            return None

        monkeypatch.setattr(auth_middleware, "resolve_principal", _spy_resolve)
        with pytest.raises(TypeError):
            mw_raw._get_user(fake_req, False)  # type: ignore[misc]
        mw_raw._get_user(fake_req)
        assert seen_refresh == [False]
        monkeypatch.setattr(auth_middleware, "resolve_principal", real_resolve)

        # _is_eligible_activity rejects HEAD even on non-excluded paths
        head_req: Any = SimpleNamespace(method="HEAD", url=SimpleNamespace(path="/v1/tasks"))
        assert mw._is_eligible_activity(head_req) is False

        # Activity refresh failure returns exact 401 for session-backed requests
        monkeypatch.setattr(
            auth_middleware.auth_routes, "refresh_session_activity", lambda _s: False
        )
        assert user_client.get("/v1/tasks").status_code == 401

        # Voice device credential works ONLY on /v1/voice/* and skips session refresh
        monkeypatch.setattr(
            auth_middleware.voice_identity,
            "principal_for",
            lambda auth: (
                {"id": "voice-u", "username": "voice-u", "role": "user", "permissions": []}
                if auth == "Bearer voice-key"
                else None
            ),
        )
        anon = TestClient(app)
        assert (
            anon.get("/v1/voice/ping", headers={"Authorization": "Bearer voice-key"}).status_code
            == 200
        )
        assert (
            anon.get("/v1/tasks", headers={"Authorization": "Bearer voice-key"}).status_code == 401
        )
