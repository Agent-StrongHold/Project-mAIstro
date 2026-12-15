"""The pack-promotion approval routes (#2829).

A ``preferred`` promotion needs a recorded human approval; these endpoints
are the recording surface. Under test: the authenticated-actor requirement,
the decision echo, and the truthful status-code mapping — 503 while the
Evolve service cannot serve the request, 404 for an unknown request, 409 for
a request already finally decided.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.evolution import EvolutionServiceNotStarted, EvolutionUnavailableError

from maistro.identity.principal import Principal

_REQUEST_ID = "pack-approval-42"


class _RecordingService:
    """Minimal service double: only the approval seam the routes call."""

    def __init__(self, outcome: Any) -> None:
        self._outcome = outcome

    async def record_pack_approval_decision(self, **kwargs: Any) -> Any:
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def _client(monkeypatch: pytest.MonkeyPatch, service: Any | None) -> TestClient:
    """The evolution router under a middleware that authenticates a human."""
    import services.evolution as evolution_module
    from routes.evolution import router

    if service is None:

        def _missing() -> Any:
            raise EvolutionServiceNotStarted()

    else:

        def _missing() -> Any:
            return service

    monkeypatch.setattr(evolution_module, "get_evolution_service", _missing, raising=False)

    app = FastAPI()
    app.include_router(router, prefix="/v1/evolution")

    @app.middleware("http")
    async def _authenticate(request: Any, call_next: Any) -> Any:
        actor = request.headers.get("x-test-actor")
        if actor:
            request.state.principal = Principal(user_id=actor)
        return await call_next(request)

    return TestClient(app)


def test_approve_records_the_attributed_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    """POST approve echoes the recorded decision with its human attribution."""
    service = _RecordingService(
        SimpleNamespace(
            request_id=_REQUEST_ID,
            status="approved",
            approver="human-7",
            decided_at="2026-12-12T00:00:00+00:00",
        )
    )
    client = _client(monkeypatch, service)
    r = client.post(
        f"/v1/evolution/pack-promotions/{_REQUEST_ID}/approve",
        headers={"x-test-actor": "human-7"},
    )
    assert r.status_code == 200
    assert r.json() == {
        "request_id": _REQUEST_ID,
        "status": "approved",
        "approver": "human-7",
        "decided_at": "2026-12-12T00:00:00+00:00",
    }


def test_reject_records_the_attributed_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    """POST reject records the refusal through the same seam."""
    service = _RecordingService(
        SimpleNamespace(
            request_id=_REQUEST_ID,
            status="rejected",
            approver="human-7",
            decided_at="2026-12-12T00:00:00+00:00",
        )
    )
    client = _client(monkeypatch, service)
    r = client.post(
        f"/v1/evolution/pack-promotions/{_REQUEST_ID}/reject",
        headers={"x-test-actor": "human-7"},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"


def test_an_anonymous_click_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """An approval must name its human: no actor, no decision (#2829)."""
    service = _RecordingService(SimpleNamespace(request_id=_REQUEST_ID, status="approved"))
    client = _client(monkeypatch, service)
    r = client.post(f"/v1/evolution/pack-promotions/{_REQUEST_ID}/approve")
    assert r.status_code == 403


def test_an_unavailable_evolution_service_is_a_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both availability failures map to 503 with the truthful code."""
    unavailable = _RecordingService(
        EvolutionUnavailableError("not restored yet", availability="unavailable")
    )
    client = _client(monkeypatch, unavailable)
    r = client.post(
        f"/v1/evolution/pack-promotions/{_REQUEST_ID}/approve",
        headers={"x-test-actor": "human-7"},
    )
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "evolution_unavailable"
    assert r.json()["detail"]["availability"] == "unavailable"

    client = _client(monkeypatch, None)
    r = client.post(
        f"/v1/evolution/pack-promotions/{_REQUEST_ID}/approve",
        headers={"x-test-actor": "human-7"},
    )
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "evolution_unavailable"


def test_an_unknown_request_is_a_404(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request id no domain holds is a 404, not a silent no-op."""
    client = _client(monkeypatch, _RecordingService(KeyError("unknown approval request 'nope'")))
    r = client.post(
        "/v1/evolution/pack-promotions/nope/approve", headers={"x-test-actor": "human-7"}
    )
    assert r.status_code == 404


def test_an_already_decided_request_is_a_409(monkeypatch: pytest.MonkeyPatch) -> None:
    """A recorded decision is final: a second decision is refused with 409."""
    client = _client(
        monkeypatch,
        _RecordingService(ValueError("approval request 'pack-approval-42' is already approved")),
    )
    r = client.post(
        f"/v1/evolution/pack-promotions/{_REQUEST_ID}/reject",
        headers={"x-test-actor": "human-7"},
    )
    assert r.status_code == 409
    assert "already approved" in r.json()["detail"]
