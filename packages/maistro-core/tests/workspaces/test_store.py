from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import (
    InMemoryWorkspaceStore,
    Workspace,
    WorkspaceAccessDenied,
    WorkspaceNotFound,
    WorkspaceRole,
)
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro.workspaces.model import WorkspaceDeleted
from maistro.workspaces.store import WorkspaceStore


class _FailingCreateRootProjectStore(InMemoryProjectScopeStore):
    def __init__(self, exc: BaseException) -> None:
        super().__init__()
        self._exc = exc
        self.purged: list[str] = []

    async def create_root(self, workspace_id: str) -> Any:
        await super().create_root(workspace_id)
        raise self._exc

    async def purge_workspace(self, workspace_id: str) -> None:
        self.purged.append(workspace_id)
        await super().purge_workspace(workspace_id)


class _FailingPurgeProjectStore(InMemoryProjectScopeStore):
    def __init__(self) -> None:
        super().__init__()
        self.fail_purge = False

    async def purge_workspace(self, workspace_id: str) -> None:
        if self.fail_purge:
            raise RuntimeError("purge exploded")
        await super().purge_workspace(workspace_id)


class _FakePersonaStore:
    def __init__(self, personas: dict[str, str] | None = None) -> None:
        self.personas: dict[str, str] = dict(personas or {})
        self.deleted: list[str] = []
        self.created: list[str] = []

    async def get_for_workspace(self, workspace_id: str) -> str | None:
        return self.personas.get(workspace_id)

    async def delete_for_workspace(self, workspace_id: str) -> None:
        self.deleted.append(workspace_id)
        self.personas.pop(workspace_id, None)

    async def create(self, persona: str) -> None:
        self.created.append(persona)


@pytest.mark.asyncio
async def test_workspace_store_keeps_identity_and_membership_separate() -> None:
    store = InMemoryWorkspaceStore()
    workspace = await store.create(creator_user_id="alice", name="Alpha")

    await store.set_membership(
        workspace.workspace_id,
        user_id="bob",
        role=WorkspaceRole.CONTRIBUTOR,
    )
    await store.set_membership(
        workspace.workspace_id,
        user_id="cara",
        role=WorkspaceRole.MEMBER,
    )

    persisted = await store.get(workspace.workspace_id)
    assert persisted is not None
    assert not hasattr(persisted, "owner_user_id")

    memberships = await store.list_memberships(workspace.workspace_id)
    assert {item.user_id: item.role for item in memberships} == {
        "alice": WorkspaceRole.OWNER,
        "bob": WorkspaceRole.CONTRIBUTOR,
        "cara": WorkspaceRole.MEMBER,
    }


@pytest.mark.asyncio
async def test_workspace_can_have_multiple_owners_and_last_owner_is_protected() -> None:
    store = InMemoryWorkspaceStore()
    workspace = await store.create(creator_user_id="alice", name="Alpha")

    with pytest.raises(WorkspaceAccessDenied):
        await store.set_membership(
            workspace.workspace_id,
            user_id="alice",
            role=WorkspaceRole.MEMBER,
        )

    await store.set_membership(
        workspace.workspace_id,
        user_id="bob",
        role=WorkspaceRole.OWNER,
    )
    alice = await store.set_membership(
        workspace.workspace_id,
        user_id="alice",
        role=WorkspaceRole.MEMBER,
    )

    assert alice.role is WorkspaceRole.MEMBER
    bob = await store.get_membership(workspace.workspace_id, user_id="bob")
    assert bob is not None
    assert bob.role is WorkspaceRole.OWNER


@pytest.mark.asyncio
async def test_workspace_listing_is_membership_driven() -> None:
    store = InMemoryWorkspaceStore()
    personal = await store.create(creator_user_id="alice", name="Personal")
    shared = await store.create(creator_user_id="bob", name="Shared")
    await store.set_membership(shared.workspace_id, user_id="alice", role=WorkspaceRole.MEMBER)

    visible = await store.list_for_user("alice")

    assert {workspace.workspace_id for workspace in visible} == {
        personal.workspace_id,
        shared.workspace_id,
    }


@pytest.mark.asyncio
async def test_convergence_import_preserves_existing_workspace_and_root_project_identity() -> None:
    store = InMemoryWorkspaceStore()

    workspace = await store.create(
        creator_user_id="alice",
        name="Imported",
        workspace_id="legacy-ws-37",
    )
    root = await store.project_store.root_for_workspace(workspace.workspace_id)

    assert workspace.workspace_id == "legacy-ws-37"
    assert root.workspace_id == "legacy-ws-37"


@pytest.mark.asyncio
async def test_ordinary_workspace_creation_still_mints_distinct_canonical_ids() -> None:
    store = InMemoryWorkspaceStore()

    first = await store.create(creator_user_id="alice", name="One")
    second = await store.create(creator_user_id="alice", name="Two")

    assert first.workspace_id != second.workspace_id
    assert first.workspace_id
    assert second.workspace_id


def test_protocol_and_keyword_only_contracts() -> None:
    store = InMemoryWorkspaceStore()
    assert isinstance(store, WorkspaceStore)
    assert isinstance(WorkspaceStore.project_store, property)

    protocol_kwonly = {
        "create": "creator_user_id",
        "get": "principal_id",
        "update": "principal_id",
        "delete": "principal_id",
        "list_memberships": "principal_id",
        "get_membership": "user_id",
        "lock_and_read_membership": "user_id",
        "set_membership": "user_id",
        "remove_membership": "user_id",
    }
    for method_name, param_name in protocol_kwonly.items():
        sig = inspect.signature(getattr(WorkspaceStore, method_name))
        assert sig.parameters[param_name].kind is inspect.Parameter.KEYWORD_ONLY
        impl_sig = inspect.signature(getattr(InMemoryWorkspaceStore, method_name))
        assert impl_sig.parameters[param_name].kind is inspect.Parameter.KEYWORD_ONLY

    init_sig = inspect.signature(InMemoryWorkspaceStore.__init__)
    assert init_sig.parameters["project_store"].kind is inspect.Parameter.KEYWORD_ONLY
    ensure_sig = inspect.signature(InMemoryWorkspaceStore._ensure_another_owner)
    assert ensure_sig.parameters["excluding_user_id"].kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.asyncio
async def test_create_rolls_back_and_purges_on_base_exception() -> None:
    failing_projects = _FailingCreateRootProjectStore(KeyboardInterrupt("abort"))
    store = InMemoryWorkspaceStore(project_store=failing_projects)

    with pytest.raises(KeyboardInterrupt):
        await store.create(creator_user_id="alice", name="Broken", workspace_id="ws-fail")

    assert await store.get("ws-fail") is None
    assert await store.list_for_user("alice") == []
    assert failing_projects.purged == ["ws-fail"]


@pytest.mark.asyncio
async def test_get_update_deep_copy_isolation_and_not_found() -> None:
    store = InMemoryWorkspaceStore()
    ws = await store.create(creator_user_id="alice", name="Alpha", workspace_id="ws-alpha")
    ws.metadata["nested"] = "leaked-from-create"
    stored_after_create = await store.get("ws-alpha")
    assert stored_after_create is not None
    assert stored_after_create.metadata == {}

    stored_after_create.metadata["nested"] = "leaked-from-get"
    stored_again = await store.get("ws-alpha", principal_id="alice")
    assert stored_again is not None
    assert stored_again.metadata == {}

    with pytest.raises(WorkspaceAuthorizationDenied):
        await store.get("ws-alpha", principal_id="   ")

    # update() mutates updated_at and returns deep copy
    renamed = stored_again.model_copy(update={"name": "Alpha Renamed", "metadata": {"k": "v"}})
    updated = await store.update(renamed)
    assert updated.name == "Alpha Renamed"
    updated.metadata["k"] = "mutated"
    persisted = await store.get("ws-alpha")
    assert persisted is not None
    assert persisted.metadata == {"k": "v"}

    # list_for_user returns deep copies in reverse chronological order
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    ws_old = await store.create(
        creator_user_id="alice", name="Old", workspace_id="ws-old", created_at=t0
    )
    ws_new = await store.create(
        creator_user_id="alice",
        name="New",
        workspace_id="ws-new",
        created_at=t0 + timedelta(days=2),
    )
    ordered = await store.list_for_user("".join(["al", "ice"]))
    ids = [w.workspace_id for w in ordered]
    assert ids.index(ws_new.workspace_id) < ids.index(ws_old.workspace_id)
    ordered[0].metadata["tamper"] = True
    check_after_list = await store.get(ordered[0].workspace_id)
    assert check_after_list is not None
    assert "tamper" not in check_after_list.metadata

    # update/delete missing raise WorkspaceNotFound
    missing = Workspace(workspace_id="ws-missing", name="Ghost")
    with pytest.raises(WorkspaceNotFound):
        await store.update(missing)
    with pytest.raises(WorkspaceNotFound):
        await store.delete("ws-missing")


@pytest.mark.asyncio
async def test_delete_membership_isolation_and_persona_compensation() -> None:
    proj = _FailingPurgeProjectStore()
    personas = _FakePersonaStore({"ws-b": "persona-b"})
    store = InMemoryWorkspaceStore(project_store=proj, persona_store=personas)

    await store.create(creator_user_id="user-a", name="A", workspace_id="ws-a")
    await store.create(creator_user_id="user-b", name="B", workspace_id="ws-b")
    await store.create(creator_user_id="user-c", name="C", workspace_id="ws-c")
    # Also create a membership whose user_id equals "ws-b" on ws-a to catch key[0]->key[1]/key[-1]
    await store.set_membership("ws-a", user_id="ws-b", role=WorkspaceRole.MEMBER)

    # Failure with persona present restores workspace, memberships, and persona
    proj.fail_purge = True
    with pytest.raises(RuntimeError, match="purge exploded"):
        await store.delete("".join(["ws-", "b"]))
    assert await store.get("ws-b") is not None
    assert await store.get_membership("ws-b", user_id="user-b") is not None
    assert personas.deleted == ["ws-b"]
    assert personas.created == ["persona-b"]

    # Failure with persona_store present but no persona for workspace restores without create()
    personas.deleted.clear()
    personas.created.clear()
    with pytest.raises(RuntimeError, match="purge exploded"):
        await store.delete("ws-c")
    assert await store.get("ws-c") is not None
    assert personas.created == []

    # Succeeding delete removes ONLY ws-b and its memberships, leaving ws-a/ws-c untouched
    proj.fail_purge = False
    await store.delete("".join(["ws-", "b"]))
    assert await store.get("ws-b") is None
    assert await store.get("ws-a") is not None
    assert await store.get("ws-c") is not None
    assert await store.get_membership("ws-a", user_id="ws-b") is not None
    assert await store.get_membership("ws-c", user_id="user-c") is not None
    # A committed delete tombstones the id, so nothing can re-create ws-b to inherit its
    # memberships; the rows themselves must still be gone, not merely unreachable.
    with pytest.raises(WorkspaceDeleted):
        await store.create(creator_user_id="user-fresh", name="B2", workspace_id="ws-b")
    assert [key for key in store._memberships if key[0] == "ws-b"] == []

    # Failure when persona_store is None restores workspace cleanly
    proj2 = _FailingPurgeProjectStore()
    store_no_persona = InMemoryWorkspaceStore(project_store=proj2, persona_store=None)
    await store_no_persona.create(creator_user_id="u1", name="NoPersona", workspace_id="ws-np")
    proj2.fail_purge = True
    with pytest.raises(RuntimeError, match="purge exploded"):
        await store_no_persona.delete("ws-np")
    assert await store_no_persona.get("ws-np") is not None


@pytest.mark.asyncio
async def test_memberships_filtering_removal_lock_read_and_owner_guards() -> None:
    store = InMemoryWorkspaceStore()
    await store.create(creator_user_id="user-a", name="A", workspace_id="ws-a")
    await store.create(creator_user_id="user-b", name="B", workspace_id="ws-b")
    await store.create(creator_user_id="user-c", name="C", workspace_id="ws-c")

    # Exact string matching (kills >=, <=, is on list_for_user / list_memberships)
    assert [w.workspace_id for w in await store.list_for_user("".join(["user-", "b"]))] == ["ws-b"]
    ws_b_members = await store.list_memberships("".join(["ws-", "b"]))
    assert [m.user_id for m in ws_b_members] == ["user-b"]

    # Re-setting sole owner as OWNER is permitted (kills role is not OWNER -> <= / and->or)
    kept = await store.set_membership("ws-b", user_id="user-b", role=WorkspaceRole.OWNER)
    assert kept.role is WorkspaceRole.OWNER

    # Add a MEMBER, update MEMBER -> CONTRIBUTOR; sole owner STILL cannot be removed (kills L379 <=)
    await store.set_membership("ws-b", user_id="user-m", role=WorkspaceRole.MEMBER)
    promoted = await store.set_membership("ws-b", user_id="user-m", role=WorkspaceRole.CONTRIBUTOR)
    assert promoted.role is WorkspaceRole.CONTRIBUTOR
    with pytest.raises(WorkspaceAccessDenied):
        await store.remove_membership("ws-b", user_id="user-b")
    await store.remove_membership("ws-b", user_id="user-m")
    assert await store.get_membership("ws-b", user_id="user-m") is None
    await store.remove_membership("ws-b", user_id="never-existed")

    # Sole owner cannot be removed even though ws-a and ws-c have owners (kills L377 >=/<= / L349)
    with pytest.raises(WorkspaceAccessDenied):
        await store.remove_membership("".join(["ws-", "b"]), user_id="".join(["user-", "b"]))

    # With a second owner on ws-b, removing user-b via non-interned string succeeds (kills L378 is not)
    await store.set_membership("ws-b", user_id="user-b2", role=WorkspaceRole.OWNER)
    await store.remove_membership("".join(["ws-", "b"]), user_id="".join(["user-", "b"]))
    assert await store.get_membership("ws-b", user_id="user-b") is None

    # lock_and_read_membership returns copy when present, None when absent (kills L367)
    present = await store.lock_and_read_membership(None, "ws-b", user_id="user-b2")
    assert present is not None
    assert present.role is WorkspaceRole.OWNER
    assert await store.lock_and_read_membership(None, "ws-b", user_id="absent") is None
