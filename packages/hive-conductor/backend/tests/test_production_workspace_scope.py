"""Production Hive task submission names a Workspace without a shared proof key (#3343)."""

from __future__ import annotations

import importlib
import pathlib
import sys
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from maistro.tasks.http_contract import DELEGATION_HEADER, WORKSPACE_ID_HEADER
from maistro.tasks.models import TaskCreate

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


def _backend_module() -> Any:
    return importlib.import_module("adapters.task_backend")


def _task_body() -> dict[str, Any]:
    return {
        "task_id": "srv-1",
        "status": "queued",
        "description": "ship it",
        "workspace": "/tmp/maistro-workspace",  # nosec B108 -- TaskCreate fixture
        "tier": 2,
        "phase": "queued",
        "progress": {"subtasks": 0, "completed": 0, "current": ""},
        "result": None,
        "created_at": "2026-08-30T00:00:00Z",
        "started_at": None,
        "completed_at": None,
    }


async def test_named_workspace_crosses_the_production_http_boundary(
    monkeypatch,
) -> None:
    task_backend_module = _backend_module()
    backend_type = task_backend_module.MaistroServerTaskBackend
    seen_headers: dict[str, str] = {}

    class _Client:
        async def post(
            self,
            url: str,
            *,
            headers: dict[str, str],
            json: object,
        ) -> httpx.Response:
            del json
            seen_headers.update(headers)
            return httpx.Response(
                202,
                request=httpx.Request("POST", url),
                json={"task_id": "srv-1", "status": "queued", "task": _task_body()},
            )

    @asynccontextmanager
    async def _client(*, timeout: float):
        assert timeout == 30.0
        yield _Client()

    monkeypatch.setattr(task_backend_module, "shared_client", _client)
    backend = backend_type(
        base_url="http://maistro-server",
        api_key="secret",
    )

    record = await backend.submit(
        TaskCreate(description="ship it"),
        user_id="user-1",
        workspace_id="workspace-a",
    )

    assert record.id == "srv-1"
    assert seen_headers[WORKSPACE_ID_HEADER] == "workspace-a"
    assert "X-Maistro-Workspace-Signature" not in seen_headers
    assert seen_headers["Authorization"] == "Bearer secret"
    assert DELEGATION_HEADER not in seen_headers


async def test_shared_bridge_admits_the_authenticated_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hive submits with its service credential; membership is the server's check."""
    task_backend_module = _backend_module()
    import tempfile
    from pathlib import Path
    from unittest.mock import patch

    import aiosqlite
    from fastapi.testclient import TestClient
    from main import app as hive_app
    from services.engine import EngineService

    from maistro.config.settings import get_settings
    from maistro.runs.store_boundary import RunStoreBoundary
    from maistro.runs.wiring import wire_execution_spine
    from maistro.tasks import queue as queue_module
    from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
    from maistro_server.api.runs import configure_run_boundary, configure_run_store
    from maistro_server.api.workspace_access import configure_workspace_store
    from maistro_server.main import app as server_app

    monkeypatch.setenv("API_KEYS", '["conductor:service-secret"]')
    get_settings.cache_clear()

    previous_queue = queue_module._queue
    queue_module._queue = None
    tmp = tempfile.TemporaryDirectory()
    conn = await aiosqlite.connect(Path(tmp.name) / "spine.db")
    (
        scope_store,
        run_store,
        admitter,
        _templates,
        _schedules,
        _continuations,
    ) = await wire_execution_spine(conn, workspace_id="default")
    workspaces = InMemoryWorkspaceStore(project_store=scope_store)
    await workspaces.create(creator_user_id="dev", name="default", workspace_id="default")
    await workspaces.set_membership("default", user_id="conductor", role=WorkspaceRole.CONTRIBUTOR)
    run_store.bind_workspace_store(workspaces)
    queue_module.configure_task_queue(admitter=admitter)
    configure_run_store(run_store)
    configure_workspace_store(workspaces)
    configure_run_boundary(RunStoreBoundary(run_store, workspaces, scope_store))

    @asynccontextmanager
    async def _server_client(*, timeout: float):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server_app),
            base_url="http://maistro-server",
            timeout=timeout,
        ) as client:
            yield client

    monkeypatch.setattr(task_backend_module, "shared_client", _server_client)
    backend = task_backend_module.MaistroServerTaskBackend(
        base_url="http://maistro-server",
        api_key="service-secret",
        service_principal="conductor",
    )

    try:
        alice_client = TestClient(hive_app)
        logged_in = alice_client.post(
            "/v1/auth/login",
            json={"username": "testuser", "password": "testpass"},
        )
        assert logged_in.status_code == 200

        engine = EngineService()
        engine._backend = backend
        with patch("services.engine._singleton", engine):
            alice_response = alice_client.post(
                "/v1/tasks",
                json={"name": "Alice work", "user_id": "bob"},
            )
        assert alice_response.status_code == 200
        alice_id = alice_response.json()["id"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server_app),
            base_url="http://maistro-server",
        ) as client:
            headers = backend._headers(user_id="user")
            own = await client.get(f"/tasks/{alice_id}", headers=headers)
            refused = await client.post(
                "/tasks",
                headers={
                    "Authorization": "Bearer service-secret",
                    DELEGATION_HEADER: "any-envelope-at-all",
                },
                json={"description": "delegated", "workspace": "/tmp/maistro-workspace"},  # nosec B108 -- refused before the path is used
            )

        assert own.status_code == 200
        assert own.json()["user_id"] == "conductor"
        assert refused.status_code == 403
    finally:
        configure_run_store(None)
        configure_run_boundary(None)
        configure_workspace_store(None)
        queue_module._queue = previous_queue
        await conn.close()
        tmp.cleanup()
        get_settings.cache_clear()


async def test_named_workspace_does_not_need_a_scope_proof_key(monkeypatch) -> None:
    task_backend_module = _backend_module()
    seen_headers: dict[str, str] = {}

    class _Client:
        async def post(
            self,
            url: str,
            *,
            headers: dict[str, str],
            json: object,
        ) -> httpx.Response:
            del json
            seen_headers.update(headers)
            return httpx.Response(
                202,
                request=httpx.Request("POST", url),
                json={"task_id": "srv-1", "status": "queued", "task": _task_body()},
            )

    @asynccontextmanager
    async def _client(*, timeout: float):
        yield _Client()

    monkeypatch.setattr(task_backend_module, "shared_client", _client)
    backend = task_backend_module.MaistroServerTaskBackend(
        base_url="http://maistro-server",
        api_key="secret",
        workspace_scope_key="",
    )

    record = await backend.submit(
        TaskCreate(description="ship it"),
        user_id="user-1",
        workspace_id="workspace-a",
    )
    assert record.id == "srv-1"
    assert seen_headers[WORKSPACE_ID_HEADER] == "workspace-a"

    with pytest.raises(ValueError, match="workspace_id must be a non-empty string"):
        await backend.submit(
            TaskCreate(description="ship it"),
            user_id="user-1",
            workspace_id="   ",
        )


async def test_unscoped_submission_does_not_fabricate_workspace_scope(
    monkeypatch,
) -> None:
    task_backend_module = _backend_module()
    backend_type = task_backend_module.MaistroServerTaskBackend
    seen_headers: dict[str, str] = {}

    class _Client:
        async def post(
            self,
            url: str,
            *,
            headers: dict[str, str],
            json: object,
        ) -> httpx.Response:
            del json
            seen_headers.update(headers)
            return httpx.Response(
                202,
                request=httpx.Request("POST", url),
                json={"task_id": "srv-1", "status": "queued", "task": _task_body()},
            )

    @asynccontextmanager
    async def _client(*, timeout: float):
        assert timeout == 30.0
        yield _Client()

    monkeypatch.setattr(task_backend_module, "shared_client", _client)
    backend = backend_type(
        base_url="http://maistro-server",
        api_key=None,
        workspace_scope_key="",
    )

    await backend.submit(TaskCreate(description="ship it"), user_id="user-1")

    assert WORKSPACE_ID_HEADER not in seen_headers
