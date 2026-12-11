"""One suite over every Project scope store: memory, SQLite, PostgreSQL.

Was `test_sqlite_scope_store.py`, which held the whole contract and exercised
only SQLite. `PgProjectScopeStore` landed with #132 and nothing but
`create_root` ever ran against it -- so the tree rules, the downward resource
visibility, the cross-Workspace and cycle refusals and the non-empty delete
refusal were all *claimed* for PostgreSQL and checked for SQLite. Two stores
implementing one contract, with one of them tested, is how they come to
disagree.

The in-memory store joined the same suite for #38: it is the store the
container wires when no durable substrate is configured, so a membership
primitive only the durable backends exercise (merge_membership landing for
#1148) ships untested against the store those callers actually run -- which
is how a branch passed review with the in-memory leg at 16.7% line coverage
on exactly the lines the gate exists to measure.

The bodies below are the SQLite suite's, generalised. "Reopen" becomes "a fresh
store instance on the same durable substrate", which is what the SQLite version
was really asserting: a new `aiosqlite` connection to the same file, or a new
store on the same pool. Both answer the same question -- does this survive the
object that wrote it.

The PostgreSQL leg needs a real server and skips without one, and a skipped leg
is untested rather than passing: that is exactly the state this file was
written to end. `MAISTRO_REQUIRE_PG_LEGS` turns the skip into a failure in the
jobs that own a server.
"""

from __future__ import annotations

import asyncio
import os
import sys
from uuid import uuid4

import pytest

from maistro.projects.scope import (
    Project,
    ProjectIntegrityError,
    ProjectMembership,
    ProjectNotEmpty,
    ProjectNotFound,
    ProjectScopeDenied,
    ProjectScopedResource,
)
from maistro.testing.postgres import postgres_dsn
from maistro.workspaces import InMemoryWorkspaceStore


class _MemoryBackend:
    """The store the container wires when no durable substrate is configured.

    `store()` hands out the same object every call: for the in-memory store
    the object *is* the substrate, so "does it survive the object that wrote
    it" is answered by construction rather than by reopening. That makes the
    reopen-shaped assertions trivially true here instead of false -- the
    honest weaker leg, not a pretend durable one. The concurrency tests still
    mean something on it: two `store()` handles are two callers, and the
    single-event-loop store must keep the same invariants the serialized
    durable writers keep (#1147/#1148).
    """

    def __init__(self) -> None:
        from maistro.projects.scope_store import InMemoryProjectScopeStore

        self._store = InMemoryProjectScopeStore()

    async def store(self):
        return self._store

    async def close(self) -> None:
        return None


class _SqliteBackend:
    """A file on disk; each `store()` opens its own connection to it."""

    def __init__(self, tmp_path) -> None:
        self._path = tmp_path / "projects.db"
        self._connections: list = []

    async def store(self):
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore

        conn = await aiosqlite.connect(self._path)
        self._connections.append(conn)
        store = SqliteProjectScopeStore(conn)
        await store.ensure_schema()
        return store

    async def close(self) -> None:
        for conn in self._connections:
            await conn.close()


class _PostgresBackend:
    """A migrated database; each `store()` is a new object on the same pool.

    One pool rather than one per store on purpose: the pool is the process's,
    and a store that opened its own would be testing a wiring the container
    never uses.
    """

    def __init__(self, pool) -> None:
        self._pool = pool

    async def store(self):
        from maistro.projects.pg_scope_store import PgProjectScopeStore

        class _ProvisionedPgScopes(PgProjectScopeStore):
            """A PG store whose fresh ids are provisioned like production's.

            #37's fence makes `create_root` refuse a Workspace id nothing
            canonical owns — including every fresh id this suite mints.
            Production never calls `create_root` for an unprovisioned id: the
            container provisions its configured Workspace at startup and
            Hive's imports provision theirs, so the fence's refusal paths are
            exercised in the wiring those paths run
            (tests/persistence/test_workspace_scope_fence_pg.py proves the
            negative against this same class, unprovisioned). This suite's
            subject is the tree contract over legitimately owned Workspaces,
            so the harness provisions each fresh id — the same
            `canonical_workspaces` row the container would write — before
            delegating to the real `create_root`.
            """

            async def create_root(self, workspace_id: str) -> Project:
                async with self._pool.acquire() as conn:
                    await conn.execute(
                        """INSERT INTO canonical_workspaces
                               (workspace_id, name, created_at, updated_at, payload)
                           VALUES ($1, $1, now(), now(), '{}'::text::jsonb)
                           ON CONFLICT (workspace_id) DO NOTHING""",
                        workspace_id,
                    )
                return await super().create_root(workspace_id)

        return _ProvisionedPgScopes(self._pool)

    async def close(self) -> None:
        return None


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def backend(request, tmp_path):
    if request.param == "memory":
        yield _MemoryBackend()
        return

    if request.param == "sqlite":
        made = _SqliteBackend(tmp_path)
        yield made
        await made.close()
        return

    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            msg = (
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL scope-store leg cannot run and must not be silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    asyncpg = pytest.importorskip("asyncpg")
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    try:
        yield _PostgresBackend(pool)
    finally:
        await pool.close()


def _workspace(suffix: str = "") -> str:
    """A workspace nothing else in the database has used.

    PostgreSQL keeps its rows between tests and between runs -- that is the
    point of it -- so a fixed id would inherit a tree an earlier run built.
    """
    return f"ws-{suffix}{uuid4().hex}"


async def test_root_tree_and_creation_defaults_survive_a_fresh_store(backend) -> None:
    workspace_id = _workspace()
    first = await backend.store()

    root = await first.create_root(workspace_id)
    parent = await first.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name="Parent",
        defaults={"model": "root-choice", "temperature": 0.4},
    )
    child = await first.create(
        workspace_id=workspace_id,
        parent_project_id=parent.project_id,
        name="Child",
        defaults={"temperature": 0.2},
    )

    second = await backend.store()
    reloaded_root = await second.create_root(workspace_id)
    lineage = await second.lineage(child.project_id)
    defaults = await second.resolve_creation_defaults(
        child.project_id,
        workspace_defaults={"model": "workspace", "max_tokens": 1000},
        persona_defaults={"voice": "technical", "temperature": 0.7},
    )

    # `create_root` is idempotent: a second call returns the existing Root
    # rather than a second one, which is what makes it safe on every startup.
    assert reloaded_root.project_id == root.project_id
    assert [project.project_id for project in lineage] == [
        root.project_id,
        parent.project_id,
        child.project_id,
    ]
    assert defaults == {
        "model": "root-choice",
        "max_tokens": 1000,
        "voice": "technical",
        "temperature": 0.2,
    }


async def test_memberships_and_resources_survive_with_downward_visibility(backend) -> None:
    workspace_id = _workspace()
    first = await backend.store()

    root = await first.create_root(workspace_id)
    left = await first.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Left"
    )
    leaf = await first.create(
        workspace_id=workspace_id, parent_project_id=left.project_id, name="Leaf"
    )
    right = await first.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Right"
    )
    membership = await first.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=left.project_id,
            principal_id="principal-1",
            grants={"publish"},
            delegable_grants={"publish"},
        )
    )
    for resource_id, project_id, resource_type in (
        ("root-credential", root.project_id, "credential"),
        ("left-binding", left.project_id, "binding"),
        ("leaf-secret", leaf.project_id, "credential"),
    ):
        await first.put_resource(
            ProjectScopedResource(
                # Namespaced per run: resource ids are unique across the whole
                # store, so a fixed one collides with the previous run's row.
                resource_id=f"{workspace_id}-{resource_id}",
                workspace_id=workspace_id,
                project_id=project_id,
                resource_type=resource_type,
            )
        )

    second = await backend.store()
    reloaded = await second.memberships_for(left.project_id, principal_id="principal-1")

    def visible(project_id: str):
        return {
            item.resource_id.removeprefix(f"{workspace_id}-") for item in visible_rows[project_id]
        }

    visible_rows = {
        leaf.project_id: await second.visible_resources(leaf.project_id),
        left.project_id: await second.visible_resources(left.project_id),
        right.project_id: await second.visible_resources(right.project_id),
    }

    assert [item.membership_id for item in reloaded] == [membership.membership_id]
    assert reloaded[0].grants == {"publish"}
    # Downward only: a leaf sees its ancestors' resources, a sibling sees none
    # of them. A resource flowing sideways is a credential leaking between
    # projects that were separated on purpose.
    assert visible(leaf.project_id) == {"root-credential", "left-binding", "leaf-secret"}
    assert visible(left.project_id) == {"root-credential", "left-binding"}
    assert visible(right.project_id) == {"root-credential"}


async def test_the_tree_rejects_cross_workspace_moves_cycles_and_root_mutation(backend) -> None:
    store = await backend.store()
    workspace_a = _workspace("a-")
    workspace_b = _workspace("b-")
    root_a = await store.create_root(workspace_a)
    root_b = await store.create_root(workspace_b)
    parent = await store.create(
        workspace_id=workspace_a, parent_project_id=root_a.project_id, name="Parent"
    )
    child = await store.create(
        workspace_id=workspace_a, parent_project_id=parent.project_id, name="Child"
    )

    with pytest.raises(ProjectIntegrityError, match="Root Project cannot be moved"):
        await store.move_project(root_a.project_id, parent_project_id=parent.project_id)
    with pytest.raises(ProjectIntegrityError, match="across Workspaces"):
        await store.move_project(parent.project_id, parent_project_id=root_b.project_id)
    with pytest.raises(ProjectIntegrityError, match="cycle"):
        await store.move_project(parent.project_id, parent_project_id=child.project_id)
    with pytest.raises(ProjectIntegrityError, match="Root Project cannot be deleted"):
        await store.delete(root_a.project_id)


async def test_delete_requires_an_explicitly_empty_project(backend) -> None:
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    parent = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Parent"
    )
    child = await store.create(
        workspace_id=workspace_id, parent_project_id=parent.project_id, name="Child"
    )

    with pytest.raises(ProjectNotEmpty, match="child Projects"):
        await store.delete(parent.project_id)

    await store.delete(child.project_id)
    await store.delete(parent.project_id)
    assert await store.get(parent.project_id) is None


async def test_delete_refuses_a_project_holding_scoped_resources(backend) -> None:
    """A resource row refuses the delete, from inside the write section.

    The child-Projects refusal above is the only non-empty shape the suite
    used to pin. The scoped-resources refusal (#38's in-section re-indent of
    it) had no test anywhere -- the coverage gate flagged both of its lines
    as changed-but-never-run -- and a delete that could take a Project with
    live resources would orphan them exactly the way the Run check prevents
    for Runs. "Not empty" is asserted per row kind, not inferred from one.
    """
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    holder = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Holder"
    )
    await store.put_resource(
        ProjectScopedResource(
            # Namespaced per run: resource ids are unique across the whole
            # store, so a fixed one collides with a previous run's row.
            resource_id=f"{workspace_id}-holder-secret",
            workspace_id=workspace_id,
            project_id=holder.project_id,
            resource_type="credential",
        )
    )

    with pytest.raises(ProjectNotEmpty, match="scoped resources"):
        await store.delete(holder.project_id)

    # A refusal is not a purge: the Project and its resource both survive it,
    # so nothing is silently lost while the caller still holds them.
    assert await store.get(holder.project_id) is not None
    assert {item.resource_id for item in await store.visible_resources(holder.project_id)} == {
        f"{workspace_id}-holder-secret"
    }


async def test_delete_refuses_then_admits_a_project_once_its_memberships_gone(backend) -> None:
    """A membership row refuses the delete; revoking it empties the Project.

    The membership refusal had no test anywhere either (same coverage-gate
    finding as the resources refusal). The full arc matters here: the refusal
    must be about the rows, not about the Project, and removing the last
    membership must leave the same delete the child-Projects test proves --
    a stale membership row that could not be cleared would make every
    non-root Project undeletable.
    """
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    holder = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Holder"
    )
    await store.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=holder.project_id,
            principal_id="holder-member",
            grants={"publish"},
            delegable_grants={"publish"},
        )
    )

    with pytest.raises(ProjectNotEmpty, match="Membership records"):
        await store.delete(holder.project_id)
    assert await store.get(holder.project_id) is not None

    await store.remove_membership(holder.project_id, principal_id="holder-member")
    await store.delete(holder.project_id)
    assert await store.get(holder.project_id) is None
    # The deleted Project refuses scope reads rather than answering empty:
    # gone means gone, on the same path that authorized the pre-delete reads.
    with pytest.raises(ProjectNotFound):
        await store.memberships_for(holder.project_id, principal_id="holder-member")


async def test_a_move_reparents_and_relineages(backend) -> None:
    """`move_project`'s success path, which the refusal test never reaches."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    left = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Left"
    )
    right = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Right"
    )
    moved = await store.create(
        workspace_id=workspace_id, parent_project_id=left.project_id, name="Moved"
    )

    await store.move_project(moved.project_id, parent_project_id=right.project_id)

    lineage = await store.lineage(moved.project_id)
    assert [p.project_id for p in lineage] == [root.project_id, right.project_id, moved.project_id]
    assert [p.project_id for p in await store.list_children(left.project_id)] == []
    assert [p.project_id for p in await store.list_children(right.project_id)] == [moved.project_id]


async def test_a_rename_changes_the_name_and_nothing_else(backend) -> None:
    """`rename_project` is identity-preserving, and the rename is durable.

    #2553's Project tabs rename a Project in place: a tab, a deep link, or a
    restored path must keep resolving to the same scope row, so every other
    field -- id, parent, workspace, defaults -- must survive byte-identical
    through a fresh store on the same substrate, not just on the object that
    wrote the rename.
    """
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    project = await store.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name="Before",
        defaults={"model": "fast"},
    )

    renamed = await store.rename_project(project.project_id, name="After")
    assert renamed.project_id == project.project_id
    assert renamed.name == "After"
    assert renamed.parent_project_id == project.parent_project_id
    assert renamed.workspace_id == workspace_id
    assert renamed.defaults == {"model": "fast"}
    assert renamed.updated_at >= project.updated_at

    # The rename survives the object that wrote it: a fresh store on the
    # same durable substrate reads "After", not the creation-time name.
    fresh = await backend.store()
    reread = await fresh.get(project.project_id)
    assert reread is not None
    assert reread.name == "After"
    # Children of a renamed Project still resolve their lineage through it.
    child = await store.create(
        workspace_id=workspace_id, parent_project_id=project.project_id, name="Child"
    )
    lineage = await fresh.lineage(child.project_id)
    assert [p.name for p in lineage] == ["Root", "After", "Child"]


async def test_a_rename_refuses_root_and_enforces_authority(backend) -> None:
    """Root immutability and the ADMINISTER boundary hold for renames.

    The Root Project's name is the Workspace's own scope label, so renaming
    it is refused the way moving and deleting it are. And because a rename
    is a structure write, an acting principal without Workspace ADMINISTER
    meets the same scoped denial every other write raises -- never a
    disclosure that the Project exists.
    """
    store = await backend.store()
    workspaces = InMemoryWorkspaceStore(project_store=store)
    store.bind_workspace_store(workspaces)
    workspace = await workspaces.create(creator_user_id="owner", name="Rename ws")
    workspace_id = workspace.workspace_id
    root = await store.root_for_workspace(workspace_id)
    project = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Named"
    )

    with pytest.raises(ProjectIntegrityError):
        await store.rename_project(root.project_id, name="Not root")

    # Unknown Project with a principal: the scoped denial, not a KeyError.
    with pytest.raises(ProjectScopeDenied):
        await store.rename_project("no-such-project", name="X", principal_id="owner")

    # A principal with no Workspace membership is denied the same way the
    # other structure writes deny them.
    with pytest.raises(ProjectScopeDenied):
        await store.rename_project(project.project_id, name="X", principal_id="outsider")
    # The owner succeeds; the name really changed.
    renamed = await store.rename_project(
        project.project_id, name="Named by owner", principal_id="owner"
    )
    assert renamed.name == "Named by owner"


async def test_pg_rename_refuses_when_the_row_vanishes_before_the_lock() -> None:
    """The committed-concurrent-delete race `rename_project`'s lock closes.

    Authorization reads a snapshot; the locked re-read must trust the row,
    not the snapshot. If a concurrent delete commits between the two reads,
    the rename must refuse with `ProjectNotFound` instead of writing a
    payload rebuilt from the stale snapshot — which would resurrect a
    Project row the tree already removed (#2553).

    PostgreSQL-only by construction: the durable backends that re-read under
    a lock are the only ones with this second read, and the race is forced
    deterministically (a wrapper that deletes the row after authorization
    succeeds) rather than hoped for from real timing.
    """
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            msg = (
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL scope-store leg cannot run and must not be silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    asyncpg = pytest.importorskip("asyncpg")
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    try:
        store = await _PostgresBackend(pool).store()
        workspace_id = _workspace()
        root = await store.create_root(workspace_id)
        project = await store.create(
            workspace_id=workspace_id,
            parent_project_id=root.project_id,
            name="Doomed",
        )

        original = store._authorize_administer

        async def authorize_then_concurrent_delete(
            project_id: str, principal_id: str | None
        ) -> Project:
            # The state a committed concurrent `delete_project` leaves
            # behind: authorization succeeded on the pre-transaction read,
            # then the row was removed before the rename took its lock.
            authorized = await original(project_id, principal_id)
            async with pool.acquire() as conn:
                await conn.execute(
                    "DELETE FROM canonical_projects WHERE project_id = $1", project_id
                )
            return authorized

        store._authorize_administer = authorize_then_concurrent_delete  # type: ignore[method-assign]

        with pytest.raises(ProjectNotFound):
            await store.rename_project(project.project_id, name="Too late")

        # And the refused rename left nothing behind: the deleted row stays
        # deleted — no payload resurrected from the stale snapshot.
        assert await store.get(project.project_id) is None
    finally:
        await pool.close()


async def test_updated_defaults_reach_a_descendants_resolution(backend) -> None:
    """`update_defaults`, and that resolution reads the stored value rather
    than one cached on the object that wrote it."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    parent = await store.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name="Parent",
        defaults={"model": "before"},
    )
    child = await store.create(
        workspace_id=workspace_id, parent_project_id=parent.project_id, name="Child"
    )

    await store.update_defaults(parent.project_id, defaults={"model": "after"})

    fresh = await backend.store()
    resolved = await fresh.resolve_creation_defaults(
        child.project_id, workspace_defaults={}, persona_defaults={}
    )
    assert resolved["model"] == "after"


async def test_a_project_owning_runs_cannot_be_deleted(backend) -> None:
    """The rule each backend expresses in its own way.

    SQLite asks the Run store through a registered predicate, because the Run
    tables belong to `runs.sqlite_store` and this store will not join across
    them. PostgreSQL states the same rule as a foreign key. Either way deleting
    the Project would leave Run history citing a Project that is gone -- so the
    store that has a predicate to register must actually consult it, which is
    what goes untested when only the foreign-key backend is exercised.
    """
    store = await backend.store()
    register = getattr(store, "set_run_owner", None)
    if register is None:
        pytest.skip("this backend enforces the rule with a foreign key, not a predicate")

    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    project = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Owns runs"
    )

    async def owns_runs(project_id: str) -> bool:
        return project_id == project.project_id

    register(owns_runs)

    with pytest.raises(ProjectNotEmpty, match="canonical Runs"):
        await store.delete(project.project_id)

    assert await store.get(project.project_id) is not None


# ── the refusals that keep one Workspace out of another ────────────


async def test_a_parent_in_another_workspace_is_refused(backend) -> None:
    store = await backend.store()
    workspace_a, workspace_b = _workspace("a-"), _workspace("b-")
    root_a = await store.create_root(workspace_a)
    await store.create_root(workspace_b)

    with pytest.raises(ProjectIntegrityError, match="same Workspace"):
        await store.create(
            workspace_id=workspace_b, parent_project_id=root_a.project_id, name="Trespass"
        )


async def test_a_membership_must_match_its_projects_workspace(backend) -> None:
    """The membership carries a `workspace_id` of its own, so the two can
    disagree — and a membership filed under the wrong Workspace is a grant
    someone in that Workspace did not make."""
    store = await backend.store()
    workspace_id = _workspace()
    other = _workspace("other-")
    root = await store.create_root(workspace_id)

    with pytest.raises(ProjectIntegrityError, match="Workspace does not match"):
        await store.set_membership(
            ProjectMembership(
                workspace_id=other,
                project_id=root.project_id,
                principal_id="principal-1",
                grants={"publish"},
            )
        )


async def test_a_delegated_merge_must_match_its_projects_workspace(backend) -> None:
    """`merge_membership` carries the same Workspace invariant
    `set_membership` does, decided inside the same critical section as the
    merge itself. A delegated re-grant filed under the wrong Workspace would
    otherwise union its grants onto a row a different Workspace's owner never
    made -- the cross-Workspace leak #38's scope tree exists to prevent,
    arriving through the one write path that bypasses the owner-only checks.
    """
    store = await backend.store()
    workspace_id = _workspace()
    other = _workspace("other-")
    root = await store.create_root(workspace_id)

    with pytest.raises(ProjectIntegrityError, match="Workspace does not match"):
        await store.merge_membership(
            ProjectMembership(
                workspace_id=other,
                project_id=root.project_id,
                principal_id="principal-1",
                grants={"read"},
            )
        )

    # Fail closed: the refused merge wrote nothing.
    assert await store.memberships_for(root.project_id, principal_id="principal-1") == []


async def test_a_resource_must_match_its_projects_workspace(backend) -> None:
    store = await backend.store()
    workspace_id = _workspace()
    other = _workspace("other-")
    root = await store.create_root(workspace_id)

    with pytest.raises(ProjectIntegrityError, match="Workspace does not match"):
        await store.put_resource(
            ProjectScopedResource(
                resource_id=f"{workspace_id}-stray",
                workspace_id=other,
                project_id=root.project_id,
                resource_type="credential",
            )
        )


async def test_a_project_cannot_be_its_own_parent(backend) -> None:
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    project = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Solo"
    )

    with pytest.raises(ProjectIntegrityError, match="its own parent"):
        await store.move_project(project.project_id, parent_project_id=project.project_id)


async def test_an_empty_workspace_id_is_refused(backend) -> None:
    """A Root Project for the empty Workspace would be a Root every unscoped
    caller shares."""
    store = await backend.store()

    with pytest.raises(ValueError, match="non-empty"):
        await store.create_root("")


async def test_a_tree_deeper_than_the_purge_bound_fails_rather_than_spinning(
    backend, monkeypatch
) -> None:
    """The bound on `purge_workspace` is behaviour, not decoration.

    The delete runs leaf-first and repeats until a pass removes nothing, so its
    termination rests on there being no cycle -- an invariant `move_project`
    enforces somewhere else entirely. If that ever breaks, a delete request has
    to FAIL; an unbounded loop would hang it instead, and a hung request is the
    harder failure to diagnose.

    The bound is patched down rather than met: building a sixty-five-deep tree
    would prove something about the number sixty-five, not about the branch.
    """
    store = await backend.store()
    module = sys.modules[type(store).__module__]
    if not hasattr(module, "_MAX_PURGE_PASSES"):
        pytest.skip(
            "this backend drains a Workspace in one pass by construction, so "
            "the iterative bound the failure mode lives in does not exist here"
        )
    monkeypatch.setattr(module, "_MAX_PURGE_PASSES", 2)

    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    parent_id = root.project_id
    for depth in range(3):
        child = await store.create(
            workspace_id=workspace_id,
            parent_project_id=parent_id,
            name=f"Depth {depth}",
        )
        parent_id = child.project_id

    with pytest.raises(ProjectIntegrityError, match="did not drain"):
        await store.purge_workspace(workspace_id)


async def test_a_tree_within_the_bound_is_purged_whole(backend) -> None:
    """The other side of it: the loop's normal exit, and what it leaves behind."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    parent_id = root.project_id
    for depth in range(3):
        child = await store.create(
            workspace_id=workspace_id,
            parent_project_id=parent_id,
            name=f"Depth {depth}",
        )
        parent_id = child.project_id

    await store.purge_workspace(workspace_id)

    # `get` answers absence with None rather than an exception, so this is the
    # question asked directly: the deepest descendant and the Root both gone.
    assert await store.get(parent_id) is None
    assert await store.get(root.project_id) is None


async def test_a_workspace_with_no_root_reports_not_found(backend) -> None:
    store = await backend.store()

    with pytest.raises(ProjectNotFound):
        await store.root_for_workspace(_workspace("never-created-"))


async def test_an_unknown_project_with_a_principal_is_a_scoped_denial(backend) -> None:
    """A principal must not learn whether a Project id exists (#1150).

    Resolving before the authority check would let `lineage` and its siblings
    answer "no such Project" for one id and "not yours" for another, making the
    store an existence oracle. With an acting principal both collapse to the
    same scoped denial; without one, `ProjectNotFound` remains the contract.
    """
    store = await backend.store()
    missing = f"proj-{uuid4().hex}"

    with pytest.raises(ProjectScopeDenied, match="Project not found"):
        await store.lineage(missing, principal_id="principal-1")
    with pytest.raises(ProjectScopeDenied, match="Project not found"):
        await store.create(
            workspace_id=_workspace("never-"),
            parent_project_id=missing,
            name="Child",
            principal_id="principal-1",
        )
    with pytest.raises(ProjectNotFound):
        await store.lineage(missing)


# ── validate_required_resources ────────────────────────────────────


async def test_required_resources_a_project_can_see_are_accepted(backend) -> None:
    """The check a cross-Project move consults before it is allowed."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    child = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Child"
    )
    resource_id = f"{workspace_id}-inherited"
    await store.put_resource(
        ProjectScopedResource(
            resource_id=resource_id,
            workspace_id=workspace_id,
            project_id=root.project_id,
            resource_type="credential",
        )
    )

    # Inherited from the ancestor, so visible: no raise.
    await store.validate_required_resources(child.project_id, {resource_id})


async def test_required_resources_a_project_cannot_see_are_denied(backend) -> None:
    """And the refusal names them, because "denied" without which resource
    leaves the caller nothing to act on."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    left = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Left"
    )
    right = await store.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Right"
    )
    hidden = f"{workspace_id}-left-only"
    await store.put_resource(
        ProjectScopedResource(
            resource_id=hidden,
            workspace_id=workspace_id,
            project_id=left.project_id,
            resource_type="credential",
        )
    )

    with pytest.raises(ProjectScopeDenied, match=hidden):
        await store.validate_required_resources(right.project_id, {hidden})


# ── membership uniqueness and revocation (#1148) ────────────────────


async def test_repeated_grants_update_the_one_canonical_membership(backend) -> None:
    """A second `set_membership` for the same principal replaces the first
    rather than adding an independent grant nothing can retract."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)

    first = await store.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="principal-1",
            grants={"publish"},
        )
    )
    second = await store.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="principal-1",
            role="editor",
            grants={"publish", "review"},
            denies={"delete"},
        )
    )

    memberships = await store.memberships_for(root.project_id, principal_id="principal-1")
    assert len(memberships) == 1
    assert memberships[0].membership_id == first.membership_id
    assert memberships[0].created_at == first.created_at
    assert memberships[0].role == "editor"
    assert memberships[0].grants == {"publish", "review"}
    assert memberships[0].denies == {"delete"}
    assert second.membership_id == first.membership_id


async def test_revoked_membership_is_gone_and_can_be_re_granted(backend) -> None:
    """An explicit revoke removes the membership fact, not only its grants,
    and revoking twice is a no-op rather than an error."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    await store.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="principal-1",
            grants={"publish"},
        )
    )

    await store.remove_membership(root.project_id, principal_id="principal-1")
    assert await store.memberships_for(root.project_id, principal_id="principal-1") == []
    await store.remove_membership(root.project_id, principal_id="principal-1")

    regranted = await store.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="principal-1",
            grants={"review"},
        )
    )

    fresh = await backend.store()
    reloaded = await fresh.memberships_for(root.project_id, principal_id="principal-1")
    assert [m.grants for m in reloaded] == [{"review"}]
    assert reloaded[0].membership_id == regranted.membership_id


async def test_concurrent_membership_writes_leave_exactly_one_row(backend) -> None:
    """Two callers granting the same principal at once resolve to one
    canonical row, never two independent grants."""
    store_a = await backend.store()
    store_b = await backend.store()
    workspace_id = _workspace()
    root = await store_a.create_root(workspace_id)

    async def grant(store, action: str) -> None:
        await store.set_membership(
            ProjectMembership(
                workspace_id=workspace_id,
                project_id=root.project_id,
                principal_id="principal-1",
                grants={action},
            )
        )

    await asyncio.gather(grant(store_a, "publish"), grant(store_b, "review"))

    fresh = await backend.store()
    memberships = await fresh.memberships_for(root.project_id, principal_id="principal-1")
    assert len(memberships) == 1
    assert memberships[0].grants in ({"publish"}, {"review"})


async def test_a_revocation_racing_a_delegated_merge_cannot_resurrect_revoked_grants(
    backend,
) -> None:
    """`merge_membership` must decide what to preserve inside the same critical
    section that writes the row (#1148). An owner revocation racing a
    delegated re-grant therefore has exactly two valid outcomes: the
    revocation commits first and the merge starts a fresh row carrying only
    the delegated grant, or the merge commits first and the revocation then
    removes the whole row. The invalid outcome -- the row coming back with
    the revoked grant unioned in -- is what reading the row with
    `memberships_for` and then upserting through `set_membership` produced
    when the revocation landed between the two calls."""
    store_a = await backend.store()
    store_b = await backend.store()
    workspace_id = _workspace()
    root = await store_a.create_root(workspace_id)

    for _ in range(5):
        await store_a.set_membership(
            ProjectMembership(
                workspace_id=workspace_id,
                project_id=root.project_id,
                principal_id="cara",
                grants={"publish"},
            )
        )
        await asyncio.gather(
            store_b.remove_membership(root.project_id, principal_id="cara"),
            store_a.merge_membership(
                ProjectMembership(
                    workspace_id=workspace_id,
                    project_id=root.project_id,
                    principal_id="cara",
                    grants={"read"},
                )
            ),
        )

        fresh = await backend.store()
        memberships = await fresh.memberships_for(root.project_id, principal_id="cara")
        assert len(memberships) <= 1
        if memberships:
            assert memberships[0].grants == {"read"}


async def test_a_delegated_merge_preserves_the_row_it_finds(backend) -> None:
    """A delegated merge into an existing row unions the caller's grants and
    delegable authority onto it and carries the row's identity, `created_at`,
    `denies` and `role` forward -- the same preservation `set_membership`'s
    callers relied on, now decided atomically inside the store."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    owner_issued = await store.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="cara",
            role="editor",
            grants={"publish"},
            denies={"delete"},
            delegable_grants={"publish"},
        )
    )

    merged = await store.merge_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="cara",
            grants={"read"},
            delegable_grants={"read"},
        )
    )

    assert merged.membership_id == owner_issued.membership_id
    assert merged.created_at == owner_issued.created_at
    assert merged.role == "editor"
    assert merged.grants == {"publish", "read"}
    assert merged.denies == {"delete"}
    assert merged.delegable_grants == {"publish", "read"}
    fresh = await backend.store()
    reloaded = await fresh.memberships_for(root.project_id, principal_id="cara")
    assert len(reloaded) == 1
    assert reloaded[0].grants == {"publish", "read"}

    # With no row left -- as after an owner revocation -- the merge starts a
    # fresh row carrying only the delegated authority.
    await store.remove_membership(root.project_id, principal_id="cara")
    re_granted = await store.merge_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="cara",
            grants={"read"},
            delegable_grants={"read"},
        )
    )
    assert re_granted.grants == {"read"}
    assert re_granted.membership_id != owner_issued.membership_id


async def test_a_membership_survives_a_fresh_store_and_a_removal(backend) -> None:
    """`remove_membership` is on the shared protocol, so every backend answers
    the same question a caller who only has the abstract store can ask."""
    store = await backend.store()
    workspace_id = _workspace()
    root = await store.create_root(workspace_id)
    await store.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id="principal-1",
            grants={"publish"},
        )
    )

    fresh = await backend.store()
    assert len(await fresh.memberships_for(root.project_id)) == 1

    await fresh.remove_membership(root.project_id, principal_id="principal-1")

    reloaded = await backend.store()
    assert await reloaded.memberships_for(root.project_id) == []


# ── move_project serialization under concurrency (#1147) ────────────


async def test_concurrent_opposite_moves_cannot_both_commit_a_cycle(backend) -> None:
    """A under B and B under A racing: at most one may win, and the tree
    stays lineage-valid either way -- never both committing a cycle.

    Each `backend.store()` call is a fresh connection (SQLite) or a fresh
    object on the shared pool (PostgreSQL), which is what makes this actually
    exercise the database's own write serialization rather than a
    single-process, single-connection lock that a second worker process would
    never see.
    """
    store_a = await backend.store()
    store_b = await backend.store()
    workspace_id = _workspace()
    root = await store_a.create_root(workspace_id)
    left = await store_a.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Left"
    )
    right = await store_a.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Right"
    )

    results = await asyncio.gather(
        store_a.move_project(left.project_id, parent_project_id=right.project_id),
        store_b.move_project(right.project_id, parent_project_id=left.project_id),
        return_exceptions=True,
    )

    refused = [isinstance(result, ProjectIntegrityError) for result in results]
    # Exactly one of the two opposite moves may commit; the other is refused
    # as a cycle rather than both succeeding and leaving lineage() unresolvable
    # for good.
    assert refused.count(True) == 1, results
    assert refused.count(False) == 1, results

    fresh = await backend.store()
    for project_id in (left.project_id, right.project_id):
        lineage = await fresh.lineage(project_id)
        assert len({project.project_id for project in lineage}) == len(lineage)


async def test_an_unlocked_writer_cannot_collide_with_a_locked_one(tmp_path) -> None:
    """`move_project`/`set_membership`/`remove_membership` open the SQLite
    write-critical section with `BEGIN IMMEDIATE`. SQLite starts a
    transaction implicitly on a connection's first DML statement even
    without an explicit `BEGIN`, so if a writer that never opted into the
    same lock (`create`, `update_defaults`, `delete`, `put_resource`) left
    one open across an `await`, a locked writer's own `BEGIN IMMEDIATE`
    would raise "cannot start a transaction within a transaction" outright
    rather than merely race (#1221 review).

    Forces the exact interleaving deterministically rather than hoping the
    event loop happens to produce it: `create()`'s own `commit()` is paused
    mid-flight, after its INSERT has opened an implicit transaction, and
    `move_project` is started while that transaction is still open.
    """
    import aiosqlite

    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore

    conn = await aiosqlite.connect(tmp_path / "unlocked-vs-locked.db")
    try:
        store = SqliteProjectScopeStore(conn)
        await store.ensure_schema()
        workspace_id = _workspace()
        root = await store.create_root(workspace_id)
        left = await store.create(
            workspace_id=workspace_id, parent_project_id=root.project_id, name="Left"
        )
        right = await store.create(
            workspace_id=workspace_id, parent_project_id=root.project_id, name="Right"
        )

        paused_before_commit = asyncio.Event()
        release_commit = asyncio.Event()
        real_commit = conn.commit

        async def commit_after_release() -> None:
            paused_before_commit.set()
            await release_commit.wait()
            await real_commit()

        conn.commit = commit_after_release  # type: ignore[method-assign]
        create_task = asyncio.ensure_future(
            store.create(workspace_id=workspace_id, parent_project_id=root.project_id, name="New")
        )
        try:
            await paused_before_commit.wait()
            # `create()`'s INSERT has executed and its implicit transaction is
            # still open here -- exactly the window the bug needed.
            move_task = asyncio.ensure_future(
                store.move_project(left.project_id, parent_project_id=right.project_id)
            )
            await asyncio.sleep(0)
            release_commit.set()
            new_project, moved = await asyncio.gather(create_task, move_task)
        finally:
            conn.commit = real_commit  # type: ignore[method-assign]

        assert new_project.project_id != moved.project_id
        lineage = await store.lineage(left.project_id)
        assert [project.project_id for project in lineage] == [
            root.project_id,
            right.project_id,
            left.project_id,
        ]
    finally:
        await conn.close()


async def test_a_pre_1148_sqlite_database_upgrades_its_membership_table_in_place(
    tmp_path,
) -> None:
    """A homelab SQLite file created before #1148 had `membership_id` as the
    primary key, so a re-grant minted a second, independent row for the same
    (project, principal). `ensure_schema()`'s `CREATE TABLE IF NOT EXISTS`
    leaves an existing table alone, so opening such a file with the new code
    must detect and migrate it in place rather than leave the old key behind
    -- where the new `ON CONFLICT(project_id, principal_id)` upsert would
    fail outright on its first write.
    """
    import json
    import uuid
    from datetime import UTC, datetime

    import aiosqlite

    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore

    db_path = tmp_path / "legacy.db"
    conn = await aiosqlite.connect(db_path)
    try:
        await conn.executescript(
            """
            CREATE TABLE canonical_projects (
                project_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                parent_project_id TEXT,
                is_root INTEGER NOT NULL CHECK (is_root IN (0, 1)),
                payload TEXT NOT NULL
            );
            CREATE TABLE canonical_project_memberships (
                membership_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                principal_id TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            """
        )
        workspace_id = _workspace()
        project_id = f"proj-{uuid.uuid4().hex[:8]}"
        await conn.execute(
            "INSERT INTO canonical_projects "
            "(project_id, workspace_id, parent_project_id, is_root, payload) "
            "VALUES (?, ?, NULL, 1, ?)",
            (
                project_id,
                workspace_id,
                json.dumps(
                    {
                        "project_id": project_id,
                        "workspace_id": workspace_id,
                        "parent_project_id": None,
                        "is_root": True,
                        "name": "Root",
                        "defaults": {},
                        "created_at": datetime.now(UTC).isoformat(),
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                ),
            ),
        )
        # Two legacy rows for the same (project, principal) -- exactly the
        # duplication #1148 fixes. The older one must not survive migration.
        older_id, newer_id = f"mem-{uuid.uuid4().hex[:8]}", f"mem-{uuid.uuid4().hex[:8]}"
        for membership_id, created_at, grants in (
            (older_id, "2020-01-01T00:00:00+00:00", ["stale"]),
            (newer_id, "2024-06-01T00:00:00+00:00", ["current"]),
        ):
            await conn.execute(
                "INSERT INTO canonical_project_memberships "
                "(membership_id, workspace_id, project_id, principal_id, payload) "
                "VALUES (?, ?, ?, 'alice', ?)",
                (
                    membership_id,
                    workspace_id,
                    project_id,
                    json.dumps(
                        {
                            "membership_id": membership_id,
                            "workspace_id": workspace_id,
                            "project_id": project_id,
                            "principal_id": "alice",
                            "role": None,
                            "grants": grants,
                            "denies": [],
                            "delegable_grants": [],
                            "created_at": created_at,
                            "updated_at": created_at,
                        }
                    ),
                ),
            )
        await conn.commit()

        store = SqliteProjectScopeStore(conn)
        await store.ensure_schema()

        memberships = await store.memberships_for(project_id)
        assert [membership.membership_id for membership in memberships] == [newer_id]
        assert memberships[0].grants == {"current"}

        # The new upsert path must now work against the migrated table.
        updated = await store.set_membership(
            ProjectMembership(
                workspace_id=workspace_id,
                project_id=project_id,
                principal_id="alice",
                grants={"publish"},
            )
        )
        assert updated.membership_id == newer_id
        again = await store.memberships_for(project_id)
        assert len(again) == 1
        assert again[0].grants == {"publish"}
    finally:
        await conn.close()
