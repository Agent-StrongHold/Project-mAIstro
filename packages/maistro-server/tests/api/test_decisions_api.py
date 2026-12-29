"""HTTP surface for setup cards and learned preferences (ADR-122826-b70a)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.decisions.engine import DecisionEngine
from maistro.decisions.learning_store import LearningStore
from maistro.decisions.setup_cards import SETUP_FAMILY, SetupGuide
from maistro.identity import Principal
from maistro_server.api import decisions as api
from maistro_server.api.auth import verify_api_key


def _as(app: FastAPI, user: str) -> None:
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id=user, roles=frozenset({"user"})
    )


@pytest.fixture
def client() -> Iterator[tuple[FastAPI, TestClient]]:
    app = FastAPI()
    app.include_router(api.router)
    _as(app, "ann")
    api.configure_decisions(SetupGuide(DecisionEngine(LearningStore(), [SETUP_FAMILY])))
    with TestClient(app) as http:
        yield app, http
    api.configure_decisions(None)


def _select(http: TestClient) -> str:
    body = http.post("/decisions/setup-cards/select", json={"message": "connect a model"}).json()
    assert body["mode"] == "card" and body["cards"][0]["card_id"] == "setup.models"
    return str(body["decision_id"])


@pytest.mark.ac("ADR-122826-b70a/AC-9")
def test_full_flow(client: tuple[FastAPI, TestClient]) -> None:
    app, http = client
    assert len(http.get("/decisions/setup-cards").json()) == 5
    did = _select(http)
    assert http.get(f"/decisions/{did}").json()["shown_at"] is None
    assert http.post(f"/decisions/{did}/shown").json()["shown_at"]
    url = f"/decisions/{did}/responses"
    swap = {"action_id": "1", "kind": "replace", "replacement_id": "setup.menu"}
    first = http.post(url, json=swap).json()
    assert http.post(url, json=swap).json() == first
    (prefs,) = http.get("/decisions/preferences").json()
    assert prefs["liked"] == ["setup.menu"] and prefs["disliked"] == ["setup.models"]

    _as(app, "bob")
    assert http.get(f"/decisions/{did}").status_code == 404
    assert http.post(url, json={"action_id": "2", "kind": "lock"}).status_code == 404
    assert http.get("/decisions/preferences").json() == []

    _as(app, "ann")
    assert http.delete("/decisions/preferences").status_code == 204
    assert http.get(f"/decisions/{did}").status_code == 404


def test_rejections(client: tuple[FastAPI, TestClient]) -> None:
    _, http = client
    url = f"/decisions/{_select(http)}/responses"
    assert http.post(url, json={"action_id": "1", "kind": "lock"}).status_code == 200
    for other in ("elsewhere", "none"):
        bad = {"action_id": "2", "kind": "replace", "replacement_id": other}
        assert http.post(url, json=bad).status_code == 422
    assert http.post(url, json={"action_id": "2", "kind": "replace"}).status_code == 422
    for message in (" ", "k" * 2001):
        r = http.post("/decisions/setup-cards/select", json={"message": message})
        assert r.status_code == 422 and "kkkk" not in r.text
    api.configure_decisions(None)
    assert http.get("/decisions/setup-cards").status_code == 503


async def test_wiring_follows_the_pool() -> None:
    api.start_decisions(object())
    assert isinstance(api.get_guide(), SetupGuide)
    await api.stop_decisions()
    api.start_decisions(None)
    await api.stop_decisions()
    with pytest.raises(api.HTTPException):
        api.get_guide()


async def test_refit_loop_survives_failures() -> None:
    done = asyncio.Event()
    calls: list[int] = []

    class Engine:
        async def refit_all(self) -> int:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("db down")
            done.set()
            return 1

    engine: Any = Engine()
    api.start_refit_loop(engine, 0.001)
    await asyncio.wait_for(done.wait(), 5)
    await api.stop_decisions()
    assert len(calls) >= 2


def test_mounted_on_the_server() -> None:
    from maistro_server.main import app

    assert "/v1/decisions/setup-cards" in app.openapi()["paths"]
