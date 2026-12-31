"""Locked Project writes refuse a row that changed after the pre-write check (#3342).

The pre-write authorization is only the fast refusal. These cases change the
Project, the parent, or the acting principal after that check and before the
locked re-read, so the refusal has to come from the write itself.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest

from maistro.projects.scope import (
    ProjectIntegrityError,
    ProjectMembership,
    ProjectNotFound,
    ProjectScopeDenied,
    ProjectScopedResource,
)
from maistro.testing.postgres import postgres_dsn
from maistro.workspaces.model import WorkspaceRole


def _user(label: str) -> str:
    return f"user-{label}{uuid4().hex}"


@pytest.fixture(params=["sqlite", "postgres"])
async def durable_spine(request, tmp_path) -> AsyncIterator[tuple[Any, Any, Any]]:
    if request.param == "sqlite":
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
        from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

        conn = await aiosqlite.connect(tmp_path / "project-write-locked.db")
        try:
            projects = SqliteProjectScopeStore(conn)
            await projects.ensure_schema()
            workspaces = SqliteWorkspaceStore(conn, project_store=projects)
            await workspaces.ensure_schema()
            yield projects, workspaces, conn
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

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    try:
        projects = PgProjectScopeStore(pool)
        workspaces = PgWorkspaceStore(pool, project_store=projects)
        yield projects, workspaces, pool
    finally:
        await pool.close()


async def _owned_child(projects: Any, workspaces: Any) -> tuple[str, str, str, str]:
    owner = _user("owner")
    workspace = await workspaces.create(creator_user_id=owner, name="Locked refusal")
    root = await projects.root_for_workspace(workspace.workspace_id)
    child = await projects.create(
        workspace_id=workspace.workspace_id,
        parent_project_id=root.project_id,
        name="Child",
    )
    return workspace.workspace_id, owner, root.project_id, child.project_id


async def _rewrite_workspace(handle: Any, project_id: str, workspace_id: str) -> None:
    if hasattr(handle, "execute") and not hasattr(handle, "acquire"):
        cursor = await handle.execute(
            "SELECT payload FROM canonical_projects WHERE project_id = ?",
            (project_id,),
        )
        row = await cursor.fetchone()
        payload = json.loads(row[0])
        payload["workspace_id"] = workspace_id
        await handle.execute(
            "UPDATE canonical_projects SET payload = ? WHERE project_id = ?",
            (json.dumps(payload), project_id),
        )
        await handle.commit()
        return
    async with handle.acquire() as conn:
        payload = await conn.fetchval(
            "SELECT payload FROM canonical_projects WHERE project_id = $1",
            project_id,
        )
        if isinstance(payload, str):
            payload = json.loads(payload)
        payload = dict(payload)
        payload["workspace_id"] = workspace_id
        await conn.execute(
            "UPDATE canonical_projects SET payload = $2::jsonb WHERE project_id = $1",
            project_id,
            json.dumps(payload),
        )


async def _delete_project_row(handle: Any, project_id: str) -> None:
    if hasattr(handle, "execute") and not hasattr(handle, "acquire"):
        await handle.execute(
            "DELETE FROM canonical_project_memberships WHERE project_id = ?",
            (project_id,),
        )
        await handle.execute("DELETE FROM canonical_projects WHERE project_id = ?", (project_id,))
        await handle.commit()
        return
    async with handle.acquire() as conn:
        await conn.execute(
            "DELETE FROM canonical_project_memberships WHERE project_id = $1",
            project_id,
        )
        await conn.execute("DELETE FROM canonical_projects WHERE project_id = $1", project_id)


def _after_first(projects: Any, method: str, mutate: Any) -> None:
    original = getattr(projects, method)
    seen = {"done": False}

    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = await original(*args, **kwargs)
        if not seen["done"]:
            seen["done"] = True
            await mutate()
        return result

    setattr(projects, method, wrapper)


async def test_a_parent_moved_to_another_workspace_cannot_gain_a_child(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, handle = durable_spine
    workspace_id, owner, root_id, _child_id = await _owned_child(projects, workspaces)
    other = await workspaces.create(creator_user_id=owner, name="Other")

    async def move_parent() -> None:
        await _rewrite_workspace(handle, root_id, other.workspace_id)

    _after_first(projects, "_authorize_administer", move_parent)
    with pytest.raises(ProjectIntegrityError, match="same Workspace"):
        await projects.create(
            workspace_id=workspace_id,
            parent_project_id=root_id,
            name="Late child",
            principal_id=owner,
        )


async def test_a_membership_write_refuses_a_project_whose_workspace_changed(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, handle = durable_spine
    workspace_id, owner, _root_id, child_id = await _owned_child(projects, workspaces)
    other = await workspaces.create(creator_user_id=owner, name="Other")
    membership = ProjectMembership(
        workspace_id=workspace_id,
        project_id=child_id,
        principal_id=owner,
        grants={"publish"},
    )

    async def move_project() -> None:
        await _rewrite_workspace(handle, child_id, other.workspace_id)

    _after_first(projects, "_authorize_membership_write", move_project)
    with pytest.raises(ProjectIntegrityError, match="Workspace does not match"):
        await projects.set_membership(membership, principal_id=owner)


async def test_a_delegated_merge_refuses_a_project_whose_workspace_changed(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, handle = durable_spine
    workspace_id, owner, _root_id, child_id = await _owned_child(projects, workspaces)
    other = await workspaces.create(creator_user_id=owner, name="Other")
    membership = ProjectMembership(
        workspace_id=workspace_id,
        project_id=child_id,
        principal_id=owner,
        grants={"publish"},
    )

    async def move_project() -> None:
        await _rewrite_workspace(handle, child_id, other.workspace_id)

    _after_first(projects, "_authorize_membership_write", move_project)
    with pytest.raises(ProjectIntegrityError, match="Workspace does not match"):
        await projects.merge_membership(membership, principal_id=owner)


async def test_a_resource_write_refuses_a_project_whose_workspace_changed(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, handle = durable_spine
    workspace_id, owner, _root_id, child_id = await _owned_child(projects, workspaces)
    other = await workspaces.create(creator_user_id=owner, name="Other")

    async def move_project() -> None:
        await _rewrite_workspace(handle, child_id, other.workspace_id)

    _after_first(projects, "_authorize_administer", move_project)
    with pytest.raises(ProjectIntegrityError, match="Workspace does not match"):
        await projects.put_resource(
            ProjectScopedResource(
                resource_id=f"res-{uuid4().hex}",
                workspace_id=workspace_id,
                project_id=child_id,
                resource_type="binding",
            ),
            principal_id=owner,
        )


async def test_postgres_locked_writes_refuse_a_project_deleted_after_authorization(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, handle = durable_spine
    if projects.__class__.__name__ != "PgProjectScopeStore":
        pytest.skip("the locked missing-row refusals are the PostgreSQL write path")
    workspace_id, owner, root_id, child_id = await _owned_child(projects, workspaces)

    async def drop_child() -> None:
        await _delete_project_row(handle, child_id)

    _after_first(projects, "_authorize_administer", drop_child)
    with pytest.raises(ProjectNotFound):
        await projects.update_defaults(child_id, defaults={"theme": "dark"}, principal_id=owner)

    workspace_id, owner, root_id, child_id = await _owned_child(projects, workspaces)

    async def drop_child_again() -> None:
        await _delete_project_row(handle, child_id)

    _after_first(projects, "_authorize_administer", drop_child_again)
    with pytest.raises(ProjectNotFound):
        await projects.delete(child_id, principal_id=owner)

    workspace_id, owner, root_id, child_id = await _owned_child(projects, workspaces)

    async def drop_for_revoke() -> None:
        await _delete_project_row(handle, child_id)

    _after_first(projects, "_authorize_administer", drop_for_revoke)
    with pytest.raises(ProjectNotFound):
        await projects.remove_membership(child_id, principal_id=owner, acting_principal_id=owner)

    workspace_id, owner, root_id, child_id = await _owned_child(projects, workspaces)

    async def drop_for_resource() -> None:
        await _delete_project_row(handle, child_id)

    _after_first(projects, "_authorize_administer", drop_for_resource)
    with pytest.raises(ProjectNotFound):
        await projects.put_resource(
            ProjectScopedResource(
                resource_id=f"res-{uuid4().hex}",
                workspace_id=workspace_id,
                project_id=child_id,
                resource_type="binding",
            ),
            principal_id=owner,
        )

    workspace_id, owner, root_id, child_id = await _owned_child(projects, workspaces)

    async def drop_parent() -> None:
        await projects.delete(child_id)
        await _delete_project_row(handle, root_id)

    _after_first(projects, "_authorize_administer", drop_parent)
    with pytest.raises(ProjectNotFound):
        await projects.create(
            workspace_id=workspace_id,
            parent_project_id=root_id,
            name="Orphan",
            principal_id=owner,
        )


async def test_postgres_locked_membership_write_refuses_a_blank_or_undelegable_principal(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, handle = durable_spine
    if projects.__class__.__name__ != "PgProjectScopeStore":
        pytest.skip("the locked membership recheck is the PostgreSQL write path")
    workspace_id, owner, _root_id, child_id = await _owned_child(projects, workspaces)
    project = await projects.get(child_id)
    assert project is not None
    membership = ProjectMembership(
        workspace_id=workspace_id,
        project_id=child_id,
        principal_id=_user("peer"),
        grants={"publish"},
    )
    async with handle.acquire() as conn:
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects._require_project_view_on(conn, project, "")
        projects._workspace_store = None
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects._require_project_view_on(conn, project, owner)
        projects.bind_workspace_store(workspaces)
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects._authorize_membership_write_on(
                conn,
                project=project,
                membership=membership,
                principal_id="",
                replacement=True,
            )

    viewer = _user("viewer")
    await workspaces.set_membership(
        workspace_id,
        user_id=viewer,
        role=WorkspaceRole.MEMBER,
        principal_id=owner,
    )
    await projects.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=child_id,
            principal_id=viewer,
            grants={"publish"},
        )
    )
    with pytest.raises(ProjectScopeDenied, match="Project not found"):
        await projects.merge_membership(
            ProjectMembership(
                workspace_id=workspace_id,
                project_id=child_id,
                principal_id=_user("guest"),
                grants={"publish"},
            ),
            principal_id=viewer,
        )

    async with handle.acquire() as conn:
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects._authorize_membership_write_on(
                conn,
                project=project,
                membership=ProjectMembership(
                    workspace_id=workspace_id,
                    project_id=child_id,
                    principal_id=_user("guest"),
                    grants={"publish"},
                ),
                principal_id=viewer,
                replacement=False,
            )
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects._authorize_membership_write(
                membership,
                viewer,
                replacement=True,
                conn=conn,
            )

    await _delete_project_row(handle, child_id)
    async with handle.acquire() as conn:
        with pytest.raises(ProjectNotFound):
            await projects._authorize_membership_write(
                membership,
                None,
                replacement=True,
                conn=conn,
            )
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects._authorize_membership_write(
                membership,
                viewer,
                replacement=True,
                conn=conn,
            )


async def test_postgres_locked_root_recheck_refuses_a_project_that_became_root(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, handle = durable_spine
    if projects.__class__.__name__ != "PgProjectScopeStore":
        pytest.skip("the locked root recheck is the PostgreSQL write path")
    workspace_id, owner, root_id, child_id = await _owned_child(projects, workspaces)
    sibling = await projects.create(
        workspace_id=workspace_id,
        parent_project_id=root_id,
        name="Sibling",
    )

    async def mark_root() -> None:
        async with handle.acquire() as conn:
            payload = await conn.fetchval(
                "SELECT payload FROM canonical_projects WHERE project_id = $1",
                child_id,
            )
            if isinstance(payload, str):
                payload = json.loads(payload)
            payload = dict(payload)
            payload["is_root"] = True
            payload["parent_project_id"] = None
            await conn.execute(
                "UPDATE canonical_projects SET payload = $2::jsonb WHERE project_id = $1",
                child_id,
                json.dumps(payload),
            )

    _after_first(projects, "_authorize_administer", mark_root)
    with pytest.raises(ProjectIntegrityError, match="Root Project cannot be moved"):
        await projects.move_project(
            child_id, parent_project_id=sibling.project_id, principal_id=owner
        )

    workspace_id, owner, root_id, child_id = await _owned_child(projects, workspaces)

    async def mark_root_again() -> None:
        async with handle.acquire() as conn:
            payload = await conn.fetchval(
                "SELECT payload FROM canonical_projects WHERE project_id = $1",
                child_id,
            )
            if isinstance(payload, str):
                payload = json.loads(payload)
            payload = dict(payload)
            payload["is_root"] = True
            payload["parent_project_id"] = None
            await conn.execute(
                "UPDATE canonical_projects SET payload = $2::jsonb WHERE project_id = $1",
                child_id,
                json.dumps(payload),
            )

    _after_first(projects, "_authorize_administer", mark_root_again)
    with pytest.raises(ProjectIntegrityError, match="Root Project cannot be deleted"):
        await projects.delete(child_id, principal_id=owner)


async def test_a_resource_identity_cannot_cross_workspaces_under_the_lock(
    durable_spine: tuple[Any, Any, Any],
) -> None:
    projects, workspaces, _handle = durable_spine
    if projects.__class__.__name__ != "SqliteProjectScopeStore":
        pytest.skip("the locked resource identity recheck is the SQLite write path")
    owner = _user("owner")
    first = await workspaces.create(creator_user_id=owner, name="First")
    second = await workspaces.create(creator_user_id=owner, name="Second")
    first_root = await projects.root_for_workspace(first.workspace_id)
    second_root = await projects.root_for_workspace(second.workspace_id)
    resource_id = f"res-{uuid4().hex}"
    await projects.put_resource(
        ProjectScopedResource(
            resource_id=resource_id,
            workspace_id=first.workspace_id,
            project_id=first_root.project_id,
            resource_type="binding",
        ),
        principal_id=owner,
    )
    with pytest.raises(ProjectIntegrityError, match="cannot cross Workspaces"):
        await projects.put_resource(
            ProjectScopedResource(
                resource_id=resource_id,
                workspace_id=second.workspace_id,
                project_id=second_root.project_id,
                resource_type="binding",
            ),
            principal_id=owner,
        )
