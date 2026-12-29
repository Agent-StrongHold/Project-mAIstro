"""HTTP behavior of server-held delegation keys and access opt-out (#3373)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore
from maistro.workspaces.agent_delegation import InMemoryWorkshopAgentGrantStore
from maistro.workspaces.agent_delegation.custody import wire_delegation_custody
from maistro_server.api import agent_custody
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal

OWNER = "auth0|alice/1"


class Api:
    def __init__(self) -> None:
        self.user = OWNER
        self.workspaces = InMemoryWorkspaceStore(project_store=InMemoryProjectScopeStore())
        self.grants = InMemoryWorkshopAgentGrantStore(workspace_store=self.workspaces)
        self.custody: Any = None
        app = FastAPI()
        app.state.container = SimpleNamespace(
            workshop_agent_grant_store=self.grants,
            delegation_custody=None,
        )
        self.app = app
        app.include_router(agent_custody.router)
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=self.user, roles=frozenset({"user"})
        )
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        self.ws = ""

    async def start(self) -> None:
        self.ws = (await self.workspaces.create(creator_user_id=OWNER, name="W")).workspace_id
        self.custody = await wire_delegation_custody(
            None,
            grant_store=self.grants,
            workspace_store=self.workspaces,
            deployment_key=Fernet.generate_key(),
        )
        self.app.state.container.delegation_custody = self.custody

    async def call(self, method: str, path: str, status: int = 200, **kwargs: Any) -> Any:
        response = await self.http.request(method, path, **kwargs)
        assert response.status_code == status, response.text
        return response.json()


@pytest.fixture
async def api() -> AsyncIterator[Api]:
    api = Api()
    await api.start()
    yield api
    await api.http.aclose()


async def test_keys_rotate_without_exposing_private_material(api: Api) -> None:
    listed = await api.call("GET", "/agent-keys")
    assert listed and "private" not in str(listed).lower()
    rotated = await api.call("POST", "/agent-keys/rotate")
    assert rotated["public_key"] != listed[0]["public_key"]
    assert "encrypted" not in rotated


async def test_owner_can_turn_access_off(api: Api) -> None:
    path = f"/workspaces/{api.ws}/agent-access"
    assert await api.call("GET", path) == {"access": "on"}
    assert await api.call("PUT", path, json={"access": "off"}) == {"access": "off"}
    assert await api.call("GET", path) == {"access": "off"}
