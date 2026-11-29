"""#2315 — admin strike recovery reads Container.strike_recovery."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from maistro.security.sentinel.authz_types import Principal as SentinelPrincipal
from maistro.security.strikes import StrikeRecord
from maistro_server.api import strikes
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal


@pytest.fixture
def app_with_recovery() -> FastAPI:
    app = FastAPI()
    app.include_router(strikes.router, prefix="/v1")
    service = MagicMock()
    service.unlock = AsyncMock(
        return_value=StrikeRecord(user_id="target", strike_count=0, disabled=False)
    )
    service.enable = AsyncMock(
        return_value=StrikeRecord(user_id="target", strike_count=1, disabled=False)
    )
    service.remove_strikes = AsyncMock(
        return_value=StrikeRecord(user_id="target", strike_count=0, disabled=False)
    )
    container = MagicMock()
    container.strike_recovery = service
    app.state.container = container
    app.state._strike_service = service
    return app


def _override(app: FastAPI, principal: Principal) -> None:
    app.dependency_overrides[verify_api_key] = lambda: principal


@pytest.mark.asyncio
async def test_admin_unlock_reads_container_strike_recovery(
    app_with_recovery: FastAPI,
) -> None:
    _override(
        app_with_recovery,
        Principal(user_id="operator", roles=frozenset({"admin", "user"})),
    )
    transport = ASGITransport(app=app_with_recovery)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/unlock")
    assert resp.status_code == 200
    body = resp.json()
    assert body["user_id"] == "target"
    assert body["is_locked"] is False
    service = app_with_recovery.state._strike_service
    service.unlock.assert_awaited_once()
    actor = service.unlock.await_args.args[0]
    assert isinstance(actor, SentinelPrincipal)
    assert actor.id == "operator"
    assert "admin" in actor.roles


@pytest.mark.asyncio
async def test_non_admin_is_forbidden(app_with_recovery: FastAPI) -> None:
    _override(
        app_with_recovery,
        Principal(user_id="operator", roles=frozenset({"user"})),
    )
    transport = ASGITransport(app=app_with_recovery)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/unlock")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_no_container_is_unavailable() -> None:
    """An app whose Container never came up answers 503, not 500 (#2461)."""
    app = FastAPI()
    app.include_router(strikes.router, prefix="/v1")
    _override(app, Principal(user_id="operator", roles=frozenset({"admin"})))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/unlock")
    assert resp.status_code == 503
    assert resp.json()["detail"] == "container not ready"


def test_view_absent_record_projects_zeros() -> None:
    """``_view`` renders an absent tracker record as a clean zero record."""
    view = strikes._view(None, user_id="target")
    assert view.user_id == "target"
    assert view.strike_count == 0
    assert view.is_locked is False
    assert view.disabled is False


@pytest.mark.asyncio
async def test_admin_enable_reads_container_strike_recovery(
    app_with_recovery: FastAPI,
) -> None:
    """Enable dispatches to ``service.enable`` with the projected actor."""
    _override(
        app_with_recovery,
        Principal(user_id="operator", roles=frozenset({"admin"})),
    )
    transport = ASGITransport(app=app_with_recovery)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/enable")
    assert resp.status_code == 200
    service = app_with_recovery.state._strike_service
    service.enable.assert_awaited_once()
    actor = service.enable.await_args.args[0]
    assert isinstance(actor, SentinelPrincipal)
    assert actor.id == "operator"


@pytest.mark.asyncio
async def test_admin_remove_strikes_sends_declared_count(
    app_with_recovery: FastAPI,
) -> None:
    """Remove with a body forwards ``count`` to the recovery service."""
    _override(
        app_with_recovery,
        Principal(user_id="operator", roles=frozenset({"admin"})),
    )
    transport = ASGITransport(app=app_with_recovery)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/remove", json={"count": 1})
    assert resp.status_code == 200
    service = app_with_recovery.state._strike_service
    service.remove_strikes.assert_awaited_once()
    actor, target = service.remove_strikes.await_args.args
    assert isinstance(actor, SentinelPrincipal)
    assert target == "target"
    assert service.remove_strikes.await_args.kwargs["count"] == 1


@pytest.mark.asyncio
async def test_admin_remove_strikes_without_body_removes_all(
    app_with_recovery: FastAPI,
) -> None:
    """Remove with no body forwards ``count=None`` (the service drops all)."""
    _override(
        app_with_recovery,
        Principal(user_id="operator", roles=frozenset({"admin"})),
    )
    transport = ASGITransport(app=app_with_recovery)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/remove")
    assert resp.status_code == 200
    service = app_with_recovery.state._strike_service
    assert service.remove_strikes.await_args.kwargs["count"] is None


@pytest.mark.asyncio
async def test_service_denial_maps_to_forbidden(app_with_recovery: FastAPI) -> None:
    """A service that refuses (record ``None``) surfaces as HTTP 403."""
    service = app_with_recovery.state._strike_service
    service.unlock = AsyncMock(return_value=None)
    _override(
        app_with_recovery,
        Principal(user_id="operator", roles=frozenset({"admin"})),
    )
    transport = ASGITransport(app=app_with_recovery)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/unlock")
    assert resp.status_code == 403
    assert resp.json()["detail"] == "strike recovery unlock denied"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["unlock", "enable", "remove"])
async def test_unauthenticated_calls_are_unauthorized(
    app_with_recovery: FastAPI, operation: str
) -> None:
    """``auth is None`` answers 401 before the admin check even runs."""
    app_with_recovery.dependency_overrides[verify_api_key] = lambda: None
    transport = ASGITransport(app=app_with_recovery)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(f"/v1/admin/strikes/target/{operation}")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "auth required"
    service = app_with_recovery.state._strike_service
    service.unlock.assert_not_awaited()
    service.enable.assert_not_awaited()
    service.remove_strikes.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_recovery_service_is_unavailable() -> None:
    app = FastAPI()
    app.include_router(strikes.router, prefix="/v1")
    container = MagicMock()
    container.strike_recovery = None
    app.state.container = container
    _override(
        app,
        Principal(user_id="operator", roles=frozenset({"admin"})),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/v1/admin/strikes/target/unlock")
    assert resp.status_code == 503
