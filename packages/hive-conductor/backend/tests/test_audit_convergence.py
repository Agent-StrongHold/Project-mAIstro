"""P0.4: one durable audit store (Workspace cutover plan, #53 / #325).

Four security-relevant events -- a failed login, an elevation, a HITL cancel
and a denied tool call -- are driven through Hive's own backend paths with a
real SQLite Container bound where the bridge binds it. Each must leave exactly
one row readable through the Container's Sentinel ``AuditLog``. ``GET /v1/audit``
must serve that same store. Hive today keys JsonStore rows by username for auth
events and by ``user_id`` for chat-tool blocks; convergence must normalize to
``Principal.user_id`` (and later Workspace/Run — SQLite audit has neither column yet).

Today none of them reach the core store: Hive's ``log_audit`` writes
``stores.audit_log`` (a ``JsonStore``) and nothing in the Hive backend reaches
``container.audit_log``. HITL cancel does write the JsonStore
(``routes/hitl.py``); canonical ``_mutate_hitl`` still emits nothing.
Each such case is in ``KNOWN_GAPS``, where the test asserts the event is still
absent from the core store -- so the change that converges one fails here until
its entry is deleted.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
import services.audit_bridge as audit_bridge
import services.chat_completion as chat_completion
from routes.audit import log_audit
from services.audit_bridge import _pending_audit_tasks, bind_audit_event_loop
from services.workspace_authority import canonical_store_for_tests, create_workspace

from maistro.container import Container, create_container
from maistro.graph import Graph, Node
from maistro.graph.durable_runs import run_durable_graph
from maistro.graph.nodes import get_node
from maistro.runs.model import RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID, grant_workspace_membership
from maistro.types.config import AgentConfig
from maistro.types.security import AuditEntry

pytestmark = [pytest.mark.contract("cross-service")]

KNOWN_GAPS: frozenset[str] = frozenset()

# Seeded by conftest._seed_test_user.
_USER = ("user", "testuser", "testpass")
_ADMIN = ("admin", "testadmin", "adminpass")


@pytest.fixture
async def container(tmp_path: Path) -> AsyncIterator[Container]:
    built = await create_container(
        AgentConfig(
            router_api_key="test-key",
            database_url=f"sqlite:///{tmp_path / 'audit-convergence.db'}",
        )
    )
    try:
        yield built
    finally:
        await built.aclose()


@pytest.fixture
def booted(container: Container, monkeypatch: pytest.MonkeyPatch) -> Container:
    """Bind the Container to the running engine exactly where the bridge puts it."""
    from services.engine import get_engine

    monkeypatch.setattr(get_engine(), "_agent_port", SimpleNamespace(container=container))
    return container


@pytest.fixture
async def client(booted: Container) -> AsyncIterator[httpx.AsyncClient]:
    """The Hive app on the test's own event loop, so the SQLite pool is shared."""
    from main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as http:
        yield http


async def _login(client: httpx.AsyncClient, username: str, password: str) -> None:
    response = await client.post(
        "/v1/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text


async def _core_rows(container: Container) -> list[AuditEntry]:
    """Every unscoped row in the Container's audit store, newest first."""
    audit_log: Any = container.audit_log
    assert audit_log is not None
    rows: list[AuditEntry] = await audit_log.get_entries(limit=10_000)
    return rows


async def _assert_converges(
    case: str, container: Container, before: list[AuditEntry], expected_actor: str
) -> None:
    after = await _core_rows(container)
    new = after[: len(after) - len(before)]
    if case in KNOWN_GAPS:
        assert new == [], f"{case} now reaches the core AuditLog; delete it from KNOWN_GAPS"
        return
    assert len(new) == 1, new
    assert new[0].user_id == expected_actor


def test_known_gaps_name_real_cases() -> None:
    cases = {
        "failed_login",
        "elevation",
        "hitl_cancel",
        "denied_tool_call",
        "audit_read_path",
    }
    assert cases >= KNOWN_GAPS


async def test_failed_login_is_one_core_audit_row(
    client: httpx.AsyncClient, booted: Container
) -> None:
    _user_id, username, _password = _USER
    before = await _core_rows(booted)

    response = await client.post(
        "/v1/auth/login", json={"username": username, "password": "not-the-password"}
    )

    assert response.status_code == 401
    await _assert_converges("failed_login", booted, before, username)


async def test_elevation_is_one_core_audit_row(
    client: httpx.AsyncClient, booted: Container
) -> None:
    _user_id, username, password = _USER
    await _login(client, username, password)
    before = await _core_rows(booted)

    response = await client.post(
        "/v1/auth/elevate", json={"password": password, "task_id": f"task-{uuid4().hex}"}
    )

    assert response.status_code == 200, response.text
    await _assert_converges("elevation", booted, before, username)


async def _paused_hitl_run(container: Container, *, creator: str) -> str:
    """A real ``human.approve_draft`` Run paused on the Container's canonical spine."""
    workspace = await create_workspace(
        creator_user_id=creator,
        name=f"Audit Convergence {uuid4().hex[:8]}",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    await grant_workspace_membership(
        canonical_store_for_tests(), workspace.id, DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    root = await canonical_store_for_tests().project_store.root_for_workspace(workspace.id)
    graph = Graph(
        workspace_id=workspace.id,
        project_id=root.project_id,
        name="approval",
        nodes=[
            Node(
                node_id="ask",
                node_type="human.approve_draft",
                inputs={"draft": {"ticket": "PROJ-1"}, "timeout_seconds": 3600},
            )
        ],
    )
    assert container.run_store is not None
    assert container.graph_run_store is not None
    admitted = await container.run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    paused = await run_durable_graph(
        graph,
        store=container.graph_run_store,
        node_resolver=lambda _node_id, _graph: get_node("human.approve_draft")(),
        run_id=admitted.run_id,
        run_store=container.run_store,
    )
    assert paused.status is RunStatus.PAUSED
    return admitted.run_id


async def test_hitl_cancel_is_one_core_audit_row(
    client: httpx.AsyncClient, booted: Container
) -> None:
    user_id, username, password = _ADMIN
    await _login(client, username, password)
    run_id = await _paused_hitl_run(booted, creator=user_id)
    before = await _core_rows(booted)

    response = await client.post(f"/v1/hitl/{run_id}/ask/cancel")

    assert response.status_code == 200, response.text
    await _assert_converges("hitl_cancel", booted, before, username)


async def test_denied_tool_call_is_one_core_audit_row(booted: Container) -> None:
    """The chat tool loop's dispatch seam refuses an unapproved workflow run."""
    user_id = _USER[0]
    before = await _core_rows(booted)

    result = await chat_completion._execute_tool(
        "run_workflow", {"dag_id": f"dag-{uuid4().hex}"}, user_id
    )

    assert result["blocked"] is True
    await _assert_converges("denied_tool_call", booted, before, user_id)


async def test_core_decision_audit_is_admin_scoped(
    client: httpx.AsyncClient, booted: Container
) -> None:
    user_id, username, password = _USER
    await _login(client, username, password)
    marker = f"private-decision-{uuid4().hex}"
    assert booted.audit_log is not None
    await booted.audit_log.log(
        AuditEntry(
            timestamp=datetime.now(UTC),
            boundary="test",
            user_id=user_id,
            verdict="denied",
            detail=marker,
            request_id=marker,
        )
    )

    response = await client.get("/v1/audit")

    assert response.status_code == 403
    assert marker not in response.text


async def test_core_detail_cannot_bypass_admin_scope_via_legacy_replica(
    client: httpx.AsyncClient,
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stores

    await _login(client, _USER[1], _USER[2])
    marker = f"private-detail-{uuid4().hex}"
    log_audit("gate_block", _USER[1], detail={"decision": marker}, severity="warning")
    mirrored = [row for row in stores.audit_log.values() if marker in str(row)]
    assert len(mirrored) == 1
    assert any(marker in row.detail for row in await _core_rows(booted))
    path = f"/v1/audit/{mirrored[0]['id']}"

    # A known ID must not expose the replica of an admin-only decision, even
    # when its actor is the requesting principal. List/export deny this too.
    response = await client.get(path)
    assert response.status_code == 403
    assert marker not in response.text

    def forbidden_lookup(*args, **kwargs):
        pytest.fail("canonical authorization must precede legacy detail lookup")

    with monkeypatch.context() as patch:
        patch.setattr(stores.audit_log, "get", forbidden_lookup)
        for detail_path in (path, "/v1/audit/nonexistent-detail"):
            denied = await client.get(detail_path)
            assert denied.status_code == 403
            assert denied.json() == response.json()


async def test_sync_audit_bridge_is_visible_in_memory_pages_and_export(
    client: httpx.AsyncClient,
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sync route writer must maintain the same indexes as async log()."""

    from routes.audit import log_audit

    from maistro.security.sentinel.audit import InMemoryAuditLog

    audit_log = InMemoryAuditLog()
    monkeypatch.setattr(booted, "audit_log", audit_log)
    await _login(client, _ADMIN[1], _ADMIN[2])
    await asyncio.to_thread(log_audit, "test-index", "sync-actor", detail={"marker": "sync-bridge"})
    await audit_log.log(
        AuditEntry(boundary="test-index", user_id="async-actor", detail="async-write")
    )
    response = await client.get("/v1/audit", params={"action": "test-index", "limit": 1})
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["entries"][0]["actor"] == "async-actor"
    assert first["next_cursor"]
    response = await client.get(
        "/v1/audit",
        params={"action": "test-index", "limit": 1, "cursor": first["next_cursor"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["entries"][0]["detail"] == {"marker": "sync-bridge"}
    assert response.json()["next_cursor"] is None
    exported = await client.get("/v1/audit/export", params={"actor": "sync-actor"})
    assert exported.status_code == 200, exported.text
    assert len(exported.text.splitlines()) == 1
    assert "sync-bridge" in exported.text


async def test_audit_route_reads_the_core_audit_log(
    client: httpx.AsyncClient, booted: Container
) -> None:
    _user_id, username, password = _ADMIN
    await _login(client, username, password)
    marker = f"p0-4-{uuid4().hex}"
    audit_log = booted.audit_log
    assert audit_log is not None
    await audit_log.log(
        AuditEntry(
            timestamp=datetime.now(UTC),
            boundary="test",
            user_id="user",
            verdict="denied",
            detail=marker,
            request_id=marker,
        )
    )

    response = await client.get("/v1/audit")

    assert response.status_code == 200, response.text
    served = response.text.count(marker)
    if "audit_read_path" in KNOWN_GAPS:
        assert served == 0, "GET /v1/audit now serves the core AuditLog; delete it from KNOWN_GAPS"
        return
    assert served >= 1
    assert set(response.json()) == {"entries", "next_cursor"}
    assert len(response.json()["entries"]) <= 50


async def test_settings_projection_uses_bounded_core_pages(
    client: httpx.AsyncClient,
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The develop projection must not reintroduce a full-corpus audit read."""
    await _login(client, _ADMIN[1], _ADMIN[2])
    audit_log = booted.audit_log
    assert audit_log is not None
    for index in range(75):
        await audit_log.log(
            AuditEntry(boundary="settings_patch", user_id="system", detail=str(index))
        )
    await audit_log.log(AuditEntry(boundary="unrelated", user_id="system"))
    original_page = audit_log.get_page
    calls = []

    async def bounded_page(**kwargs):
        assert kwargs["limit"] == 50
        # #1050: the settings trail also serves Workspace preference writes
        # (profile_preference_set via Profile UI / PATCH / Agent profile_set).
        # Still per-action bounded pages — never a corpus materialization.
        assert kwargs["boundary"] in {
            "settings_patch",
            "settings_reload",
            "settings_update",
            "profile_preference_set",
        }
        calls.append(kwargs)
        return await original_page(**kwargs)

    async def forbidden_list(**kwargs):
        pytest.fail("projection must not materialize the corpus")

    monkeypatch.setattr(audit_log, "get_page", bounded_page)
    monkeypatch.setattr(audit_log, "get_entries", forbidden_list)
    response = await client.get("/v1/settings/audit", params={"limit": 60})
    assert response.status_code == 200, response.text
    assert len(response.json()) == 60
    assert [e["detail"]["message"] for e in response.json()] == [str(i) for i in range(74, 14, -1)]
    assert len(calls) == 5  # two matching pages, one empty page per other action
    assert sum(call["cursor"] is not None for call in calls) == 1


async def test_core_cursor_route_filters_before_page_and_streams_same_corpus(
    client: httpx.AsyncClient,
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _login(client, _ADMIN[1], _ADMIN[2])
    assert booted.audit_log is not None
    stamp = datetime.now(UTC)
    for index in range(5):
        await booted.audit_log.log(
            AuditEntry(
                timestamp=stamp,
                boundary="cursor-test",
                user_id="alice",
                verdict="denied",
                detail=f"entry-{index}",
                request_id="",  # absent correlation must not randomize IDs
            )
        )

    async def forbidden_list(**kwargs):
        pytest.fail("canonical HTTP pagination must not list-and-slice")

    monkeypatch.setattr(booted.audit_log, "get_entries", forbidden_list)
    first = await client.get("/v1/audit", params={"action": "cursor-test", "limit": 2})
    assert first.status_code == 200
    page = first.json()
    assert len(page["entries"]) == 2
    assert page["next_cursor"]
    assert (
        await client.get("/v1/audit", params={"action": "cursor-test", "limit": 2})
    ).json() == page
    await booted.audit_log.log(AuditEntry(boundary="unrelated", user_id="bob"))
    second = await client.get(
        "/v1/audit",
        params={
            "action": "cursor-test",
            "limit": 2,
            "cursor": page["next_cursor"],
        },
    )
    assert second.status_code == 200
    assert len(second.json()["entries"]) == 2
    assert {entry["id"] for entry in page["entries"]}.isdisjoint(
        entry["id"] for entry in second.json()["entries"]
    )
    export = await client.get(
        "/v1/audit/export",
        params={
            "action": "cursor-test",
            "actor": "alice",
            "severity": "warning",
        },
    )
    assert export.status_code == 200
    import json

    rows = [json.loads(line) for line in export.text.splitlines()]
    assert len(rows) == 5
    assert {row["detail"]["message"] for row in rows} == {f"entry-{i}" for i in range(5)}
    monkeypatch.setattr("routes.audit.EXPORT_MAX_ENTRIES", 3)
    capped = await client.get("/v1/audit/export", params={"action": "cursor-test"})
    assert capped.status_code == 200
    assert len(capped.text.splitlines()) == 3
    assert (await client.get("/v1/audit", params={"cursor": "invalid"})).status_code == 400


async def test_unmatchable_severity_returns_an_empty_page_without_querying(
    client: httpx.AsyncClient,
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Core's AuditLog has no `critical` severity: a filter it cannot match is
    an empty page by contract, answered before the authority is asked a
    question it cannot mean — never an error, never a proxied foreign value."""
    await _login(client, _ADMIN[1], _ADMIN[2])
    assert booted.audit_log is not None

    async def forbidden_page(**kwargs):
        pytest.fail(f"severity the authority cannot match must not reach it: {kwargs}")

    monkeypatch.setattr(booted.audit_log, "get_page", forbidden_page)
    page = await client.get("/v1/audit", params={"severity": "critical"})
    assert page.status_code == 200, page.text
    assert page.json() == {"entries": [], "next_cursor": None}
    export = await client.get("/v1/audit/export", params={"severity": "critical"})
    assert export.status_code == 200, export.text
    assert export.text == ""


@pytest.mark.parametrize(
    "path", ["/v1/audit", "/v1/audit/export", "/v1/settings/audit", "/v1/schedules/history"]
)
async def test_core_authorization_precedes_any_query(
    client: httpx.AsyncClient,
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    await _login(client, _USER[1], _USER[2])

    async def forbidden_query(**kwargs):
        pytest.fail("unauthorized audit read reached the store")

    monkeypatch.setattr(booted.audit_log, "get_page", forbidden_query)
    monkeypatch.setattr(booted.audit_log, "get_entries", forbidden_query)
    response = await client.get(path)
    assert response.status_code == 403


@pytest.mark.parametrize("canonical", [False, True], ids=["legacy", "canonical"])
def test_pm_audit_contract_against_each_production_authority(
    container: Container, monkeypatch: pytest.MonkeyPatch, canonical: bool
) -> None:
    """Run the external PM assertion against real routes, auth, and both stores.

    Only transport and boot binding differ from compose. Neither audit responses
    nor engine health are mocked, so selecting the wrong contract fails here.
    """
    import runpy
    from contextlib import closing

    import stores
    from adapters.maistro_core import MaistroCoreBridge, StubAgentPort
    from fastapi.testclient import TestClient
    from main import app
    from routes.auth import hash_password
    from services.engine import get_engine

    engine = get_engine()
    bridge = MaistroCoreBridge()
    bridge._container = container
    monkeypatch.setattr(engine, "_agent_port", bridge if canonical else StubAgentPort())
    monkeypatch.setattr(engine, "_state", "ready")
    monkeypatch.setattr(engine, "_configured", canonical)
    for user_id, username, password in (
        ("user", "pmuser", "pmpass1234"),
        ("admin", "admin", "adminpass123"),
    ):
        monkeypatch.setitem(
            stores.users,
            user_id,
            stores.users[user_id].model_copy(
                update={"username": username, "password_hash": hash_password(password)}
            ),
        )
    # The shared suite boot/binding is already installed. Don't start a second
    # lifespan when the external assertion opens its isolated administrator.
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: closing(TestClient(app)))
    namespace = runpy.run_path(str(Path(__file__).parents[2] / "tests/e2e/test_pm_workflow_api.py"))
    with closing(TestClient(app)) as pm:
        login = pm.post("/v1/auth/login", json={"username": "pmuser", "password": "pmpass1234"})
        assert login.status_code == 200
        namespace["TestAuditTrail"]().test_audit_log_has_entries(
            pm, login.cookies.get("hive_session")
        )


class _AsyncOnlyAuditLog:
    """Async-only AuditLog shaped like PgAuditLog (neither SQLite nor InMemory)."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def log(self, entry: AuditEntry) -> None:
        await asyncio.sleep(0)
        self.entries.append(entry)


async def test_write_core_audit_sync_from_running_loop_does_not_deadlock(
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Sync ``log_audit`` called on the ASGI loop thread schedules instead of deadlocking."""
    audit_log = _AsyncOnlyAuditLog()
    monkeypatch.setattr(booted, "audit_log", audit_log)
    bind_audit_event_loop(asyncio.get_running_loop())

    try:
        with caplog.at_level(logging.ERROR, logger="services.audit_bridge"):
            started = time.monotonic()
            log_audit("async_loop_sync_call", "alice", detail={"ok": True})
            elapsed = time.monotonic() - started
            if _pending_audit_tasks:
                await asyncio.gather(*list(_pending_audit_tasks))
    finally:
        bind_audit_event_loop(None)

    assert elapsed < 1.0, f"write_core_audit_sync blocked the event loop for {elapsed:.2f}s"
    assert not [r for r in caplog.records if "core audit write failed" in r.getMessage()]
    assert [e.boundary for e in audit_log.entries] == ["async_loop_sync_call"]


async def test_write_core_audit_sync_from_worker_thread_blocks_until_persisted(
    booted: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sync ``log_audit`` from a worker thread still completes before returning."""
    audit_log = _AsyncOnlyAuditLog()
    monkeypatch.setattr(booted, "audit_log", audit_log)
    bind_audit_event_loop(asyncio.get_running_loop())

    try:
        await asyncio.to_thread(log_audit, "worker_thread_sync_call", "bob")
    finally:
        bind_audit_event_loop(None)

    assert [e.boundary for e in audit_log.entries] == ["worker_thread_sync_call"]


@pytest.mark.asyncio
async def test_write_core_audit_sync_from_running_event_loop_does_not_deadlock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Calling sync audit bridge from an async route on PgAuditLog must not self-deadlock."""
    recorded: list[AuditEntry] = []

    class _AsyncOnlyPgAuditStub:
        async def log(self, entry: AuditEntry) -> None:
            recorded.append(entry)

    def _forbid_cross_thread_deadlock(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("run_coroutine_threadsafe on the currently running loop deadlocks the loop")

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(audit_bridge, "_main_loop", loop)
    monkeypatch.setattr(audit_bridge, "core_audit_log", lambda: _AsyncOnlyPgAuditStub())
    monkeypatch.setattr(audit_bridge, "_engine_container", lambda: None)
    monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", _forbid_cross_thread_deadlock)

    entry = AuditEntry(boundary="workshop_auto_actions_update", user_id="u-1", detail="{}")
    audit_bridge.write_core_audit_sync(entry)
    await asyncio.sleep(0)

    assert recorded == [entry]
