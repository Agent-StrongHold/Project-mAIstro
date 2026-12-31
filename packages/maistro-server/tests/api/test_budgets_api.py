"""Workspace budget management through the server API (#3339)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro.quota.budgets import BudgetService, InMemoryBudgetStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import budgets, workspaces
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api() -> AsyncIterator[Any]:
    store = InMemoryWorkspaceStore()
    ws = (await store.create(creator_user_id="owner", name="A")).workspace_id
    await store.set_membership(ws, user_id="member", role=WorkspaceRole.MEMBER)
    await store.set_membership(ws, user_id="contrib", role=WorkspaceRole.CONTRIBUTOR)
    app = FastAPI()
    app.include_router(workspaces.router)
    workspaces.configure_workspace_store(store)
    budgets.configure_budgets(BudgetService(InMemoryBudgetStore(), None))
    async with _client(app) as http:

        def login(user: str, role: str = "user") -> None:
            app.dependency_overrides[verify_api_key] = lambda: Principal(
                user_id=user, roles=frozenset({role})
            )

        yield http, login, f"/workspaces/{ws}/budgets"
    budgets.configure_budgets(None)
    workspaces.configure_workspace_store(None)


async def test_contributor_can_create_read_change_and_remove_a_budget(api: Any) -> None:
    http, login, url = api
    login("contrib")
    created = await http.post(url, json={"unit": "requests", "limit": 5})
    assert created.status_code == 201, created.text
    budget_id = created.json()["budget_id"]
    listed = await http.get(url)
    assert [row["budget_id"] for row in listed.json()] == [budget_id]
    assert (await http.get(f"{url}/{budget_id}")).json()["limit"] == 5
    usage = await http.get(f"{url}/{budget_id}/usage")
    assert usage.json()["spent"] == 0
    updated = await http.patch(f"{url}/{budget_id}", json={"limit": 8})
    assert updated.json()["limit"] == 8
    assert (await http.delete(f"{url}/{budget_id}")).status_code == 204
    assert (await http.get(url)).json() == []


async def test_member_can_read_but_cannot_change_a_budget(api: Any) -> None:
    http, login, url = api
    login("contrib")
    created = (await http.post(url, json={"unit": "tokens", "limit": 10})).json()
    login("member")
    assert (await http.get(url)).status_code == 200
    assert (await http.post(url, json={"unit": "tokens", "limit": 1})).status_code == 403
    assert (await http.patch(f"{url}/{created['budget_id']}", json={"limit": 2})).status_code == 403
    login("stranger")
    assert (await http.get(url)).status_code == 404


async def test_budget_refusals(api: Any) -> None:
    http, login, url = api
    login("owner")
    assert (await http.get("/workspaces/nope/budgets")).status_code == 404
    assert (await http.get(f"{url}/missing")).status_code == 404
    bad = await http.post(url, json={"unit": "requests", "limit": 1, "scope": "run"})
    assert bad.status_code == 422
    price = await http.put(f"{url}/prices/frontier", json={"micro_usd_per_token": 3})
    assert price.status_code == 200
    qualified = await http.put(f"{url}/prices/anthropic/granted", json={"micro_usd_per_token": 4})
    assert qualified.status_code == 200
    assert qualified.json()["model"] == "anthropic/granted"
    budgets.configure_budgets(None)
    assert (await http.get(url)).status_code == 503


async def test_admin_and_cross_workspace_budget_access(api: Any) -> None:
    http, login, url = api
    login("contrib")
    created = (await http.post(url, json={"unit": "requests", "limit": 2})).json()
    login("ops", "admin")
    assert (await http.get(url)).status_code == 200
    assert (await http.get("/workspaces/nope/budgets")).status_code == 404
    other = url.replace(url.split("/")[2], "somewhere-else")
    # A budget id from this Workspace is invisible under another Workspace path
    # once that Workspace itself is missing.
    assert (await http.get(f"{other}/{created['budget_id']}")).status_code == 404
    login("contrib")
    bad = await http.patch(f"{url}/{created['budget_id']}", json={"period": "year"})
    assert bad.status_code == 422
