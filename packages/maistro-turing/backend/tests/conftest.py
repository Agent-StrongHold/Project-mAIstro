"""Test fixtures for the Turing backend.

Resets the state singleton per test and provides authed_client / admin_client
(auto login) plus a turing_service_client (service-key headers).

Imports are package-relative. The flat `from state import ...` form this
replaced could not be fixed by sys.path ordering: packages/maistro-core/tests/
has no __init__.py but its `state/` and `config/` subdirectories do, so
collecting them binds top-level `state` and `config` in sys.modules — and an
already-imported name beats any path precedence. maistro-core is collected
first, so the names were always poisoned before this file ran, producing 26
setup errors in the full suite while every test here passed in isolation.
"""

from __future__ import annotations

import os

import pytest

# This suite drives the app over plain HTTP through Starlette's TestClient, so
# it is a local-development context in the sense #369 defines one: a `Secure`
# cookie is never sent back over `http://`, and every test that needs a
# logged-in session would fail with no session rather than a useful error.
#
# Declared here with the same flag a developer running the service locally
# sets, rather than weakening the production default to suit the tests — which
# is the arrangement #369 exists to undo. `test_session_cookie.py` asserts the
# production shape directly, without this environment.
os.environ.setdefault("TURING_ALLOW_INSECURE_TRANSPORT", "1")

# The dev-stub login accounts (routes/auth.py) are gated off by default so a
# real deployment has no universal known admin login; tests opt in explicitly.
os.environ["TURING_ALLOW_DEV_AUTH"] = "1"

# Production refuses to start without an explicitly configured service key. The
# suite supplies a test-only value rather than relying on a production fallback.
os.environ.setdefault("TURING_SERVICE_KEY", "test-turing-service-key")


@pytest.fixture(autouse=True)
def _enabled_cognitive_surface(monkeypatch):
    """Opt this suite in to the enabled cognitive surface, per request.

    The #54 owner ruling (2026-12-01) leaves the Turing cognitive surface
    dormant by default; this suite exercises the enabled surface — the same
    routes the ruling keeps gated — so it opts in the way a governed
    deployment would. The opt-in is a request-time seam, deliberately NOT an
    import-time environment variable: monkeypatch restores it after every
    test, so the flag cannot leak across tests (or fail to reach a test whose
    module was imported before an import-time set), and the dormant default —
    asserted by test_dormancy_gate.py, which deletes the variable per test —
    stays the process's honest baseline between requests. The gate itself
    reads the flag from the one explicit source (config.cognition_enabled())
    at request time.
    """
    monkeypatch.setenv("TURING_COGNITION_ENABLED", "1")


@pytest.fixture(autouse=True)
def _reset_state():
    from ..execution import reset_execution_plane
    from ..main import app
    from ..state import reset_state

    # Reuse the exact canonical security object composed by the application;
    # tests must not accidentally exercise a parallel Warden/audit authority.
    app.state.turing_security.audit_log._entries.clear()
    reset_state(inbound_security=app.state.turing_security)
    reset_execution_plane(inbound_security=app.state.turing_security)
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from ..main import app

    return TestClient(app)


@pytest.fixture
def authed_client():
    from fastapi.testclient import TestClient

    from ..main import app

    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    assert r.status_code == 200
    return c


@pytest.fixture
def admin_client():
    from fastapi.testclient import TestClient

    from ..main import app

    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"username": "testadmin", "password": "adminpass"})
    assert r.status_code == 200
    return c


@pytest.fixture
def turing_service_client():
    """Client that sends the Turing-internal service key header."""
    from fastapi.testclient import TestClient

    from ..config import turing_service_key
    from ..main import app

    c = TestClient(app, headers={"X-Service-Key": turing_service_key()})
    return c
