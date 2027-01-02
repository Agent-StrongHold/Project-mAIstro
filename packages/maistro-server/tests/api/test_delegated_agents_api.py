"""HTTP behavior of delegated agent records (#3372)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro.workspaces.agent_delegation import InMemoryWorkshopAgentGrantStore
from maistro_server.api import agent_authority
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal

OWNER = "auth0|alice/1"


def _limits(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "permissions": ["run"],
        "resources": [],
        "tools": [],
        "memory_read": [],
        "memory_write": [],
        "approvals": [],
        "budget": None,
        "model_budget_cents": None,
        "may_delegate": True,
        "expires_at": None,
        "autonomy_level": 0,
    }
    return {**base, **changes}


class Api:
    def __init__(self) -> None:
        self.user = OWNER
        self.workspaces = InMemoryWorkspaceStore(project_store=InMemoryProjectScopeStore())
        app = FastAPI()
        app.state.container = SimpleNamespace(
            workshop_agent_grant_store=InMemoryWorkshopAgentGrantStore(
                workspace_store=self.workspaces
            )
        )
        app.include_router(agent_authority.router)
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=self.user, roles=frozenset({"user"})
        )
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        self.ws = ""

    async def call(self, method: str, path: str, status: int = 200, **kwargs: Any) -> Any:
        response = await self.http.request(method, "/delegated-agents" + path, **kwargs)
        assert response.status_code == status, response.text
        return response.json()


@pytest.fixture
async def api() -> AsyncIterator[Api]:
    api = Api()
    api.ws = (await api.workspaces.create(creator_user_id=OWNER, name="W")).workspace_id
    yield api
    await api.http.aclose()


async def test_owner_manages_agents(api: Api) -> None:
    root = await api.call("POST", "/persistent", json={})
    assert root["workspace_id"] is None and root["user_id"] == OWNER
    agent = await api.call("POST", "/persistent", json={"workspace_id": api.ws})
    path = f"/{agent['agent_id']}"
    assert agent["limits"]["autonomy_level"] == 0
    assert await api.call("GET", path) == agent

    body = {"expected_revision": 1, "limits": _limits()}
    changed = await api.call("PUT", f"{path}/limits", json=body)
    assert (changed["agent_id"], changed["revision"]) == (agent["agent_id"], 2)
    await api.call("PUT", f"{path}/limits", 409, json=body)
    await api.call("PUT", f"{path}/limits", 422, json={"expected_revision": 2, "limits": {}})

    task = {"parent_id": agent["agent_id"], "task_id": "t", "limits": _limits()}
    child = await api.call("POST", "/tasks", 201, json=task)
    await api.call("POST", "/tasks", 400, json={**task, "task_id": " "})
    await api.call("POST", "/tasks", 400, json={**task, "limits": _limits(permissions=["admin"])})
    retired = await api.call("DELETE", f"/{child['agent_id']}?expected_revision=1")
    assert retired["retired_at"] is not None
    assert len(await api.call("GET", "")) == 2
    assert len(await api.call("GET", "?include_retired=true")) == 3


async def test_other_users_cannot_reach_an_agent(api: Api) -> None:
    agent = await api.call("POST", "/persistent", json={"workspace_id": api.ws})
    path = f"/{agent['agent_id']}"
    await api.workspaces.set_membership(api.ws, user_id="bob", role=WorkspaceRole.MEMBER)
    api.user = "bob"
    foreign = await api.call("GET", path, 404)
    assert foreign == await api.call("GET", "/unknown", 404)
    await api.call("PUT", f"{path}/limits", 404, json={"expected_revision": 1, "limits": _limits()})
    assert await api.call("GET", "") == []
    await api.call("POST", "/persistent", 403, json={"workspace_id": api.ws})
    await api.call("POST", "/persistent", 422, json={"user_id": OWNER})
