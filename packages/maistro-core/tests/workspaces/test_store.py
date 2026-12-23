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
