"""The lifespan bridges the container's User store to the app state auth reads.

Production bug (#3196, confirmed on ``16d1e3c90``): ``verify_api_key`` resolves
every principal through ``auth._user_store_from_app``, which reads
``app.state.user_store`` — an attribute nothing in production ever set. The
lifespan wired only ``app.state.container``, yet the container it builds always
carries a real User store (``create_container`` → ``wire_user_store``, with the
in-memory reference as the no-database fallback), so every authenticated
request on the real app died at ``_canonicalize_principal`` with 503 "User
store is not configured" while a live store sat on the container. The suite
stayed green only because tests install the attribute themselves
(``_identity_test_support.install_user_store``); the manual repro — a request
with a valid API key against a real server — 503'd.

The fix bridges the attribute wherever the container is set. This file is the
regression guard: it enters the REAL lifespan (the one ``_build_container`` and
``app.state.container = ...`` run in), installs nothing, and asserts an
authenticated request resolves its principal instead of 503-ing.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import pytest

import maistro.config.settings as settings_module
from maistro_server import main


@pytest.fixture(autouse=True)
def _app_state_hygiene() -> Iterator[None]:
    """Leave the module-level app as bare as the next test expects it.

    ``install_user_store``-style tests set ``state.user_store`` themselves and
    bare-app 503 assertions rely on its absence, so neither the container nor
    the bridged store this test proves may leak past its teardown.
    """
    main.app.state.container = None
    main.app.state.user_store = None
    yield
    settings_module.set_yaml_config(None)
    main.app.state.container = None
    main.app.state.user_store = None


@pytest.fixture(autouse=True)
def _no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the Container fully in-memory: the wiring, not the backend, is under test."""
    monkeypatch.setattr(main, "resolve_database_url", lambda: "")


@pytest.fixture()
def _auth_boot_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A DB-less boot env with auth ON and one valid ``principal:secret`` entry."""
    for key in list(os.environ):
        if key.startswith("DB_") or key in (
            "DATABASE_URL",
            "ROUTER_API_KEY",
            "MAISTRO_CONFIG",
            "API_KEYS",
            "ADMIN_API_KEYS",
        ):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ROUTER_API_KEY", "user-store-wiring-test-router-key")
    monkeypatch.setenv("API_KEYS", '["wiring-user:wiring-api-key"]')
    monkeypatch.setenv("REQUIRE_AUTH", "true")
    monkeypatch.setenv("DEBUG", "true")


class TestUserStoreBridgedToAppState:
    async def test_real_lifespan_authenticates_through_the_container_store(
        self, _auth_boot_env: None
    ) -> None:
        """The production path: lifespan → container → bridged store → 200.

        Before the bridge this was the manual repro's in-process shape: a valid
        bearer on the real app answered 503 "User store is not configured"
        because ``app.state.user_store`` never existed outside tests.
        """
        async with main.app.router.lifespan_context(main.app):
            container = main.app.state.container
            assert container is not None
            assert container.user_store is not None
            # The bridge: auth's app-state attribute names the same store the
            # container holds (and that ``session_auth`` reads through
            # ``app.state.container``) — one store, both accessors live.
            assert main.app.state.user_store is container.user_store

            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                response = await client.get(
                    "/v1/tasks",
                    headers={"Authorization": "Bearer wiring-api-key"},
                )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["count"] == 0

            # Canonicalization really ran against the bridged store: the
            # API-key principal owns a canonical maistro.users row.
            user = await main.app.state.user_store.get("wiring-user")
            assert user is not None
            assert user.id == "wiring-user"
