from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.workspaces import (
    InMemoryWorkspaceStore,
    WorkspaceMembership,
    WorkspaceOwnershipError,
    WorkspaceRole,
)
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app


def _principal(user_id: str) -> Principal:
    return Principal(
        user_id=user_id,
        roles=frozenset({"user"}),
    )


def _as_user(app: FastAPI, user_id: str) -> None:
    principal = _principal(user_id)
    app.dependency_overrides[verify_api_key] = lambda: principal


@pytest.fixture
async def api() -> AsyncIterator[tuple[FastAPI, TestClient, InMemoryWorkspaceStore]]:
    app = FastAPI()
    app.include_router(workspace_api.router)
    store = InMemoryWorkspaceStore()
    workspace_api.configure_workspace_store(store)
    client = TestClient(app)
    try:
        yield app, client, store
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)


async def test_create_list_and_get_use_authenticated_canonical_membership(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")

    created_response = client.post(
        "/workspaces",
        json={"name": "Alpha", "description": "canonical"},
    )
    assert created_response.status_code == 201
    created = created_response.json()

    listed = client.get("/workspaces")
    assert listed.status_code == 200
    assert [item["workspace_id"] for item in listed.json()] == [created["workspace_id"]]

    fetched = client.get(f"/workspaces/{created['workspace_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Alpha"

    members = client.get(f"/workspaces/{created['workspace_id']}/members")
    assert members.status_code == 200
    assert members.json()[0]["user_id"] == "alice"
    assert members.json()[0]["role"] == "owner"


async def test_non_member_cannot_discover_workspace_identity(api) -> None:
    app, client, store = api
    workspace = await store.create(creator_user_id="alice", name="Private")
    _as_user(app, "mallory")

    assert client.get(f"/workspaces/{workspace.workspace_id}").status_code == 404
    assert client.get(f"/workspaces/{workspace.workspace_id}/members").status_code == 404


async def test_unknown_workspace_is_404_without_existence_leak(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")

    assert client.get("/workspaces/no-such-workspace").status_code == 404


async def test_owner_can_add_member_but_contributor_cannot_administer(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]

    added = client.put(
        f"/workspaces/{workspace_id}/members/bob",
        json={"role": "contributor"},
    )
    assert added.status_code == 200
    assert added.json()["role"] == "contributor"

    _as_user(app, "bob")
    visible = client.get(f"/workspaces/{workspace_id}")
    assert visible.status_code == 200
    forbidden = client.patch(f"/workspaces/{workspace_id}", json={"name": "Hijacked"})
    assert forbidden.status_code == 403


async def test_non_owner_cannot_remove_another_member(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]
    assert (
        client.put(
            f"/workspaces/{workspace_id}/members/bob",
            json={"role": "contributor"},
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/workspaces/{workspace_id}/members/cara",
            json={"role": "member"},
        ).status_code
        == 200
    )

    _as_user(app, "bob")
    response = client.delete(f"/workspaces/{workspace_id}/members/cara")

    assert response.status_code == 403


async def test_member_can_remove_self(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]
    assert (
        client.put(
            f"/workspaces/{workspace_id}/members/bob",
            json={"role": "member"},
        ).status_code
        == 200
    )

    _as_user(app, "bob")
    response = client.delete(f"/workspaces/{workspace_id}/members/bob")

    assert response.status_code == 204
    assert client.get(f"/workspaces/{workspace_id}").status_code == 404


async def test_owner_can_remove_another_member(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]
    client.put(f"/workspaces/{workspace_id}/members/bob", json={"role": "member"})

    response = client.delete(f"/workspaces/{workspace_id}/members/bob")

    assert response.status_code == 204
    members = client.get(f"/workspaces/{workspace_id}/members").json()
    assert [item["user_id"] for item in members] == ["alice"]


async def test_last_owner_cannot_remove_self(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Owned"}).json()["workspace_id"]

    response = client.delete(f"/workspaces/{workspace_id}/members/alice")

    assert response.status_code == 409


async def test_last_owner_cannot_demote_self(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Owned"}).json()["workspace_id"]

    response = client.put(
        f"/workspaces/{workspace_id}/members/alice",
        json={"role": "member"},
    )

    assert response.status_code == 409


async def test_owner_can_update_identity_fields(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Before"}).json()["workspace_id"]

    updated = client.patch(
        f"/workspaces/{workspace_id}",
        json={"name": "After", "description": "renamed"},
    )

    assert updated.status_code == 200
    assert updated.json()["name"] == "After"
    assert updated.json()["description"] == "renamed"


async def test_empty_identity_patch_is_safe_noop(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Stable"}).json()["workspace_id"]

    updated = client.patch(f"/workspaces/{workspace_id}", json={})

    assert updated.status_code == 200
    assert updated.json()["name"] == "Stable"


async def test_owner_can_delete_empty_workspace(api) -> None:
    app, client, _store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Disposable"}).json()["workspace_id"]

    response = client.delete(f"/workspaces/{workspace_id}")

    assert response.status_code == 204
    assert client.get("/workspaces").json() == []


async def test_workspace_delete_conflict_is_409(api, monkeypatch: pytest.MonkeyPatch) -> None:
    app, client, store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Durable"}).json()["workspace_id"]
    blocked = AsyncMock(side_effect=WorkspaceOwnershipError("Workspace has durable state"))
    monkeypatch.setattr(store, "delete", blocked)

    response = client.delete(f"/workspaces/{workspace_id}")

    assert response.status_code == 409
    assert "durable state" in response.json()["detail"]


def test_unauthenticated_dev_principal_fallback_is_explicit() -> None:
    assert workspace_api._user_id(None) == "dev"


def test_production_app_mounts_workspace_routes_at_v1_and_legacy_paths() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/v1/workspaces" in paths
    assert "/workspaces" in paths


async def test_routes_fail_closed_when_no_workspace_store_is_configured() -> None:
    app = FastAPI()
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(None)
    client = TestClient(app)
    try:
        response = client.get("/workspaces")
        assert response.status_code == 503
    finally:
        client.close()
        workspace_api.configure_workspace_store(None)


async def test_a_write_refusal_at_the_boundary_is_the_routes_403_not_a_500(
    api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Workspace write refused by the store boundary is a 403, not a 500 (#1150).

    The boundary re-resolves the requester's ADMINISTER authority inside the
    store call. Ownership revoked between the route's own owner check and that
    boundary check must render as the route's owner-permission 403, not escape
    as an unhandled ``WorkspaceAuthorizationDenied``.
    """
    app, client, store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]
    client.put(f"/workspaces/{workspace_id}/members/bob", json={"role": "owner"})

    async def _ownership_revoked_after_the_route_check(*args: object, **kwargs: object) -> None:
        # A co-owner demotes the requester between the route's owner check
        # and the store's boundary authorization.
        await store.set_membership(workspace_id, user_id="alice", role=WorkspaceRole.CONTRIBUTOR)

    monkeypatch.setattr(
        workspace_api, "require_workspace_owner", _ownership_revoked_after_the_route_check
    )

    updated = client.patch(f"/workspaces/{workspace_id}", json={"name": "Renamed"})
    deleted = client.delete(f"/workspaces/{workspace_id}")
    promoted = client.put(f"/workspaces/{workspace_id}/members/cara", json={"role": "member"})

    assert updated.status_code == 403
    assert "Workspace owner permission required" in updated.json()["detail"]
    assert deleted.status_code == 403
    assert promoted.status_code == 403


async def test_a_read_refusal_at_the_boundary_is_a_404_not_a_500(
    api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Workspace read refused by the store boundary is a 404, not a 500 (#1150).

    The route answers a Workspace the requester cannot see with the same 404
    an unknown Workspace gets, so a refusal that arrives from the boundary
    keeps that answer instead of becoming a server fault.
    """
    app, client, store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]
    client.put(f"/workspaces/{workspace_id}/members/bob", json={"role": "owner"})

    original_get = store.get

    async def _membership_revoked_before_the_store_read(*args: object, **kwargs: object) -> object:
        # The requester leaves the Workspace between the operation's
        # membership check and the store's boundary authorization.
        await store.remove_membership(workspace_id, user_id="alice")
        return await original_get(*args, **kwargs)

    monkeypatch.setattr(store, "get", _membership_revoked_before_the_store_read)

    fetched = client.get(f"/workspaces/{workspace_id}")

    original_list = store.list_memberships

    async def _membership_revoked_before_the_member_list(*args: object, **kwargs: object) -> object:
        # The requester leaves the Workspace between the operation's
        # membership check and the store's boundary authorization.
        await store.remove_membership(workspace_id, user_id="alice")
        return await original_list(*args, **kwargs)

    await store.set_membership(workspace_id, user_id="alice", role=WorkspaceRole.OWNER)
    monkeypatch.setattr(store, "list_memberships", _membership_revoked_before_the_member_list)
    listed = client.get(f"/workspaces/{workspace_id}/members")

    assert fetched.status_code == 404
    assert "Workspace not found" in fetched.json()["detail"]
    assert listed.status_code == 404
    assert "Workspace not found" in listed.json()["detail"]


async def test_a_membership_removal_refusal_at_the_boundary_is_a_403_not_a_500(
    api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removing another member is refused by the boundary as a 403, not a 500 (#1150).

    ``remove_membership`` re-resolves the requester's ADMINISTER authority in
    the store, so a revocation that lands after the route's own check is
    refused there. The route must render that refusal as its own 403 and leave
    the membership in place.
    """
    app, client, store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]
    client.put(f"/workspaces/{workspace_id}/members/bob", json={"role": "member"})
    client.put(f"/workspaces/{workspace_id}/members/cara", json={"role": "owner"})

    async def _ownership_revoked_after_the_route_check(
        *args: object, **kwargs: object
    ) -> WorkspaceMembership:
        await store.set_membership(workspace_id, user_id="alice", role=WorkspaceRole.CONTRIBUTOR)
        # The route's own check already read the pre-revocation membership.
        return WorkspaceMembership(
            workspace_id=workspace_id, user_id="alice", role=WorkspaceRole.OWNER
        )

    monkeypatch.setattr(
        workspace_api, "require_workspace_membership", _ownership_revoked_after_the_route_check
    )

    response = client.delete(f"/workspaces/{workspace_id}/members/bob")

    assert response.status_code == 403
    assert "Workspace owner permission required" in response.json()["detail"]
    members = client.get(f"/workspaces/{workspace_id}/members").json()
    assert "bob" in [item["user_id"] for item in members]


async def test_a_removal_refusal_after_a_membership_loss_is_a_404_not_a_500(
    api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requester who left the Workspace gets the 404, not a 500 (#1150).

    The refusal must not disclose more than the route already does: a
    principal who is no longer a member is answered exactly like an unknown
    Workspace.
    """
    app, client, store = api
    _as_user(app, "alice")
    workspace_id = client.post("/workspaces", json={"name": "Shared"}).json()["workspace_id"]
    client.put(f"/workspaces/{workspace_id}/members/bob", json={"role": "member"})
    client.put(f"/workspaces/{workspace_id}/members/cara", json={"role": "owner"})

    async def _membership_revoked_after_the_route_check(
        *args: object, **kwargs: object
    ) -> WorkspaceMembership:
        await store.remove_membership(workspace_id, user_id="alice")
        # The route's own check already read the pre-revocation membership.
        return WorkspaceMembership(
            workspace_id=workspace_id, user_id="alice", role=WorkspaceRole.OWNER
        )

    monkeypatch.setattr(
        workspace_api, "require_workspace_membership", _membership_revoked_after_the_route_check
    )

    response = client.delete(f"/workspaces/{workspace_id}/members/bob")

    assert response.status_code == 404
    assert "Workspace not found" in response.json()["detail"]
