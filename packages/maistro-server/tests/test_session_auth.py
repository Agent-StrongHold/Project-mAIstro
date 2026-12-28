"""Session-cookie auth against the real canonical User store."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from maistro.users import InMemoryUserStore, UserStatus
from maistro_server.api import session_auth
from maistro_server.main import app


@pytest.fixture
def client_and_store():
    store = InMemoryUserStore()
    user = asyncio.run(
        store.create(
            username="alice",
            password="correct horse",
            permissions=["graphs.write", "proposals.approve"],
        )
    )
    previous = getattr(app.state, "container", None)
    app.state.container = SimpleNamespace(user_store=store)
    session_auth._session_store.clear()
    client = TestClient(app, base_url="https://testserver")
    try:
        yield client, store, user
    finally:
        session_auth._session_store.clear()
        app.state.container = previous


def test_login_rejects_wrong_password(client_and_store) -> None:
    client, _, _ = client_and_store
    response = client.post("/v1/auth/login", json={"username": "alice", "password": "wrong"})
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid credentials"


def test_login_whoami_and_logout(client_and_store) -> None:
    client, _, user = client_and_store
    login = client.post("/v1/auth/login", json={"username": "alice", "password": "correct horse"})
    assert login.status_code == 200
    assert login.json()["user"]["user_id"] == user.id
    assert login.json()["user"]["permissions"] == ["graphs.write", "proposals.approve"]
    assert "maistro_session" in client.cookies

    whoami = client.get("/v1/auth/whoami")
    assert whoami.status_code == 200
    assert whoami.json()["authenticated"] is True
    assert whoami.json()["user"]["user_id"] == user.id

    logout = client.post("/v1/auth/logout")
    assert logout.status_code == 200
    assert client.get("/v1/auth/whoami").json() == {"authenticated": False}


def test_disabling_user_revokes_live_session(client_and_store) -> None:
    client, store, user = client_and_store
    client.post("/v1/auth/login", json={"username": "alice", "password": "correct horse"})
    assert client.get("/v1/auth/whoami").json()["authenticated"] is True

    asyncio.run(store.set_status(user.id, UserStatus.DISABLED))

    assert client.get("/v1/auth/whoami").json() == {"authenticated": False}


def test_elevate_reauthenticates_and_records_task_scoped_grant(client_and_store) -> None:
    client, _, _ = client_and_store
    client.post("/v1/auth/login", json={"username": "alice", "password": "correct horse"})

    denied = client.post(
        "/v1/auth/elevate",
        json={"task_id": "task-1", "password": "wrong", "permissions": ["graphs.write"]},
    )
    assert denied.status_code == 401

    granted = client.post(
        "/v1/auth/elevate",
        json={"task_id": "task-1", "password": "correct horse", "permissions": ["graphs.write"]},
    )
    assert granted.status_code == 200
    assert granted.json()["task_id"] == "task-1"
    assert granted.json()["permissions"] == ["graphs.write"]

    session_id = client.cookies.get("maistro_session")
    record = session_auth._session_store[session_id]
    assert record["grants"]["task-1"]["permissions"] == ["graphs.write"]
