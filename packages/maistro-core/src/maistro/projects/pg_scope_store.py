"""PostgreSQL persistence for the canonical Workspace Project scope tree (#132).

The durable twin of `sqlite_scope_store.py`, against the system of record
ADR-082226-5104 names. Same protocol, same integrity rules, same errors — the
conformance suite runs one set of bodies against both, because "implements the
same protocol as" being a docstring rather than a test is how `PgStrikeTracker`
came to be unusable (#134).

What differs is not the SQL but the concurrency. SQLite serialises writers at
the database, so `create_root`'s read-then-insert cannot race. PostgreSQL does
not, so the partial unique index on `is_root` is the primary defence here rather
than a backstop: two callers can both see no root, and only one can insert one.

Payloads are JSONB and come back as dicts, because the pool registers a JSON
codec (`maistro.persistence._register_json_codecs`). That is why this reads
`model_validate` where the SQLite store reads `model_validate_json`.

This store also satisfies `TransactionalProjectScopeStore` (#1121):
`transaction()` acquires a connection from the pool and opens a transaction on
it, and `create_root_in` / `purge_workspace_in` issue their statements on a
connection the caller holds. `PgWorkspaceStore` writes the Workspace row, the
owner membership and the Root Project on one such connection, so a crash
between them can no longer leave half a Workspace behind. `create_root` and
`purge_workspace` are those methods inside a `transaction()` of their own.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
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

if TYPE_CHECKING:
    from maistro.workspaces.store import WorkspaceStore
from maistro.runs.evidence_json import json_of, model_of

#: Passes the leaf-first Project purge may take before it gives up. A Workspace
#: tree deeper than this is pathological, and a loop that cannot terminate is
#: worse than one that refuses.
_MAX_PURGE_PASSES = 64

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg


class PgProjectScopeStore:
    """Durable Project tree, membership, defaults, and scoped-resource store."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool
        self._workspace_store: WorkspaceStore | None = None

    def bind_workspace_store(self, workspace_store: WorkspaceStore) -> None:
        self._workspace_store = workspace_store

    async def _require_project_view(self, project: Project, principal_id: str) -> None:
        from maistro.workspaces.store_boundary import is_blank_principal, require_project_view

        workspace_store = self._workspace_store
        if workspace_store is None:
            raise ProjectScopeDenied("Project not found")
        if is_blank_principal(principal_id):
            raise ProjectScopeDenied("Project not found")
        await require_project_view(project, workspace_store, principal_id)

    async def _require_project_view_on(
        self, conn: Any, project: Project, principal_id: str
    ) -> None:
        from maistro.workspaces.authorization import (
            WorkspaceAction,
            WorkspaceAuthorizationDenied,
        )
        from maistro.workspaces.model import WorkspaceNotFound
        from maistro.workspaces.store_boundary import (
            is_blank_principal,
            require_workspace_action_on,
        )

        workspace_store = self._workspace_store
        if workspace_store is None:
            raise ProjectScopeDenied("Project not found")
        if is_blank_principal(principal_id):
            raise ProjectScopeDenied("Project not found")
        try:
            await require_workspace_action_on(
                workspace_store,
                conn,
                project.workspace_id,
                principal_id,
                WorkspaceAction.VIEW,
            )
        except (WorkspaceAuthorizationDenied, WorkspaceNotFound) as exc:
            raise ProjectScopeDenied("Project not found") from exc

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
        self, conn: Any, project: Project, principal_id: str | None
    ) -> None:
        """Re-decide ADMINISTER for a Project write on the writing connection.

        The pre-write `_authorize_administer` is a fast refusal, not the
        decision: an administer grant revoked between it and the write's lock
        still let the write through, because the check had answered about a
        roster that had already changed (#1150). Re-asking on the connection
        that holds the lock — through `require_project_administer_on`, so the
        rule is still the one `WorkspaceAuthorizer` applies — serialises the
        read that decides with the revocation it races. ``None`` stays the
        internal/system shape.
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
        self,
        membership: ProjectMembership,
        principal_id: str | None,
        *,
        replacement: bool,
        conn: Any = None,
    ) -> Project:
        if conn is None:
            project = await self._authorize_view(membership.project_id, principal_id)
        else:
            try:
                project = await self._require(membership.project_id, conn=conn)
            except ProjectNotFound:
                if principal_id is None:
                    raise
                raise ProjectScopeDenied("Project not found") from None
            if principal_id is not None:
                await self._require_project_view_on(conn, project, principal_id)
        if principal_id is not None and self._workspace_store is not None:
            if conn is None:
                from maistro.projects.authorization import authorize_membership_write

                await authorize_membership_write(
                    self,
                    project=project,
                    workspace_store=self._workspace_store,
                    membership=membership,
                    principal_id=principal_id,
                    replacement=replacement,
                )
            else:
                await self._authorize_membership_write_on(
                    conn,
                    project=project,
                    membership=membership,
                    principal_id=principal_id,
                    replacement=replacement,
                )
        return project

    async def _memberships_on(
        self, conn: Any, project_id: str, *, principal_id: str
    ) -> list[ProjectMembership]:
        rows = await conn.fetch(
            """SELECT payload FROM canonical_project_memberships
               WHERE project_id = $1 AND principal_id = $2""",
            project_id,
            principal_id,
        )
        return [model_of(ProjectMembership, row["payload"]) for row in rows]

    async def _authorize_membership_write_on(
        self,
        conn: Any,
        *,
        project: Project,
        membership: ProjectMembership,
        principal_id: str,
        replacement: bool,
    ) -> None:
        """Re-decide a membership write on the connection that holds the lock."""
        from maistro.projects.authorization import EffectiveAuthorization
        from maistro.workspaces.store_boundary import is_blank_principal

        if is_blank_principal(principal_id):
            raise ProjectScopeDenied("Project not found")
        try:
            await self._require_project_administer_on(conn, project, principal_id)
            return
        except ProjectScopeDenied:
            pass
        if replacement or membership.denies:
            raise ProjectScopeDenied("Project not found")

        grants: set[str] = set()
        denies: set[str] = set()
        delegable: set[str] = set()
        for ancestor in await self._lineage(membership.project_id, conn=conn):
            for held in await self._memberships_on(
                conn, ancestor.project_id, principal_id=principal_id
            ):
                grants.update(held.grants)
                denies.update(held.denies)
                delegable.update(held.delegable_grants)
        effective = EffectiveAuthorization(
            grants=frozenset(grants - denies),
            denies=frozenset(denies),
            delegable_grants=frozenset(delegable.intersection(grants - denies)),
        )
        for action in sorted(membership.grants | membership.delegable_grants):
            if not effective.can_delegate(action):
                raise ProjectScopeDenied("Project not found")

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Any]:
        """One pooled connection with a transaction open on it.

        The handle `TransactionalProjectScopeStore` names: a Workspace store on
        the same pool writes its own rows on the yielded connection and passes
        it to `create_root_in` / `purge_workspace_in`, so both stores' rows
        commit or roll back as one (#1121).
        """
        async with self._pool.acquire() as conn, conn.transaction():
            yield conn

    async def purge_workspace(self, workspace_id: str) -> None:
        """Tear down every Project row this Workspace owns, in a transaction of its own."""
        async with self.transaction() as conn:
            await self.purge_workspace_in(conn, workspace_id)

    async def purge_workspace_in(self, conn: Any, workspace_id: str) -> None:
        """Tear down every Project row this Workspace owns, on the caller's connection.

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
            "DELETE FROM canonical_project_resources WHERE workspace_id = $1",
            workspace_id,
        )
        await conn.execute(
            "DELETE FROM canonical_project_memberships WHERE workspace_id = $1",
            workspace_id,
        )
        for _ in range(_MAX_PURGE_PASSES):
            status = await conn.execute(
                """DELETE FROM canonical_projects
                    WHERE workspace_id = $1
                      AND project_id NOT IN (
                          SELECT parent_project_id
                            FROM canonical_projects
                           WHERE workspace_id = $1
                             AND parent_project_id IS NOT NULL)""",
                workspace_id,
            )
            if status.endswith(" 0"):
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

    async def create_root_in(self, conn: Any, workspace_id: str) -> Project:
        """Create or return the Workspace's durable Root Project on the caller's connection.

        `ON CONFLICT DO NOTHING` against the partial unique index, then read
        back on the same connection. Checking first and inserting second would
        let two concurrent callers both find no root and both try to create
        one — the loser gets a unique violation rather than the root that now
        exists.

        The Workspace itself is verified on this connection first, under its
        own row lock (#37): `SELECT ... FOR UPDATE` is the serialization point
        `PgWorkspaceStore.delete` also takes, so a delete and an admission
        order against each other instead of racing — an admission either
        commits while the Workspace row still exists (the delete then purges
        the root with everything else) or finds the row gone and refuses
        before the insert, leaving zero rows. The `canonical_projects` →
        `canonical_workspaces` foreign key backs the same fence for any
        write that bypasses this method.
        """
        if not workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty string")
        from maistro.workspaces.model import WorkspaceNotFound

        exists = await conn.fetchval(
            "SELECT 1 FROM canonical_workspaces WHERE workspace_id = $1 FOR UPDATE",
            workspace_id,
        )
        if exists is None:
            raise WorkspaceNotFound(workspace_id)
        root = Project(
            workspace_id=workspace_id,
            name="Root",
            parent_project_id=None,
            is_root=True,
        )
        await conn.execute(
            """INSERT INTO canonical_projects
               (project_id, workspace_id, parent_project_id, is_root, payload)
               VALUES ($1, $2, NULL, TRUE, $3::text::jsonb)
               ON CONFLICT DO NOTHING""",
            root.project_id,
            root.workspace_id,
            json_of(root),
        )
        # Read back inside the transaction: a read on another pooled
        # connection would not see an uncommitted insert.
        written = await self._root_or_none(workspace_id, conn=conn)
        if written is None:
            raise ProjectNotFound(f"Root Project for Workspace {workspace_id!r}")
        return written

    async def root_for_workspace(
        self, workspace_id: str, *, principal_id: str | None = None
    ) -> Project:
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
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await self._payload(
                "SELECT payload FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                parent_project_id,
                conn=conn,
            )
            if locked is None:
                raise ProjectNotFound(parent_project_id)
            parent = model_of(Project, locked)
            await self._require_project_administer_on(conn, parent, principal_id)
            if parent.workspace_id != workspace_id:
                raise ProjectIntegrityError("Project parent must belong to the same Workspace")
            await conn.execute(
                """INSERT INTO canonical_projects
                   (project_id, workspace_id, parent_project_id, is_root, payload)
                   VALUES ($1, $2, $3, FALSE, $4::text::jsonb)""",
                project.project_id,
                project.workspace_id,
                project.parent_project_id,
                json_of(project),
            )
        return project

    async def get(self, project_id: str, *, principal_id: str | None = None) -> Project | None:
        payload = await self._payload(
            "SELECT payload FROM canonical_projects WHERE project_id = $1", project_id
        )
        if payload is None:
            return None
        project = model_of(Project, payload)
        if principal_id is not None:
            await self._require_project_view(project, principal_id)
        return project

    async def lineage(self, project_id: str, *, principal_id: str | None = None) -> list[Project]:
        await self._authorize_view(project_id, principal_id)
        return await self._lineage(project_id)

    async def _lineage(self, project_id: str, *, conn: Any = None) -> list[Project]:
        """Root-first ancestry, optionally inside a caller's transaction.

        `move_project` walks this while holding a lock it must not release, so
        the walk has to be able to run on the caller's connection rather than
        checking a row back out of the pool.
        """
        current = await self._require(project_id, conn=conn)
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
            current = await self._require(current.parent_project_id, conn=conn)

        lineage.reverse()
        return lineage

    async def list_children(
        self, project_id: str, *, principal_id: str | None = None
    ) -> list[Project]:
        await self._authorize_view(project_id, principal_id)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT payload FROM canonical_projects WHERE parent_project_id = $1",
                project_id,
            )
        children = [model_of(Project, row["payload"]) for row in rows]
        # Sorted in Python, not SQL: the ordering keys live inside the payload,
        # and an ORDER BY over JSONB extraction would be a different comparison
        # than the SQLite store's — the point of the conformance suite is that
        # they agree.
        children.sort(key=lambda item: (item.created_at, item.project_id))
        return children

    async def move_project(
        self,
        project_id: str,
        *,
        parent_project_id: str,
        principal_id: str | None = None,
    ) -> Project:
        project = await self._authorize_administer(project_id, principal_id)
        if project.is_root:
            raise ProjectIntegrityError("Root Project cannot be moved")
        parent = await self._require(parent_project_id)
        if parent.workspace_id != project.workspace_id:
            raise ProjectIntegrityError("Project cannot move across Workspaces")
        if parent.project_id == project.project_id:
            raise ProjectIntegrityError("Project cannot be its own parent")
        # Check and write under one lock on the Workspace's Projects. Two
        # callers concurrently moving A under B and B under A both observed the
        # original tree, both passed, and both wrote — leaving a cycle that
        # makes `lineage()` and every resolution built on it raise for good.
        # Locking the whole Workspace serialises moves rather than trying to
        # lock the particular rows a lineage walk will visit, which is not
        # knowable before the walk.
        #
        # Authority is re-decided under that same lock, on the writing
        # connection: the pre-lock `_authorize_administer` is only the fast
        # refusal, and a grant revoked between it and the lock still let the
        # move complete (#1150's acting-principal write race, closed for #38).
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT project_id FROM canonical_projects WHERE workspace_id = $1 FOR UPDATE",
                project.workspace_id,
            )
            project = await self._require(project_id, conn=conn)
            await self._require_project_administer_on(conn, project, principal_id)
            if project.is_root:
                raise ProjectIntegrityError("Root Project cannot be moved")
            ancestor_ids = {
                item.project_id for item in await self._lineage(parent_project_id, conn=conn)
            }
            if project.project_id in ancestor_ids:
                raise ProjectIntegrityError("Project move would create a cycle")
            updated = project.model_copy(
                update={
                    "parent_project_id": parent_project_id,
                    "updated_at": datetime.now(UTC),
                }
            )
            await self._update_project(updated, conn=conn)
        return updated

    async def rename_project(
        self,
        project_id: str,
        *,
        name: str,
        principal_id: str | None = None,
    ) -> Project:
        """Rename a non-root Project and persist the renamed payload.

        Authorization is checked on the pre-transaction read (a rename cannot
        change what ADMINISTER keys on), but the row is then locked and
        re-read so the payload written is the one that committed last: a
        concurrent move or defaults update can commit between authorization
        and the write, and persisting a payload built from the earlier
        snapshot would silently revert it (#2553).
        """

        project = await self._authorize_administer(project_id, principal_id)
        if project.is_root:
            raise ProjectIntegrityError("Root Project cannot be renamed")
        async with self._pool.acquire() as conn, conn.transaction():
            current = await self._payload(
                "SELECT payload FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                project_id,
                conn=conn,
            )
            if current is None:
                raise ProjectNotFound(project_id)
            project = model_of(Project, current)
            await self._require_project_administer_on(conn, project, principal_id)
            updated = project.model_copy(
                deep=True,
                update={"name": name, "updated_at": datetime.now(UTC)},
            )
            await self._update_project(updated, conn=conn)
        return updated

    async def update_defaults(
        self,
        project_id: str,
        *,
        defaults: dict[str, Any],
        principal_id: str | None = None,
    ) -> Project:
        await self._authorize_administer(project_id, principal_id)
        async with self._pool.acquire() as conn, conn.transaction():
            current = await self._payload(
                "SELECT payload FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                project_id,
                conn=conn,
            )
            if current is None:
                raise ProjectNotFound(project_id)
            project = model_of(Project, current)
            await self._require_project_administer_on(conn, project, principal_id)
            updated = project.model_copy(
                deep=True,
                update={"defaults": dict(defaults), "updated_at": datetime.now(UTC)},
            )
            await self._update_project(updated, conn=conn)
        return updated

    async def delete(self, project_id: str, *, principal_id: str | None = None) -> None:
        project = await self._authorize_administer(project_id, principal_id)
        if project.is_root:
            raise ProjectIntegrityError("Root Project cannot be deleted")
        checks = (
            (
                "SELECT 1 FROM canonical_projects WHERE parent_project_id = $1 LIMIT 1",
                "Project has child Projects",
            ),
            (
                "SELECT 1 FROM canonical_project_resources WHERE project_id = $1 LIMIT 1",
                "Project has scoped resources",
            ),
            (
                "SELECT 1 FROM canonical_project_memberships WHERE project_id = $1 LIMIT 1",
                "Project has ProjectMembership records",
            ),
            # Migration 010's foreign key is what actually stops this; the check
            # is here so the caller gets the rule that refused rather than a
            # constraint name. Without either, deleting a Project left durable
            # Run history pointing at a Project that no longer existed.
            (
                "SELECT 1 FROM canonical_runs WHERE project_id = $1 LIMIT 1",
                "Project has canonical Runs",
            ),
        )
        async with self._pool.acquire() as conn, conn.transaction():
            current = await self._payload(
                "SELECT payload FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                project_id,
                conn=conn,
            )
            if current is None:
                raise ProjectNotFound(project_id)
            project = model_of(Project, current)
            await self._require_project_administer_on(conn, project, principal_id)
            if project.is_root:
                raise ProjectIntegrityError("Root Project cannot be deleted")
            for sql, message in checks:
                if await conn.fetchval(sql, project_id) is not None:
                    raise ProjectNotEmpty(message)
            await conn.execute("DELETE FROM canonical_projects WHERE project_id = $1", project_id)

    async def resolve_creation_defaults(
        self,
        project_id: str,
        *,
        workspace_defaults: dict[str, Any] | None = None,
        persona_defaults: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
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
        minting a second, independent grant (#1148) -- the existing row is
        read under `FOR UPDATE` so the decision of what to preserve is
        atomic with the write. A supplied ``principal_id`` is the acting
        principal whose membership-write authority is enforced (#1150); this
        replacement upsert requires ADMINISTER, while `merge_membership`
        takes the delegable-add path.
        """
        project = await self._authorize_membership_write(membership, principal_id, replacement=True)
        if project.workspace_id != membership.workspace_id:
            raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
        async with self._pool.acquire() as conn, conn.transaction():
            project = await self._require(membership.project_id, conn=conn)
            await conn.execute(
                "SELECT project_id FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                membership.project_id,
            )
            await self._authorize_membership_write(
                membership, principal_id, replacement=True, conn=conn
            )
            if project.workspace_id != membership.workspace_id:
                raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
            existing = await self._membership_or_none(
                membership.project_id, membership.principal_id, conn=conn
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
            # `FOR UPDATE` cannot lock a row that does not exist yet, so two
            # first-time grants for the same (project, principal) can both
            # read `existing=None` and each choose their own membership_id.
            # Reading the row back from the same statement that wrote it,
            # rather than trusting the pre-computed `updated` value, means
            # the returned membership always matches what this call actually
            # persisted -- whichever of the two committed last -- instead of
            # a value the other writer's conflict resolution has already
            # superseded.
            row = await conn.fetchrow(
                """INSERT INTO canonical_project_memberships
                   (project_id, principal_id, workspace_id, membership_id, payload)
                   VALUES ($1, $2, $3, $4, $5::text::jsonb)
                   ON CONFLICT (project_id, principal_id) DO UPDATE SET
                     workspace_id = EXCLUDED.workspace_id,
                     membership_id = EXCLUDED.membership_id,
                     payload = EXCLUDED.payload
                   RETURNING payload""",
                updated.project_id,
                updated.principal_id,
                updated.workspace_id,
                updated.membership_id,
                json_of(updated),
            )
        return model_of(ProjectMembership, row["payload"])

    async def merge_membership(
        self,
        membership: ProjectMembership,
        *,
        principal_id: str | None = None,
    ) -> ProjectMembership:
        """Merge a delegated re-grant into the canonical row atomically.

        The existing row is read under `FOR UPDATE` inside the same
        transaction that writes the merge, so a concurrent owner
        `remove_membership` blocks until this commits (or finds no row left
        to preserve if it commits first) -- an upsert fed by a separately
        read row could resurrect a revoked principal with stale grants
        (#1148). As in `set_membership`, the row is read back from the
        `RETURNING` clause rather than trusting a pre-computed value. A
        supplied ``principal_id`` is the acting principal whose
        membership-write authority is enforced (#1150).
        """
        project = await self._authorize_membership_write(
            membership, principal_id, replacement=False
        )
        if project.workspace_id != membership.workspace_id:
            raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
        async with self._pool.acquire() as conn, conn.transaction():
            project = await self._require(membership.project_id, conn=conn)
            await conn.execute(
                "SELECT project_id FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                membership.project_id,
            )
            await self._authorize_membership_write(
                membership, principal_id, replacement=False, conn=conn
            )
            if project.workspace_id != membership.workspace_id:
                raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
            existing = await self._membership_or_none(
                membership.project_id, membership.principal_id, conn=conn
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
            row = await conn.fetchrow(
                """INSERT INTO canonical_project_memberships
                   (project_id, principal_id, workspace_id, membership_id, payload)
                   VALUES ($1, $2, $3, $4, $5::text::jsonb)
                   ON CONFLICT (project_id, principal_id) DO UPDATE SET
                     workspace_id = EXCLUDED.workspace_id,
                     membership_id = EXCLUDED.membership_id,
                     payload = EXCLUDED.payload
                   RETURNING payload""",
                updated.project_id,
                updated.principal_id,
                updated.workspace_id,
                updated.membership_id,
                json_of(updated),
            )
        return model_of(ProjectMembership, row["payload"])

    async def remove_membership(
        self,
        project_id: str,
        *,
        principal_id: str,
        acting_principal_id: str | None = None,
    ) -> None:
        """Revoke a principal's membership at one Project, if any exists."""

        await self._authorize_administer(project_id, acting_principal_id)
        async with self._pool.acquire() as conn, conn.transaction():
            current = await self._payload(
                "SELECT payload FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                project_id,
                conn=conn,
            )
            if current is None:
                raise ProjectNotFound(project_id)
            await self._require_project_administer_on(
                conn, model_of(Project, current), acting_principal_id
            )
            await conn.execute(
                """DELETE FROM canonical_project_memberships
                   WHERE project_id = $1 AND principal_id = $2""",
                project_id,
                principal_id,
            )

    async def memberships_for(
        self,
        project_id: str,
        *,
        principal_id: str | None = None,
        acting_principal_id: str | None = None,
    ) -> list[ProjectMembership]:
        await self._authorize_view(project_id, acting_principal_id)
        sql = "SELECT payload FROM canonical_project_memberships WHERE project_id = $1"
        params: tuple[str, ...] = (project_id,)
        if principal_id is not None:
            sql += " AND principal_id = $2"
            params = (project_id, principal_id)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        memberships = [model_of(ProjectMembership, row["payload"]) for row in rows]
        memberships.sort(key=lambda item: (item.created_at, item.membership_id))
        return memberships

    async def put_resource(
        self, resource: ProjectScopedResource, *, principal_id: str | None = None
    ) -> ProjectScopedResource:
        project = await self._authorize_administer(resource.project_id, principal_id)
        if project.workspace_id != resource.workspace_id:
            raise ProjectIntegrityError("resource Workspace does not match Project")
        # The Workspace guard is in the conflict clause, not only in a check
        # before it. Two Workspaces racing on one `resource_id` both saw no
        # existing row here, and the unconditional DO UPDATE then let the loser
        # replace the winner's workspace, project and payload — both calls
        # reporting success while one Workspace's resource was silently moved.
        # `RETURNING` distinguishes "written" from "refused": the predicate
        # makes the update a no-op for a foreign Workspace, and no row comes
        # back.
        async with self._pool.acquire() as conn, conn.transaction():
            current = await self._payload(
                "SELECT payload FROM canonical_projects WHERE project_id = $1 FOR UPDATE",
                resource.project_id,
                conn=conn,
            )
            if current is None:
                raise ProjectNotFound(resource.project_id)
            project = model_of(Project, current)
            await self._require_project_administer_on(conn, project, principal_id)
            if project.workspace_id != resource.workspace_id:
                raise ProjectIntegrityError("resource Workspace does not match Project")
            written = await conn.fetchval(
                """INSERT INTO canonical_project_resources
                   (resource_id, workspace_id, project_id, resource_type, payload)
                   VALUES ($1, $2, $3, $4, $5::text::jsonb)
                   ON CONFLICT (resource_id) DO UPDATE SET
                     workspace_id = EXCLUDED.workspace_id,
                     project_id = EXCLUDED.project_id,
                     resource_type = EXCLUDED.resource_type,
                     payload = EXCLUDED.payload
                   WHERE canonical_project_resources.workspace_id = EXCLUDED.workspace_id
                   RETURNING resource_id""",
                resource.resource_id,
                resource.workspace_id,
                resource.project_id,
                resource.resource_type,
                json_of(resource),
            )
        if written is None:
            raise ProjectIntegrityError("resource identity cannot cross Workspaces")
        return resource

    async def visible_resources(
        self,
        project_id: str,
        *,
        resource_type: str | None = None,
        principal_id: str | None = None,
    ) -> list[ProjectScopedResource]:
        lineage = await self.lineage(project_id, principal_id=principal_id)
        project_ids = {project.project_id for project in lineage}
        workspace_id = lineage[-1].workspace_id
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT payload FROM canonical_project_resources WHERE workspace_id = $1",
                workspace_id,
            )
        resources = [model_of(ProjectScopedResource, row["payload"]) for row in rows]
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
        visible = {resource.resource_id for resource in await self.visible_resources(project_id)}
        missing = sorted(resource_ids - visible)
        if missing:
            raise ProjectScopeDenied(
                f"destination Project cannot see required resources: {', '.join(missing)}"
            )

    # ── internals ─────────────────────────────────────────────────

    async def _update_project(self, project: Project, *, conn: Any = None) -> None:
        sql = """UPDATE canonical_projects
                 SET parent_project_id = $1, payload = $2::text::jsonb
                 WHERE project_id = $3"""
        params = (project.parent_project_id, json_of(project), project.project_id)
        if conn is not None:
            await conn.execute(sql, *params)
            return
        async with self._pool.acquire() as acquired:
            await acquired.execute(sql, *params)

    async def _root_or_none(self, workspace_id: str, *, conn: Any = None) -> Project | None:
        payload = await self._payload(
            "SELECT payload FROM canonical_projects WHERE workspace_id = $1 AND is_root",
            workspace_id,
            conn=conn,
        )
        return model_of(Project, payload) if payload is not None else None

    async def _membership_or_none(
        self,
        project_id: str,
        principal_id: str,
        *,
        conn: Any = None,
    ) -> ProjectMembership | None:
        sql = (
            "SELECT payload FROM canonical_project_memberships "
            "WHERE project_id = $1 AND principal_id = $2 FOR UPDATE"
        )
        payload = await self._payload(sql, project_id, principal_id, conn=conn)
        return model_of(ProjectMembership, payload) if payload is not None else None

    async def _resource_or_none(self, resource_id: str) -> ProjectScopedResource | None:
        payload = await self._payload(
            "SELECT payload FROM canonical_project_resources WHERE resource_id = $1",
            resource_id,
        )
        return model_of(ProjectScopedResource, payload) if payload is not None else None

    async def _require(self, project_id: str, *, conn: Any = None) -> Project:
        payload = await self._payload(
            "SELECT payload FROM canonical_projects WHERE project_id = $1",
            project_id,
            conn=conn,
        )
        if payload is None:
            raise ProjectNotFound(project_id)
        return model_of(Project, payload)

    async def _payload(self, sql: str, *params: Any, conn: Any = None) -> Any | None:
        if conn is not None:
            return await conn.fetchval(sql, *params)
        async with self._pool.acquire() as acquired:
            return await acquired.fetchval(sql, *params)


__all__ = ["PgProjectScopeStore"]
