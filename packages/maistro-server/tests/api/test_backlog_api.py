"""Workspace BacklogItem API (#98): membership reads, contributor writes, CAS."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.identity import Principal
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro.workspaces.backlog import InMemoryBacklogItemStore
from maistro.workspaces.backlog_history import (
    BacklogHistoryEvent,
    BacklogHistoryEventKind,
    InMemoryBacklogHistoryStore,
)
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app


def _as_user(app: FastAPI, user_id: str) -> None:
    principal = Principal(user_id=user_id, roles=frozenset({"user"}))
    app.dependency_overrides[verify_api_key] = lambda: principal


class _Api(SimpleNamespace):
    app: FastAPI
    client: TestClient
    workspaces: InMemoryWorkspaceStore
    projects: InMemoryProjectScopeStore


@pytest.fixture
async def api() -> AsyncIterator[_Api]:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    app = FastAPI()
    app.state.container = SimpleNamespace(
        project_scope_store=projects,
        backlog_store=InMemoryBacklogItemStore(project_store=projects),
        backlog_history_store=InMemoryBacklogHistoryStore(),
    )
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    client = TestClient(app)
    try:
        yield _Api(app=app, client=client, workspaces=workspaces, projects=projects)
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)


async def _workspace(api: _Api, name: str = "Alpha") -> tuple[str, str]:
    workspace = await api.workspaces.create(creator_user_id="owner", name=name)
    await api.workspaces.set_membership(
        workspace.workspace_id, user_id="member", role=WorkspaceRole.MEMBER
    )
    await api.workspaces.set_membership(
        workspace.workspace_id, user_id="contributor", role=WorkspaceRole.CONTRIBUTOR
    )
    root = await api.projects.root_for_workspace(workspace.workspace_id)
    return workspace.workspace_id, root.project_id


def _create(api: _Api, workspace_id: str, project_id: str, **fields) -> dict:
    response = api.client.post(
        f"/workspaces/{workspace_id}/backlog",
        json={"project_id": project_id, "title": "Ship backlog", **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_contributor_creates_and_member_reads(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    created = _create(
        api,
        workspace_id,
        project_id,
        external_key="engine-001",
        goal_ref={"goal_id": "g-1", "goal_revision": 4},
    )
    assert created["workspace_id"] == workspace_id
    assert created["version"] == 1
    assert created["goal_ref"] == {"goal_id": "g-1", "goal_revision": 4}

    _as_user(api.app, "member")
    listed = api.client.get(f"/workspaces/{workspace_id}/backlog")
    assert listed.status_code == 200
    assert [item["item_id"] for item in listed.json()] == [created["item_id"]]
    filtered = api.client.get(f"/workspaces/{workspace_id}/backlog", params={"status": "blocked"})
    assert filtered.json() == []
    fetched = api.client.get(f"/workspaces/{workspace_id}/backlog/{created['item_id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created


async def test_member_cannot_write(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    other = _create(api, workspace_id, project_id)

    _as_user(api.app, "member")
    base = f"/workspaces/{workspace_id}/backlog"
    responses = [
        api.client.post(base, json={"project_id": project_id, "title": "x"}),
        api.client.patch(f"{base}/{item['item_id']}", json={"expected_version": 1, "title": "x"}),
        api.client.put(f"{base}/{item['item_id']}/dependencies/{other['item_id']}"),
        api.client.delete(f"{base}/{item['item_id']}/dependencies/{other['item_id']}"),
        api.client.put(
            f"{base}/{item['item_id']}/parent",
            json={"expected_version": 1, "parent_item_id": other["item_id"]},
        ),
    ]
    assert [r.status_code for r in responses] == [403] * 5
    assert api.client.get(f"{base}/{item['item_id']}").json()["version"] == 1


async def test_non_member_gets_404(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)

    _as_user(api.app, "stranger")
    base = f"/workspaces/{workspace_id}/backlog"
    assert api.client.get(base).status_code == 404
    assert api.client.get(f"{base}/{item['item_id']}").status_code == 404
    assert api.client.post(base, json={"project_id": project_id, "title": "x"}).status_code == 404


async def test_stale_patch_returns_409_with_the_current_item(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    url = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"

    first = api.client.patch(url, json={"expected_version": 1, "status": "accepted"})
    assert first.status_code == 200
    assert (first.json()["version"], first.json()["status"]) == (2, "accepted")

    stale = api.client.patch(url, json={"expected_version": 1, "title": "Overwrite"})
    assert stale.status_code == 409
    assert stale.json()["current"] == first.json()
    assert api.client.get(url).json() == first.json()

    missing_version = api.client.patch(url, json={"title": "No version"})
    assert missing_version.status_code == 422


async def test_cross_workspace_ids_return_404(api) -> None:
    a_id, a_project = await _workspace(api, "A")
    b_id, b_project = await _workspace(api, "B")
    _as_user(api.app, "contributor")
    a_item = _create(api, a_id, a_project)
    b_item = _create(api, b_id, b_project)

    a_base = f"/workspaces/{a_id}/backlog"
    assert api.client.get(f"{a_base}/{b_item['item_id']}").status_code == 404
    assert (
        api.client.patch(
            f"{a_base}/{b_item['item_id']}", json={"expected_version": 1, "title": "x"}
        ).status_code
        == 404
    )
    assert (
        api.client.put(f"{a_base}/{a_item['item_id']}/dependencies/{b_item['item_id']}").status_code
        == 404
    )
    assert (
        api.client.put(
            f"{a_base}/{a_item['item_id']}/parent",
            json={"expected_version": 1, "parent_item_id": b_item["item_id"]},
        ).status_code
        == 404
    )
    assert api.client.post(a_base, json={"project_id": b_project, "title": "x"}).status_code == 404
    assert (
        api.client.patch(
            f"{a_base}/{a_item['item_id']}", json={"expected_version": 1, "project_id": b_project}
        ).status_code
        == 404
    )
    assert api.client.get(f"{a_base}/{a_item['item_id']}").json()["version"] == 1


async def test_dependency_and_parent_edges(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    parent = _create(api, workspace_id, project_id, rank=1)
    child = _create(api, workspace_id, project_id, rank=2)
    base = f"/workspaces/{workspace_id}/backlog"

    assert (
        api.client.put(f"{base}/{child['item_id']}/dependencies/{parent['item_id']}").status_code
        == 204
    )
    deps = api.client.get(f"{base}/{child['item_id']}/dependencies").json()
    assert [d["item_id"] for d in deps] == [parent["item_id"]]
    dependents = api.client.get(f"{base}/{parent['item_id']}/dependents").json()
    assert [d["item_id"] for d in dependents] == [child["item_id"]]
    cycle = api.client.put(f"{base}/{parent['item_id']}/dependencies/{child['item_id']}")
    assert cycle.status_code == 409
    self_edge = api.client.put(f"{base}/{parent['item_id']}/dependencies/{parent['item_id']}")
    assert self_edge.status_code == 409

    moved = api.client.put(
        f"{base}/{child['item_id']}/parent",
        json={"expected_version": 1, "parent_item_id": parent["item_id"]},
    )
    assert moved.status_code == 200
    assert (moved.json()["parent_item_id"], moved.json()["version"]) == (parent["item_id"], 2)
    children = api.client.get(f"{base}/{parent['item_id']}/children").json()
    assert [c["item_id"] for c in children] == [child["item_id"]]
    stale = api.client.put(
        f"{base}/{child['item_id']}/parent",
        json={"expected_version": 1, "parent_item_id": None},
    )
    assert stale.status_code == 409
    assert stale.json()["current"]["version"] == 2

    assert (
        api.client.delete(f"{base}/{child['item_id']}/dependencies/{parent['item_id']}").status_code
        == 204
    )
    assert api.client.get(f"{base}/{child['item_id']}/dependencies").json() == []


async def test_set_parent_reports_stale_version_over_a_bad_parent(api) -> None:
    """A stale expected_version must win over a missing/foreign parent_item_id.

    Checking the parent first would return 404 and hide the 409, so the
    caller could not tell a rebase-me conflict apart from a bad request.
    """
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    base = f"/workspaces/{workspace_id}/backlog"

    stale_and_missing = api.client.put(
        f"{base}/{item['item_id']}/parent",
        json={"expected_version": 99, "parent_item_id": "does-not-exist"},
    )
    assert stale_and_missing.status_code == 409
    assert stale_and_missing.json()["current"]["item_id"] == item["item_id"]
    assert api.client.get(f"{base}/missing/children").status_code == 404


async def test_create_refuses_claim_fields_and_duplicate_external_key(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    base = f"/workspaces/{workspace_id}/backlog"

    claimed = api.client.post(base, json={"project_id": project_id, "title": "x", "fence_token": 3})
    assert claimed.status_code == 422
    _create(api, workspace_id, project_id, external_key="engine-001")
    duplicate = api.client.post(
        base, json={"project_id": project_id, "title": "x", "external_key": "engine-001"}
    )
    assert duplicate.status_code == 409


def test_backlog_routes_are_mounted_on_the_server() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/backlog" in paths
    assert "/v1/workspaces/{workspace_id}/backlog/{item_id}" in paths


async def test_backlog_routes_fail_closed_without_a_container_store() -> None:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    workspace = await workspaces.create(creator_user_id="owner", name="Alpha")
    app = FastAPI()
    app.state.container = SimpleNamespace(project_scope_store=projects)
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    _as_user(app, "owner")
    try:
        with TestClient(app) as client:
            response = client.get(f"/workspaces/{workspace.workspace_id}/backlog")
        assert response.status_code == 503
    finally:
        workspace_api.configure_workspace_store(None)


async def test_malformed_writes_are_422_or_404_not_500(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    base = f"/workspaces/{workspace_id}/backlog"
    url = f"{base}/{item['item_id']}"

    for field in ("title", "rank", "status", "description", "paused", "acceptance_refs"):
        response = api.client.patch(url, json={"expected_version": 1, field: None})
        assert response.status_code == 422, (field, response.text)
    infinite = api.client.patch(
        url,
        content='{"expected_version": 1, "rank": 1e999}',
        headers={"content-type": "application/json"},
    )
    assert infinite.status_code == 422
    missing_parent = api.client.post(
        base, json={"project_id": project_id, "title": "x", "parent_item_id": "nope"}
    )
    assert missing_parent.status_code == 404
    listed = api.client.get(base)
    assert listed.status_code == 200
    assert [i["version"] for i in listed.json()] == [1]


# -- claims (#100): claim/renew/release over the same membership boundary -----


def _claim(api: _Api, workspace_id: str, item_id: str, **json) -> dict:
    response = api.client.post(f"/workspaces/{workspace_id}/backlog/{item_id}/claim", json=json)
    assert response.status_code == 200, response.text
    return response.json()


async def test_contributor_claim_cycle_records_claimant_lease_and_fence(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    base = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"

    claimed = _claim(api, workspace_id, item["item_id"])
    assert claimed["claimant_principal_id"] == "contributor"
    assert claimed["claimant_agent_id"] is None
    assert claimed["fence_token"] == 1
    assert claimed["lease_expires_at"] is not None
    assert claimed["version"] == item["version"] + 1
    assert claimed["goal_ref"] == item["goal_ref"]

    # The dedicated claim read shows the live receipt; any member sees it.
    _as_user(api.app, "member")
    snapshot = api.client.get(f"{base}/claim")
    assert snapshot.status_code == 200
    assert snapshot.json()["claimant_principal_id"] == "contributor"
    assert snapshot.json()["fence_token"] == 1
    _as_user(api.app, "contributor")

    # A second claim loses atomically, and the current item shows the holder.
    held = api.client.post(f"{base}/claim", json={}, headers={"X-Ignore": "1"})
    assert held.status_code == 409
    assert held.json()["current"] == claimed

    # An edit of a claimed item needs the live fence.
    fenceless = api.client.patch(base, json={"expected_version": claimed["version"], "title": "x"})
    assert fenceless.status_code == 409
    assert fenceless.json()["current"] == claimed
    fenced = api.client.patch(
        base,
        json={"expected_version": claimed["version"], "title": "holder edit", "fence_token": 1},
    )
    assert fenced.status_code == 200, fenced.text

    # Renewal extends the lease at the same generation; the fence stays.
    renewed = api.client.post(f"{base}/claim/renew", json={"fence_token": 1, "lease_seconds": 1800})
    assert renewed.status_code == 200
    assert renewed.json()["fence_token"] == 1
    assert renewed.json()["lease_expires_at"] >= claimed["lease_expires_at"]
    stale_renewal = api.client.post(
        f"{base}/claim/renew", json={"fence_token": 9, "lease_seconds": 500}
    )
    assert stale_renewal.status_code == 409

    # Release clears the claim; the old receipt can no longer renew or edit.
    released = api.client.post(f"{base}/claim/release", json={"fence_token": 1})
    assert released.status_code == 200
    assert released.json()["claimant_principal_id"] is None
    assert released.json()["lease_expires_at"] is None
    assert released.json()["fence_token"] == 2
    released_again = api.client.post(f"{base}/claim/release", json={"fence_token": 2})
    assert released_again.status_code == 409
    assert api.client.get(f"{base}/claim").json() is None
    unclaimed_edit = api.client.patch(
        base, json={"expected_version": released.json()["version"], "title": "anyone"}
    )
    assert unclaimed_edit.status_code == 200


async def test_claim_records_the_agent_run_and_declared_scope(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(
        api,
        workspace_id,
        project_id,
        allowed_scope=["packages/"],
        protected_scope=["deploy/"],
    )
    base = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"

    claimed = _claim(
        api,
        workspace_id,
        item["item_id"],
        agent_id="agent-7",
        run_id="run-9",
        scope=["packages/maistro-core/src/x.py"],
    )
    assert claimed["claimant_agent_id"] == "agent-7"
    assert claimed["claim_run_id"] == "run-9"
    assert claimed["claimant_principal_id"] == "contributor"

    released = api.client.post(
        f"{base}/claim/release", json={"fence_token": claimed["fence_token"]}
    )
    assert released.status_code == 200
    protected = api.client.post(
        f"{base}/claim", json={"agent_id": "agent-7", "scope": ["deploy/prod.yml"]}
    )
    assert protected.status_code == 409
    assert "protected scope" in protected.json()["detail"]
    outside = api.client.post(
        f"{base}/claim", json={"agent_id": "agent-7", "scope": ["frontend/app.ts"]}
    )
    assert outside.status_code == 409
    assert "allowed scope" in outside.json()["detail"]


async def test_human_only_items_refuse_agent_claims_over_http(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id, autonomy_mode="human-only")

    refused = api.client.post(
        f"/workspaces/{workspace_id}/backlog/{item['item_id']}/claim", json={"agent_id": "agent-1"}
    )
    assert refused.status_code == 409
    assert "autonomy mode" in refused.json()["detail"]
    human = _claim(api, workspace_id, item["item_id"])
    assert human["claimant_principal_id"] == "contributor"


async def test_claim_refused_on_open_dependencies_returns_409_with_reason(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    dependency = _create(api, workspace_id, project_id, rank=1)
    item = _create(api, workspace_id, project_id, rank=2)
    base = f"/workspaces/{workspace_id}/backlog"
    assert (
        api.client.put(f"{base}/{item['item_id']}/dependencies/{dependency['item_id']}").status_code
        == 204
    )

    refused = api.client.post(f"{base}/{item['item_id']}/claim", json={})
    assert refused.status_code == 409
    assert dependency["item_id"] in refused.json()["detail"]
    fetched = api.client.get(f"{base}/{item['item_id']}").json()
    assert fetched["claimant_principal_id"] is None

    satisfied = api.client.patch(
        f"{base}/{dependency['item_id']}",
        json={"expected_version": 1, "status": "implemented"},
    )
    assert satisfied.status_code == 200
    claimed = _claim(api, workspace_id, item["item_id"])
    assert claimed["fence_token"] == 1


async def test_claim_authorization_follows_the_membership_boundary(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    base = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"

    _as_user(api.app, "member")
    assert api.client.post(f"{base}/claim", json={}).status_code == 403
    assert (
        api.client.post(
            f"{base}/claim/renew", json={"fence_token": 1, "lease_seconds": 10}
        ).status_code
        == 403
    )
    assert api.client.post(f"{base}/claim/release", json={"fence_token": 1}).status_code == 403
    _as_user(api.app, "stranger")
    assert api.client.post(f"{base}/claim", json={}).status_code == 404

    # A cross-Workspace id stays a 404, never a claim on someone else's item.
    b_id, b_project = await _workspace(api, "Beta")
    _as_user(api.app, "contributor")
    other = _create(api, b_id, b_project)
    assert (
        api.client.post(
            f"/workspaces/{workspace_id}/backlog/{other['item_id']}/claim", json={}
        ).status_code
        == 404
    )


async def test_claim_body_validation_is_422(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    base = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"

    assert api.client.post(f"{base}/claim", json={"lease_seconds": 0}).status_code == 422
    assert api.client.post(f"{base}/claim", json={"fence_token": 1}).status_code == 422
    assert (
        api.client.post(
            f"{base}/claim/renew", json={"fence_token": 0, "lease_seconds": 10}
        ).status_code
        == 422
    )
    assert api.client.post(f"{base}/claim/release", json={}).status_code == 422
    assert api.client.post(f"{base}/claim", json={"unknown": 1}).status_code == 422


async def test_reorder_sets_rank_and_refuses_blocked(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id, rank=1)
    url = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"

    moved = api.client.post(
        f"{url}/reorder",
        json={"expected_version": 1, "rank": 4.5, "status": "accepted"},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["rank"] == 4.5
    assert moved.json()["status"] == "accepted"
    assert moved.json()["version"] == 2

    blocked_drag = api.client.post(
        f"{url}/reorder",
        json={"expected_version": 2, "rank": 9, "status": "blocked"},
    )
    assert blocked_drag.status_code == 422
    current = api.client.get(url).json()
    assert current["rank"] == 4.5
    assert current["status"] == "accepted"
    assert current["version"] == 2

    stale = api.client.post(f"{url}/reorder", json={"expected_version": 1, "rank": 1})
    assert stale.status_code == 409
    assert stale.json()["current"]["version"] == 2

    _as_user(api.app, "member")
    assert (
        api.client.post(f"{url}/reorder", json={"expected_version": 2, "rank": 1}).status_code
        == 403
    )


async def test_block_requires_a_reason_and_records_it(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    url = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"
    accepted = api.client.patch(url, json={"expected_version": 1, "status": "accepted"})
    assert accepted.status_code == 200

    side_door = api.client.patch(url, json={"expected_version": 2, "status": "blocked"})
    assert side_door.status_code == 422
    created_blocked = api.client.post(
        f"/workspaces/{workspace_id}/backlog",
        json={"project_id": project_id, "title": "Parked", "status": "blocked"},
    )
    assert created_blocked.status_code == 422
    assert api.client.get(url).json()["status"] == "accepted"

    missing = api.client.post(f"{url}/block", json={"expected_version": 2, "reason": "  "})
    assert missing.status_code == 422

    blocked = api.client.post(
        f"{url}/block",
        json={"expected_version": 2, "reason": "waiting on review"},
    )
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["status"] == "blocked"
    history = api.client.get(f"{url}/history", params={"kind": "blocker_recorded"})
    assert history.status_code == 200
    assert [event["blocker_reason"] for event in history.json()] == ["waiting on review"]

    _as_user(api.app, "member")
    assert (
        api.client.post(
            f"{url}/unblock", json={"expected_version": blocked.json()["version"]}
        ).status_code
        == 403
    )

    _as_user(api.app, "contributor")
    cleared = api.client.post(
        f"{url}/unblock", json={"expected_version": blocked.json()["version"]}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["status"] == "accepted"
    cleared_history = api.client.get(f"{url}/history", params={"kind": "blocker_cleared"})
    assert len(cleared_history.json()) == 1

    again = api.client.post(f"{url}/unblock", json={"expected_version": cleared.json()["version"]})
    assert again.status_code == 409


async def test_decompose_creates_children_and_bumps_the_parent(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    parent = _create(
        api,
        workspace_id,
        project_id,
        priority="high",
        source="interview",
        acceptance_refs=["AC-1"],
    )
    url = f"/workspaces/{workspace_id}/backlog/{parent['item_id']}"

    empty = api.client.post(f"{url}/decompose", json={"expected_version": 1, "children": []})
    assert empty.status_code == 422
    untitled = api.client.post(
        f"{url}/decompose",
        json={"expected_version": 1, "children": [{"title": "  "}]},
    )
    assert untitled.status_code == 422
    assert api.client.get(f"{url}/children").json() == []

    split = api.client.post(
        f"{url}/decompose",
        json={
            "expected_version": 1,
            "children": [
                {"title": "Cut the door", "description": "first"},
                {"title": "Prove the door"},
            ],
        },
    )
    assert split.status_code == 200, split.text
    body = split.json()
    assert body["parent"]["version"] == 2
    assert body["parent"]["acceptance_refs"] == ["AC-1"]
    assert [child["title"] for child in body["children"]] == ["Cut the door", "Prove the door"]
    assert {child["parent_item_id"] for child in body["children"]} == {parent["item_id"]}
    assert {child["priority"] for child in body["children"]} == {"high"}
    assert {child["source"] for child in body["children"]} == {"interview"}
    listed = api.client.get(f"{url}/children").json()
    assert {child["item_id"] for child in listed} == {
        child["item_id"] for child in body["children"]
    }

    history = api.client.get(f"{url}/history", params={"kind": "decomposition_recorded"})
    assert history.json()[0]["child_item_ids"] == [child["item_id"] for child in body["children"]]

    stale = api.client.post(
        f"{url}/decompose",
        json={"expected_version": 1, "children": [{"title": "Late"}]},
    )
    assert stale.status_code == 409
    assert len(api.client.get(f"{url}/children").json()) == 2


async def test_block_fails_closed_without_a_history_store(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    api.app.state.container.backlog_history_store = None
    response = api.client.post(
        f"/workspaces/{workspace_id}/backlog/{item['item_id']}/block",
        json={"expected_version": 1, "reason": "ci red"},
    )
    assert response.status_code == 503
    assert (
        api.client.get(f"/workspaces/{workspace_id}/backlog/{item['item_id']}").json()["status"]
        == "proposed"
    )


async def test_block_verbs_cover_stale_reblock_and_missing_history(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    url = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"

    stale_block = api.client.post(f"{url}/block", json={"expected_version": 9, "reason": "late"})
    assert stale_block.status_code == 409
    assert api.client.get(url).json()["status"] == "proposed"

    blocked = api.client.post(f"{url}/block", json={"expected_version": 1, "reason": "first hold"})
    assert blocked.status_code == 200, blocked.text
    again = api.client.post(
        f"{url}/block",
        json={"expected_version": blocked.json()["version"], "reason": "still waiting"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "blocked"
    reasons = api.client.get(f"{url}/history", params={"kind": "blocker_recorded"}).json()
    assert [event["blocker_reason"] for event in reasons] == ["first hold", "still waiting"]

    stale_unblock = api.client.post(f"{url}/unblock", json={"expected_version": 1})
    assert stale_unblock.status_code == 409
    assert api.client.get(url).json()["status"] == "blocked"

    parked = _create(api, workspace_id, project_id, title="No trail")
    parked_url = f"/workspaces/{workspace_id}/backlog/{parked['item_id']}"
    store = api.app.state.container.backlog_store
    await store.update(parked["item_id"], expected_version=1, changes={"status": "blocked"})
    history = api.app.state.container.backlog_history_store
    await history.append(
        BacklogHistoryEvent(
            workspace_id=workspace_id,
            project_id=project_id,
            item_id=parked["item_id"],
            kind=BacklogHistoryEventKind.STATUS_MOVED,
            from_status="proposed",
            to_status="accepted",
        )
    )
    await history.append(
        BacklogHistoryEvent(
            workspace_id=workspace_id,
            project_id=project_id,
            item_id=parked["item_id"],
            kind=BacklogHistoryEventKind.STATUS_MOVED,
            from_status="not-a-status",
            to_status="blocked",
        )
    )
    restored = api.client.post(f"{parked_url}/unblock", json={"expected_version": 2})
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "proposed"

    claimed = _create(api, workspace_id, project_id, title="Held")
    held = _claim(api, workspace_id, claimed["item_id"])
    refused = api.client.post(
        f"/workspaces/{workspace_id}/backlog/{claimed['item_id']}/decompose",
        json={"expected_version": held["version"], "children": [{"title": "child"}]},
    )
    assert refused.status_code == 409
    children = api.client.get(
        f"/workspaces/{workspace_id}/backlog/{claimed['item_id']}/children"
    ).json()
    assert children == []


async def test_backlog_verbs_hide_foreign_items(api) -> None:
    workspace_id, _project_id = await _workspace(api)
    other_id, other_project = await _workspace(api, "Beta")
    _as_user(api.app, "contributor")
    foreign = _create(api, other_id, other_project)
    base = f"/workspaces/{workspace_id}/backlog/{foreign['item_id']}"
    assert (
        api.client.post(f"{base}/reorder", json={"expected_version": 1, "rank": 2}).status_code
        == 404
    )
    assert (
        api.client.post(f"{base}/block", json={"expected_version": 1, "reason": "no"}).status_code
        == 404
    )
    assert api.client.post(f"{base}/unblock", json={"expected_version": 1}).status_code == 404
    assert (
        api.client.post(
            f"{base}/decompose",
            json={"expected_version": 1, "children": [{"title": "x"}]},
        ).status_code
        == 404
    )


class _HistoryFailsAfter(InMemoryBacklogHistoryStore):
    def __init__(self, succeed: int) -> None:
        super().__init__()
        self._left = succeed

    async def append(self, event: BacklogHistoryEvent) -> BacklogHistoryEvent:
        if self._left <= 0:
            raise RuntimeError("history write failed")
        self._left -= 1
        return await super().append(event)


async def test_decompose_keeps_the_parent_scope_on_each_child(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    parent = _create(
        api,
        workspace_id,
        project_id,
        allowed_scope=["packages/"],
        protected_scope=["deploy/"],
    )
    split = api.client.post(
        f"/workspaces/{workspace_id}/backlog/{parent['item_id']}/decompose",
        json={"expected_version": 1, "children": [{"title": "Cut the door"}]},
    )
    assert split.status_code == 200, split.text
    child = split.json()["children"][0]
    assert child["allowed_scope"] == ["packages/"]
    assert child["protected_scope"] == ["deploy/"]

    protected = api.client.post(
        f"/workspaces/{workspace_id}/backlog/{child['item_id']}/claim",
        json={"agent_id": "agent-7", "scope": ["deploy/prod.yml"]},
    )
    assert protected.status_code == 409
    assert "protected scope" in protected.json()["detail"]
    outside = api.client.post(
        f"/workspaces/{workspace_id}/backlog/{child['item_id']}/claim",
        json={"agent_id": "agent-7", "scope": ["frontend/app.ts"]},
    )
    assert outside.status_code == 409
    assert "allowed scope" in outside.json()["detail"]
    claimed = _claim(
        api,
        workspace_id,
        child["item_id"],
        agent_id="agent-7",
        scope=["packages/maistro-core/src/x.py"],
    )
    assert claimed["claimant_agent_id"] == "agent-7"


async def test_block_restores_status_when_history_cannot_be_recorded(api) -> None:
    workspace_id, project_id = await _workspace(api)
    _as_user(api.app, "contributor")
    item = _create(api, workspace_id, project_id)
    url = f"/workspaces/{workspace_id}/backlog/{item['item_id']}"
    api.app.state.container.backlog_history_store = _HistoryFailsAfter(succeed=1)

    blocked = api.client.post(f"{url}/block", json={"expected_version": 1, "reason": "waiting"})
    assert blocked.status_code == 503
    current = api.client.get(url).json()
    assert current["status"] == "proposed"
    assert current["version"] > item["version"]

    api.app.state.container.backlog_history_store = InMemoryBacklogHistoryStore()
    retried = api.client.post(
        f"{url}/block",
        json={"expected_version": current["version"], "reason": "waiting on review"},
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "blocked"
    history = api.client.get(f"{url}/history", params={"kind": "blocker_recorded"})
    assert [event["blocker_reason"] for event in history.json()] == ["waiting on review"]

    api.app.state.container.backlog_history_store = _HistoryFailsAfter(succeed=0)
    cleared = api.client.post(
        f"{url}/unblock", json={"expected_version": retried.json()["version"]}
    )
    assert cleared.status_code == 503
    held = api.client.get(url).json()
    assert held["status"] == "blocked"
