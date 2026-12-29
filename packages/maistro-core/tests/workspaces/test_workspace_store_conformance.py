"""One suite over all three Workspace stores (#516).

`InMemoryWorkspaceStore` was the only implementation, so every rule it holds --
the owner-of-last-resort refusal, the membership orderings, the compensating
delete when the Root Project fails -- was a rule of the reference and of
nothing else. A durable twin that agrees with it only in its docstring is the
state `PgStrikeTracker` was in when #134 found it unusable, so the bodies below
run against all three: the reference, SQLite, and PostgreSQL.

The in-memory leg is in the same suite rather than in a file of its own on
purpose. It is the definition of the contract; running it here is what makes
"the durable stores behave like the reference" a comparison rather than an
assertion.

The PostgreSQL leg needs a real migrated server and skips without one, and a
skipped leg is untested rather than passing. `MAISTRO_REQUIRE_PG_LEGS` turns
that skip into a failure in the jobs that own a server.

Regression, #1121: the durable stores wrote the Workspace and its Root Project
in two transactions -- commit, then `create_root` on a second connection with
an in-process compensator; and `delete` the same way round. A process crash
between the halves left a Workspace with no Root Project (which
`root_for_workspace` assumes exists) or a Project tree with no Workspace. The
last two classes below inject a failure at each seam between the halves and
read a *fresh* store back: after a failure mid-create it sees neither the
Workspace nor a root; after a failure mid-delete it sees both. The seams are
where the durable stores now join one transaction, so an injected exception
there is the closest a test can come to pulling the plug.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC
from typing import Any
from uuid import uuid4

import pytest

from maistro.projects.scope import ProjectNotFound
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.testing.postgres import postgres_dsn
from maistro.workspaces.model import (
    WorkspaceAccessDenied,
    WorkspaceNotFound,
    WorkspaceRole,
)


class _MemoryBackend:
    """The reference. Every `store()` is the same object, because an in-memory
    store *is* its own substrate -- a second instance would share nothing, which
    would make the reopen assertions vacuously false rather than meaningfully
    true."""

    supports_concurrent_writers = False
    #: The reference has no transaction to join, so its seams are the plain
    #: protocol methods the durable stores wrap (#1121).
    root_insert_seam = "create_root"
    purge_seam = "purge_workspace"

    def __init__(self) -> None:
        from maistro.workspaces.store import InMemoryWorkspaceStore

        self._store = InMemoryWorkspaceStore(project_store=InMemoryProjectScopeStore())

    async def store(self):
        return self._store

    async def close(self) -> None:
        return None


class _SqliteBackend:
    """A file on disk; each `store()` opens its own connection to it."""

    supports_concurrent_writers = False
    root_insert_seam = "create_root_in"
    purge_seam = "purge_workspace_in"

    def __init__(self, tmp_path) -> None:
        self._path = tmp_path / "workspaces.db"
        self._connections: list = []

    async def store(self):
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
        from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

        conn = await aiosqlite.connect(self._path)
        self._connections.append(conn)
        scope_store = SqliteProjectScopeStore(conn)
        await scope_store.ensure_schema()
        store = SqliteWorkspaceStore(conn, project_store=scope_store)
        await store.ensure_schema()
        return store

    async def close(self) -> None:
        for conn in self._connections:
            await conn.close()


class _PostgresBackend:
    """A migrated database; each `store()` is a new object on the same pool."""

    supports_concurrent_writers = True
    root_insert_seam = "create_root_in"
    purge_seam = "purge_workspace_in"

    def __init__(self, pool) -> None:
        self._pool = pool

    async def store(self):
        from maistro.projects.pg_scope_store import PgProjectScopeStore
        from maistro.workspaces.pg_store import PgWorkspaceStore

        return PgWorkspaceStore(self._pool, project_store=PgProjectScopeStore(self._pool))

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
                "the PostgreSQL Workspace-store leg cannot run and must not be "
                "silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    asyncpg = pytest.importorskip("asyncpg")
    # `min_size=2`, not 1. asyncpg's pool hands out the connections it has and
    # queues the rest, so a one-connection pool serialises every caller by
    # itself -- and the concurrency test below then passes with the row lock
    # removed, proving only that the pool was the bottleneck. Two connections
    # is the smallest number at which "do two writers race" is a question this
    # fixture can ask.
    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    try:
        yield _PostgresBackend(pool)
    finally:
        await pool.close()


#: How long the owner check is held open in the race test below. Long enough
#: that two sub-millisecond transactions overlap inside it with room to spare,
#: short enough that the test costs a blink.
_RACE_WINDOW_SECONDS = 0.25


def _user(label: str = "") -> str:
    """A user id nothing else in the database has used.

    PostgreSQL keeps its rows between tests and between runs -- that is the
    point of it -- so a fixed id would inherit memberships an earlier run made.
    """
    return f"user-{label}{uuid4().hex}"


@contextmanager
def _refusing(target: Any, attribute: str, message: str) -> Iterator[list[tuple[Any, ...]]]:
    """Make one method of `target` raise `RuntimeError(message)` for the block.

    Yields the positional arguments of every refused call, so a test can
    assert the seam was actually reached -- a rollback assertion on a seam
    nothing called is vacuous.
    """
    original = getattr(target, attribute)
    calls: list[tuple[Any, ...]] = []

    async def refuse(*args: Any, **kwargs: Any) -> None:
        calls.append(args)
        raise RuntimeError(message)

    setattr(target, attribute, refuse)
    try:
        yield calls
    finally:
        setattr(target, attribute, original)


async def _assert_whole(backend, workspace_id: str, *, user_id: str) -> None:
    """A fresh store sees the Workspace, the membership, and the Root Project."""
    fresh = await backend.store()
    assert await fresh.get(workspace_id) is not None
    membership = await fresh.get_membership(workspace_id, user_id=user_id)
    assert membership is not None
    assert membership.role is WorkspaceRole.OWNER
    root = await fresh.project_store.root_for_workspace(workspace_id)
    assert root.workspace_id == workspace_id
    assert root.is_root


async def _assert_gone(backend, workspace_id: str, *, user_id: str) -> None:
    """A fresh store sees neither the Workspace, its membership, nor a root."""
    fresh = await backend.store()
    assert await fresh.get(workspace_id) is None
    with pytest.raises(WorkspaceNotFound):
        await fresh.get_membership(workspace_id, user_id=user_id)
    with pytest.raises(ProjectNotFound):
        await fresh.project_store.root_for_workspace(workspace_id)


class TestIdentityAndMembershipSurviveTheObjectThatWroteThem:
    async def test_a_workspace_its_owner_and_its_root_project_are_readable_from_a_fresh_store(
        self, backend
    ) -> None:
        creator = _user("creator-")
        first = await backend.store()

        workspace = await first.create(creator_user_id=creator, name="Engineering")

        second = await backend.store()
        reloaded = await second.get(workspace.workspace_id)
        membership = await second.get_membership(workspace.workspace_id, user_id=creator)
        root = await second.project_store.root_for_workspace(workspace.workspace_id)

        assert reloaded is not None
        assert reloaded.workspace_id == workspace.workspace_id
        assert reloaded.name == "Engineering"
        assert membership is not None
        assert membership.role is WorkspaceRole.OWNER
        assert root.workspace_id == workspace.workspace_id
        assert root.is_root

    async def test_timestamps_come_back_timezone_aware_in_utc(self, backend) -> None:
        """A naive column reads back as a value that compares unequal to what
        was written, and the model builds every timestamp with `datetime.now(UTC)`."""
        first = await backend.store()
        workspace = await first.create(creator_user_id=_user(), name="Timestamps")

        reloaded = await (await backend.store()).get(workspace.workspace_id)

        assert reloaded is not None
        assert reloaded.created_at.tzinfo is not None
        assert reloaded.created_at.utcoffset() == UTC.utcoffset(None)
        assert reloaded.created_at == workspace.created_at

    async def test_update_persists_and_moves_updated_at_forward(self, backend) -> None:
        first = await backend.store()
        workspace = await first.create(creator_user_id=_user(), name="Before")

        renamed = await first.update(workspace.model_copy(update={"name": "After"}))
        reloaded = await (await backend.store()).get(workspace.workspace_id)

        assert renamed.name == "After"
        assert renamed.updated_at >= workspace.updated_at
        assert reloaded is not None
        assert reloaded.name == "After"

    async def test_delete_removes_the_workspace_and_cascades_its_memberships(self, backend) -> None:
        creator = _user("creator-")
        first = await backend.store()
        workspace = await first.create(creator_user_id=creator, name="Doomed")

        await first.delete(workspace.workspace_id)

        second = await backend.store()
        assert await second.get(workspace.workspace_id) is None
        # Reached through the membership accessor rather than by counting rows,
        # because the cascade is the durable stores' and the loop is the
        # reference's -- the question is whether the membership is gone, not how.
        with pytest.raises(WorkspaceNotFound):
            await second.get_membership(workspace.workspace_id, user_id=creator)

    async def test_delete_purges_the_whole_project_tree_it_owns(self, backend) -> None:
        """The clause `delete`'s contract states and no durable store honoured.

        `purge_workspace` was reached through
        `getattr(store, "purge_workspace", None)`, and only the in-memory
        reference defined it. So this passed on the reference and silently did
        nothing on PostgreSQL and SQLite, leaving the Project tree, its
        memberships and its scoped resources behind with no Workspace to reach
        them by (Codex, #516).

        A *nested* child, not just the Root Project: both schemas declare
        `ON DELETE RESTRICT` on the self-referencing parent link, so a purge
        that deletes in the wrong order fails on the parent rather than
        silently under-deleting. One level is enough to tell those apart.
        """
        from maistro.projects.scope import ProjectMembership, ProjectScopedResource

        creator = _user("creator-")
        first = await backend.store()
        workspace = await first.create(creator_user_id=creator, name="Doomed")
        projects = first.project_store

        root = await projects.root_for_workspace(workspace.workspace_id)
        child = await projects.create(
            workspace_id=workspace.workspace_id,
            parent_project_id=root.project_id,
            name="Child",
        )
        await projects.set_membership(
            ProjectMembership(
                workspace_id=workspace.workspace_id,
                project_id=child.project_id,
                principal_id=creator,
            )
        )
        await projects.put_resource(
            ProjectScopedResource(
                resource_id=f"res-{uuid4().hex[:8]}",
                workspace_id=workspace.workspace_id,
                project_id=child.project_id,
                resource_type="secret",
            )
        )

        await first.delete(workspace.workspace_id)

        second = await backend.store()
        assert await second.get(workspace.workspace_id) is None
        # Read back through the Project store rather than by counting rows: the
        # question is whether anything can still reach them.
        assert await second.project_store.get(child.project_id) is None
        assert await second.project_store.get(root.project_id) is None


class TestTheRosterOrderingsTheProtocolPromises:
    async def test_list_for_user_returns_only_that_users_workspaces_newest_first(
        self, backend
    ) -> None:
        member = _user("member-")
        stranger = _user("stranger-")
        store = await backend.store()

        older = await store.create(creator_user_id=member, name="Older")
        newer = await store.create(creator_user_id=member, name="Newer")
        await store.create(creator_user_id=stranger, name="Not theirs")

        listed = await store.list_for_user(member)

        assert [item.workspace_id for item in listed] == [
            newer.workspace_id,
            older.workspace_id,
        ]

    async def test_list_memberships_orders_by_added_at_then_user_id(self, backend) -> None:
        creator = _user("a-creator-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=creator, name="Roster")

        second = _user("b-")
        third = _user("c-")
        await store.set_membership(
            workspace.workspace_id, user_id=second, role=WorkspaceRole.CONTRIBUTOR
        )
        await store.set_membership(workspace.workspace_id, user_id=third, role=WorkspaceRole.MEMBER)

        memberships = await store.list_memberships(workspace.workspace_id)

        assert [item.user_id for item in memberships] == [creator, second, third]
        assert [item.role for item in memberships] == [
            WorkspaceRole.OWNER,
            WorkspaceRole.CONTRIBUTOR,
            WorkspaceRole.MEMBER,
        ]

    async def test_setting_an_existing_membership_keeps_its_original_added_at(
        self, backend
    ) -> None:
        """Otherwise a role change silently reorders the roster."""
        creator = _user("creator-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=creator, name="Promotion")
        member = _user("member-")

        first = await store.set_membership(
            workspace.workspace_id, user_id=member, role=WorkspaceRole.MEMBER
        )
        promoted = await store.set_membership(
            workspace.workspace_id, user_id=member, role=WorkspaceRole.CONTRIBUTOR
        )

        assert promoted.added_at == first.added_at
        assert promoted.role is WorkspaceRole.CONTRIBUTOR


class TestAWorkspaceKeepsAnOwner:
    async def test_the_last_owner_cannot_demote_themselves(self, backend) -> None:
        creator = _user("creator-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=creator, name="Sole owner")

        with pytest.raises(WorkspaceAccessDenied):
            await store.set_membership(
                workspace.workspace_id, user_id=creator, role=WorkspaceRole.MEMBER
            )

        still_owner = await store.get_membership(workspace.workspace_id, user_id=creator)
        assert still_owner is not None
        assert still_owner.role is WorkspaceRole.OWNER

    async def test_the_last_owner_cannot_be_removed(self, backend) -> None:
        creator = _user("creator-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=creator, name="Sole owner")

        with pytest.raises(WorkspaceAccessDenied):
            await store.remove_membership(workspace.workspace_id, user_id=creator)

    async def test_an_owner_may_step_down_once_another_exists(self, backend) -> None:
        creator = _user("creator-")
        successor = _user("successor-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=creator, name="Handover")

        await store.set_membership(
            workspace.workspace_id, user_id=successor, role=WorkspaceRole.OWNER
        )
        await store.remove_membership(workspace.workspace_id, user_id=creator)

        remaining = await store.list_memberships(workspace.workspace_id)
        assert [item.user_id for item in remaining] == [successor]

    async def test_two_concurrent_demotions_cannot_both_win(self, backend) -> None:
        """The rule is about a set, and a read-then-write cannot hold it.

        Two owners demoted at the same moment: both read one *other* owner,
        both consider themselves safe, and the Workspace ends with none -- a
        Workspace no route can administer, produced by two operations that each
        obeyed the rule.

        The interleaving is forced rather than hoped for. `asyncio.gather` alone
        does not reproduce it: each store call is a handful of sub-millisecond
        round trips, so the scheduler runs them back to back and the second
        reads a roster the first has already changed. That version of this test
        passed with the row lock removed, which makes it evidence of nothing.
        So the owner check is held open for a beat. With the lock, the second
        demotion is still waiting on the Workspace row when the first commits,
        and reads the roster it left behind; without it, both read the roster
        inside the same window and both proceed.
        """
        if not backend.supports_concurrent_writers:
            pytest.skip("single-writer backend; the interleaving under test cannot occur")

        from maistro.workspaces.pg_store import PgWorkspaceStore

        first_owner = _user("first-")
        second_owner = _user("second-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=first_owner, name="Race")
        await store.set_membership(
            workspace.workspace_id, user_id=second_owner, role=WorkspaceRole.OWNER
        )

        held = PgWorkspaceStore._require_another_owner

        async def hold_the_check(self, conn, workspace_id, *, excluding_user_id):
            await asyncio.sleep(_RACE_WINDOW_SECONDS)
            await held(self, conn, workspace_id, excluding_user_id=excluding_user_id)

        # Separate store objects so the two writes take separate connections
        # from the pool; one object would serialise them by accident.
        left = await backend.store()
        right = await backend.store()
        PgWorkspaceStore._require_another_owner = hold_the_check  # type: ignore[method-assign]
        try:
            results = await asyncio.gather(
                left.set_membership(
                    workspace.workspace_id, user_id=first_owner, role=WorkspaceRole.MEMBER
                ),
                right.set_membership(
                    workspace.workspace_id, user_id=second_owner, role=WorkspaceRole.MEMBER
                ),
                return_exceptions=True,
            )
        finally:
            PgWorkspaceStore._require_another_owner = held  # type: ignore[method-assign]

        refused = [item for item in results if isinstance(item, WorkspaceAccessDenied)]
        assert len(refused) == 1, results

        owners = [
            item
            for item in await store.list_memberships(workspace.workspace_id)
            if item.role is WorkspaceRole.OWNER
        ]
        assert len(owners) == 1


class TestAnAbsentWorkspaceIsRefusedTheSameWayEverywhere:
    async def test_get_returns_none(self, backend) -> None:
        assert await (await backend.store()).get("no-such-workspace") is None

    @pytest.mark.parametrize(
        "call",
        [
            "list_memberships",
            "get_membership",
            "set_membership",
            "remove_membership",
            "delete",
        ],
    )
    async def test_the_membership_accessors_raise_workspace_not_found(
        self, backend, call: str
    ) -> None:
        store = await backend.store()
        missing = f"no-such-workspace-{uuid4().hex}"
        arguments: dict[str, dict] = {
            "list_memberships": {},
            "get_membership": {"user_id": "someone"},
            "set_membership": {"user_id": "someone", "role": WorkspaceRole.MEMBER},
            "remove_membership": {"user_id": "someone"},
            "delete": {},
        }

        with pytest.raises(WorkspaceNotFound):
            await getattr(store, call)(missing, **arguments[call])

    async def test_update_of_an_absent_workspace_raises(self, backend) -> None:
        from maistro.workspaces.model import Workspace

        store = await backend.store()

        with pytest.raises(WorkspaceNotFound):
            await store.update(Workspace(name="never created"))

    async def test_removing_an_absent_membership_from_a_real_workspace_is_a_no_op(
        self, backend
    ) -> None:
        """Distinct from the case above: the Workspace exists, the membership
        does not, and the reference returns rather than raising."""
        store = await backend.store()
        workspace = await store.create(creator_user_id=_user(), name="Quiet")

        await store.remove_membership(workspace.workspace_id, user_id="never-a-member")


class TestInitialRosterIsPartOfCreation:
    async def test_create_commits_the_entire_roster_with_the_root(self, backend) -> None:
        store = await backend.store()
        creator, member, coowner = _user(), _user(), _user()
        workspace = await store.create(
            creator_user_id=creator,
            name="Imported roster",
            initial_memberships={
                creator: WorkspaceRole.OWNER,
                member: WorkspaceRole.CONTRIBUTOR,
                coowner: WorkspaceRole.OWNER,
            },
        )
        fresh = await backend.store()
        roster = await fresh.list_memberships(workspace.workspace_id)
        assert {m.user_id: m.role for m in roster} == {
            creator: WorkspaceRole.OWNER,
            member: WorkspaceRole.CONTRIBUTOR,
            coowner: WorkspaceRole.OWNER,
        }
        assert all(m.added_at == workspace.created_at for m in roster)
        root = await fresh.project_store.root_for_workspace(workspace.workspace_id)
        assert root.workspace_id == workspace.workspace_id

    @pytest.mark.parametrize("invalid", ["blank_user", "creator_demotion", "invalid_role"])
    async def test_invalid_roster_writes_nothing(self, backend, invalid) -> None:
        store = await backend.store()
        creator, workspace_id = _user(), f"ws-{uuid4().hex}"
        roles = {
            "blank_user": {" ": WorkspaceRole.MEMBER},
            "creator_demotion": {creator: WorkspaceRole.MEMBER},
            "invalid_role": {_user(): "not-a-role"},
        }[invalid]
        with pytest.raises(ValueError):
            await store.create(
                creator_user_id=creator,
                name="Invalid import",
                workspace_id=workspace_id,
                initial_memberships=roles,
            )
        fresh = await backend.store()
        assert await fresh.get(workspace_id) is None
        with pytest.raises(ProjectNotFound):
            await fresh.project_store.root_for_workspace(workspace_id)
        with pytest.raises(WorkspaceNotFound):
            await fresh.list_memberships(workspace_id)

    async def test_root_failure_rolls_back_every_initial_member(self, backend) -> None:
        store = await backend.store()
        creator, member, workspace_id = _user(), _user(), f"ws-{uuid4().hex}"
        with (
            _refusing(store.project_store, backend.root_insert_seam, "root failed") as calls,
            pytest.raises(RuntimeError, match="root failed"),
        ):
            await store.create(
                creator_user_id=creator,
                name="Atomic import",
                workspace_id=workspace_id,
                initial_memberships={member: WorkspaceRole.MEMBER},
            )
        assert calls
        fresh = await backend.store()
        assert await fresh.get(workspace_id) is None
        with pytest.raises(ProjectNotFound):
            await fresh.project_store.root_for_workspace(workspace_id)
        # Reusing this never-committed id proves no hidden memberships survived.
        await fresh.create(creator_user_id=creator, name="Retry", workspace_id=workspace_id)
        assert await fresh.get_membership(workspace_id, user_id=member) is None


class TestARootProjectFailureLeavesNoWorkspaceBehind:
    async def test_create_rolls_back_when_the_root_project_cannot_be_made(self, backend) -> None:
        """A Workspace without a Root Project is a Workspace whose Runs can
        never be filed, which is worse than no Workspace at all.

        The failure is injected *after* the Workspace and membership rows are
        written and *before* the root is: on the durable stores that is the
        in-transaction root seam, so the rows already written must roll back
        rather than be compensated (#1121); on the reference it is
        `create_root` itself, and the dict entries are undone by hand. Either
        way a fresh store must see none of the three.
        """
        store = await backend.store()
        creator = _user("creator-")

        with (
            _refusing(
                store.project_store, backend.root_insert_seam, "scope store is down"
            ) as calls,
            pytest.raises(RuntimeError, match="scope store is down"),
        ):
            await store.create(creator_user_id=creator, name="Doomed")

        assert len(calls) == 1
        workspace_id = calls[0][-1]
        assert isinstance(workspace_id, str)
        await _assert_gone(backend, workspace_id, user_id=creator)


class TestAFailureMidDeleteLeavesTheWorkspaceWhole:
    """`delete` is two stores' writes as much as `create` is (#1121).

    The durable stores deleted the Workspace row, committed, and only then
    purged the Project tree, so a crash between the two left Projects with no
    Workspace to reach them by. Both halves now share one transaction, and
    a failure in either half must leave a fresh store seeing the Workspace,
    its owner membership, and its Root Project exactly as they were.
    """

    async def test_a_failure_at_the_workspace_row_delete_leaves_everything_intact(
        self, backend
    ) -> None:
        """On the durable stores the Workspace row goes *after* the purge, in
        the same transaction, so this failure lands after the Project tree is
        already deleted -- and the rollback must bring the tree back. The
        reference cannot un-purge, so it orders its row delete first and
        restores on a purge failure; the seam is the same and so is the
        contract."""
        creator = _user("creator-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=creator, name="Kept")

        with (
            _refusing(store, "_delete_workspace_row", "workspace row is stuck") as calls,
            pytest.raises(RuntimeError, match="workspace row is stuck"),
        ):
            await store.delete(workspace.workspace_id)

        assert len(calls) == 1
        await _assert_whole(backend, workspace.workspace_id, user_id=creator)

    async def test_a_failure_during_the_project_purge_leaves_everything_intact(
        self, backend
    ) -> None:
        creator = _user("creator-")
        store = await backend.store()
        workspace = await store.create(creator_user_id=creator, name="Kept")

        with (
            _refusing(store.project_store, backend.purge_seam, "purge is stuck") as calls,
            pytest.raises(RuntimeError, match="purge is stuck"),
        ):
            await store.delete(workspace.workspace_id)

        assert len(calls) == 1
        await _assert_whole(backend, workspace.workspace_id, user_id=creator)

    async def test_every_listed_workspace_still_has_a_root_after_the_injections(
        self, backend
    ) -> None:
        """`root_for_workspace` is an invariant, not a hope: after a failed
        create and two failed deletes, every Workspace `list_for_user` returns
        has a Root Project, and the failed create is not among them. A lazily
        invented root on read would make this pass for the wrong reason; the
        stop condition of #1121 forbids one, and `_assert_gone` above is what
        would catch it."""
        creator = _user("creator-")
        store = await backend.store()
        kept = await store.create(creator_user_id=creator, name="Kept")

        with (
            _refusing(store.project_store, backend.root_insert_seam, "down"),
            pytest.raises(RuntimeError),
        ):
            await store.create(creator_user_id=creator, name="Doomed")
        with _refusing(store, "_delete_workspace_row", "stuck"), pytest.raises(RuntimeError):
            await store.delete(kept.workspace_id)
        with (
            _refusing(store.project_store, backend.purge_seam, "stuck"),
            pytest.raises(RuntimeError),
        ):
            await store.delete(kept.workspace_id)

        fresh = await backend.store()
        listed = await fresh.list_for_user(creator)
        assert [item.workspace_id for item in listed] == [kept.workspace_id]
        for item in listed:
            root = await fresh.project_store.root_for_workspace(item.workspace_id)
            assert root.is_root


async def _project_row_count(backend, workspace_id: str) -> int:
    """How many canonical Project rows a Workspace id carries, on any backend.

    The fence's refusal criterion is quantitative -- an unknown or deleted
    Workspace must end with *zero* Project rows, not merely no resolvable
    root -- so the durable legs are read back in raw SQL rather than through
    the API a bug could short-circuit. The reference is read through its
    substrate-is-the-object dict, which is the same statement the durable
    legs make in SQL.
    """
    if isinstance(backend, _PostgresBackend):
        return await backend._pool.fetchval(
            "SELECT COUNT(*) FROM canonical_projects WHERE workspace_id = $1", workspace_id
        )
    if isinstance(backend, _SqliteBackend):
        import aiosqlite

        conn = await aiosqlite.connect(backend._path)
        try:
            async with conn.execute(
                "SELECT COUNT(*) FROM canonical_projects WHERE workspace_id = ?",
                (workspace_id,),
            ) as cursor:
                (count,) = await cursor.fetchone()
        finally:
            await conn.close()
        return int(count)
    return len(
        [
            project_id
            for project_id, project in backend._store.project_store._projects.items()
            if project.workspace_id == workspace_id
        ]
    )


class TestTheCanonicalWorkspaceFence:
    """`create_root` refuses a Workspace the paired Workspace store does not own (#38).

    This is the root-integrity repair's core invariant: exactly one immutable
    Root Project for every *existing* Workspace -- never a Root minted for an
    identity the canonical Workspace store does not own, on first admission or
    on a stale one. The fence is registered by the pairing itself (the
    Workspace stores register it on the Project store they are constructed
    with), which is what lets a bare scope-store fixture keep minting roots
    for synthetic ids while every production pairing refuses.
    """

    async def test_an_unknown_workspace_is_refused_and_leaves_zero_rows(self, backend) -> None:
        """`create_root` for an id no Workspace row owns refuses, and the
        refusal leaves the store with zero Project rows for it -- the exact
        gap the 2026-11-21 audit described: a Root could be minted for an
        identity the canonical store does not own, with only a blank check
        before the insert."""
        store = await backend.store()
        ghost = f"ws-{uuid4().hex}"

        with pytest.raises(WorkspaceNotFound):
            await store.project_store.create_root(ghost)

        assert await _project_row_count(backend, ghost) == 0

    async def test_a_workspace_deleted_then_reused_refuses_and_leaves_zero_rows(
        self, backend
    ) -> None:
        """A Workspace that existed, was deleted, and whose id is then reused
        -- the stale-binding case -- refuses on a *fresh* store: the refusal
        is the store's fence, not a process-local cache."""
        store = await backend.store()
        creator = _user("creator-")
        doomed = await store.create(creator_user_id=creator, name="Doomed")
        await store.delete(doomed.workspace_id)

        fresh = await backend.store()
        with pytest.raises(WorkspaceNotFound):
            await fresh.project_store.create_root(doomed.workspace_id)

        assert await _project_row_count(backend, doomed.workspace_id) == 0

    async def test_the_paired_workspace_is_still_admissible_and_its_root_is_unique(
        self, backend
    ) -> None:
        """The fence must not refuse the Workspaces the paired store does own,
        nor disturb the one-Root invariant: a second `create_root` for a
        paired Workspace returns the same immutable Root, never a second one."""
        store = await backend.store()
        creator = _user("creator-")
        workspace = await store.create(creator_user_id=creator, name="Paired")

        root = await store.project_store.create_root(workspace.workspace_id)
        again = await store.project_store.create_root(workspace.workspace_id)
        assert root.project_id == again.project_id
        assert root.is_root

    async def test_a_concurrent_delete_cannot_let_an_admission_mint_a_root(self, backend) -> None:
        """The delete/admit race, forced on the durable legs.

        The deleting side holds the Workspace row lock open (PostgreSQL's
        `DELETE`, SQLite's `BEGIN IMMEDIATE` -- the same holds `PgWorkspaceStore.delete`'s
        new leading `FOR UPDATE` and the SQLite write section take), and the
        admitting side calls `create_root` while that hold is open. The fence
        must park the admission behind the delete's lock -- asserted
        structurally, before the release -- and then refuse against the
        committed absence, leaving zero Project rows for the deleted id.

        The in-memory leg has no hold to take: its fence check and insert are
        one straight-line non-suspending section, so an interleaving cannot be
        forced and none can occur -- the same doctrine the conformance suite
        already states for that leg's atomicity, which is why the two durable
        legs carry this test and the reference carries the two above.
        """
        if isinstance(backend, _MemoryBackend):
            pytest.skip(
                "the reference store never suspends between fence check and insert, "
                "so there is no window to hold open -- the refusal itself is covered "
                "by the two tests above"
            )

        store = await backend.store()
        creator = _user("creator-")
        workspace = await store.create(creator_user_id=creator, name="Raced")
        workspace_id = workspace.workspace_id

        sqlite_hold_open = False
        if isinstance(backend, _PostgresBackend):
            hold = backend._pool
        else:
            import aiosqlite

            hold = await aiosqlite.connect(backend._path)
            sqlite_hold_open = True

        admission = None
        deletion = None
        try:
            if isinstance(backend, _PostgresBackend):
                async with hold.acquire() as conn, conn.transaction():
                    # Hold the Workspace row itself (`FOR UPDATE`): the
                    # store delete's leading lock and the admission fence's
                    # verification both take this row, so both park here
                    # (#37's ordering). The legacy-orphan form this leg used
                    # to force -- a raw row DELETE while a Root still
                    # references the Workspace -- is refused outright by the
                    # canonical_projects -> canonical_workspaces RESTRICT
                    # foreign key (migration 073), so the surviving race is
                    # against the store's own purge-then-row delete: the
                    # delete is queued first, so after the hold releases it
                    # takes the row, purges the Root, commits, and the
                    # admission parked behind it verifies against the
                    # committed absence.
                    await conn.execute(
                        "SELECT workspace_id FROM canonical_workspaces"
                        " WHERE workspace_id = $1 FOR UPDATE",
                        workspace_id,
                    )
                    deletion = asyncio.create_task(store.delete(workspace_id))
                    await asyncio.sleep(0.1)
                    # Structurally parked behind the row lock, not by timing:
                    # the hold's transaction is still open, so the delete's
                    # leading lock has not been taken yet.
                    assert not deletion.done()
                    admission = asyncio.create_task(store.project_store.create_root(workspace_id))
                    await asyncio.sleep(0.1)
                    # Parked behind the queued delete, not by timing: a fence
                    # that did not take the row lock would already have
                    # returned the existing Root here.
                    assert not admission.done()
            else:
                await hold.execute("BEGIN IMMEDIATE")
                await hold.execute(
                    "DELETE FROM canonical_workspaces WHERE workspace_id = ?",
                    (workspace_id,),
                )
                admission = asyncio.create_task(store.project_store.create_root(workspace_id))
                await asyncio.sleep(0.1)
                assert not admission.done()
                await hold.commit()
                await hold.close()
                sqlite_hold_open = False

            with pytest.raises(WorkspaceNotFound):
                await admission
            # The store delete purged the Root with the row; the purge below
            # is the idempotent drain for the legacy-orphan form (the SQLite
            # leg's raw row delete leaves exactly that). Running it here also
            # proves the refusal minted nothing: what the purge collects is
            # exactly the pre-existing Root, and the count below ends at zero.
            await store.project_store.purge_workspace(workspace_id)
            fresh = await backend.store()
            assert await fresh.get(workspace_id) is None
            assert await _project_row_count(backend, workspace_id) == 0
        finally:
            if admission is not None and not admission.done():
                admission.cancel()
            if deletion is not None and not deletion.done():
                deletion.cancel()
            if isinstance(backend, _SqliteBackend) and sqlite_hold_open:
                await hold.rollback()
                await hold.close()
            # PostgreSQL keeps its rows between tests and between runs; purge
            # whatever survived so nothing leaks into the next one. Idempotent
            # with the in-test purge above.
            cleanup = await backend.store()
            await cleanup.project_store.purge_workspace(workspace_id)


@pytest.mark.parametrize("loss", ["demote", "remove"])
async def test_losing_ownership_revokes_the_self_improvement_grant(backend, loss: str) -> None:
    """A grant does not come back when its enabler regains ownership (ADR-122826-b452)."""
    from maistro.workspaces.self_improvement import SELF_IMPROVEMENT_FLAG, SelfImprovementSettings

    store = await backend.store()
    enabler, other, third = _user("a"), _user("b"), _user("c")
    workspace = await store.create(creator_user_id=enabler, name="grant")
    workspace_id = workspace.workspace_id
    try:
        await store.set_membership(workspace_id, user_id=other, role=WorkspaceRole.OWNER)
        await store.set_membership(workspace_id, user_id=third, role=WorkspaceRole.OWNER)
        settings = SelfImprovementSettings(store)
        grant = await settings.set_enabled(workspace_id, enabled=True, principal_id=enabler)

        # Losing another owner's role, or restating the enabler's, keeps the grant.
        await store.set_membership(workspace_id, user_id=third, role=WorkspaceRole.MEMBER)
        await store.set_membership(workspace_id, user_id=enabler, role=WorkspaceRole.OWNER)
        assert await settings.read(workspace_id) == grant

        if loss == "demote":
            await store.set_membership(workspace_id, user_id=enabler, role=WorkspaceRole.MEMBER)
        else:
            await store.remove_membership(workspace_id, user_id=enabler)
        await store.set_membership(workspace_id, user_id=enabler, role=WorkspaceRole.OWNER)

        reopened = await backend.store()
        stored = await reopened.get(workspace_id)
        assert stored is not None
        assert SELF_IMPROVEMENT_FLAG not in stored.metadata
        assert (await SelfImprovementSettings(reopened).read(workspace_id)).enabled is False
    finally:
        await store.delete(workspace_id)
