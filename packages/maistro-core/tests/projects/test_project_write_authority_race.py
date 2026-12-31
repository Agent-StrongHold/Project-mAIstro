"""Project writes re-decide authority and re-read the row under the lock (#3342).

`move_project` already re-checks ADMINISTER on the writing connection. The
other Project writes still authorize before the transaction, so a grant
revoked after that check can still commit. `update_defaults` and the
PostgreSQL `move_project` also persist a snapshot read before the lock, so a
concurrent move or rename can be written back to the earlier tree.

These tests open that window without depending on timing: the pre-write
authorization succeeds, then a real membership removal or a second write
lands before the first write commits.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest

from maistro.projects.scope import (
    Project,
    ProjectMembership,
    ProjectScopeDenied,
    ProjectScopedResource,
)
from maistro.testing.postgres import postgres_dsn
from maistro.workspaces.model import WorkspaceRole


def _user(label: str) -> str:
    return f"user-{label}{uuid4().hex}"


@pytest.fixture(params=["sqlite", "postgres"])
async def durable_spine(request, tmp_path) -> AsyncIterator[tuple[Any, Any]]:
    if request.param == "sqlite":
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
        from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

        conn = await aiosqlite.connect(tmp_path / "project-write-race.db")
        try:
            projects = SqliteProjectScopeStore(conn)
            await projects.ensure_schema()
            workspaces = SqliteWorkspaceStore(conn, project_store=projects)
            await workspaces.ensure_schema()
            yield projects, workspaces
        finally:
            await conn.close()
        return

    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS is set but the PostgreSQL DSN is empty")
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    asyncpg = pytest.importorskip("asyncpg")
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.workspaces.pg_store import PgWorkspaceStore

    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    try:
        projects = PgProjectScopeStore(pool)
        workspaces = PgWorkspaceStore(pool, project_store=projects)
        yield projects, workspaces
    finally:
        await pool.close()


async def _two_owner_workspace(projects: Any, workspaces: Any) -> tuple[str, str, str, str, str]:
    owner = _user("owner")
    peer = _user("peer")
    workspace = await workspaces.create(creator_user_id=owner, name="Project write race")
    await workspaces.set_membership(
        workspace.workspace_id,
        user_id=peer,
        role=WorkspaceRole.OWNER,
        principal_id=owner,
    )
    root = await projects.root_for_workspace(workspace.workspace_id)
    first = await projects.create(
        workspace_id=workspace.workspace_id, parent_project_id=root.project_id, name="First"
    )
    second = await projects.create(
        workspace_id=workspace.workspace_id, parent_project_id=root.project_id, name="Second"
    )
    return workspace.workspace_id, owner, peer, first.project_id, second.project_id


def _revoke_after(
    projects: Any,
    workspaces: Any,
    *,
    workspace_id: str,
    owner: str,
    peer: str,
    method: str,
) -> list[bool]:
    original = getattr(projects, method)
    revoked: list[bool] = []

    async def authorize_then_revoke(*args: Any, **kwargs: Any) -> Any:
        authorized = await original(*args, **kwargs)
        if not revoked:
            revoked.append(True)
            await workspaces.remove_membership(workspace_id, user_id=owner, principal_id=peer)
        return authorized

    setattr(projects, method, authorize_then_revoke)
    return revoked


@pytest.mark.parametrize(
    "write",
    ["create", "rename", "defaults", "delete", "membership", "merge", "remove", "resource"],
)
async def test_a_principal_revoked_before_commit_cannot_complete_a_project_write(
    durable_spine, write: str
) -> None:
    projects, workspaces = durable_spine
    workspace_id, owner, peer, first_id, second_id = await _two_owner_workspace(
        projects, workspaces
    )
    if write == "remove":
        await projects.set_membership(
            ProjectMembership(
                workspace_id=workspace_id,
                project_id=second_id,
                principal_id=peer,
                grants={"publish"},
            )
        )
    method = (
        "_authorize_membership_write"
        if write in {"membership", "merge"}
        else "_authorize_administer"
    )
    revoked = _revoke_after(
        projects,
        workspaces,
        workspace_id=workspace_id,
        owner=owner,
        peer=peer,
        method=method,
    )

    with pytest.raises(ProjectScopeDenied):
        await _perform_write(
            projects,
            write,
            workspace_id=workspace_id,
            owner=owner,
            peer=peer,
            first_id=first_id,
            second_id=second_id,
        )

    assert revoked == [True], "the revocation never happened, so the test proves nothing"
    await _assert_write_left_no_change(
        projects, write, first_id=first_id, second_id=second_id, peer=peer
    )


async def _perform_write(
    projects: Any,
    write: str,
    *,
    workspace_id: str,
    owner: str,
    peer: str,
    first_id: str,
    second_id: str,
) -> None:
    membership = ProjectMembership(
        workspace_id=workspace_id,
        project_id=second_id,
        principal_id=peer,
        grants={"publish"},
        delegable_grants={"publish"},
    )
    actions = {
        "create": lambda: projects.create(
            workspace_id=workspace_id,
            parent_project_id=first_id,
            name="Child",
            principal_id=owner,
        ),
        "rename": lambda: projects.rename_project(second_id, name="Renamed", principal_id=owner),
        "defaults": lambda: projects.update_defaults(
            second_id, defaults={"theme": "dark"}, principal_id=owner
        ),
        "delete": lambda: projects.delete(second_id, principal_id=owner),
        "membership": lambda: projects.set_membership(membership, principal_id=owner),
        "merge": lambda: projects.merge_membership(membership, principal_id=owner),
        "remove": lambda: projects.remove_membership(
            second_id, principal_id=peer, acting_principal_id=owner
        ),
        "resource": lambda: projects.put_resource(
            ProjectScopedResource(
                resource_id=f"res-{uuid4().hex}",
                workspace_id=workspace_id,
                project_id=second_id,
                resource_type="binding",
            ),
            principal_id=owner,
        ),
    }
    await actions[write]()


async def _assert_write_left_no_change(
    projects: Any, write: str, *, first_id: str, second_id: str, peer: str
) -> None:
    current = await projects.get(second_id)
    assert current is not None
    if write == "create":
        assert [child.name for child in await projects.list_children(first_id)] == []
    elif write == "rename":
        assert current.name == "Second"
    elif write == "defaults":
        assert current.defaults == {}
    elif write in {"membership", "merge"}:
        assert await projects.memberships_for(second_id) == []
    elif write == "remove":
        remaining = await projects.memberships_for(second_id)
        assert [row.principal_id for row in remaining] == [peer]
    elif write == "resource":
        assert await projects.visible_resources(second_id) == []


async def test_a_defaults_update_does_not_revert_a_concurrent_move(durable_spine) -> None:
    projects, _workspaces = durable_spine
    _workspace_id, owner, _peer, first_id, second_id = await _two_owner_workspace(
        projects, _workspaces
    )
    original = projects._authorize_administer
    moved: list[bool] = []

    async def authorize_then_move(project_id: str, principal_id: str | None) -> Project:
        authorized = await original(project_id, principal_id)
        if not moved and project_id == second_id:
            moved.append(True)
            await projects.move_project(second_id, parent_project_id=first_id, principal_id=owner)
        return authorized

    projects._authorize_administer = authorize_then_move  # type: ignore[method-assign]
    updated = await projects.update_defaults(
        second_id, defaults={"theme": "dark"}, principal_id=owner
    )

    assert moved == [True]
    assert updated.parent_project_id == first_id
    assert updated.defaults == {"theme": "dark"}
    current = await projects.get(second_id)
    assert current is not None
    assert current.parent_project_id == first_id
    assert current.defaults == {"theme": "dark"}


async def test_a_move_does_not_revert_a_concurrent_rename(durable_spine) -> None:
    projects, _workspaces = durable_spine
    _workspace_id, owner, _peer, first_id, second_id = await _two_owner_workspace(
        projects, _workspaces
    )
    original = projects._authorize_administer
    renamed: list[bool] = []

    async def authorize_then_rename(project_id: str, principal_id: str | None) -> Project:
        authorized = await original(project_id, principal_id)
        if not renamed and project_id == second_id:
            renamed.append(True)
            await projects.rename_project(second_id, name="Renamed", principal_id=owner)
        return authorized

    projects._authorize_administer = authorize_then_rename  # type: ignore[method-assign]
    moved = await projects.move_project(second_id, parent_project_id=first_id, principal_id=owner)

    assert renamed == [True]
    assert moved.name == "Renamed"
    assert moved.parent_project_id == first_id
    current = await projects.get(second_id)
    assert current is not None
    assert current.name == "Renamed"
    assert current.parent_project_id == first_id


async def test_an_intact_admin_can_still_write(durable_spine) -> None:
    projects, _workspaces = durable_spine
    workspace_id, owner, peer, first_id, second_id = await _two_owner_workspace(
        projects, _workspaces
    )
    child = await projects.create(
        workspace_id=workspace_id,
        parent_project_id=first_id,
        name="Child",
        principal_id=owner,
    )
    renamed = await projects.rename_project(second_id, name="Renamed", principal_id=owner)
    defaults = await projects.update_defaults(
        second_id, defaults={"theme": "dark"}, principal_id=owner
    )
    membership = await projects.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=second_id,
            principal_id=peer,
            grants={"publish"},
        ),
        principal_id=owner,
    )
    resource = await projects.put_resource(
        ProjectScopedResource(
            resource_id=f"res-{uuid4().hex}",
            workspace_id=workspace_id,
            project_id=second_id,
            resource_type="binding",
        ),
        principal_id=owner,
    )

    assert child.name == "Child"
    assert renamed.name == "Renamed"
    assert defaults.defaults == {"theme": "dark"}
    assert membership.principal_id == peer
    assert resource.project_id == second_id
    await projects.remove_membership(second_id, principal_id=peer, acting_principal_id=owner)
    await projects.delete(child.project_id, principal_id=owner)
    assert await projects.get(child.project_id) is None


async def test_postgres_membership_write_finishes_on_a_single_connection_pool() -> None:
    """The in-transaction re-check must not borrow a second pooled connection."""
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS is set but the PostgreSQL DSN is empty")
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    asyncpg = pytest.importorskip("asyncpg")
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.workspaces.pg_store import PgWorkspaceStore

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=1)
    try:
        projects = PgProjectScopeStore(pool)
        workspaces = PgWorkspaceStore(pool, project_store=projects)
        projects.bind_workspace_store(workspaces)
        owner = _user("pool-owner")
        peer = _user("pool-peer")
        workspace = await workspaces.create(creator_user_id=owner, name="Single connection")
        root = await projects.root_for_workspace(workspace.workspace_id)
        child = await projects.create(
            workspace_id=workspace.workspace_id,
            parent_project_id=root.project_id,
            name="Child",
            principal_id=owner,
        )
        written = await asyncio.wait_for(
            projects.set_membership(
                ProjectMembership(
                    workspace_id=workspace.workspace_id,
                    project_id=child.project_id,
                    principal_id=peer,
                    grants={"publish"},
                ),
                principal_id=owner,
            ),
            timeout=5,
        )
        assert written.principal_id == peer
    finally:
        await pool.close()
