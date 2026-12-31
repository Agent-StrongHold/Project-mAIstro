"""SQLite persistence for the canonical Workspace Project scope tree.

This store also satisfies `TransactionalProjectScopeStore` (#1121). Its
`transaction()` is `_serialized_write` with the connection yielded: the one
`asyncio.Lock` this connection has, a `BEGIN IMMEDIATE`, and a commit or
rollback at the end. `SqliteWorkspaceStore` shares the connection, so it takes
*this* critical section for its own writes rather than a lock of its own --
two locks over one connection is how "cannot start a transaction within a
transaction" happens -- and issues `create_root_in` / `purge_workspace_in`
inside it, so a Workspace and its Root Project commit together or not at all.
`create_root` and `purge_workspace` are those methods inside a `transaction()`
of their own.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.projects.scope import (
    Project,
    ProjectIntegrityError,
    ProjectMembership,
    ProjectNotEmpty,
    ProjectNotFound,
    ProjectScopeDenied,
    ProjectScopedResource,
)
from maistro.sqlite_schema import (
    connection_transaction_lock,
    execute_schema_script,
    serialized_schema_upgrade,
)

if TYPE_CHECKING:
    from maistro.workspaces.store import WorkspaceStore

if TYPE_CHECKING:
    import aiosqlite

#: Passes the leaf-first Project purge may take before it gives up. A Workspace
#: tree deeper than this is pathological, and a loop that cannot terminate is
#: worse than one that refuses.
_MAX_PURGE_PASSES = 64

_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS canonical_projects (
    project_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    parent_project_id TEXT,
    is_root INTEGER NOT NULL CHECK (is_root IN (0, 1)),
    payload TEXT NOT NULL,
    FOREIGN KEY (parent_project_id) REFERENCES canonical_projects(project_id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_canonical_projects_one_root
    ON canonical_projects(workspace_id)
    WHERE is_root = 1;
CREATE INDEX IF NOT EXISTS idx_canonical_projects_parent
    ON canonical_projects(parent_project_id);
CREATE INDEX IF NOT EXISTS idx_canonical_projects_workspace
    ON canonical_projects(workspace_id);

-- One row per (project_id, principal_id): a re-grant, role change, or
-- explicit deny replaces the existing row (keeping its membership_id and
-- created_at) rather than accumulating a second, independent grant nothing
-- can fully retract (#1148). Mirrors canonical_workspace_memberships, which
-- has keyed on (workspace_id, user_id) since migration 019.
CREATE TABLE IF NOT EXISTS canonical_project_memberships (
    project_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    membership_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (project_id, principal_id),
    FOREIGN KEY (project_id) REFERENCES canonical_projects(project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_canonical_project_memberships_principal
    ON canonical_project_memberships(principal_id);

CREATE TABLE IF NOT EXISTS canonical_project_resources (
    resource_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES canonical_projects(project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_canonical_project_resources_project_type
    ON canonical_project_resources(project_id, resource_type);
"""


class SqliteProjectScopeStore:
    """Durable Project tree, membership, defaults, and scoped-resource store."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        """Bind the store to an application-owned SQLite connection."""

        self._conn = conn
        self._owns_runs: Callable[[str], Awaitable[bool]] | None = None
        self._workspace_store: WorkspaceStore | None = None
        # One connection, so this orders same-process writers; `BEGIN
        # IMMEDIATE` is what protects a second process sharing this file.
        # Every writer takes it through `_serialized_write` (#1147, #1148,
        # #1221 review) -- SQLite starts a transaction implicitly on a
        # connection's first DML statement even without an explicit `BEGIN`,
        # so an unlocked writer left mid-statement would make a locked one's
        # `BEGIN IMMEDIATE` raise "cannot start a transaction within a
        # transaction" the moment their awaits interleaved. Keyed by the
        # connection rather than minted per store (#38): the Run store on this
        # same connection takes the identical lock, so its `create_run` scope
        # validation cannot interleave with this store's `delete` ownership
        # check -- the orphaned-Run window the M1-A2 review found.
        self._write_lock = connection_transaction_lock(conn)

    def bind_workspace_store(self, workspace_store: WorkspaceStore) -> None:
        self._workspace_store = workspace_store

    def set_run_owner(self, owns_runs: Callable[[str], Awaitable[bool]]) -> None:
        """Register the predicate `delete()` consults for Run ownership."""

        self._owns_runs = owns_runs

    async def _require_project_view(self, project: Project, principal_id: str) -> None:
        from maistro.workspaces.store_boundary import is_blank_principal, require_project_view

        workspace_store = self._workspace_store
        if workspace_store is None:
            raise ProjectScopeDenied("Project not found")
        if is_blank_principal(principal_id):
            raise ProjectScopeDenied("Project not found")
        await require_project_view(project, workspace_store, principal_id)

    async def _require_project_administer(self, project: Project, principal_id: str) -> None:
        from maistro.workspaces.store_boundary import (
            is_blank_principal,
            require_project_administer,
        )

        workspace_store = self._workspace_store
        if workspace_store is None:
            raise ProjectScopeDenied("Project not found")
        if is_blank_principal(principal_id):
            raise ProjectScopeDenied("Project not found")
        await require_project_administer(project, workspace_store, principal_id)

    async def _require_project_administer_on(
        self, conn: aiosqlite.Connection, project: Project, principal_id: str | None
    ) -> None:
        """Re-decide ADMINISTER inside the write transaction (#1150).

        The pre-lock `_authorize_administer` call can go stale when a
        revocation commits between it and this connection's `BEGIN
        IMMEDIATE`; re-reading the acting principal's membership under that
        lock serialises the revocation with the mutation, so a revoked
        admin's move rolls back with its own transaction. The decision is
        `require_project_administer_on`'s — the one `WorkspaceAuthorizer`
        applies — so the re-check cannot drift from the rule it re-checks,
        and ``None`` stays the internal/system shape.
        """
        if principal_id is None:
            return
        from maistro.workspaces.store_boundary import (
            is_blank_principal,
            require_project_administer_on,
        )

        workspace_store = self._workspace_store
        if workspace_store is None:
            raise ProjectScopeDenied("Project not found")
        if is_blank_principal(principal_id):
            raise ProjectScopeDenied("Project not found")
        await require_project_administer_on(project, workspace_store, conn, principal_id)

    async def _resolve_for_authorization(
        self, project_id: str, principal_id: str | None
    ) -> Project:
        """Resolve the Project, collapsing not-found into the scoped denial.

        The store boundary must not be an existence oracle: with an acting
        principal, an unknown Project and one in a foreign Workspace are
        indistinguishable, so both surface as the same `ProjectScopeDenied`.
        """
        try:
            return await self._require(project_id)
        except ProjectNotFound:
            if principal_id is None:
                raise
            raise ProjectScopeDenied("Project not found") from None

    async def _authorize_view(self, project_id: str, principal_id: str | None) -> Project:
        project = await self._resolve_for_authorization(project_id, principal_id)
        if principal_id is not None:
            await self._require_project_view(project, principal_id)
        return project

    async def _authorize_administer(self, project_id: str, principal_id: str | None) -> Project:
        project = await self._resolve_for_authorization(project_id, principal_id)
        if principal_id is not None:
            await self._require_project_administer(project, principal_id)
        return project

    async def _authorize_membership_write(
        self, membership: ProjectMembership, principal_id: str | None, *, replacement: bool
    ) -> Project:
        project = await self._authorize_view(membership.project_id, principal_id)
        if principal_id is not None and self._workspace_store is not None:
            from maistro.projects.authorization import authorize_membership_write

            await authorize_membership_write(
                self,
                project=project,
                workspace_store=self._workspace_store,
                membership=membership,
                principal_id=principal_id,
                replacement=replacement,
            )
        return project

    @asynccontextmanager
    async def _serialized_write(self) -> AsyncIterator[None]:
        """Take this connection's one write-critical section.

        Every method that mutates this connection must go through here,
        not only the ones whose own correctness needs the read-then-write
        to be atomic -- a plain, unlocked `execute()` elsewhere can leave an
        implicit transaction open across an `await`, and this `BEGIN
        IMMEDIATE` would then fail outright rather than merely race.
        """
        async with self._write_lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                await self._conn.rollback()
                raise
            else:
                await self._conn.commit()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """`_serialized_write`, with the connection it guards yielded.

        The handle `TransactionalProjectScopeStore` names. A Workspace store
        on this connection writes its rows inside this block and passes the
        connection to `create_root_in` / `purge_workspace_in`; the lock is
        this store's because the connection is, and there must be exactly one
        (#1121).
        """
        async with self._serialized_write():
            yield self._conn

    async def ensure_schema(self) -> None:
        """Create canonical Project tables and integrity indexes."""

        await self._conn.execute("PRAGMA foreign_keys = ON")
        async with serialized_schema_upgrade(self._conn):
            await self._migrate_legacy_membership_primary_key()
            await execute_schema_script(self._conn, _SCHEMA)

    async def _migrate_legacy_membership_primary_key(self) -> None:
        """Upgrade a pre-#1148 `canonical_project_memberships` table in place.

        Before #1148 the table's primary key was `membership_id`, so a
        re-grant minted a second, independent row. `executescript(_SCHEMA)`'s
        `CREATE TABLE IF NOT EXISTS` leaves an already-existing table alone,
        so a homelab database created by an older release would keep the old
        key indefinitely and the new `ON CONFLICT(project_id, principal_id)`
        in `set_membership` would fail with "no unique or exclusion
        constraint matching" on its very first write.
        """
        cursor = await self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'canonical_project_memberships'"
        )
        row = await cursor.fetchone()
        if row is None or "PRIMARY KEY (project_id, principal_id)" in row[0]:
            return  # fresh database, or already migrated
        await self._conn.execute(
            "ALTER TABLE canonical_project_memberships "
            "RENAME TO canonical_project_memberships_legacy_pk"
        )
        await execute_schema_script(self._conn, _SCHEMA)
        await self._conn.execute(
            """INSERT INTO canonical_project_memberships
                   (project_id, principal_id, workspace_id, membership_id, payload)
               SELECT project_id, principal_id, workspace_id, membership_id, payload
                 FROM canonical_project_memberships_legacy_pk AS kept
                WHERE rowid = (
                    SELECT candidate.rowid
                      FROM canonical_project_memberships_legacy_pk AS candidate
                     WHERE candidate.project_id = kept.project_id
                       AND candidate.principal_id = kept.principal_id
                     ORDER BY json_extract(candidate.payload, '$.created_at') DESC,
                              candidate.membership_id DESC
                     LIMIT 1
                )"""
        )
        await self._conn.execute("DROP TABLE canonical_project_memberships_legacy_pk")

    async def purge_workspace(self, workspace_id: str) -> None:
        """Tear down every Project row this Workspace owns, in a transaction of its own."""
        async with self.transaction() as conn:
            await self.purge_workspace_in(conn, workspace_id)

    async def purge_workspace_in(self, conn: aiosqlite.Connection, workspace_id: str) -> None:
        """Tear down every Project row this Workspace owns, inside the caller's transaction.

        Children before parents, because both schemas declare
        `ON DELETE RESTRICT` on the self-referencing parent link and on the
        membership and resource links -- so a single bulk delete fails on the
        first row whose child is still present. Rather than compute depth,
        this deletes the current leaves and repeats: the set shrinks by at
        least one level each pass, so it terminates in tree-depth passes.

        The bound is not decoration. A cycle cannot exist -- `move_project`
        refuses one -- but a spin here would hang a delete request rather than
        fail it, and a loop whose termination depends on an invariant enforced
        somewhere else should say so out loud when the invariant breaks.
        """
        await conn.execute(
            "DELETE FROM canonical_project_resources WHERE workspace_id = ?",
            (workspace_id,),
        )
        await conn.execute(
            "DELETE FROM canonical_project_memberships WHERE workspace_id = ?",
            (workspace_id,),
        )
        for _ in range(_MAX_PURGE_PASSES):
            cursor = await conn.execute(
                """DELETE FROM canonical_projects
                    WHERE workspace_id = ?
                      AND project_id NOT IN (
                          SELECT parent_project_id
                            FROM canonical_projects
                           WHERE workspace_id = ?
                             AND parent_project_id IS NOT NULL)""",
                (workspace_id, workspace_id),
            )
            if cursor.rowcount == 0:
                return
        msg = (
            f"Project tree for workspace {workspace_id} did not drain in "
            f"{_MAX_PURGE_PASSES} passes; it is deeper than that or cyclic"
        )
        raise ProjectIntegrityError(msg)

    async def create_root(self, workspace_id: str) -> Project:
        """Create or return the Workspace's durable Root Project, in a transaction of its own."""

        async with self.transaction() as conn:
            return await self.create_root_in(conn, workspace_id)

    async def create_root_in(self, conn: aiosqlite.Connection, workspace_id: str) -> Project:
        """Create or return the Workspace's durable Root Project inside the caller's transaction.

        `INSERT OR IGNORE` against the partial unique index and a read back on
        the same connection, both under the caller's `BEGIN IMMEDIATE`, so the
        existence check cannot race a second writer.

        The Workspace itself is verified on this connection first (#37). Under
        `BEGIN IMMEDIATE` SQLite has one writer, so the answer is the
        transaction's own: a Workspace deleted by a committed transaction is
        already gone when this one begins, and one deleted concurrently waits
        for this transaction to commit first. A database where the Workspace
        authority was never provisioned — no `canonical_workspaces` table —
        keeps the pre-#37 behaviour: there is no authority to ask yet, and the
        container provisions it before the first admission. Once provisioned,
        the table exists forever, so the fence covers every deployment that
        has ever created a Workspace.
        """

        if not workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty string")
        if await self._workspace_row(conn, workspace_id) is False:
            # False, not None: None means the authority was never provisioned
            # on this database (keep the pre-#37 behaviour); False means it
            # was provisioned and the row is genuinely absent — refuse.
            from maistro.workspaces.model import WorkspaceNotFound

            raise WorkspaceNotFound(workspace_id)
        root = Project(
            workspace_id=workspace_id,
            name="Root",
            parent_project_id=None,
            is_root=True,
        )
        await conn.execute(
            """INSERT OR IGNORE INTO canonical_projects
               (project_id, workspace_id, parent_project_id, is_root, payload)
               VALUES (?, ?, NULL, 1, ?)""",
            (root.project_id, root.workspace_id, root.model_dump_json()),
        )
        return await self.root_for_workspace(workspace_id)

    @staticmethod
    async def _workspace_row(conn: aiosqlite.Connection, workspace_id: str) -> bool | None:
        """Whether the canonical Workspace row exists, or None while unknown.

        None is the not-provisioned answer: the `canonical_workspaces` table
        itself is absent, so this database has never owned a Workspace and
        there is no authority to consult. A missing *row* on a provisioned
        database is a real negative and refuses the write.
        """
        import sqlite3

        try:
            async with conn.execute(
                "SELECT 1 FROM canonical_workspaces WHERE workspace_id = ?",
                (workspace_id,),
            ) as cursor:
                row = await cursor.fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table: canonical_workspaces" in str(exc):
                return None
            raise
        return row is not None

    async def root_for_workspace(
        self, workspace_id: str, *, principal_id: str | None = None
    ) -> Project:
        """Return the canonical Root Project for a Workspace."""

        root = await self._root_or_none(workspace_id)
        if root is None:
            raise ProjectNotFound(f"Root Project for Workspace {workspace_id!r}")
        if principal_id is not None:
            await self._authorize_view(root.project_id, principal_id)
        return root

    async def create(
        self,
        *,
        workspace_id: str,
        parent_project_id: str,
        name: str,
        defaults: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        principal_id: str | None = None,
    ) -> Project:
        """Persist a child Project beneath a same-Workspace parent."""

        parent = await self._authorize_administer(parent_project_id, principal_id)
        if parent.workspace_id != workspace_id:
            raise ProjectIntegrityError("Project parent must belong to the same Workspace")
        project = Project(
            workspace_id=workspace_id,
            name=name,
            parent_project_id=parent_project_id,
            defaults=dict(defaults or {}),
            metadata=dict(metadata or {}),
        )
        async with self._serialized_write():
            parent = await self._require(parent_project_id)
            await self._require_project_administer_on(self._conn, parent, principal_id)
            if parent.workspace_id != workspace_id:
                raise ProjectIntegrityError("Project parent must belong to the same Workspace")
            await self._conn.execute(
                """INSERT INTO canonical_projects
                   (project_id, workspace_id, parent_project_id, is_root, payload)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    project.project_id,
                    project.workspace_id,
                    project.parent_project_id,
                    int(project.is_root),
                    project.model_dump_json(),
                ),
            )
        return project

    async def get(self, project_id: str, *, principal_id: str | None = None) -> Project | None:
        """Load a Project by ID, or return ``None`` when absent."""

        row = await self._fetchone(
            "SELECT payload FROM canonical_projects WHERE project_id = ?",
            (project_id,),
        )
        if row is None:
            return None
        project = Project.model_validate_json(row[0])
        if principal_id is not None:
            await self._require_project_view(project, principal_id)
        return project

    async def lineage(self, project_id: str, *, principal_id: str | None = None) -> list[Project]:
        """Load validated ancestry ordered from Root Project to target."""

        current = await self._authorize_view(project_id, principal_id)
        workspace_id = current.workspace_id
        lineage: list[Project] = []
        seen: set[str] = set()

        while True:
            if current.project_id in seen:
                raise ProjectIntegrityError("Project tree contains a cycle")
            if current.workspace_id != workspace_id:
                raise ProjectIntegrityError("Project ancestry crossed a Workspace boundary")
            seen.add(current.project_id)
            lineage.append(current)
            if current.is_root:
                break
            if current.parent_project_id is None:
                raise ProjectIntegrityError("non-root Project lost its parent")
            current = await self._require(current.parent_project_id)

        lineage.reverse()
        return lineage

    async def list_children(
        self, project_id: str, *, principal_id: str | None = None
    ) -> list[Project]:
        """Load the target Project's direct children in stable order."""

        await self._authorize_view(project_id, principal_id)
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_projects WHERE parent_project_id = ?",
            (project_id,),
        )
        rows = await cursor.fetchall()
        children = [Project.model_validate_json(row[0]) for row in rows]
        children.sort(key=lambda item: (item.created_at, item.project_id))
        return children

    async def move_project(
        self,
        project_id: str,
        *,
        parent_project_id: str,
        principal_id: str | None = None,
    ) -> Project:
        """Move a non-root Project without crossing Workspaces or forming a cycle.

        Serializes the ancestry check and the reparent write as one SQLite
        write-critical section (#1147). Two concurrent moves such as A under B
        and B under A could otherwise both read the pre-move tree, both pass
        the cycle check, and both commit -- leaving a cycle `lineage()` can
        never resolve again. `asyncio.Lock` orders same-process callers;
        `BEGIN IMMEDIATE` takes SQLite's write lock before the read, which is
        what a second process sharing this file actually needs.

        Authority is re-decided inside that same critical section: the
        pre-lock `_authorize_administer` is only the fast refusal, and an
        administer grant revoked between it and the `BEGIN IMMEDIATE` still
        let the move complete (#1150's acting-principal write race, closed
        for #38).
        """
        await self._authorize_administer(project_id, principal_id)
        async with self._serialized_write():
            project = await self._require(project_id)
            if project.is_root:
                raise ProjectIntegrityError("Root Project cannot be moved")
            parent = await self._require(parent_project_id)
            if parent.workspace_id != project.workspace_id:
                raise ProjectIntegrityError("Project cannot move across Workspaces")
            if parent.project_id == project.project_id:
                raise ProjectIntegrityError("Project cannot be its own parent")
            await self._require_project_administer_on(self._conn, project, principal_id)
            ancestor_ids = {item.project_id for item in await self.lineage(parent_project_id)}
            if project.project_id in ancestor_ids:
                raise ProjectIntegrityError("Project move would create a cycle")

            updated = project.model_copy(
                update={
                    "parent_project_id": parent_project_id,
                    "updated_at": datetime.now(UTC),
                }
            )
            await self._conn.execute(
                """UPDATE canonical_projects
                   SET parent_project_id = ?, payload = ?
                   WHERE project_id = ?""",
                (updated.parent_project_id, updated.model_dump_json(), updated.project_id),
            )
        return updated

    async def rename_project(
        self,
        project_id: str,
        *,
        name: str,
        principal_id: str | None = None,
    ) -> Project:
        """Rename a non-root Project, writing the renamed payload atomically.

        Authorization is resolved before the write section, matching
        `move_project`; the rename itself is a single-row payload update, so
        the write-critical section keeps it serialized against the tree
        mutations that share this connection's lock (#1147).
        """

        await self._authorize_administer(project_id, principal_id)
        async with self._serialized_write():
            project = await self._require(project_id)
            await self._require_project_administer_on(self._conn, project, principal_id)
            if project.is_root:
                raise ProjectIntegrityError("Root Project cannot be renamed")
            updated = project.model_copy(
                deep=True,
                update={"name": name, "updated_at": datetime.now(UTC)},
            )
            await self._conn.execute(
                """UPDATE canonical_projects
                   SET payload = ?
                   WHERE project_id = ?""",
                (updated.model_dump_json(), updated.project_id),
            )
        return updated

    async def update_defaults(
        self,
        project_id: str,
        *,
        defaults: dict[str, Any],
        principal_id: str | None = None,
    ) -> Project:
        """Replace a Project's defaults and persist its update timestamp."""

        await self._authorize_administer(project_id, principal_id)
        async with self._serialized_write():
            project = await self._require(project_id)
            await self._require_project_administer_on(self._conn, project, principal_id)
            updated = project.model_copy(
                deep=True,
                update={"defaults": dict(defaults), "updated_at": datetime.now(UTC)},
            )
            await self._conn.execute(
                """UPDATE canonical_projects
                   SET parent_project_id = ?, payload = ?
                   WHERE project_id = ?""",
                (updated.parent_project_id, updated.model_dump_json(), updated.project_id),
            )
        return updated

    async def delete(self, project_id: str, *, principal_id: str | None = None) -> None:
        """Delete an empty non-root Project while retaining integrity checks.

        Every refusal shares the write-critical section with the DELETE, the
        Run-ownership one included (#38): the check and the deletion are one
        check-then-act pair over tables another store on this connection
        writes, and a `create_run` committing between an unlocked check and a
        locked DELETE left a Run filed under a Project that no longer existed
        -- the M1-A2 review's orphaned-Run interleaving. Inside the section the
        pair is atomic against every writer that takes the same per-connection
        lock; `BEGIN IMMEDIATE` holds SQLite's write lock before the reads, so
        a second process's `create_run` -- which opens its own transaction
        before its scope validation -- serializes the same way.
        """

        await self._authorize_administer(project_id, principal_id)
        async with self._serialized_write():
            project = await self._require(project_id)
            await self._require_project_administer_on(self._conn, project, principal_id)
            if project.is_root:
                raise ProjectIntegrityError("Root Project cannot be deleted")
            if await self._exists(
                "SELECT 1 FROM canonical_projects WHERE parent_project_id = ? LIMIT 1",
                (project_id,),
            ):
                raise ProjectNotEmpty("Project has child Projects")
            if await self._exists(
                "SELECT 1 FROM canonical_project_resources WHERE project_id = ? LIMIT 1",
                (project_id,),
            ):
                raise ProjectNotEmpty("Project has scoped resources")
            if await self._exists(
                "SELECT 1 FROM canonical_project_memberships WHERE project_id = ? LIMIT 1",
                (project_id,),
            ):
                raise ProjectNotEmpty("Project has ProjectMembership records")
            # The Run tables belong to `runs.sqlite_store`, so this store asks
            # rather than joining: deleting a Project out from under its Run
            # history is the rule, and only the Run store can answer whether it
            # applies. PostgreSQL expresses the same rule as a foreign key.
            if self._owns_runs is not None and await self._owns_runs(project_id):
                raise ProjectNotEmpty("Project has canonical Runs")
            await self._conn.execute(
                "DELETE FROM canonical_projects WHERE project_id = ?",
                (project_id,),
            )

    async def resolve_creation_defaults(
        self,
        project_id: str,
        *,
        workspace_defaults: dict[str, Any] | None = None,
        persona_defaults: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Merge creation defaults in Workspace, Persona, then lineage order."""

        resolved = dict(workspace_defaults or {})
        resolved.update(persona_defaults or {})
        for project in await self.lineage(project_id):
            resolved.update(project.defaults)
        return resolved

    async def set_membership(
        self,
        membership: ProjectMembership,
        *,
        principal_id: str | None = None,
    ) -> ProjectMembership:
        """Create or update the one canonical membership per (project, principal).

        Keyed on `(project_id, principal_id)`, carrying the prior row's
        `membership_id` and `created_at` forward on an update rather than
        minting a second, independent grant (#1148). Locked the same way
        `move_project` is: the read that decides what to preserve must be
        atomic with the write. A supplied ``principal_id`` is the acting
        principal whose membership-write authority is enforced (#1150); this
        replacement upsert requires ADMINISTER, while `merge_membership`
        takes the delegable-add path.
        """
        project = await self._authorize_membership_write(membership, principal_id, replacement=True)
        if project.workspace_id != membership.workspace_id:
            raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
        async with self._serialized_write():
            project = await self._require(membership.project_id)
            await self._authorize_membership_write(membership, principal_id, replacement=True)
            if project.workspace_id != membership.workspace_id:
                raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
            existing = await self._membership_or_none(
                membership.project_id, membership.principal_id
            )
            updated = membership.model_copy(
                update={
                    "membership_id": (
                        existing.membership_id if existing else membership.membership_id
                    ),
                    "created_at": existing.created_at if existing else membership.created_at,
                    "updated_at": datetime.now(UTC),
                }
            )
            await self._conn.execute(
                """INSERT INTO canonical_project_memberships
                   (project_id, principal_id, workspace_id, membership_id, payload)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(project_id, principal_id) DO UPDATE SET
                     workspace_id = excluded.workspace_id,
                     membership_id = excluded.membership_id,
                     payload = excluded.payload""",
                (
                    updated.project_id,
                    updated.principal_id,
                    updated.workspace_id,
                    updated.membership_id,
                    updated.model_dump_json(),
                ),
            )
        return updated

    async def merge_membership(
        self,
        membership: ProjectMembership,
        *,
        principal_id: str | None = None,
    ) -> ProjectMembership:
        """Merge a delegated re-grant into the canonical row atomically.

        Locked the same way `set_membership` is: the read that decides what
        to preserve and the write that stores it share one `_serialized_write`
        critical section, so an owner's `remove_membership` either commits
        entirely before it (leaving no row to preserve -- no resurrection of
        revoked grants) or is ordered after it (#1148). A supplied
        ``principal_id`` is the acting principal whose membership-write
        authority (owner, or a delegable grant) is enforced (#1150).
        """
        project = await self._authorize_membership_write(
            membership, principal_id, replacement=False
        )
        if project.workspace_id != membership.workspace_id:
            raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
        async with self._serialized_write():
            project = await self._require(membership.project_id)
            await self._authorize_membership_write(membership, principal_id, replacement=False)
            if project.workspace_id != membership.workspace_id:
                raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
            existing = await self._membership_or_none(
                membership.project_id, membership.principal_id
            )
            if existing is None:
                updated = membership.model_copy(update={"updated_at": datetime.now(UTC)})
            else:
                updated = membership.model_copy(
                    update={
                        "membership_id": existing.membership_id,
                        "created_at": existing.created_at,
                        "role": existing.role,
                        "grants": existing.grants | membership.grants,
                        "denies": existing.denies,
                        "delegable_grants": (
                            existing.delegable_grants | membership.delegable_grants
                        ),
                        "updated_at": datetime.now(UTC),
                    }
                )
            await self._conn.execute(
                """INSERT INTO canonical_project_memberships
                   (project_id, principal_id, workspace_id, membership_id, payload)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(project_id, principal_id) DO UPDATE SET
                     workspace_id = excluded.workspace_id,
                     membership_id = excluded.membership_id,
                     payload = excluded.payload""",
                (
                    updated.project_id,
                    updated.principal_id,
                    updated.workspace_id,
                    updated.membership_id,
                    updated.model_dump_json(),
                ),
            )
        return updated

    async def memberships_for(
        self,
        project_id: str,
        *,
        principal_id: str | None = None,
        acting_principal_id: str | None = None,
    ) -> list[ProjectMembership]:
        """Load memberships at one Project, optionally for one principal."""

        await self._authorize_view(project_id, acting_principal_id)
        sql = "SELECT payload FROM canonical_project_memberships WHERE project_id = ?"
        params: tuple[str, ...] = (project_id,)
        if principal_id is not None:
            sql += " AND principal_id = ?"
            params = (project_id, principal_id)
        cursor = await self._conn.execute(sql, params)
        rows = await cursor.fetchall()
        memberships = [ProjectMembership.model_validate_json(row[0]) for row in rows]
        memberships.sort(key=lambda item: (item.created_at, item.membership_id))
        return memberships

    async def remove_membership(
        self,
        project_id: str,
        *,
        principal_id: str,
        acting_principal_id: str | None = None,
    ) -> None:
        """Revoke a principal's membership at one Project, if any exists."""

        await self._authorize_administer(project_id, acting_principal_id)
        async with self._serialized_write():
            project = await self._require(project_id)
            await self._require_project_administer_on(self._conn, project, acting_principal_id)
            await self._conn.execute(
                """DELETE FROM canonical_project_memberships
                   WHERE project_id = ? AND principal_id = ?""",
                (project_id, principal_id),
            )

    async def put_resource(
        self, resource: ProjectScopedResource, *, principal_id: str | None = None
    ) -> ProjectScopedResource:
        """Upsert a Project resource without allowing cross-Workspace reuse."""

        project = await self._authorize_administer(resource.project_id, principal_id)
        if project.workspace_id != resource.workspace_id:
            raise ProjectIntegrityError("resource Workspace does not match Project")
        async with self._serialized_write():
            project = await self._require(resource.project_id)
            await self._require_project_administer_on(self._conn, project, principal_id)
            if project.workspace_id != resource.workspace_id:
                raise ProjectIntegrityError("resource Workspace does not match Project")
            existing = await self._resource_or_none(resource.resource_id)
            if existing is not None and existing.workspace_id != resource.workspace_id:
                raise ProjectIntegrityError("resource identity cannot cross Workspaces")
            await self._conn.execute(
                """INSERT INTO canonical_project_resources
                   (resource_id, workspace_id, project_id, resource_type, payload)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(resource_id) DO UPDATE SET
                     workspace_id = excluded.workspace_id,
                     project_id = excluded.project_id,
                     resource_type = excluded.resource_type,
                     payload = excluded.payload""",
                (
                    resource.resource_id,
                    resource.workspace_id,
                    resource.project_id,
                    resource.resource_type,
                    resource.model_dump_json(),
                ),
            )
        return resource

    async def visible_resources(
        self,
        project_id: str,
        *,
        resource_type: str | None = None,
        principal_id: str | None = None,
    ) -> list[ProjectScopedResource]:
        """Load resources owned by the target Project or its ancestors."""

        lineage = await self.lineage(project_id, principal_id=principal_id)
        project_ids = {project.project_id for project in lineage}
        workspace_id = lineage[-1].workspace_id
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_project_resources WHERE workspace_id = ?",
            (workspace_id,),
        )
        rows = await cursor.fetchall()
        resources = [ProjectScopedResource.model_validate_json(row[0]) for row in rows]
        visible = [
            resource
            for resource in resources
            if resource.project_id in project_ids
            and (resource_type is None or resource.resource_type == resource_type)
        ]
        visible.sort(key=lambda item: (item.resource_type, item.resource_id))
        return visible

    async def validate_required_resources(
        self,
        project_id: str,
        resource_ids: set[str],
    ) -> None:
        """Reject resource IDs outside the target Project's visible ancestry."""

        visible = {resource.resource_id for resource in await self.visible_resources(project_id)}
        missing = sorted(resource_ids - visible)
        if missing:
            raise ProjectScopeDenied(
                f"destination Project cannot see required resources: {', '.join(missing)}"
            )

    async def _insert_project(self, project: Project) -> None:
        async with self._serialized_write():
            await self._conn.execute(
                """INSERT INTO canonical_projects
                   (project_id, workspace_id, parent_project_id, is_root, payload)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    project.project_id,
                    project.workspace_id,
                    project.parent_project_id,
                    int(project.is_root),
                    project.model_dump_json(),
                ),
            )

    async def _update_project(self, project: Project) -> None:
        async with self._serialized_write():
            await self._conn.execute(
                """UPDATE canonical_projects
                   SET parent_project_id = ?, payload = ?
                   WHERE project_id = ?""",
                (project.parent_project_id, project.model_dump_json(), project.project_id),
            )

    async def _root_or_none(self, workspace_id: str) -> Project | None:
        row = await self._fetchone(
            "SELECT payload FROM canonical_projects WHERE workspace_id = ? AND is_root = 1",
            (workspace_id,),
        )
        return Project.model_validate_json(row[0]) if row is not None else None

    async def _membership_or_none(
        self, project_id: str, principal_id: str
    ) -> ProjectMembership | None:
        row = await self._fetchone(
            """SELECT payload FROM canonical_project_memberships
               WHERE project_id = ? AND principal_id = ?""",
            (project_id, principal_id),
        )
        return ProjectMembership.model_validate_json(row[0]) if row is not None else None

    async def _resource_or_none(self, resource_id: str) -> ProjectScopedResource | None:
        row = await self._fetchone(
            "SELECT payload FROM canonical_project_resources WHERE resource_id = ?",
            (resource_id,),
        )
        return ProjectScopedResource.model_validate_json(row[0]) if row is not None else None

    async def _require(self, project_id: str) -> Project:
        project = await self.get(project_id)
        if project is None:
            raise ProjectNotFound(project_id)
        return project

    async def _exists(self, sql: str, params: tuple[str, ...]) -> bool:
        return await self._fetchone(sql, params) is not None

    async def _fetchone(
        self,
        sql: str,
        params: tuple[str, ...],
    ) -> tuple[Any, ...] | None:
        cursor = await self._conn.execute(sql, params)
        row = await cursor.fetchone()
        return tuple(row) if row is not None else None


__all__ = ["SqliteProjectScopeStore"]
