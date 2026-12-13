"""The move-authority re-check on the writing connection (#38, #1150).

`move_project` decided the acting principal's ADMINISTER grant *before* the
Workspace lock that guards the cycle check and the reparent write — the same
shape the Workspace store boundary had before #1150's fix: an administer
grant revoked between that check and the write still completed the move,
because the check had answered about a roster that had already changed.

The fix follows the store-boundary pattern the Workspace stores set: the
pre-write `_authorize_administer` stays as the fast refusal, and the
decision is re-read inside the write's own critical section, on the
connection that holds the lock — PostgreSQL's `SELECT ... FOR UPDATE` over
the Workspace's Project rows, SQLite's `BEGIN IMMEDIATE` — so the read that
decides is serialized with the revocation it races.

These tests pin that without depending on timing: the owner's administer
grant is revoked *between* the pre-lock authorization and the write, by a
wrapper that delegates to the real resolver first and performs a real
membership removal through the Workspace store second. The move must refuse,
and leave the tree where it was. The control beside it shows the same move
succeeds when the authority is intact, so the refusal cannot be vacuous.

The in-memory reference is not in this suite: there is no await between its
decision and its write, so it cannot be the store that races — the same
exemption `test_store_boundary_authority_race.py` records.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest

from maistro.projects.scope import Project, ProjectScopeDenied
from maistro.testing.postgres import postgres_dsn
from maistro.workspaces.model import WorkspaceRole


def _user(label: str) -> str:
    """A user id nothing else in the database has used.

    PostgreSQL keeps its rows between tests and between runs, so a fixed id
    would inherit a membership an earlier run made.
    """
    return f"user-{label}{uuid4().hex}"


@pytest.fixture(params=["sqlite", "postgres"])
async def durable_spine(request, tmp_path) -> AsyncIterator[tuple[Any, Any]]:
    """The paired durable stores a principal-carrying move runs against.

    Yields ``(projects, workspaces)``: a Project scope store with its
    Workspace authority bound — the pairing `WorkspaceStore.__init__`
    performs, so authorization and the move run through the production
    composition rather than a store wired alone.
    """
    if request.param == "sqlite":
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
        from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

        conn = await aiosqlite.connect(tmp_path / "move-authority-race.db")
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
            msg = (
                "MAISTRO_REQUIRE_PG_LEGS is set but the PostgreSQL DSN is empty: "
                "the durable Project-scope leg cannot run and must not be "
                "silently skipped"
            )
            raise RuntimeError(msg)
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
    """One Workspace with two owners, a Root, and two movable children.

    Two owners so the revocation below is a legal membership removal through
    the real store API — no last-owner refusal, no direct SQL.
    """
    owner = _user("owner")
    peer = _user("peer")
    workspace = await workspaces.create(creator_user_id=owner, name="Move authority race")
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


async def test_a_revoked_admin_cannot_complete_a_move(durable_spine) -> None:
    """The window: revoked between the pre-lock check and the write."""
    projects, workspaces = durable_spine
    workspace_id, owner, peer, first_id, second_id = await _two_owner_workspace(
        projects, workspaces
    )

    original = projects._authorize_administer
    revoked: list[bool] = []

    async def authorize_then_revoke(project_id: str, principal_id: str | None) -> Project:
        # The state a committed concurrent revocation leaves behind: the
        # pre-lock authorization succeeded on the roster as it was, and the
        # removal lands after that answer and before the write takes its
        # lock. Delegating to the real resolver first is what makes this the
        # race rather than a mock of it.
        authorized = await original(project_id, principal_id)
        if not revoked and principal_id == owner and project_id == second_id:
            revoked.append(True)
            await workspaces.remove_membership(workspace_id, user_id=owner, principal_id=peer)
        return authorized

    projects._authorize_administer = authorize_then_revoke  # type: ignore[method-assign]
    with pytest.raises(ProjectScopeDenied):
        await projects.move_project(second_id, parent_project_id=first_id, principal_id=owner)

    assert revoked == [True], "the revocation never happened, so the test proves nothing"
    # The refused move left the tree where it was: Second still hangs off the
    # Root, not off First.
    moved = await projects.get(second_id)
    assert moved is not None
    assert moved.parent_project_id != first_id


async def test_an_admin_with_intact_authority_still_moves(durable_spine) -> None:
    """The control: the same move succeeds when nobody was revoked."""
    projects, _workspaces = durable_spine
    _workspace_id, _owner, _peer, first_id, second_id = await _two_owner_workspace(
        projects, _workspaces
    )

    moved = await projects.move_project(second_id, parent_project_id=first_id, principal_id=_owner)

    assert moved.parent_project_id == first_id
    reread = await projects.get(second_id)
    assert reread is not None
    assert reread.parent_project_id == first_id


async def test_a_principal_that_goes_blank_before_the_lock_is_refused(durable_spine) -> None:
    """The re-check, not just the fast refusal, rejects a blank principal.

    `_authorize_administer` already refuses a blank principal, so the only way
    the connection-bound re-check sees one is if it goes blank after the
    pre-lock answer and before the lock: the same window the revocation race
    uses. Pin that the re-check refuses it and the tree stays put.
    """
    projects, workspaces = durable_spine
    workspace_id, owner, _peer, first_id, second_id = await _two_owner_workspace(
        projects, workspaces
    )
    del workspace_id

    original = projects._authorize_administer
    seen: list[str | None] = []

    async def authorize_then_blank(project_id: str, principal_id: str | None) -> Project:
        authorized = await original(project_id, principal_id)
        if not seen and project_id == second_id:
            seen.append(principal_id)
            return authorized.model_copy(update={"name": authorized.name})
        return authorized

    # The re-check reads the principal the caller passed; to hand it a blank
    # one after a successful pre-check, wrap the re-check's own principal.
    original_on = projects._require_project_administer_on

    async def recheck_with_blank_principal(
        conn: Any, project: Project, principal_id: str | None
    ) -> None:
        await original_on(conn, project, "  ")

    projects._authorize_administer = authorize_then_blank  # type: ignore[method-assign]
    projects._require_project_administer_on = recheck_with_blank_principal  # type: ignore[method-assign]
    try:
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects.move_project(second_id, parent_project_id=first_id, principal_id=owner)
    finally:
        projects._authorize_administer = original  # type: ignore[method-assign]
        projects._require_project_administer_on = original_on  # type: ignore[method-assign]

    assert seen == [owner], "the pre-lock check never ran, so the re-check was not reached"
    moved = await projects.get(second_id)
    assert moved is not None
    assert moved.parent_project_id != first_id


async def test_a_store_unbound_before_the_lock_refuses_rather_than_writing(durable_spine) -> None:
    """The re-check refuses when the Workspace authority unbinds mid-move.

    Same window as above: the binding is present for the pre-lock check and
    absent by the time the lock is held. The re-check must refuse, not write.
    """
    projects, workspaces = durable_spine
    _workspace_id, owner, _peer, first_id, second_id = await _two_owner_workspace(
        projects, workspaces
    )

    original = projects._authorize_administer
    bound = projects._workspace_store
    unbound: list[bool] = []

    async def authorize_then_unbind(project_id: str, principal_id: str | None) -> Project:
        authorized = await original(project_id, principal_id)
        if not unbound and project_id == second_id:
            unbound.append(True)
            projects._workspace_store = None
        return authorized

    projects._authorize_administer = authorize_then_unbind  # type: ignore[method-assign]
    try:
        with pytest.raises(ProjectScopeDenied, match="Project not found"):
            await projects.move_project(second_id, parent_project_id=first_id, principal_id=owner)
    finally:
        projects._authorize_administer = original  # type: ignore[method-assign]
        projects._workspace_store = bound

    assert unbound == [True]
    moved = await projects.get(second_id)
    assert moved is not None
    assert moved.parent_project_id != first_id
