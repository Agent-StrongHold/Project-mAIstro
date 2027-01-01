"""Workspace composition door: membership, registry, revision, and durability."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workshop.model import (
    LayoutPersistenceError,
    WidgetRegistration,
)
from maistro.workshop.pg_store import PgWidgetRegistry, PgWorkspaceLayoutStore
from maistro.workshop.registry import InMemoryWidgetRegistry
from maistro.workshop.runtime import WorkshopCompositionRuntime
from maistro.workshop.sqlite_store import SqliteWidgetRegistry, SqliteWorkspaceLayoutStore
from maistro.workshop.stores import InMemoryWorkspaceLayoutStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import workspace_composition
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app

_DIGEST = "a" * 64


def _principal(user_id: str) -> Principal:
    return Principal(user_id=user_id, roles=frozenset({"user"}))


def _as_user(app: FastAPI, user_id: str) -> None:
    app.dependency_overrides[verify_api_key] = lambda: _principal(user_id)


def _registration(widget_id: str, host: str) -> WidgetRegistration:
    return WidgetRegistration(
        widget_id=widget_id,
        host=host,  # type: ignore[arg-type]
        title="Goal widget",
        extension_id="acme.goals",
        version="1.2.3",
        source_sha256=_DIGEST,
    )


def _instance(instance_id: str, widget_id: str, *, pinned: bool = False) -> dict[str, object]:
    return {
        "id": instance_id,
        "widget_id": widget_id,
        "pinned": pinned,
        "position": 0,
    }


@pytest.fixture
async def api() -> AsyncIterator[
    tuple[
        FastAPI,
        TestClient,
        InMemoryWorkspaceStore,
        InMemoryProjectScopeStore,
        InMemoryWidgetRegistry,
    ]
]:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    registry = InMemoryWidgetRegistry()
    runtime = WorkshopCompositionRuntime(InMemoryWorkspaceLayoutStore(), registry)
    app = FastAPI()
    app.state.container = SimpleNamespace(project_scope_store=projects)
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    workspace_composition.configure_workspace_composition(runtime)
    client = TestClient(app)
    try:
        yield app, client, workspaces, projects, registry
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)
        workspace_composition.configure_workspace_composition(None)


async def _owned(api, *, contributor: str | None = None, member: str | None = None):
    app, client, workspaces, projects, registry = api
    workspace = await workspaces.create(creator_user_id="alice", name="Studio")
    if contributor is not None:
        await workspaces.set_membership(
            workspace.workspace_id, user_id=contributor, role=WorkspaceRole.CONTRIBUTOR
        )
    if member is not None:
        await workspaces.set_membership(
            workspace.workspace_id, user_id=member, role=WorkspaceRole.MEMBER
        )
    root = await projects.root_for_workspace(workspace.workspace_id)
    await registry.register(_registration("goal_widget", "home"))
    await registry.register(_registration("goal_widget", "project"))
    return app, client, workspace, root, registry


async def test_member_reads_empty_home_and_contributor_saves_a_registered_widget(api) -> None:
    app, client, workspace, _root, _registry = await _owned(api, contributor="bob", member="cara")
    _as_user(app, "cara")
    empty = client.get(f"/workspaces/{workspace.workspace_id}/composition")
    assert empty.status_code == 200
    assert empty.json()["revision"] == 0
    assert empty.json()["regions"] == []

    _as_user(app, "bob")
    saved = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={"expected_revision": 0, "regions": [_instance("wi-1", "goal_widget")]},
    )
    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    assert saved.json()["regions"][0]["widget_id"] == "goal_widget"

    _as_user(app, "cara")
    refused = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={"regions": [_instance("wi-2", "goal_widget")]},
    )
    assert refused.status_code == 403


async def test_unknown_widget_stale_revision_and_outsider_are_refused(api) -> None:
    app, client, workspace, _root, _registry = await _owned(api)
    _as_user(app, "alice")
    unknown = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={"regions": [_instance("wi-1", "missing_widget")]},
    )
    assert unknown.status_code == 422
    still_empty = client.get(f"/workspaces/{workspace.workspace_id}/composition")
    assert still_empty.json()["revision"] == 0

    saved = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={"expected_revision": 0, "regions": [_instance("wi-1", "goal_widget")]},
    )
    assert saved.status_code == 200
    stale = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={"expected_revision": 0, "regions": []},
    )
    assert stale.status_code == 409

    _as_user(app, "mallory")
    outsider = client.get(f"/workspaces/{workspace.workspace_id}/composition")
    assert outsider.status_code == 404


async def test_adaptive_compose_keeps_the_pinned_instance(api) -> None:
    app, client, workspace, root, _registry = await _owned(api)
    _as_user(app, "alice")
    saved = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={
            "expected_revision": 0,
            "regions": [
                _instance("wi-pin", "goal_widget", pinned=True),
                _instance("wi-old", "goal_widget"),
            ],
        },
    )
    assert saved.status_code == 200
    composed = client.post(
        f"/workspaces/{workspace.workspace_id}/composition/adaptive",
        json={
            "expected_revision": 1,
            "regions": [_instance("wi-new", "goal_widget")],
        },
    )
    assert composed.status_code == 200
    ids = {region["id"] for region in composed.json()["regions"]}
    assert ids == {"wi-pin", "wi-new"}

    pinned_payload = client.post(
        f"/workspaces/{workspace.workspace_id}/composition/adaptive",
        json={"regions": [_instance("wi-pin", "goal_widget", pinned=True)]},
    )
    assert pinned_payload.status_code == 409

    project = client.put(
        f"/workspaces/{workspace.workspace_id}/projects/{root.project_id}/composition",
        json={
            "expected_revision": 0,
            "regions": [_instance("wi-pp", "goal_widget", pinned=True)],
        },
    )
    assert project.status_code == 200
    project_composed = client.post(
        f"/workspaces/{workspace.workspace_id}/projects/{root.project_id}/composition/adaptive",
        json={"expected_revision": 1, "regions": [_instance("wi-pa", "goal_widget")]},
    )
    assert project_composed.status_code == 200
    assert {region["id"] for region in project_composed.json()["regions"]} == {
        "wi-pp",
        "wi-pa",
    }
    read = client.get(
        f"/workspaces/{workspace.workspace_id}/projects/{root.project_id}/composition"
    )
    assert read.status_code == 200
    assert read.json()["project_id"] == root.project_id


async def test_foreign_project_and_missing_runtime_stay_closed(api) -> None:
    app, client, workspace, _root, _registry = await _owned(api)
    other_app, _other_client, other_workspaces, other_projects, _other = api
    other = await other_workspaces.create(creator_user_id="bob", name="Other")
    other_root = await other_projects.root_for_workspace(other.workspace_id)
    _as_user(app, "alice")
    foreign = client.get(
        f"/workspaces/{workspace.workspace_id}/projects/{other_root.project_id}/composition"
    )
    missing = client.get(
        f"/workspaces/{workspace.workspace_id}/projects/does-not-exist/composition"
    )
    assert foreign.status_code == 404
    assert missing.status_code == 404

    workspace_composition.configure_workspace_composition(None)
    unavailable = client.get(f"/workspaces/{workspace.workspace_id}/composition")
    assert unavailable.status_code == 503
    del other_app


async def test_adaptive_layout_validation_is_refused(api) -> None:
    app, client, workspace, _root, _registry = await _owned(api)
    _as_user(app, "alice")
    duplicate = client.post(
        f"/workspaces/{workspace.workspace_id}/composition/adaptive",
        json={
            "regions": [
                _instance("wi-1", "goal_widget"),
                _instance("wi-1", "goal_widget"),
            ]
        },
    )
    assert duplicate.status_code == 422
    empty = client.get(f"/workspaces/{workspace.workspace_id}/composition")
    assert empty.json()["revision"] == 0
    assert empty.json()["regions"] == []

    pinned = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={
            "expected_revision": 0,
            "regions": [_instance("wi-pin", "goal_widget", pinned=True)],
        },
    )
    assert pinned.status_code == 200
    overflow = client.post(
        f"/workspaces/{workspace.workspace_id}/composition/adaptive",
        json={
            "expected_revision": 1,
            "regions": [_instance(f"wi-{index}", "goal_widget") for index in range(48)],
        },
    )
    assert overflow.status_code == 422
    kept = client.get(f"/workspaces/{workspace.workspace_id}/composition")
    assert kept.json()["revision"] == 1
    assert [region["id"] for region in kept.json()["regions"]] == ["wi-pin"]


def test_composition_module_imports_without_aiosqlite() -> None:
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[4]
    script = """
import sys

class _Block:
    def find_spec(self, name, path, target=None):
        if name == "aiosqlite" or name.startswith("aiosqlite."):
            raise ModuleNotFoundError("No module named aiosqlite")
        return None

sys.meta_path.insert(0, _Block())
import maistro_server.api.workspace_composition
import maistro_server.main
print("imported")
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        str(root / part)
        for part in (
            "packages/maistro-core/src",
            "packages/maistro-server/src",
            "packages/maistro-canvas/src",
            "packages/maistro-design/src",
        )
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        cwd=root,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert "imported" in completed.stdout


async def test_duplicate_instances_and_store_failure_are_not_stored(api, monkeypatch) -> None:
    app, client, workspace, _root, _registry = await _owned(api)
    _as_user(app, "alice")
    duplicate = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={
            "regions": [
                _instance("wi-1", "goal_widget"),
                _instance("wi-1", "goal_widget"),
            ]
        },
    )
    assert duplicate.status_code == 422

    async def _fail(*_args, **_kwargs):
        raise LayoutPersistenceError("row did not land")

    monkeypatch.setattr(
        workspace_composition.WorkshopCompositionRuntime,
        "save_composition",
        _fail,
    )
    failed = client.put(
        f"/workspaces/{workspace.workspace_id}/composition",
        json={"regions": [_instance("wi-1", "goal_widget")]},
    )
    assert failed.status_code == 503

    async def _fail_load(*_args, **_kwargs):
        raise LayoutPersistenceError("row did not load")

    monkeypatch.setattr(
        workspace_composition.WorkshopCompositionRuntime,
        "load_composition",
        _fail_load,
    )
    unread = client.get(f"/workspaces/{workspace.workspace_id}/composition")
    assert unread.status_code == 503


async def test_sqlite_composition_survives_reopening_the_store(tmp_path: Path) -> None:
    path = tmp_path / "workshop.sqlite"
    layout_conn = await aiosqlite.connect(path)
    registry_conn = await aiosqlite.connect(path)
    layouts = SqliteWorkspaceLayoutStore(layout_conn)
    registry = SqliteWidgetRegistry(registry_conn)
    await layouts.ensure_schema()
    await registry.ensure_schema()
    await registry.register(_registration("goal_widget", "home"))

    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    workspace = await workspaces.create(creator_user_id="alice", name="Durable")
    app = FastAPI()
    app.state.container = SimpleNamespace(project_scope_store=projects)
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    workspace_composition.configure_workspace_composition(
        WorkshopCompositionRuntime(layouts, registry)
    )
    _as_user(app, "alice")
    client = TestClient(app)
    try:
        saved = client.put(
            f"/workspaces/{workspace.workspace_id}/composition",
            json={"regions": [_instance("wi-1", "goal_widget")]},
        )
        assert saved.status_code == 200
    finally:
        client.close()
        await layout_conn.close()
        await registry_conn.close()

    layout_conn = await aiosqlite.connect(path)
    registry_conn = await aiosqlite.connect(path)
    layouts = SqliteWorkspaceLayoutStore(layout_conn)
    registry = SqliteWidgetRegistry(registry_conn)
    workspace_composition.configure_workspace_composition(
        WorkshopCompositionRuntime(layouts, registry)
    )
    client = TestClient(app)
    try:
        loaded = client.get(f"/workspaces/{workspace.workspace_id}/composition")
        assert loaded.status_code == 200
        assert loaded.json()["regions"][0]["id"] == "wi-1"
    finally:
        client.close()
        workspace_api.configure_workspace_store(None)
        workspace_composition.configure_workspace_composition(None)
        await layout_conn.close()
        await registry_conn.close()


async def test_open_binds_sqlite_and_postgres_stores(tmp_path: Path, monkeypatch) -> None:
    await workspace_composition.open_workspace_composition(data_dir=tmp_path, pg_pool=None)
    assert (tmp_path / "workshop.sqlite").is_file()
    await workspace_composition.close_workspace_composition()

    seen: list[object] = []

    class _Store:
        def __init__(self, pool: object) -> None:
            seen.append(pool)

        async def ensure_schema(self) -> None:
            return None

    monkeypatch.setattr(workspace_composition, "PgWorkspaceLayoutStore", _Store)
    monkeypatch.setattr(workspace_composition, "PgWidgetRegistry", _Store)
    pool = object()
    await workspace_composition.open_workspace_composition(data_dir=tmp_path, pg_pool=pool)
    assert seen == [pool, pool]
    await workspace_composition.close_workspace_composition()


@pytest.mark.skipif(
    not os.getenv("MAISTRO_TEST_PG_DSN"),
    reason="MAISTRO_TEST_PG_DSN is unset",
)
async def test_postgres_composition_survives_a_new_pool() -> None:
    dsn = os.environ["MAISTRO_TEST_PG_DSN"]
    pool = await asyncpg.create_pool(dsn)
    assert pool is not None
    try:
        layouts = PgWorkspaceLayoutStore(pool)
        registry = PgWidgetRegistry(pool)
        await layouts.ensure_schema()
        await registry.ensure_schema()
        await registry.register(_registration("goal_widget", "home"))
        projects = InMemoryProjectScopeStore()
        workspaces = InMemoryWorkspaceStore(project_store=projects)
        workspace = await workspaces.create(creator_user_id="alice", name="Pg")
        app = FastAPI()
        app.state.container = SimpleNamespace(project_scope_store=projects)
        app.include_router(workspace_api.router)
        workspace_api.configure_workspace_store(workspaces)
        workspace_composition.configure_workspace_composition(
            WorkshopCompositionRuntime(layouts, registry)
        )
        _as_user(app, "alice")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            saved = await client.put(
                f"/workspaces/{workspace.workspace_id}/composition",
                json={"regions": [_instance("wi-pg", "goal_widget")]},
            )
            assert saved.status_code == 200
    finally:
        await pool.close()

    pool = await asyncpg.create_pool(dsn)
    assert pool is not None
    try:
        layouts = PgWorkspaceLayoutStore(pool)
        registry = PgWidgetRegistry(pool)
        app = FastAPI()
        app.state.container = SimpleNamespace(project_scope_store=projects)
        app.include_router(workspace_api.router)
        workspace_api.configure_workspace_store(workspaces)
        workspace_composition.configure_workspace_composition(
            WorkshopCompositionRuntime(layouts, registry)
        )
        _as_user(app, "alice")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            loaded = await client.get(f"/workspaces/{workspace.workspace_id}/composition")
            assert loaded.status_code == 200
            assert loaded.json()["regions"][0]["id"] == "wi-pg"
    finally:
        workspace_api.configure_workspace_store(None)
        workspace_composition.configure_workspace_composition(None)
        await pool.close()


def test_production_app_mounts_composition_routes() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/v1/workspaces/{workspace_id}/composition" in paths
    assert "/workspaces/{workspace_id}/projects/{project_id}/composition" in paths


def test_unmapped_composition_error_is_not_swallowed() -> None:
    with pytest.raises(RuntimeError, match="unexpected"):
        workspace_composition._write_error(RuntimeError("unexpected"))
