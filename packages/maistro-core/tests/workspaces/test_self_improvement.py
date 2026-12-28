"""The per-Workspace self-improvement flag (ADR-122826-b452)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro.workspaces.model import WorkspaceNotFound, WorkspaceRole
from maistro.workspaces.self_improvement import SELF_IMPROVEMENT_FLAG, SelfImprovementSettings
from maistro.workspaces.sqlite_store import SqliteWorkspaceStore
from maistro.workspaces.store import InMemoryWorkspaceStore

pytestmark = pytest.mark.contract("behavioral")


async def _workspace() -> tuple[InMemoryWorkspaceStore, SelfImprovementSettings, str]:
    store = InMemoryWorkspaceStore()
    workspace = await store.create(creator_user_id="owner", name="ws")
    await store.set_membership(
        workspace.workspace_id, user_id="contributor", role=WorkspaceRole.CONTRIBUTOR
    )
    return store, SelfImprovementSettings(store), workspace.workspace_id


@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_flag_is_off_by_default_and_for_unknown_workspaces() -> None:
    _, settings, workspace_id = await _workspace()

    flag = await settings.read(workspace_id)

    assert flag.enabled is False
    assert flag.enabled_by is None and flag.enabled_at is None
    assert (await settings.read("missing")).enabled is False


@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_owner_enables_and_the_grant_names_who_and_when() -> None:
    store, settings, workspace_id = await _workspace()

    flag = await settings.set_enabled(workspace_id, enabled=True, principal_id="owner")

    assert flag.enabled is True
    assert flag.enabled_by == "owner"
    assert flag.enabled_at is not None
    stored = await store.get(workspace_id)
    assert stored is not None
    assert stored.metadata[SELF_IMPROVEMENT_FLAG] == {
        "enabled_by": "owner",
        "enabled_at": flag.enabled_at.isoformat().replace("+00:00", "Z"),
    }
    assert await settings.read(workspace_id) == flag


@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_reenabling_keeps_the_original_grant() -> None:
    store, settings, workspace_id = await _workspace()
    await store.set_membership(workspace_id, user_id="second", role=WorkspaceRole.OWNER)
    first = await settings.set_enabled(workspace_id, enabled=True, principal_id="owner")

    again = await settings.set_enabled(workspace_id, enabled=True, principal_id="second")

    assert again == first


@pytest.mark.parametrize("principal", ["contributor", "outsider", ""])
@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_only_an_owner_can_change_the_flag(principal: str, enabled: bool) -> None:
    _, settings, workspace_id = await _workspace()
    await settings.set_enabled(workspace_id, enabled=not enabled, principal_id="owner")

    with pytest.raises(WorkspaceAuthorizationDenied):
        await settings.set_enabled(workspace_id, enabled=enabled, principal_id=principal)

    assert (await settings.read(workspace_id)).enabled is (not enabled)


@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_disabling_preserves_other_metadata() -> None:
    store, settings, workspace_id = await _workspace()
    workspace = await store.get(workspace_id)
    assert workspace is not None
    await store.update(workspace.model_copy(update={"metadata": {"theme": "dark"}}))
    await settings.set_enabled(workspace_id, enabled=True, principal_id="owner")

    flag = await settings.set_enabled(workspace_id, enabled=False, principal_id="owner")

    assert flag.enabled is False
    stored = await store.get(workspace_id)
    assert stored is not None
    assert stored.metadata == {"theme": "dark"}


@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_flag_stops_applying_when_its_enabler_loses_ownership() -> None:
    store, settings, workspace_id = await _workspace()
    await store.set_membership(workspace_id, user_id="second", role=WorkspaceRole.OWNER)
    await settings.set_enabled(workspace_id, enabled=True, principal_id="owner")

    await store.set_membership(workspace_id, user_id="owner", role=WorkspaceRole.CONTRIBUTOR)
    assert (await settings.read(workspace_id)).enabled is False

    await store.set_membership(workspace_id, user_id="owner", role=WorkspaceRole.OWNER)
    assert (await settings.read(workspace_id)).enabled is False

    renewed = await settings.set_enabled(workspace_id, enabled=True, principal_id="second")
    assert renewed.enabled is True and renewed.enabled_by == "second"


@pytest.mark.parametrize(
    "raw",
    [
        True,
        {"enabled_by": "owner"},
        {"enabled_by": " ", "enabled_at": "2026-12-28T00:00:00Z"},
        {"enabled_by": "owner", "enabled_at": "2026-12-28T00:00:00"},
    ],
)
@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_malformed_grant_reads_as_off(raw: Any) -> None:
    store, settings, workspace_id = await _workspace()
    workspace = await store.get(workspace_id)
    assert workspace is not None
    await store.update(workspace.model_copy(update={"metadata": {SELF_IMPROVEMENT_FLAG: raw}}))

    assert (await settings.read(workspace_id)).enabled is False


@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_workspace_deleted_during_a_change_is_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, settings, workspace_id = await _workspace()

    async def gone(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(store, "get", gone)
    with pytest.raises(WorkspaceNotFound):
        await settings.set_enabled(workspace_id, enabled=True, principal_id="owner")


@pytest.mark.ac("ADR-122826-b452/AC-1")
async def test_flag_survives_a_restart_on_sqlite(tmp_path: Path) -> None:
    path = tmp_path / "workspaces.db"

    async def open_store() -> tuple[aiosqlite.Connection, SqliteWorkspaceStore]:
        conn = await aiosqlite.connect(path)
        projects = SqliteProjectScopeStore(conn)
        await projects.ensure_schema()
        store = SqliteWorkspaceStore(conn, project_store=projects)
        await store.ensure_schema()
        return conn, store

    conn, store = await open_store()
    workspace = await store.create(creator_user_id="owner", name="durable")
    flag = await SelfImprovementSettings(store).set_enabled(
        workspace.workspace_id, enabled=True, principal_id="owner"
    )
    await conn.close()

    conn, store = await open_store()
    try:
        assert await SelfImprovementSettings(store).read(workspace.workspace_id) == flag
    finally:
        await conn.close()


@pytest.mark.ac("ADR-122826-b452/AC-1")
@pytest.mark.parametrize("enabler", ["contributor", "outsider"])
async def test_a_stored_grant_from_a_non_owner_reads_as_off(enabler: str) -> None:
    store, settings, workspace_id = await _workspace()
    workspace = await store.get(workspace_id)
    assert workspace is not None
    stale = {"enabled_by": enabler, "enabled_at": "2026-12-28T00:00:00Z"}
    await store.update(workspace.model_copy(update={"metadata": {SELF_IMPROVEMENT_FLAG: stale}}))

    assert (await settings.read(workspace_id)).enabled is False
