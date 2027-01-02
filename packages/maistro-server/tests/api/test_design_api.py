"""Design projects, catalogs, render refusal, and consistency on maistro-server (H-47)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro.runs.store import InMemoryRunStore
from maistro.workspaces import InMemoryWorkspaceStore
from maistro_server.api import design as design_api
from maistro_server.api import workspace_access
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


class MemoryDesignStore:
    """In-memory design projects scoped by Workspace id."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], Any] = {}

    async def create(self, project: Any) -> Any:
        self._rows[(project.org_id, project.id)] = project
        return project

    async def get(self, project_id: str, *, org_id: str) -> Any:
        return self._rows.get((org_id, project_id))

    async def list_by_skill(self, skill_slug: str, org_id: str) -> list[Any]:
        return [
            project
            for (scope, _), project in self._rows.items()
            if scope == org_id and project.skill_slug == skill_slug
        ]

    async def list_by_org(self, org_id: str) -> list[Any]:
        return [project for (scope, _), project in self._rows.items() if scope == org_id]

    async def update(self, project: Any, *, org_id: str) -> Any:
        self._rows[(org_id, project.id)] = project
        return project

    async def delete(self, project_id: str, *, org_id: str) -> None:
        self._rows.pop((org_id, project_id), None)


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(design_api.router, prefix="/v1")
    workspaces = InMemoryWorkspaceStore()
    workspace = await workspaces.create(creator_user_id="alice", name="Studio")
    workspace_access.configure_workspace_store(workspaces)
    design_api.start_design_runtime(
        InMemoryRunStore(project_store=workspaces.project_store, workspace_store=workspaces)
    )
    design_api.configure_design_door(
        engine=design_api._ENGINE,
        store=MemoryDesignStore(),
        run_store=design_api._RUN_STORE,
        ready=True,
    )

    def login(user: str, *roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=user, roles=frozenset(roles or ("user",))
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        http.workspace_id = workspace.workspace_id  # type: ignore[attr-defined]
        login("alice")
        yield http
    design_api.configure_design_door()
    workspace_access.configure_workspace_store(None)


def _discovery() -> dict[str, Any]:
    return {
        "skill_slug": "login-flow",
        "design_system_slug": "default",
        "responses": {"auth_methods": "Email/Password", "brand_tone": "Professional"},
    }


async def test_catalogs_are_readable(api: httpx.AsyncClient) -> None:
    skills = await api.get("/v1/design/skills")
    packs = await api.get("/v1/design/packs")
    systems = await api.get("/v1/design/systems")
    discovery = await api.get("/v1/design/skills/login-flow/discovery")
    assert skills.status_code == 200
    assert any(row["slug"] == "login-flow" for row in skills.json())
    assert packs.status_code == 200
    assert packs.json()
    assert systems.status_code == 200
    assert systems.json()["ready"] is True
    assert any(row["slug"] == "default" for row in systems.json()["systems"])
    assert discovery.status_code == 200
    assert {field["key"] for field in discovery.json()} >= {"auth_methods", "brand_tone"}


async def test_create_list_and_open_a_project(api: httpx.AsyncClient) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    created = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json=_discovery(),
    )
    assert created.status_code == 200
    project_id = created.json()["id"]
    assert created.json()["org_id"] == workspace_id
    listed = await api.get("/v1/design/projects", params={"workspace_id": workspace_id})
    assert [row["id"] for row in listed.json()] == [project_id]
    opened = await api.get(
        f"/v1/design/projects/{project_id}",
        params={"workspace_id": workspace_id},
    )
    assert opened.status_code == 200
    assert opened.json()["outputs"]


async def test_foreign_workspace_project_is_not_found(api: httpx.AsyncClient) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    created = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json=_discovery(),
    )
    api.login("bob")  # type: ignore[attr-defined]
    hidden = await api.get(
        f"/v1/design/projects/{created.json()['id']}",
        params={"workspace_id": workspace_id},
    )
    assert hidden.status_code == 404


async def test_render_stays_unavailable(api: httpx.AsyncClient) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    created = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json=_discovery(),
    )
    project_id = created.json()["id"]
    refused = await api.post(
        f"/v1/design/projects/{project_id}/render",
        params={"workspace_id": workspace_id},
    )
    polled = await api.get(
        f"/v1/design/projects/{project_id}/render/job-1",
        params={"workspace_id": workspace_id},
    )
    assert refused.status_code == 501
    assert polled.status_code == 501


async def test_consistency_refuses_a_mismatched_snapshot(api: httpx.AsyncClient) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    created = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json=_discovery(),
    )
    project_id = created.json()["id"]
    refused = await api.post(
        f"/v1/design/projects/{project_id}/consistency",
        params={"workspace_id": workspace_id},
        json={
            "project_id": "other",
            "brief": {"brief_id": "b1", "version": 1, "goal_revision": "g1"},
        },
    )
    assert refused.status_code == 400
    evaluated = await api.post(
        f"/v1/design/projects/{project_id}/consistency",
        params={"workspace_id": workspace_id},
        json={
            "project_id": project_id,
            "brief": {"brief_id": "b1", "version": 1, "goal_revision": "g1"},
        },
    )
    assert evaluated.status_code == 200
    assert "passed" in evaluated.json()
    empty = await api.post(
        f"/v1/design/projects/{project_id}/consistency",
        params={"workspace_id": workspace_id},
        json={},
    )
    invalid_version = await api.post(
        f"/v1/design/projects/{project_id}/consistency",
        params={"workspace_id": workspace_id},
        json={
            "project_id": project_id,
            "brief": {"brief_id": "b1", "version": "nope", "goal_revision": "g1"},
        },
    )
    assert empty.status_code == 422
    assert invalid_version.status_code == 422


async def test_missing_store_and_spine_are_503(api: httpx.AsyncClient) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    design_api.configure_design_door(
        engine=design_api._ENGINE,
        store=None,
        run_store=design_api._RUN_STORE,
        ready=True,
    )
    listed = await api.get("/v1/design/projects", params={"workspace_id": workspace_id})
    assert listed.status_code == 503
    design_api.configure_design_door(
        engine=design_api._ENGINE,
        store=MemoryDesignStore(),
        run_store=None,
        ready=True,
    )
    created = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json=_discovery(),
    )
    assert created.status_code == 503


async def test_unready_engine_is_503(api: httpx.AsyncClient) -> None:
    design_api.configure_design_door(ready=False, cause="catalogs missing")
    refused = await api.get("/v1/design/skills")
    assert refused.status_code == 503
    assert "catalogs missing" in refused.text


async def test_unknown_skill_and_incomplete_discovery_are_refused(
    api: httpx.AsyncClient,
) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    missing = await api.get("/v1/design/skills/no-such-skill/discovery")
    assert missing.status_code == 404
    incomplete = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json={"skill_slug": "login-flow", "responses": {}},
    )
    assert incomplete.status_code == 400
    unknown = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json={
            "skill_slug": "no-such-skill",
            "responses": {"auth_methods": "Email/Password", "brand_tone": "Professional"},
        },
    )
    assert unknown.status_code == 404


async def test_anonymous_design_read_is_401(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: None
    assert (await api.get("/v1/design/skills")).status_code == 401


async def test_skill_filter_lists_only_that_skill(api: httpx.AsyncClient) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json=_discovery(),
    )
    listed = await api.get(
        "/v1/design/projects",
        params={"workspace_id": workspace_id, "skill_slug": "pitch-deck"},
    )
    assert listed.status_code == 200
    assert listed.json() == []


async def test_missing_project_is_404(api: httpx.AsyncClient) -> None:
    missing = await api.get(
        "/v1/design/projects/missing",
        params={"workspace_id": api.workspace_id},  # type: ignore[attr-defined]
    )
    render = await api.post(
        "/v1/design/projects/missing/render",
        params={"workspace_id": api.workspace_id},  # type: ignore[attr-defined]
    )
    assert missing.status_code == 404
    assert render.status_code == 404


async def test_unknown_design_system_and_bad_trust_tier_are_refused(
    api: httpx.AsyncClient,
) -> None:
    workspace_id = api.workspace_id  # type: ignore[attr-defined]
    unknown = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json={**_discovery(), "design_system_slug": "no-such-system"},
    )
    bad_tier = await api.post(
        "/v1/design/projects",
        params={"workspace_id": workspace_id},
        json={**_discovery(), "trust_tier": "not-a-tier"},
    )
    assert unknown.status_code == 404
    assert bad_tier.status_code == 400


async def test_blank_principal_is_401(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="", roles=frozenset({"user"})
    )
    assert (await api.get("/v1/design/skills")).status_code == 401


async def test_catalog_load_failure_and_missing_package_are_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(_registry: object) -> None:
        raise RuntimeError("catalog broken")

    monkeypatch.setattr("maistro_design.skills.builtins.load_builtins", boom)
    design_api.start_design_runtime(None)
    assert design_api._READY is False
    assert design_api._CAUSE == "design catalogs could not be loaded"

    import builtins

    real_import = builtins.__import__

    def missing(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith("maistro_design"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    design_api.start_design_runtime(None)
    assert design_api._CAUSE == "maistro-design is not installed"
    design_api.configure_design_door()


async def test_bind_design_store_keeps_the_loaded_engine() -> None:
    design_api.start_design_runtime(None)
    store = MemoryDesignStore()
    design_api.bind_design_store(store)
    assert design_api._STORE is store
    assert design_api._READY is True
    design_api.configure_design_door()


async def test_design_error_and_missing_pack_package_are_refused(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro_design.types import DesignError

    async def boom(*_args: object, **_kwargs: object) -> object:
        raise DesignError("project preparation failed")

    monkeypatch.setattr(design_api._ENGINE, "generate", boom)
    refused = await api.post(
        "/v1/design/projects",
        params={"workspace_id": api.workspace_id},  # type: ignore[attr-defined]
        json=_discovery(),
    )
    assert refused.status_code == 400

    import builtins

    real_import = builtins.__import__

    def missing(name: str, *args: object, **kwargs: object) -> object:
        if name == "maistro_design.packs":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    packs = await api.get("/v1/design/packs")
    assert packs.status_code == 503


def test_design_door_binds_postgres_store_when_a_session_factory_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from maistro_server import main as server_main

    bound: list[object] = []
    monkeypatch.setattr(server_main.memory_store, "get_async_session_factory", lambda: object())
    monkeypatch.setattr(
        "maistro_design.stores.PgDesignProjectStore",
        lambda factory: ("pg", factory),
    )
    monkeypatch.setattr(design_api, "bind_design_store", bound.append)
    server_main._attach_design_door(SimpleNamespace(run_store=object()))
    assert bound and bound[0][0] == "pg"
    design_api.configure_design_door()


def test_design_door_stays_unbound_when_the_store_package_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import builtins
    from types import SimpleNamespace

    from maistro_server import main as server_main

    monkeypatch.setattr(server_main.memory_store, "get_async_session_factory", lambda: object())
    real_import = builtins.__import__

    def missing(name: str, *args: object, **kwargs: object) -> object:
        if name == "maistro_design.stores":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    server_main._attach_design_door(SimpleNamespace(run_store=None))
    assert design_api._STORE is None
    design_api.configure_design_door()


async def test_production_server_mounts_the_design_door(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    async with _client(app) as http, lifespan(app):
        listed = await http.get("/v1/design/skills")
    assert listed.status_code in {200, 401, 403, 503}
