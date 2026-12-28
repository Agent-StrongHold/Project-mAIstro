"""SQLite persistence for the canonical Workspace (homelab/single-instance).

The same protocol and the same rules as `pg_store.py`, read against the same
conformance suite. Two things genuinely differ, and both are about what SQLite
already guarantees.

**Serialisation.** PostgreSQL needs an explicit `SELECT ... FOR UPDATE` to make
"a Workspace must retain at least one owner" atomic, because two connections
can read the roster concurrently. SQLite allows one writer at a time, so a
`BEGIN IMMEDIATE` around the read-then-write is the whole of it — the write
lock is taken before the roster is read, and a second writer waits rather than
reading a roster that is about to change.

**Timestamps.** SQLite has no timestamp type; a `datetime` stored through
aiosqlite comes back as text, and a naive one comes back indistinguishable from
an aware one. Both stores must return timezone-aware UTC, because the reference
builds them with `datetime.now(UTC)` and a naive value compares unequal to what
was written. So ordering columns are stored as ISO-8601 text — which sorts
correctly for UTC — and the values callers actually read come back from the
JSON payload, where pydantic restores the offset.

**One connection, one lock, one transaction (#1121).** This store and the
SQLite Project scope store write on the same aiosqlite connection, and a
Workspace is rows in both: the Workspace, its owner membership, and its Root
Project. They used to be written as commit-then-`create_root`, with an
in-process compensator for an exception between the two and nothing for a
crash there; `delete` was the same in reverse. Now, when the paired Project
store is a `TransactionalProjectScopeStore` (the SQLite one is), every write
here takes *its* `transaction()` -- its `asyncio.Lock`, its `BEGIN IMMEDIATE`,
its commit or rollback -- and `create`/`delete` issue `create_root_in` /
`purge_workspace_in` inside that same block. The lock has to be the scope
store's rather than one of this store's own: two locks over one connection
let two `BEGIN IMMEDIATE`s interleave, which SQLite reports as "cannot start a
transaction within a transaction". A Project store that cannot join a
transaction is refused at construction: the wiring never pairs one with this
store, and a compensating path that is not crash-consistent by construction
would be dead code carrying a promise it cannot keep.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NotRequired, TypedDict

from maistro.projects.scope_store import DurableProjectScopeStore, TransactionalProjectScopeStore
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade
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
    import aiosqlite

    from maistro.personas.store import PersonaStore
    from maistro.projects.scope_store import ProjectScopeStore


class _WorkspaceCreateKwargs(TypedDict):
    name: str
    description: str
    workspace_id: NotRequired[str]
    created_at: NotRequired[datetime]
    updated_at: NotRequired[datetime]


_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS canonical_workspaces (
    workspace_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_canonical_workspaces_created
    ON canonical_workspaces(created_at);

CREATE TABLE IF NOT EXISTS canonical_workspace_memberships (
    workspace_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    added_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (workspace_id, user_id),
    FOREIGN KEY (workspace_id) REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_canonical_workspace_memberships_user
    ON canonical_workspace_memberships(user_id);
CREATE INDEX IF NOT EXISTS idx_canonical_workspace_memberships_owner
    ON canonical_workspace_memberships(workspace_id)
    WHERE role = 'owner';

-- Deletion is recorded, not forgotten (#37): a row here means the id was a
-- canonical Workspace once and its delete committed. `create` refuses such
-- an id inside the same write transaction that would mint it, so a stale
-- convergence import cannot resurrect deleted authority even with its
-- Hive-local journal lost or corrupt. Columns match migration 069's
-- PostgreSQL table — the schema-parity suite holds the two dialects to one
-- shape.
CREATE TABLE IF NOT EXISTS canonical_workspace_deletions (
    workspace_id TEXT PRIMARY KEY,
    deleted_at TEXT NOT NULL
);
"""


class SqliteWorkspaceStore:
    """Durable Workspace identity and membership store for a single instance."""

    def __init__(
        self,
        conn: aiosqlite.Connection,
        *,
        project_store: ProjectScopeStore,
        persona_store: PersonaStore | None = None,
    ) -> None:
        if not isinstance(project_store, TransactionalProjectScopeStore):
            msg = (
                "SqliteWorkspaceStore needs a Project store that can join its transaction "
                f"(#1121); {type(project_store).__name__} cannot. Pair it with "
                "SqliteProjectScopeStore on the same connection."
            )
            raise TypeError(msg)
        self._conn = conn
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

    async def ensure_schema(self) -> None:
        """Create the Workspace tables and their indexes."""
        await self._conn.execute("PRAGMA foreign_keys = ON")
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)

    @asynccontextmanager
    async def _write_transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """The one write-critical section this connection has: the Project
        store's, because the connection is shared and a second lock over it
        is the "cannot start a transaction within a transaction" failure
        (#1121)."""
        async with self._project_store.transaction() as conn:
            yield conn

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
        workspace_kwargs: _WorkspaceCreateKwargs = {"name": name, "description": description}
        if workspace_id is not None:
            workspace_kwargs["workspace_id"] = workspace_id
        if created_at is not None:
            workspace_kwargs["created_at"] = created_at
        if updated_at is not None:
            workspace_kwargs["updated_at"] = updated_at
        workspace = Workspace(**workspace_kwargs)
        memberships = creation_memberships(workspace, creator_user_id, initial_memberships)
        # One `BEGIN IMMEDIATE` ... `COMMIT` for identity, roster and Root. The
        # Root Project is written last, inside the block, so a failure
        # anywhere rolls the Workspace and membership back with it.
        async with self._write_transaction() as conn:
            # The tombstone check rides the same transaction as the insert,
            # not a read before it: `BEGIN IMMEDIATE` holds SQLite's write
            # lock across both statements, so a delete that commits in
            # between is impossible and the refusal is the transaction's own
            # answer, not a race (#37).
            cursor = await conn.execute(
                "SELECT 1 FROM canonical_workspace_deletions WHERE workspace_id = ?",
                (workspace.workspace_id,),
            )
            if await cursor.fetchone() is not None:
                raise WorkspaceDeleted(workspace.workspace_id)
            await self._insert_workspace(workspace)
            for member in memberships:
                await self._write_membership(member)
            await self._project_store.create_root_in(conn, workspace.workspace_id)
        return workspace

    async def get(self, workspace_id: str, *, principal_id: str | None = None) -> Workspace | None:
        """Return the Workspace, or ``None`` when no record has that id."""
        from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
        from maistro.workspaces.store_boundary import is_blank_principal, require_workspace_view

        async with self._conn.execute(
            "SELECT payload FROM canonical_workspaces WHERE workspace_id = ?",
            (workspace_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        if principal_id is not None:
            if is_blank_principal(principal_id):
                raise WorkspaceAuthorizationDenied
            await require_workspace_view(self, workspace_id, principal_id)
        return Workspace.model_validate_json(row[0])

    async def update(self, workspace: Workspace, *, principal_id: str | None = None) -> Workspace:
        """Persist a changed Workspace and stamp ``updated_at``.

        A supplied principal must administer the Workspace (#1150): renaming
        or re-describing it is an owner mutation, not a member read.
        """
        from maistro.workspaces.store_boundary import authorize_workspace_administer

        await authorize_workspace_administer(self, workspace.workspace_id, principal_id)
        updated = workspace.model_copy(update={"updated_at": datetime.now(UTC)})
        async with self._write_transaction() as conn:
            await self._require_administer_on(conn, workspace.workspace_id, principal_id)
            cursor = await conn.execute(
                """UPDATE canonical_workspaces
                      SET name = ?, updated_at = ?, payload = ?
                    WHERE workspace_id = ?""",
                (
                    updated.name,
                    _iso(updated.updated_at),
                    updated.model_dump_json(),
                    updated.workspace_id,
                ),
            )
            if cursor.rowcount == 0:
                raise WorkspaceNotFound(workspace.workspace_id)
        return updated

    async def delete(self, workspace_id: str, *, principal_id: str | None = None) -> None:
        """Remove the Workspace, its memberships, and its Projects.

        A supplied principal must administer the Workspace (#1150). The
        check runs before the write opens, so an outsider's attempt does not
        touch the rows even if it races a membership change, and is re-read
        inside the write transaction, so a demotion that commits in between
        still refuses (#1150).
        """
        from maistro.workspaces.store_boundary import authorize_workspace_administer

        await authorize_workspace_administer(self, workspace_id, principal_id)
        # Purge first, then the Workspace row, in one transaction (#1121).
        # `WorkspaceNotFound` from the row delete rolls the purge back with
        # it, so deleting an absent Workspace touches nothing. The live
        # Persona leaves through its canonical store in the same window, so a
        # Persona or Project failure rolls the whole delete back.
        async with self._write_transaction() as conn:
            await self._require_administer_on(conn, workspace_id, principal_id)
            await self._project_store.purge_workspace_in(conn, workspace_id)
            if self.persona_store is not None:
                await self.persona_store.delete_for_workspace_in(conn, workspace_id)
            await self._delete_workspace_row(conn, workspace_id)
            # The tombstone commits with the delete or not at all (#37): a
            # rolled-back delete leaves the id re-creatable, because the
            # Workspace it names is still there.
            await conn.execute(
                "INSERT OR REPLACE INTO canonical_workspace_deletions"
                " (workspace_id, deleted_at) VALUES (?, ?)",
                (workspace_id, _iso(datetime.now(UTC))),
            )

    async def list_for_user(self, user_id: str) -> list[Workspace]:
        """Workspaces the user is a member of, newest first."""
        async with self._conn.execute(
            """SELECT w.payload
                 FROM canonical_workspaces w
                 JOIN canonical_workspace_memberships m
                   ON m.workspace_id = w.workspace_id
                WHERE m.user_id = ?
                ORDER BY w.created_at DESC""",
            (user_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [Workspace.model_validate_json(row[0]) for row in rows]

    async def list_memberships(
        self, workspace_id: str, *, principal_id: str | None = None
    ) -> list[WorkspaceMembership]:
        """Every membership in the Workspace, ordered by (added_at, user_id).

        A supplied principal must be able to view the Workspace (#1150).
        """
        from maistro.workspaces.store_boundary import authorize_workspace_view

        await authorize_workspace_view(self, workspace_id, principal_id)
        await self._require_workspace(workspace_id)
        async with self._conn.execute(
            """SELECT payload FROM canonical_workspace_memberships
                WHERE workspace_id = ?
                ORDER BY added_at, user_id""",
            (workspace_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [WorkspaceMembership.model_validate_json(row[0]) for row in rows]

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
        await self._require_workspace(workspace_id)
        async with self._conn.execute(
            """SELECT payload FROM canonical_workspace_memberships
                WHERE workspace_id = ? AND user_id = ?""",
            (workspace_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        return WorkspaceMembership.model_validate_json(row[0]) if row is not None else None

    async def set_membership(
        self,
        workspace_id: str,
        *,
        user_id: str,
        role: WorkspaceRole,
        principal_id: str | None = None,
    ) -> WorkspaceMembership:
        """Create or re-role a membership, refusing to strip the last owner.

        The roster is read inside `BEGIN IMMEDIATE`, so the write lock is
        taken before the owner count is asked, not after.

        A supplied principal must administer the Workspace (#1150), re-read
        inside the write transaction so a demotion that commits between the
        first check and the lock still refuses (#1150).
        """
        from maistro.workspaces.store_boundary import authorize_workspace_administer

        await authorize_workspace_administer(self, workspace_id, principal_id)
        async with self._write_transaction() as conn:
            await self._require_workspace(workspace_id)
            await self._require_administer_on(conn, workspace_id, principal_id)
            existing = await self._membership(workspace_id, user_id)
            if (
                existing is not None
                and existing.role is WorkspaceRole.OWNER
                and role is not WorkspaceRole.OWNER
            ):
                await self._require_another_owner(workspace_id, excluding_user_id=user_id)
                await self._revoke_owner_grant(conn, workspace_id, user_id)

            membership = WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=user_id,
                role=role,
                added_at=existing.added_at if existing is not None else datetime.now(UTC),
            )
            await self._write_membership(membership)
        return membership

    async def remove_membership(
        self, workspace_id: str, *, user_id: str, principal_id: str | None = None
    ) -> None:
        """Drop a membership, refusing to strip the last owner.

        A supplied principal must administer the Workspace, or be the member
        removing themselves (#1150), re-read inside the write transaction so
        a concurrent demotion still refuses (#1150).
        """
        from maistro.workspaces.store_boundary import authorize_membership_removal

        await authorize_membership_removal(
            self, workspace_id, user_id=user_id, principal_id=principal_id
        )
        async with self._write_transaction() as conn:
            await self._require_workspace(workspace_id)
            await self._require_removal_on(
                conn, workspace_id, user_id=user_id, principal_id=principal_id
            )
            existing = await self._membership(workspace_id, user_id)
            if existing is None:
                return
            if existing.role is WorkspaceRole.OWNER:
                await self._require_another_owner(workspace_id, excluding_user_id=user_id)
                await self._revoke_owner_grant(conn, workspace_id, user_id)
            await conn.execute(
                """DELETE FROM canonical_workspace_memberships
                    WHERE workspace_id = ? AND user_id = ?""",
                (workspace_id, user_id),
            )

    async def _revoke_owner_grant(
        self, conn: aiosqlite.Connection, workspace_id: str, user_id: str
    ) -> None:
        workspace = await self.get(workspace_id)
        revoked = None if workspace is None else without_owner_grant(workspace, user_id)
        if revoked is not None:
            await conn.execute(
                "UPDATE canonical_workspaces SET updated_at = ?, payload = ? WHERE workspace_id = ?",
                (_iso(revoked.updated_at), revoked.model_dump_json(), workspace_id),
            )

    async def _insert_workspace(self, workspace: Workspace) -> None:
        await self._conn.execute(
            """INSERT INTO canonical_workspaces
                   (workspace_id, name, created_at, updated_at, payload)
               VALUES (?, ?, ?, ?, ?)""",
            (
                workspace.workspace_id,
                workspace.name,
                _iso(workspace.created_at),
                _iso(workspace.updated_at),
                workspace.model_dump_json(),
            ),
        )

    async def _delete_workspace_row(self, conn: aiosqlite.Connection, workspace_id: str) -> None:
        """Delete the Workspace row (memberships cascade), or refuse."""
        cursor = await conn.execute(
            "DELETE FROM canonical_workspaces WHERE workspace_id = ?",
            (workspace_id,),
        )
        if cursor.rowcount == 0:
            raise WorkspaceNotFound(workspace_id)

    async def _write_membership(self, membership: WorkspaceMembership) -> None:
        await self._conn.execute(
            """INSERT INTO canonical_workspace_memberships
                   (workspace_id, user_id, role, added_at, payload)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (workspace_id, user_id) DO UPDATE
                   SET role = excluded.role,
                       added_at = excluded.added_at,
                       payload = excluded.payload""",
            (
                membership.workspace_id,
                membership.user_id,
                membership.role.value,
                _iso(membership.added_at),
                membership.model_dump_json(),
            ),
        )

    async def _membership(self, workspace_id: str, user_id: str) -> WorkspaceMembership | None:
        async with self._conn.execute(
            """SELECT payload FROM canonical_workspace_memberships
                WHERE workspace_id = ? AND user_id = ?""",
            (workspace_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        return WorkspaceMembership.model_validate_json(row[0]) if row is not None else None

    async def _require_workspace(self, workspace_id: str) -> None:
        async with self._conn.execute(
            "SELECT 1 FROM canonical_workspaces WHERE workspace_id = ?",
            (workspace_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise WorkspaceNotFound(workspace_id)

    async def _require_administer_on(
        self, conn: aiosqlite.Connection, workspace_id: str, principal_id: str | None
    ) -> None:
        """Re-decide ADMINISTER inside the write transaction (#1150).

        The pre-transaction `authorize_workspace_administer` call can go
        stale when a demotion or removal commits between it and this
        connection's `BEGIN IMMEDIATE`; re-reading the acting principal's
        membership under that lock serialises revocation with the
        mutation, so a revoked owner's write rolls back with its own
        transaction.

        The decision is the canonical one -- `decide_workspace_action`,
        shared with `WorkspaceAuthorizer` -- so the re-check cannot drift
        from the rule it re-checks, and there is still exactly one rule.
        ``None`` stays the internal/system shape.
        """
        if principal_id is None:
            return
        from maistro.workspaces.authorization import WorkspaceAction
        from maistro.workspaces.store_boundary import require_workspace_action_on

        await require_workspace_action_on(
            self, conn, workspace_id, principal_id, WorkspaceAction.ADMINISTER
        )

    async def _require_removal_on(
        self,
        conn: aiosqlite.Connection,
        workspace_id: str,
        *,
        user_id: str,
        principal_id: str | None,
    ) -> None:
        """Re-decide a membership removal inside the write transaction (#1150).

        Removing oneself needs only membership, and removing anyone else is
        an administer action; both are re-decided under the lock, by the
        same rule the pre-write check used.
        """
        if principal_id is None:
            return
        from maistro.workspaces.store_boundary import require_membership_removal_on

        await require_membership_removal_on(
            self, conn, workspace_id, user_id=user_id, principal_id=principal_id
        )

    async def lock_and_read_membership(
        self, conn: aiosqlite.Connection, workspace_id: str, *, user_id: str
    ) -> WorkspaceMembership | None:
        """One membership, on the connection the caller already holds (#1150).

        A durable write calls this inside its `BEGIN IMMEDIATE`, so the read
        that decides authority is serialized with a revocation that commits
        before the lock was taken -- the property a pre-write check cannot
        have, since it answers from a roster that may already have changed.
        """
        async with conn.execute(
            """SELECT payload FROM canonical_workspace_memberships
                WHERE workspace_id = ? AND user_id = ?""",
            (workspace_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        return WorkspaceMembership.model_validate_json(row[0]) if row is not None else None

    async def _require_another_owner(self, workspace_id: str, *, excluding_user_id: str) -> None:
        async with self._conn.execute(
            """SELECT 1 FROM canonical_workspace_memberships
                WHERE workspace_id = ? AND user_id <> ? AND role = ?
                LIMIT 1""",
            (workspace_id, excluding_user_id, WorkspaceRole.OWNER.value),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise WorkspaceAccessDenied("a Workspace must retain at least one owner")


def _iso(value: datetime) -> str:
    """An ordering key that sorts the way the datetime does."""
    return value.astimezone(UTC).isoformat()


__all__ = ["SqliteWorkspaceStore"]
