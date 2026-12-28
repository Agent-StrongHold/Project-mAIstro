"""PostgreSQL persistence for the canonical Workspace (#516).

The durable twin of `sqlite_store.py` and of `InMemoryWorkspaceStore`, which
stays the reference the other two are read against. One conformance suite runs
one set of bodies over all three, because "implements the same protocol as"
being a docstring rather than a test is how `PgStrikeTracker` came to be
unusable (#134).

What differs from the reference is not the SQL but the concurrency, and it
concentrates in one rule: **a Workspace must retain at least one owner.**
`InMemoryWorkspaceStore` enforces it by reading the roster and then writing,
which is correct in a single event loop and wrong the moment two processes do
it at once. Two callers each demoting one of the last two owners both see the
*other* owner, both proceed, and the Workspace ends up with none — a Workspace
no route can administer, produced by two operations that individually obeyed
the rule.

So every write that could remove the last owner takes `SELECT ... FOR UPDATE`
on the Workspace row first. The lock is not protecting the Workspace row's
contents; it is the serialisation point for the membership rows beneath it,
which is the only place a "how many owners are left" question can be asked and
answered atomically. `create` takes it too, so a demotion cannot interleave
with the owner membership being written.

A `CHECK` constraint cannot express this — it sees one row, and the rule is
about a set. A deferred constraint trigger could, at the cost of putting the
invariant in a second place that has to agree with this one; the row lock keeps
it in the store, where the reference implementation's version of the same rule
already lives.

Payloads are JSONB and come back as dicts, because the pool registers a JSON
codec (`maistro.persistence._register_json_codecs`). That is why this reads
`model_of` where the SQLite store parses text.

**Crash consistency (#1121).** A Workspace is three writes across two stores:
the Workspace row, the owner membership, and the Root Project. They used to be
two transactions -- commit the first two, then `create_root` on a second
pooled connection with an in-process compensator -- and `delete` was the same
in reverse. A crash between the halves left a Workspace with no Root Project,
which `root_for_workspace` treats as impossible, or a Project tree with no
Workspace. When the paired Project store is a `TransactionalProjectScopeStore`
(the PostgreSQL one on this same pool is), `create` and `delete` run every
statement on the one connection its `transaction()` yields, so all of it
commits or none of it does. A Project store that cannot join a transaction is
refused at construction: the wiring never pairs one with this store, and a
compensating path that is not crash-consistent by construction would be dead
code carrying a promise it cannot keep.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, NotRequired, TypedDict

from maistro.projects.scope_store import DurableProjectScopeStore, TransactionalProjectScopeStore
from maistro.runs.evidence_json import json_of, model_of
from maistro.workspaces.model import (
    Workspace,
    WorkspaceAccessDenied,
    WorkspaceDeleted,
    WorkspaceMembership,
    WorkspaceNotFound,
    WorkspaceRole,
    creation_memberships,
    without_owner_grant,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

    from maistro.personas.store import PersonaStore
    from maistro.projects.scope_store import ProjectScopeStore


class _WorkspaceCreateKwargs(TypedDict):
    name: str
    description: str
    workspace_id: NotRequired[str]
    created_at: NotRequired[datetime]
    updated_at: NotRequired[datetime]


class PgWorkspaceStore:
    """Durable Workspace identity and membership store."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        *,
        project_store: ProjectScopeStore,
        persona_store: PersonaStore | None = None,
    ) -> None:
        if not isinstance(project_store, TransactionalProjectScopeStore):
            msg = (
                "PgWorkspaceStore needs a Project store that can join its transaction "
                f"(#1121); {type(project_store).__name__} cannot. Pair it with "
                "PgProjectScopeStore on the same pool."
            )
            raise TypeError(msg)
        self._pool = pool
        self._project_store: DurableProjectScopeStore = project_store
        # Pairing is the composition point: bind the Project store to this
        # Workspace store so scoped Project reads cannot run unauthorized
        # (#1150).
        self._project_store.bind_workspace_store(self)
        self.persona_store = persona_store

    @property
    def project_store(self) -> ProjectScopeStore:
        """The paired Project store, satisfying `WorkspaceStore`'s read-only contract."""
        return self._project_store

    async def create(
        self,
        *,
        creator_user_id: str,
        name: str,
        description: str = "",
        workspace_id: str | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        initial_memberships: Mapping[str, WorkspaceRole] | None = None,
    ) -> Workspace:
        """Write the Workspace, its initial memberships, and its Root Project.

        Ordinary callers omit the explicit identity/timestamps. Those values
        exist only for convergence imports so a durable legacy Workspace keeps
        both its canonical ID and chronology (#37).
        """
        workspace_kwargs: _WorkspaceCreateKwargs = {"name": name, "description": description}
        if workspace_id is not None:
            workspace_kwargs["workspace_id"] = workspace_id
        if created_at is not None:
            workspace_kwargs["created_at"] = created_at
        if updated_at is not None:
            workspace_kwargs["updated_at"] = updated_at
        workspace = Workspace(**workspace_kwargs)
        memberships = creation_memberships(workspace, creator_user_id, initial_memberships)
        # One transaction for identity, the entire roster and Root (#37/#1121).
        # No member is replayed after commit, when another client can revoke.
        # The Root Project is
        # written *last* and read back on the same connection, so a failure
        # anywhere rolls the Workspace and membership back with it; there is
        # nothing to compensate.
        async with self._project_store.transaction() as conn:
            # The tombstone check rides the same transaction as the insert,
            # not a read before it (#37). There is no row to lock — the
            # Workspace does not exist yet — so the serialization against a
            # concurrent delete is the insert itself plus the re-check below:
            #   * delete commits first → this check refuses before anything
            #     is written, and the tombstone keeps refusing later;
            #   * this insert lands first → the delete's row-delete blocks on
            #     the uncommitted row and waits for this transaction;
            #   * a delete commits between the two checks → the re-check
            #     refuses an id the tombstone has already claimed, and the
            #     rolled-back insert leaves nothing behind.
            tombstoned = await conn.fetchval(
                "SELECT 1 FROM canonical_workspace_deletions WHERE workspace_id = $1",
                workspace.workspace_id,
            )
            if tombstoned is not None:
                raise WorkspaceDeleted(workspace.workspace_id)
            await self._insert_workspace(conn, workspace)
            tombstoned = await conn.fetchval(
                "SELECT 1 FROM canonical_workspace_deletions WHERE workspace_id = $1",
                workspace.workspace_id,
            )
            if tombstoned is not None:
                raise WorkspaceDeleted(workspace.workspace_id)
            for member in memberships:
                await self._insert_membership(conn, member)
            await self._project_store.create_root_in(conn, workspace.workspace_id)
        return workspace

    async def get(self, workspace_id: str, *, principal_id: str | None = None) -> Workspace | None:
        """Return the Workspace, or ``None`` when no record has that id."""
        from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
        from maistro.workspaces.store_boundary import is_blank_principal, require_workspace_view

        async with self._pool.acquire() as conn:
            payload = await conn.fetchval(
                "SELECT payload FROM canonical_workspaces WHERE workspace_id = $1",
                workspace_id,
            )
        if payload is None:
            return None
        if principal_id is not None:
            if is_blank_principal(principal_id):
                raise WorkspaceAuthorizationDenied
            await require_workspace_view(self, workspace_id, principal_id)
        return model_of(Workspace, payload)

    async def update(self, workspace: Workspace, *, principal_id: str | None = None) -> Workspace:
        """Persist a changed Workspace and stamp ``updated_at``.

        A supplied principal must administer the Workspace (#1150): renaming
        or re-describing it is an owner mutation, not a member read.
        """
        from maistro.workspaces.store_boundary import authorize_workspace_administer

        await authorize_workspace_administer(self, workspace.workspace_id, principal_id)
        updated = workspace.model_copy(update={"updated_at": datetime.now(UTC)})
        from maistro.workspaces.authorization import WorkspaceAction
        from maistro.workspaces.store_boundary import require_workspace_action_on

        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_workspace(conn, workspace.workspace_id)
            await require_workspace_action_on(
                self, conn, workspace.workspace_id, principal_id, WorkspaceAction.ADMINISTER
            )
            status = await conn.execute(
                """UPDATE canonical_workspaces
                      SET name = $2, updated_at = $3, payload = $4::text::jsonb
                    WHERE workspace_id = $1""",
                updated.workspace_id,
                updated.name,
                updated.updated_at,
                json_of(updated),
            )
        if status.endswith(" 0"):
            raise WorkspaceNotFound(workspace.workspace_id)
        return updated

    async def delete(self, workspace_id: str, *, principal_id: str | None = None) -> None:
        """Remove the Workspace, its memberships, and its Projects.

        A supplied principal must administer the Workspace (#1150). The
        check runs before the write opens, so an outsider's attempt does not
        touch the rows even if it races a membership change, and is re-read
        on the locked connection inside the transaction, so a demotion that
        commits in between still refuses (#1150).
        """
        from maistro.workspaces.authorization import WorkspaceAction
        from maistro.workspaces.store_boundary import (
            authorize_workspace_administer,
            require_workspace_action_on,
        )

        await authorize_workspace_administer(self, workspace_id, principal_id)
        # Purge first, then the Workspace row, in one transaction (#1121).
        # `WorkspaceNotFound` from the row delete rolls the purge back with
        # it, so deleting an absent Workspace touches nothing. The live
        # Persona leaves through its canonical store in the same window, so a
        # Persona or Project failure rolls the whole delete back.
        async with self._project_store.transaction() as conn:
            await self._lock_workspace(conn, workspace_id)
            await require_workspace_action_on(
                self, conn, workspace_id, principal_id, WorkspaceAction.ADMINISTER
            )
            await self._project_store.purge_workspace_in(conn, workspace_id)
            if self.persona_store is not None:
                await self.persona_store.delete_for_workspace_in(conn, workspace_id)
            await self._delete_workspace_row(conn, workspace_id)
            # The tombstone commits with the delete or not at all (#37): a
            # rolled-back delete leaves the id re-creatable, because the
            # Workspace it names is still there.
            await conn.execute(
                """INSERT INTO canonical_workspace_deletions
                       (workspace_id, deleted_at)
                   VALUES ($1, $2)
                   ON CONFLICT (workspace_id) DO NOTHING""",
                workspace_id,
                datetime.now(UTC),
            )

    async def list_for_user(self, user_id: str) -> list[Workspace]:
        """Workspaces the user is a member of, newest first."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT w.payload
                     FROM canonical_workspaces w
                     JOIN canonical_workspace_memberships m
                       ON m.workspace_id = w.workspace_id
                    WHERE m.user_id = $1
                    ORDER BY w.created_at DESC""",
                user_id,
            )
        return [model_of(Workspace, row["payload"]) for row in rows]

    async def list_memberships(
        self, workspace_id: str, *, principal_id: str | None = None
    ) -> list[WorkspaceMembership]:
        """Every membership in the Workspace, ordered by (added_at, user_id).

        A supplied principal must be able to view the Workspace (#1150).
        """
        from maistro.workspaces.store_boundary import authorize_workspace_view

        await authorize_workspace_view(self, workspace_id, principal_id)
        async with self._pool.acquire() as conn:
            await self._require_workspace(conn, workspace_id)
            rows = await conn.fetch(
                """SELECT payload FROM canonical_workspace_memberships
                    WHERE workspace_id = $1
                    ORDER BY added_at, user_id""",
                workspace_id,
            )
        return [model_of(WorkspaceMembership, row["payload"]) for row in rows]

    async def get_membership(
        self,
        workspace_id: str,
        *,
        user_id: str,
        principal_id: str | None = None,
    ) -> WorkspaceMembership | None:
        """One user's membership, or ``None`` when they are not a member.

        A supplied principal must be able to view the Workspace (#1150).
        """
        from maistro.workspaces.store_boundary import authorize_workspace_view

        await authorize_workspace_view(self, workspace_id, principal_id)
        async with self._pool.acquire() as conn:
            await self._require_workspace(conn, workspace_id)
            payload = await conn.fetchval(
                """SELECT payload FROM canonical_workspace_memberships
                    WHERE workspace_id = $1 AND user_id = $2""",
                workspace_id,
                user_id,
            )
        return model_of(WorkspaceMembership, payload) if payload is not None else None

    async def set_membership(
        self,
        workspace_id: str,
        *,
        user_id: str,
        role: WorkspaceRole,
        principal_id: str | None = None,
    ) -> WorkspaceMembership:
        """Create or re-role a membership, refusing to strip the last owner.

        A supplied principal must administer the Workspace (#1150) -- first
        as a fast refusal before any lock, then re-read on the locked
        connection inside the transaction, so an owner demoted between the
        two reads refuses here rather than writing with stale authority
        (#1150).
        """
        from maistro.workspaces.authorization import WorkspaceAction
        from maistro.workspaces.store_boundary import (
            authorize_workspace_administer,
            require_workspace_action_on,
        )

        await authorize_workspace_administer(self, workspace_id, principal_id)
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_workspace(conn, workspace_id)
            await require_workspace_action_on(
                self, conn, workspace_id, principal_id, WorkspaceAction.ADMINISTER
            )
            existing_payload = await conn.fetchval(
                """SELECT payload FROM canonical_workspace_memberships
                    WHERE workspace_id = $1 AND user_id = $2""",
                workspace_id,
                user_id,
            )
            existing = (
                model_of(WorkspaceMembership, existing_payload)
                if existing_payload is not None
                else None
            )
            if (
                existing is not None
                and existing.role is WorkspaceRole.OWNER
                and role is not WorkspaceRole.OWNER
            ):
                await self._require_another_owner(conn, workspace_id, excluding_user_id=user_id)
                await self._revoke_owner_grant(conn, workspace_id, user_id)

            membership = WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=user_id,
                role=role,
                added_at=existing.added_at if existing is not None else datetime.now(UTC),
            )
            await self._insert_membership(conn, membership, on_conflict_update=True)
        return membership

    async def remove_membership(
        self, workspace_id: str, *, user_id: str, principal_id: str | None = None
    ) -> None:
        """Drop a membership, refusing to strip the last owner.

        A supplied principal must administer the Workspace, or be the member
        removing themselves (#1150) -- fast refusal first, then the same
        rule re-decided on the locked connection inside the transaction, so
        a concurrent demotion still refuses (#1150).
        """
        from maistro.workspaces.store_boundary import (
            authorize_membership_removal,
            require_membership_removal_on,
        )

        await authorize_membership_removal(
            self, workspace_id, user_id=user_id, principal_id=principal_id
        )
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_workspace(conn, workspace_id)
            await require_membership_removal_on(
                self, conn, workspace_id, user_id=user_id, principal_id=principal_id
            )
            role = await conn.fetchval(
                """SELECT role FROM canonical_workspace_memberships
                    WHERE workspace_id = $1 AND user_id = $2""",
                workspace_id,
                user_id,
            )
            if role is None:
                return
            if role == WorkspaceRole.OWNER.value:
                await self._require_another_owner(conn, workspace_id, excluding_user_id=user_id)
                await self._revoke_owner_grant(conn, workspace_id, user_id)
            await conn.execute(
                """DELETE FROM canonical_workspace_memberships
                    WHERE workspace_id = $1 AND user_id = $2""",
                workspace_id,
                user_id,
            )

    _INSERT_MEMBERSHIP: Final = """
        INSERT INTO canonical_workspace_memberships
            (workspace_id, user_id, role, added_at, payload)
        VALUES ($1, $2, $3, $4, $5::text::jsonb)
    """
    _UPSERT_MEMBERSHIP: Final = """
        INSERT INTO canonical_workspace_memberships
            (workspace_id, user_id, role, added_at, payload)
        VALUES ($1, $2, $3, $4, $5::text::jsonb)
        ON CONFLICT (workspace_id, user_id) DO UPDATE
            SET role = EXCLUDED.role,
                added_at = EXCLUDED.added_at,
                payload = EXCLUDED.payload
    """

    async def _revoke_owner_grant(self, conn: Any, workspace_id: str, user_id: str) -> None:
        payload = await conn.fetchval(
            "SELECT payload FROM canonical_workspaces WHERE workspace_id = $1", workspace_id
        )
        revoked = without_owner_grant(model_of(Workspace, payload), user_id)
        if revoked is not None:
            await conn.execute(
                """UPDATE canonical_workspaces SET updated_at = $2, payload = $3::text::jsonb
                    WHERE workspace_id = $1""",
                workspace_id,
                revoked.updated_at,
                json_of(revoked),
            )

    async def _insert_workspace(self, conn: Any, workspace: Workspace) -> None:
        await conn.execute(
            """INSERT INTO canonical_workspaces
                   (workspace_id, name, created_at, updated_at, payload)
               VALUES ($1, $2, $3, $4, $5::text::jsonb)""",
            workspace.workspace_id,
            workspace.name,
            workspace.created_at,
            workspace.updated_at,
            json_of(workspace),
        )

    async def _delete_workspace_row(self, conn: Any, workspace_id: str) -> None:
        """Delete the Workspace row (memberships cascade), or refuse."""
        status = await conn.execute(
            "DELETE FROM canonical_workspaces WHERE workspace_id = $1",
            workspace_id,
        )
        if status.endswith(" 0"):
            raise WorkspaceNotFound(workspace_id)

    async def _insert_membership(
        self,
        conn: Any,
        membership: WorkspaceMembership,
        *,
        on_conflict_update: bool = False,
    ) -> None:
        await conn.execute(
            self._UPSERT_MEMBERSHIP if on_conflict_update else self._INSERT_MEMBERSHIP,
            membership.workspace_id,
            membership.user_id,
            membership.role.value,
            membership.added_at,
            json_of(membership),
        )

    async def lock_and_read_membership(
        self, conn: Any, workspace_id: str, *, user_id: str
    ) -> WorkspaceMembership | None:
        """One membership, on the connection the caller already holds (#1150).

        A durable write calls this after taking the Workspace row lock
        (`SELECT ... FOR UPDATE`), so the read that decides authority is
        serialized with a revocation that commits before the lock was
        granted -- the property a pre-write check on a second pooled
        connection cannot have.
        """
        payload = await conn.fetchval(
            """SELECT payload FROM canonical_workspace_memberships
                WHERE workspace_id = $1 AND user_id = $2""",
            workspace_id,
            user_id,
        )
        return model_of(WorkspaceMembership, payload) if payload is not None else None

    async def _lock_workspace(self, conn: Any, workspace_id: str) -> None:
        """Serialise membership writes for one Workspace, or refuse."""
        locked = await conn.fetchval(
            "SELECT workspace_id FROM canonical_workspaces WHERE workspace_id = $1 FOR UPDATE",
            workspace_id,
        )
        if locked is None:
            raise WorkspaceNotFound(workspace_id)

    async def _require_workspace(self, conn: Any, workspace_id: str) -> None:
        exists = await conn.fetchval(
            "SELECT 1 FROM canonical_workspaces WHERE workspace_id = $1",
            workspace_id,
        )
        if exists is None:
            raise WorkspaceNotFound(workspace_id)

    async def _require_another_owner(
        self, conn: Any, workspace_id: str, *, excluding_user_id: str
    ) -> None:
        other_owner = await conn.fetchval(
            """SELECT 1 FROM canonical_workspace_memberships
                WHERE workspace_id = $1 AND user_id <> $2 AND role = $3
                LIMIT 1""",
            workspace_id,
            excluding_user_id,
            WorkspaceRole.OWNER.value,
        )
        if other_owner is None:
            raise WorkspaceAccessDenied("a Workspace must retain at least one owner")


__all__ = ["PgWorkspaceStore"]
