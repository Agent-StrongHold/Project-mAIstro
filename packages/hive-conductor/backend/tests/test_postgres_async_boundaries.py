"""Async code that needs the stores, on the PostgreSQL deployment tier.

There the stores sit behind a synchronous adapter that refuses to run on the
event loop (it would deadlock the loop it needs). Code that is reached from
async handlers therefore has to take its store work to a worker thread, or
await the async resolver. These tests drive the places that used to call the
adapter on the loop and answer for it with the wrong thing: a first-run wizard
that could never be reached, a device credential that crashed the request, and
WebSocket handshakes that refused every live session.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import stores
from routes import auth as auth_routes
from routes import missions as missions_routes
from routes import ws as ws_routes
from services import username_registry, voice_identity
from services.event_fanout import InProcessFanout, set_event_fanout

from maistro.security.passwords import hash_password

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from _scaling_pg_double import (  # noqa: E402
    PgConductor,
    make_account,
    pg_conductor,
    session_document,
)


@pytest.fixture
async def pg() -> AsyncIterator[PgConductor]:
    async with pg_conductor() as conductor:
        yield conductor


@pytest.fixture(autouse=True)
def _fanout():
    installed = InProcessFanout()
    set_event_fanout(installed)
    yield installed
    set_event_fanout(None)


class _FakeWebSocket:
    """Just enough of a WebSocket for the handshake helpers and the DAG stream."""

    def __init__(self, *, cookies: dict[str, str] | None = None, **headers: str) -> None:
        self.cookies = cookies or {}
        self.headers = {k.lower().replace("_", "-"): v for k, v in headers.items()}
        self.query_params: dict[str, str] = {}
        self.closed: tuple[int, str | None] | None = None
        self.accepted = False
        self.sent: list[Any] = []

    async def accept(self) -> None:
        self.accepted = True

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        if self.closed is None:
            self.closed = (code, reason)

    async def send_json(self, data: Any) -> None:
        self.sent.append(data)


# ---------------------------------------------------------------------------
# The helper itself
# ---------------------------------------------------------------------------


async def test_store_work_runs_off_the_loop_only_where_the_stores_need_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main_thread = threading.get_ident()
    seen: list[int] = []

    def work() -> str:
        seen.append(threading.get_ident())
        return "done"

    monkeypatch.setattr(stores, "_persisted", SimpleNamespace(bypass_local_cache=True))
    assert await stores.run_blocking_store_call(work) == "done"
    monkeypatch.setattr(stores, "_persisted", SimpleNamespace(bypass_local_cache=False))
    assert await stores.run_blocking_store_call(work) == "done"
    monkeypatch.setattr(stores, "_persisted", None)
    assert await stores.run_blocking_store_call(work) == "done"

    on_postgres, on_sqlite, in_memory = seen
    assert on_postgres != main_thread
    assert on_sqlite == main_thread
    assert in_memory == main_thread


# ---------------------------------------------------------------------------
# First-run setup, before there is an account to sign in with
# ---------------------------------------------------------------------------


async def test_the_setup_wizard_is_reachable_on_an_empty_database(pg: PgConductor) -> None:
    async with pg.client() as client:
        questions = await client.get("/v1/setup/questions")
        models = await client.get("/v1/settings/models")
        # What is not part of first-run setup stays behind a session.
        agents = await client.get("/v1/dags")

    assert questions.status_code == 200
    assert models.status_code == 200
    assert agents.status_code == 401


async def test_the_setup_wizard_closes_when_the_first_account_exists(pg: PgConductor) -> None:
    await pg.add_account(make_account("u-alice", "alice"))

    async with pg.client() as client:
        questions = await client.get("/v1/setup/questions")
        models = await client.get("/v1/settings/models")

    assert questions.status_code == 401
    assert models.status_code == 401


async def test_the_setup_wizard_closes_when_setup_has_been_recorded(pg: PgConductor) -> None:
    await pg.backend.put_raw("sessions", "__hive_setup__", json.dumps({"configured": True}))

    async with pg.client() as client:
        questions = await client.get("/v1/setup/questions")

    assert questions.status_code == 401


async def test_unreadable_setup_state_keeps_the_wizard_closed_and_says_so(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> bool:
        raise RuntimeError("store unavailable")

    monkeypatch.setattr("routes.setup._is_setup_complete", broken)

    with caplog.at_level("WARNING", logger="hive.auth_middleware"):
        async with pg.client() as client:
            questions = await client.get("/v1/setup/questions")

    assert questions.status_code == 401
    assert any("setup state unreadable" in record.getMessage() for record in caplog.records)


# ---------------------------------------------------------------------------
# The voice device credential
# ---------------------------------------------------------------------------

_DEVICE_KEY = "device-key-0123456789"
_PASSWORD = "Correct-Horse-Battery-9!"


async def _voice_configured(pg: PgConductor, monkeypatch: pytest.MonkeyPatch) -> None:
    account = make_account("u-voice", "voice-user", password_hash=hash_password(_PASSWORD))
    await asyncio.to_thread(username_registry.create_users, [account])
    monkeypatch.setenv("VOICE_SERVICE_KEY", _DEVICE_KEY)
    monkeypatch.setenv("VOICE_SERVICE_ACCOUNT", "voice-user")


async def test_the_device_credential_authenticates_voice_requests(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _voice_configured(pg, monkeypatch)

    async with pg.client() as client:
        with_key = await client.post(
            "/v1/voice/converse", headers={"Authorization": f"Bearer {_DEVICE_KEY}"}
        )
        wrong_key = await client.post(
            "/v1/voice/converse", headers={"Authorization": "Bearer not-the-device-key"}
        )
        elsewhere = await client.get("/v1/dags", headers={"Authorization": f"Bearer {_DEVICE_KEY}"})

    # Past the door (whatever the route itself says about an empty request).
    assert with_key.status_code not in (401, 500)
    assert wrong_key.status_code == 401
    # The key is scoped to /v1/voice/.
    assert elsewhere.status_code == 401


async def test_a_failing_device_credential_check_is_a_401_not_a_crash(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_authorization: str | None) -> dict[str, Any] | None:
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(voice_identity, "principal_for", broken)

    async with pg.client() as client:
        response = await client.post(
            "/v1/voice/converse", headers={"Authorization": f"Bearer {_DEVICE_KEY}"}
        )

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# WebSocket handshakes
# ---------------------------------------------------------------------------


async def _elevated_dag_writer(pg: PgConductor) -> str:
    """A live session whose owner holds ``dags.write`` through a task elevation."""
    account = make_account("u-alice", "alice", permissions=["dags.write"])
    await pg.add_account(account)
    expires = (auth_routes._session_now() + timedelta(minutes=10)).isoformat()
    return await pg.add_session(
        "cookie-alice",
        session_document(
            account,
            elevated_grants={"ops-console": ["dags.write"]},
            elevated_grant_expires={"ops-console": expires},
        ),
    )


async def test_a_live_session_passes_the_socket_handshake(pg: PgConductor) -> None:
    session_id = await pg.login(
        make_account("u-alice", "alice", permissions=["dags.write"]), "cookie-alice"
    )
    socket = _FakeWebSocket(cookies={"hive_session": session_id})

    user = await ws_routes._authenticate(socket)  # type: ignore[arg-type]
    refreshed = await ws_routes._refresh_authenticated_activity(socket)  # type: ignore[arg-type]

    assert user is not None
    assert user["id"] == "u-alice"
    assert refreshed is not None
    assert socket.closed is None


async def test_a_socket_handshake_checks_the_permission_of_a_live_session(
    pg: PgConductor,
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    socket = _FakeWebSocket(cookies={"hive_session": session_id})

    user = await ws_routes._authenticate(socket, permission="dags.write")  # type: ignore[arg-type]

    assert user is None
    assert socket.closed == (1008, "Permission 'dags.write' required")


async def test_a_socket_handshake_refuses_an_unknown_session(pg: PgConductor) -> None:
    await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    socket = _FakeWebSocket(cookies={"hive_session": "not-a-session"})

    user = await ws_routes._authenticate(socket)  # type: ignore[arg-type]

    assert user is None
    assert socket.closed == (1008, "Authentication required")


async def _last_activity(pg: PgConductor, session_id: str) -> datetime:
    stored = json.loads(await pg.backend.get_raw("sessions", session_id) or "{}")
    return datetime.fromisoformat(stored["last_activity_at"])


async def test_a_socket_handshake_touches_activity_only_after_it_passes(pg: PgConductor) -> None:
    long_ago = auth_routes._session_now() - timedelta(minutes=10)
    session_id = await pg.login(
        make_account("u-alice", "alice"), "cookie-alice", last_activity_at=long_ago
    )
    denied = _FakeWebSocket(cookies={"hive_session": session_id})

    # A handshake that fails the permission check must not slide the idle window.
    assert (
        await ws_routes._refresh_authenticated_activity(  # type: ignore[arg-type]
            denied, permission="dags.write"
        )
        is None
    )
    assert denied.closed is not None
    assert await _last_activity(pg, session_id) == long_ago

    # One that passes does.
    passing = _FakeWebSocket(cookies={"hive_session": session_id})
    assert await ws_routes._refresh_authenticated_activity(passing) is not None  # type: ignore[arg-type]
    assert await _last_activity(pg, session_id) > long_ago


async def test_the_dag_socket_reports_a_missing_dag_instead_of_crashing(pg: PgConductor) -> None:
    session_id = await _elevated_dag_writer(pg)
    socket = _FakeWebSocket(cookies={"hive_session": session_id})
    user = await ws_routes._authenticate(socket, permission="dags.write")  # type: ignore[arg-type]
    assert user is not None

    await ws_routes._stream_dag_run(socket, "no-such-dag", user, scope=None)  # type: ignore[arg-type]

    assert socket.sent == [{"error": "dag not found"}]
    assert socket.closed is not None


async def test_the_dag_socket_answers_a_failing_lookup_instead_of_dropping_the_socket(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id = await _elevated_dag_writer(pg)
    socket = _FakeWebSocket(cookies={"hive_session": session_id})
    user = await ws_routes._authenticate(socket, permission="dags.write")  # type: ignore[arg-type]
    assert user is not None

    def unreachable(_dag_id: str) -> None:
        raise TimeoutError("password=hunter2 store timed out")

    monkeypatch.setattr(stores.dags, "get", unreachable)

    await ws_routes._stream_dag_run(socket, "d-1", user, scope=None)  # type: ignore[arg-type]

    assert [frame["status"] for frame in socket.sent] == ["failed"]
    assert "hunter2" not in json.dumps(socket.sent)
    assert socket.closed is not None


async def test_the_dag_socket_runs_the_dag_it_found(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    dag = {"id": "d-1", "name": "demo", "nodes": [], "edges": []}
    await pg.backend.put_raw("dags", "d-1", json.dumps(dag))
    session_id = await _elevated_dag_writer(pg)
    socket = _FakeWebSocket(cookies={"hive_session": session_id})
    user = await ws_routes._authenticate(socket, permission="dags.write")  # type: ignore[arg-type]
    assert user is not None
    ran: list[dict[str, Any]] = []

    async def record(_websocket: Any, *, dag_id: str, dag: dict, scope: Any) -> None:
        ran.append({"dag_id": dag_id, "dag": dag})

    monkeypatch.setattr(ws_routes, "_stream_canonical_run", record)

    await ws_routes._stream_dag_run(socket, "d-1", user, scope=None)  # type: ignore[arg-type]

    assert socket.accepted is True
    assert ran == [{"dag_id": "d-1", "dag": dag}]


# ---------------------------------------------------------------------------
# Deleting a mission revokes the elevation granted for it
# ---------------------------------------------------------------------------


async def test_deleting_a_mission_revokes_the_elevation_granted_for_it(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = make_account("u-alice", "alice", permissions=["rsi.execute"])
    await pg.add_account(account)
    expires = (auth_routes._session_now().replace(microsecond=0)).isoformat()
    await pg.add_session(
        "cookie-alice",
        session_document(
            account,
            elevated_grants={"ops-console": ["rsi.execute"], "other-task": ["rsi.execute"]},
            elevated_grant_expires={"ops-console": expires, "other-task": expires},
        ),
    )

    class _Engine:
        _backend = object()

        async def cancel_task(self, _task_id: str, *, user_id: str) -> bool:
            return True

    monkeypatch.setattr(missions_routes, "get_engine", lambda: _Engine())
    monkeypatch.setattr(missions_routes, "_user_id", lambda _request: "u-alice")

    await missions_routes.delete_mission("ops-console", SimpleNamespace())  # type: ignore[arg-type]

    stored = json.loads(await pg.backend.get_raw("sessions", "cookie-alice") or "{}")
    assert stored["elevated_grants"] == {"other-task": ["rsi.execute"]}


class _CountingLock:
    """Stands in for the session lock and counts how often it is taken."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.entered = 0

    def __enter__(self) -> Any:
        self.entered += 1
        return self._inner.__enter__()

    def __exit__(self, *exc: Any) -> Any:
        return self._inner.__exit__(*exc)


async def test_revoking_a_task_elevation_reads_every_session_once_and_locks_only_the_holders(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    expires = (auth_routes._session_now() + timedelta(minutes=10)).isoformat()
    for index in range(30):
        account = make_account(f"u-{index}", f"user{index}", permissions=["rsi.execute"])
        await pg.add_account(account)
        holds = index in (3, 17)
        await pg.add_session(
            f"cookie-{index}",
            session_document(
                account,
                elevated_grants={"ops-console": ["rsi.execute"]} if holds else {},
                elevated_grant_expires={"ops-console": expires} if holds else {},
            ),
        )
    lock = _CountingLock(auth_routes._SESSION_LOCK)
    monkeypatch.setattr(auth_routes, "_SESSION_LOCK", lock)
    row_reads: list[str] = []
    real_get = stores.sessions.get
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, *a, **k: (row_reads.append(key), real_get(key, *a, **k))[1],
    )

    revoked = await asyncio.to_thread(auth_routes.revoke_task_elevation_for_task, "ops-console")

    assert revoked == 2
    # No row-by-row ``get`` walk, and the process-wide lock is taken once per
    # session that actually holds the grant, not across the whole table.
    assert row_reads == []
    assert lock.entered == 2
    for index in range(30):
        stored = json.loads(await pg.backend.get_raw("sessions", f"cookie-{index}") or "{}")
        assert "ops-console" not in stored["elevated_grants"]
