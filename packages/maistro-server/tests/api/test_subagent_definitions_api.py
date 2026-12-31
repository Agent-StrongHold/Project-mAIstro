"""HTTP behavior of Workspace Subagent definitions (#3382)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.graph.subagents import InMemorySubagentDefinitions
from maistro.identity import Principal
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore
from maistro_server.api import subagent_definitions
from maistro_server.api.auth import verify_api_key
from maistro_server.api.workspace_access import configure_workspace_store
from maistro_server.main import lifespan

OWNER = "alice"
STRANGER = "bob"


def _body(workspace_id: str) -> dict[str, Any]:
    return {
        "definition_id": "researcher",
        "workspace_id": workspace_id,
        "instructions": "Answer from the topic.",
        "allowed_tools": ["lookup"],
        "model": "gemini-3.1-flash-lite",
        "max_model_calls": 3,
        "model_budget_cents": 10,
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object"},
    }


class Api:
    def __init__(self) -> None:
        self.user = OWNER
        self.workspaces = InMemoryWorkspaceStore(project_store=InMemoryProjectScopeStore())
        self.definitions = InMemorySubagentDefinitions()
        configure_workspace_store(self.workspaces)
        subagent_definitions.configure_subagent_definitions(self.definitions)
        app = FastAPI()
        app.include_router(subagent_definitions.router)
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=self.user, roles=frozenset({"user"})
        )
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        self.ws = ""

    async def call(self, method: str, path: str, status: int = 200, **kwargs: Any) -> Any:
        response = await self.http.request(method, path, **kwargs)
        assert response.status_code == status, response.text
        if status == 204:
            return None
        return response.json()


@pytest.fixture
async def api() -> AsyncIterator[Api]:
    api = Api()
    api.ws = (await api.workspaces.create(creator_user_id=OWNER, name="W")).workspace_id
    yield api
    subagent_definitions.configure_subagent_definitions(None)
    configure_workspace_store(None)
    await api.http.aclose()


@pytest.mark.asyncio
async def test_owner_can_store_and_read_a_definition(api: Api) -> None:
    path = f"/workspaces/{api.ws}/subagent-definitions/researcher"
    saved = await api.call("PUT", path, json=_body(api.ws))
    assert saved["instructions"] == "Answer from the topic."
    loaded = await api.call("GET", path)
    assert loaded["definition_id"] == "researcher"
    listed = await api.call("GET", f"/workspaces/{api.ws}/subagent-definitions")
    assert [row["definition_id"] for row in listed] == ["researcher"]
    await api.call("DELETE", path, status=204)
    await api.call("GET", path, status=404)


@pytest.mark.asyncio
async def test_a_stranger_cannot_read_or_write_definitions(api: Api) -> None:
    path = f"/workspaces/{api.ws}/subagent-definitions/researcher"
    await api.call("PUT", path, json=_body(api.ws))
    api.user = STRANGER
    await api.call("GET", path, status=404)
    await api.call("PUT", path, json=_body(api.ws), status=404)


@pytest.mark.asyncio
async def test_a_member_can_read_but_cannot_write(api: Api) -> None:
    path = f"/workspaces/{api.ws}/subagent-definitions/researcher"
    await api.call("PUT", path, json=_body(api.ws))
    await api.workspaces.set_membership(
        api.ws, user_id=STRANGER, role=WorkspaceRole.MEMBER, principal_id=OWNER
    )
    api.user = STRANGER
    loaded = await api.call("GET", path)
    assert loaded["definition_id"] == "researcher"
    await api.call("PUT", path, json=_body(api.ws), status=403)


@pytest.mark.asyncio
async def test_path_identity_must_match_the_definition(api: Api) -> None:
    body = _body(api.ws)
    body["definition_id"] = "other"
    await api.call(
        "PUT",
        f"/workspaces/{api.ws}/subagent-definitions/researcher",
        json=body,
        status=400,
    )


@pytest.mark.asyncio
async def test_missing_store_and_missing_delete_are_refused(api: Api) -> None:
    path = f"/workspaces/{api.ws}/subagent-definitions/researcher"
    await api.call("DELETE", path, status=404)
    subagent_definitions.configure_subagent_definitions(None)
    await api.call("GET", f"/workspaces/{api.ws}/subagent-definitions", status=503)


@pytest.mark.asyncio
async def test_lifespan_installs_and_clears_the_definition_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import MagicMock

    for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    test_app = MagicMock()
    test_app.state = MagicMock()
    async with lifespan(test_app):
        assert subagent_definitions.get_subagent_definitions() is not None
    with pytest.raises(Exception, match="No Subagent definition store"):
        subagent_definitions.get_subagent_definitions()
