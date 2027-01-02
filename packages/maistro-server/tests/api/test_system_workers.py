"""Operator routes pause a System worker, raise an alert, and refuse a non-admin."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from maistro.events.envelope import InMemoryEventStore
from maistro.system_workers import WorkerControl
from maistro_server.api import system_workers
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal

pytestmark = [pytest.mark.contract("behavioral")]


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(system_workers.router, prefix="/v1")
    system_workers.configure_system_workers(WorkerControl(InMemoryEventStore()))
    return app


def _as(app: FastAPI, principal: Principal) -> None:
    app.dependency_overrides[verify_api_key] = lambda: principal


@pytest.fixture(autouse=True)
def _clear_control() -> None:
    yield
    system_workers.configure_system_workers(None)


@pytest.mark.asyncio
async def test_admin_pause_stops_the_worker_and_returns_the_alert() -> None:
    app = _app()
    _as(app, Principal(user_id="operator", roles=frozenset({"admin"})))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        paused = await client.post(
            "/v1/system-workers/events/pause",
            json={"reason": "hold delivery"},
        )
        assert paused.status_code == 200
        body = paused.json()
        assert body["paused"] is True
        assert body["identity"] == "system:events"
        assert body["alert"]["reason"] == "hold delivery"
        assert body["alert"]["actor_id"] == "operator"
        assert await system_workers.worker_may_run("events", "process_durable_events") is False
        assert await system_workers.worker_may_run("recovery", "recover_abandoned_attempts") is True

        listed = await client.get("/v1/system-workers")
        assert listed.status_code == 200
        events = next(item for item in listed.json() if item["worker_id"] == "events")
        assert events["alert"]["event_id"] == body["alert"]["event_id"]

        resumed = await client.post(
            "/v1/system-workers/events/resume",
            json={"reason": "delivery restored"},
        )
        assert resumed.status_code == 200
        assert resumed.json()["paused"] is False
        assert resumed.json()["alert"] is None
        assert await system_workers.worker_may_run("events", "process_durable_events") is True


@pytest.mark.asyncio
async def test_non_admin_cannot_pause_a_worker() -> None:
    app = _app()
    _as(app, Principal(user_id="member", roles=frozenset({"user"})))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        refused = await client.post(
            "/v1/system-workers/dispatch/pause",
            json={"reason": "no"},
        )
        assert refused.status_code == 403
        listed = await client.get("/v1/system-workers")
        assert listed.status_code == 403


@pytest.mark.asyncio
async def test_unknown_worker_is_not_found() -> None:
    app = _app()
    _as(app, Principal(user_id="operator", roles=frozenset({"admin"})))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        missing = await client.post(
            "/v1/system-workers/unknown/pause",
            json={"reason": "no such worker"},
        )
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_paused_events_worker_does_not_run_the_durable_event_tick() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from maistro_server.durable_event_tick import tick_durable_events

    app = _app()
    _as(app, Principal(user_id="operator", roles=frozenset({"admin"})))
    container = MagicMock()
    container.process_durable_events = AsyncMock(return_value=3)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        paused = await client.post(
            "/v1/system-workers/events/pause",
            json={"reason": "hold delivery"},
        )
        assert paused.status_code == 200
    assert await tick_durable_events(container) == 0
    container.process_durable_events.assert_not_called()


@pytest.mark.asyncio
async def test_paused_recovery_worker_does_not_run_the_abandoned_attempt_tick() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from maistro_server.abandoned_attempt_recovery import tick_abandoned_attempt_recovery

    app = _app()
    _as(app, Principal(user_id="operator", roles=frozenset({"admin"})))
    container = MagicMock()
    container.recover_abandoned_attempts = AsyncMock(return_value=2)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        paused = await client.post(
            "/v1/system-workers/recovery/pause",
            json={"reason": "hold recovery"},
        )
        assert paused.status_code == 200
    assert await tick_abandoned_attempt_recovery(container) == 0
    container.recover_abandoned_attempts.assert_not_called()


@pytest.mark.asyncio
async def test_a_pause_read_failure_skips_the_tick_and_does_not_raise() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from maistro_server.abandoned_attempt_recovery import tick_abandoned_attempt_recovery
    from maistro_server.durable_event_tick import tick_durable_events

    class _BrokenControl:
        async def require_running(self, worker_id: str, operation: str) -> None:
            del worker_id, operation
            raise RuntimeError("event store unavailable")

    system_workers.configure_system_workers(_BrokenControl())  # type: ignore[arg-type]
    events = MagicMock()
    events.process_durable_events = AsyncMock(return_value=3)
    recovery = MagicMock()
    recovery.recover_abandoned_attempts = AsyncMock(return_value=2)

    assert await tick_durable_events(events) == 0
    assert await tick_abandoned_attempt_recovery(recovery) == 0
    events.process_durable_events.assert_not_called()
    recovery.recover_abandoned_attempts.assert_not_called()


@pytest.mark.asyncio
async def test_worker_routes_refuse_missing_auth_blank_reason_and_unconfigured_control() -> None:
    app = _app()
    app.dependency_overrides[verify_api_key] = lambda: None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        missing_auth = await client.get("/v1/system-workers")
        assert missing_auth.status_code == 401

    _as(app, Principal(user_id="operator", roles=frozenset({"admin"})))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        blank = await client.post("/v1/system-workers/events/pause", json={"reason": "   "})
        assert blank.status_code == 422
        blank_resume = await client.post(
            "/v1/system-workers/events/resume",
            json={"reason": "   "},
        )
        assert blank_resume.status_code == 422
        missing_resume = await client.post(
            "/v1/system-workers/unknown/resume",
            json={"reason": "no such worker"},
        )
        assert missing_resume.status_code == 404

    system_workers.configure_system_workers(None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unconfigured = await client.get("/v1/system-workers")
        assert unconfigured.status_code == 503


def _execution_container() -> Any:
    from unittest.mock import AsyncMock, MagicMock

    container = MagicMock()
    container.execute_admitted_runs = AsyncMock(return_value=1)
    container.resume_parked_runs = AsyncMock(return_value=1)
    container.recover_stranded_chat_admissions = AsyncMock(return_value=1)
    container.graph_run_store = MagicMock()
    container.run_store = MagicMock()
    container.node_resolver = MagicMock()
    container.guest_peers = MagicMock()
    container.harness_adapters = {}
    container.canonical_event_publisher = None
    container.capability_effects = None
    return container


async def _pause(worker_id: str) -> None:
    app = _app()
    _as(app, Principal(user_id="operator", roles=frozenset({"admin"})))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        paused = await client.post(
            f"/v1/system-workers/{worker_id}/pause",
            json={"reason": "hold cadence"},
        )
        assert paused.status_code == 200


@pytest.mark.asyncio
async def test_paused_dispatch_skips_admission_and_due_wakes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from maistro_server import canonical_execution_tick as cadence

    poll = AsyncMock(return_value=0)
    recover = AsyncMock(return_value=2)
    wake = AsyncMock(return_value=4)
    monkeypatch.setattr(cadence, "poll_external_results", poll)
    monkeypatch.setattr(cadence, "recover_queued_graph_runs", recover)
    monkeypatch.setattr(cadence, "resume_due_graph_runs", wake)
    container = _execution_container()
    await _pause("dispatch")

    assert await cadence.tick_canonical_execution(container) == 3
    container.execute_admitted_runs.assert_not_called()
    container.resume_parked_runs.assert_not_called()
    wake.assert_not_called()
    container.recover_stranded_chat_admissions.assert_awaited_once()
    recover.assert_awaited_once()
    poll.assert_awaited_once()


@pytest.mark.asyncio
async def test_paused_recovery_skips_crashed_graph_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from maistro_server import canonical_execution_tick as cadence

    poll = AsyncMock(return_value=8)
    recover = AsyncMock(return_value=2)
    wake = AsyncMock(return_value=4)
    monkeypatch.setattr(cadence, "poll_external_results", poll)
    monkeypatch.setattr(cadence, "recover_queued_graph_runs", recover)
    monkeypatch.setattr(cadence, "resume_due_graph_runs", wake)
    container = _execution_container()
    await _pause("recovery")

    assert await cadence.tick_canonical_execution(container) == 7
    poll.assert_not_called()
    recover.assert_not_called()
    wake.assert_awaited_once()
    container.execute_admitted_runs.assert_awaited_once()
    container.resume_parked_runs.assert_awaited_once()
    container.recover_stranded_chat_admissions.assert_awaited_once()


@pytest.mark.asyncio
async def test_paused_cleanup_skips_stranded_chat_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from maistro_server import canonical_execution_tick as cadence

    monkeypatch.setattr(cadence, "poll_external_results", AsyncMock(return_value=0))
    monkeypatch.setattr(cadence, "recover_queued_graph_runs", AsyncMock(return_value=0))
    monkeypatch.setattr(cadence, "resume_due_graph_runs", AsyncMock(return_value=0))
    container = _execution_container()
    await _pause("cleanup")

    assert await cadence.tick_canonical_execution(container) == 2
    container.recover_stranded_chat_admissions.assert_not_called()
    container.execute_admitted_runs.assert_awaited_once()
    container.resume_parked_runs.assert_awaited_once()
