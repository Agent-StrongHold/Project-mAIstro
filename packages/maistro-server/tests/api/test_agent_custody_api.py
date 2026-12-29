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
from maistro.workspaces.agent_delegation.custody import CustodyError, wire_delegation_custody
from maistro_server.api import agent_custody, workshop_agent_grants
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal
from maistro_server.api.workspace_access import configure_workspace_store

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
        app.include_router(workshop_agent_grants.router, prefix="/workspaces")
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=self.user, roles=frozenset({"user"})
        )
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        self.ws = ""

    async def start(self) -> None:
        configure_workspace_store(self.workspaces)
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
    assert await api.call("PUT", path, json={"access": "on"}) == {"access": "on"}


async def test_custody_routes_refuse_when_unconfigured_or_foreign(api: Api) -> None:
    api.app.state.container.delegation_custody = None
    await api.call("GET", "/agent-keys", 503)
    api.app.state.container.delegation_custody = api.custody
    other = (await api.workspaces.create(creator_user_id="bob", name="B")).workspace_id
    await api.call("GET", f"/workspaces/{other}/agent-access", 404)
    await api.call("PUT", f"/workspaces/{api.ws}/agent-access", 422, json={"access": "maybe"})
    await api.call("PUT", f"/workspaces/{other}/agent-access", 404, json={"access": "off"})


async def test_grant_issues_a_chain_when_custody_is_configured(api: Api) -> None:
    granted = await api.call("POST", f"/workspaces/{api.ws}/workshop-agent-grants", 201, json={})
    chain = await api.custody.current_chain(granted["grant_id"])
    assert chain is not None


async def test_grant_revokes_when_chain_issue_sees_an_opt_out(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def turned_off(_grant: Any) -> None:
        raise CustodyError("access is turned off for this Workspace")

    monkeypatch.setattr(api.custody, "issue_chain", turned_off)
    refused = await api.http.post(f"/workspaces/{api.ws}/workshop-agent-grants", json={})
    assert refused.status_code == 409
    agent = await api.grants.agents.ensure_persistent(api.user, api.ws)
    assert await api.grants.get_active(api.ws, agent.agent_id) is None


async def test_grant_reraises_a_chain_issue_failure(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(_grant: Any) -> None:
        raise CustodyError("chain renewal did not produce a current chain")

    monkeypatch.setattr(api.custody, "issue_chain", broken)
    with pytest.raises(CustodyError, match="did not produce"):
        await api.http.post(f"/workspaces/{api.ws}/workshop-agent-grants", json={})


async def test_grant_refuses_while_access_is_off(api: Api) -> None:
    await api.call("PUT", f"/workspaces/{api.ws}/agent-access", json={"access": "off"})
    refused = await api.http.post(f"/workspaces/{api.ws}/workshop-agent-grants", json={})
    assert refused.status_code == 409
    agent = await api.grants.agents.ensure_persistent(api.user, api.ws)
    assert await api.grants.get_active(api.ws, agent.agent_id) is None


async def test_access_errors_are_mapped(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    async def conflict(*_args: Any, **_kwargs: Any) -> None:
        raise CustodyError("access is turned off for this Workspace")

    async def invalid(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("bad access")

    monkeypatch.setattr(api.custody, "set_access", conflict)
    await api.call("PUT", f"/workspaces/{api.ws}/agent-access", 409, json={"access": "off"})
    monkeypatch.setattr(api.custody, "set_access", invalid)
    await api.call("PUT", f"/workspaces/{api.ws}/agent-access", 400, json={"access": "off"})
