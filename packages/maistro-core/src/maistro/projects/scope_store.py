"""Reference persistence for the canonical Workspace Project scope tree."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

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


@runtime_checkable
class ProjectScopeStore(Protocol):
    """Persistence boundary for the canonical Workspace Project tree."""

    async def create_root(self, workspace_id: str) -> Project:
        """Create or return the Workspace's single Root Project."""

        ...

    async def root_for_workspace(
        self, workspace_id: str, *, principal_id: str | None = None
    ) -> Project:
        """Return the canonical Root Project for a Workspace."""

        ...

    def bind_workspace_store(self, workspace_store: WorkspaceStore) -> None:
        """Pair this Project store with the Workspace store it resolves scope in.

        The Workspace store calls this at construction, so a composed pair
        cannot leave Project scoping unwired (#1150).
        """

        ...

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
        """Create a child Project beneath a same-Workspace parent."""

        ...

    async def get(self, project_id: str, *, principal_id: str | None = None) -> Project | None:
        """Return a Project by ID, or ``None`` when it does not exist."""

        ...

    async def lineage(self, project_id: str, *, principal_id: str | None = None) -> list[Project]:
        """Return the Project lineage ordered from Root Project to target."""

        ...

    async def list_children(
        self, project_id: str, *, principal_id: str | None = None
    ) -> list[Project]:
        """Return the target Project's direct children."""

        ...

    async def move_project(
        self,
        project_id: str,
        *,
        parent_project_id: str,
        principal_id: str | None = None,
    ) -> Project:
        """Move a non-root Project beneath a valid same-Workspace parent."""

        ...

    async def rename_project(
        self,
        project_id: str,
        *,
        name: str,
        principal_id: str | None = None,
    ) -> Project:
        """Rename a non-root Project in place, preserving its scope identity."""

        ...

    async def update_defaults(
        self,
        project_id: str,
        *,
        defaults: dict[str, Any],
        principal_id: str | None = None,
    ) -> Project:
        """Replace the defaults owned by a Project."""

        ...

    async def delete(self, project_id: str, *, principal_id: str | None = None) -> None:
        """Delete an empty non-root Project."""

        ...

    async def resolve_creation_defaults(
        self,
        project_id: str,
        *,
        workspace_defaults: dict[str, Any] | None = None,
        persona_defaults: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolve creation defaults from Workspace, Persona, and ancestry."""

        ...

    async def set_membership(
        self,
        membership: ProjectMembership,
        *,
        principal_id: str | None = None,
    ) -> ProjectMembership:
        """Create or update the one canonical membership for this principal.

        Keyed on `(project_id, principal_id)`, not on `membership_id`: a
        second call for the same principal at the same Project replaces the
        existing row -- carrying its original `membership_id` and
        `created_at` forward -- rather than adding a second, independent
        grant no later call can ever fully retract (#1148).
        """

        ...

    async def merge_membership(
        self,
        membership: ProjectMembership,
        *,
        principal_id: str | None = None,
    ) -> ProjectMembership:
        """Merge a delegated re-grant into the canonical row atomically.

        The read that decides what to preserve and the write that stores it
        are one critical section: when a row already exists for
        `(project_id, principal_id)`, its `membership_id`, `created_at`,
        `denies`, `role`, `grants` and `delegable_grants` are preserved and
        the caller's `grants`/`delegable_grants` are unioned in; when none
        exists, `membership` becomes the row. An owner's revocation that
        commits first therefore leaves no row to preserve, so the merge
        cannot resurrect a revoked principal carrying stale grants -- the
        failure mode of reading `memberships_for` and then writing through
        `set_membership` as two separate calls (#1148).
        """

        ...

    async def memberships_for(
        self,
        project_id: str,
        *,
        principal_id: str | None = None,
        acting_principal_id: str | None = None,
    ) -> list[ProjectMembership]:
        """List memberships at one Project, optionally for one principal.

        ``principal_id`` narrows the list to one subject; the optional
        ``acting_principal_id`` is the requester whose VIEW authority is
        enforced at the boundary (#1150).
        """

        ...

    async def remove_membership(
        self,
        project_id: str,
        *,
        principal_id: str,
        acting_principal_id: str | None = None,
    ) -> None:
        """Revoke a principal's membership at one Project.

        A no-op when the principal has no membership there: revocation is
        idempotent the same way `WorkspaceStore.remove_membership` is.
        ``acting_principal_id`` is the requester whose authority is checked;
        ``None`` is the internal/system shape, not a self-service fallback.
        """

        ...

    async def put_resource(
        self, resource: ProjectScopedResource, *, principal_id: str | None = None
    ) -> ProjectScopedResource:
        """Create or replace a resource owned by a Project."""

        ...

    async def visible_resources(
        self,
        project_id: str,
        *,
        resource_type: str | None = None,
        principal_id: str | None = None,
    ) -> list[ProjectScopedResource]:
        """List resources visible from the target Project's ancestry."""

        ...

    async def purge_workspace(self, workspace_id: str) -> None:
        """Tear down every Project row a Workspace owns.

        On the Protocol rather than duck-typed. It was optional, discovered
        with `getattr(store, "purge_workspace", None)`, and only the in-memory
        reference defined it -- so on every durable deployment the call was
        skipped and `WorkspaceStore.delete` left the whole Project tree,
        its memberships and its scoped resources orphaned, against its own
        stated contract (Codex, #516). Optional by duck-typing meant absent in
        production and present in the tests.
        """
        ...

    async def validate_required_resources(
        self,
        project_id: str,
        resource_ids: set[str],
    ) -> None:
        """Reject required resources that are not visible at the target."""

        ...


@runtime_checkable
class TransactionalProjectScopeStore(Protocol):
    """A scope store whose Workspace-lifecycle writes can join one transaction.

    A Workspace and its Root Project are two stores' rows, and the Workspace
    stores used to write them in two transactions: commit the Workspace, then
    `create_root`; commit the delete, then `purge_workspace`. In-process
    compensation covered an exception between the halves and nothing covered
    a crash there, which left a Workspace with no Root Project (a thing
    `root_for_workspace` treats as impossible) or a Project tree with no
    Workspace to reach it by (#1121).

    The durable scope stores share a database with their Workspace store --
    the same asyncpg pool, or the same aiosqlite connection -- so the fix is
    one transaction, and this Protocol is the shape of it. `transaction()`
    opens the scope store's own write transaction and yields the connection
    handle it runs on; the Workspace store writes its rows on that handle and
    calls the `_in` methods with it, and the whole lot commits or rolls back
    together. The `transaction()` is the *scope store's* rather than the
    Workspace store's because on SQLite the two write on one connection, and
    a second lock over that connection is how "cannot start a transaction
    within a transaction" happens; the scope store's critical section is the
    only one there can be.

    `ProjectScopeStore.create_root` and `purge_workspace` keep their
    contracts: the durable stores implement each as its `_in` twin inside its
    own `transaction()`. The in-memory reference does not implement this
    Protocol -- it has no transaction to join -- and a Workspace store paired
    with a non-transactional scope store falls back to compensating, which is
    not crash-consistent by construction and says so where it does it.
    """

    def transaction(self) -> AbstractAsyncContextManager[Any]:
        """Open this store's write transaction, yielding the connection it runs on."""

        ...

    async def create_root_in(self, conn: Any, workspace_id: str) -> Project:
        """`create_root`, issued on the caller's open transaction."""

        ...

    async def purge_workspace_in(self, conn: Any, workspace_id: str) -> None:
        """`purge_workspace`, issued on the caller's open transaction."""

        ...


@runtime_checkable
class DurableProjectScopeStore(ProjectScopeStore, TransactionalProjectScopeStore, Protocol):
    """A Project store that is both the full canonical interface and joinable.

    `PgWorkspaceStore`/`SqliteWorkspaceStore` need both roles at once: the
    canonical `ProjectScopeStore` surface `WorkspaceStore.project_store`
    exposes to callers, and the `TransactionalProjectScopeStore` surface they
    use internally to write the Workspace, its membership, and its Root
    Project on one connection (#1121). Naming that intersection once here,
    rather than at each call site, is what lets the field keep a single
    static type that is honestly a subtype of `ProjectScopeStore`.
    """


class InMemoryProjectScopeStore:
    """Reference Project tree with downward-only scoped-resource visibility."""

    def __init__(self) -> None:
        """Initialize an empty isolated Project tree store."""

        self._projects: dict[str, Project] = {}
        self._root_by_workspace: dict[str, str] = {}
        # Keyed on (project_id, principal_id), not membership_id: see
        # `set_membership`'s docstring (#1148).
        self._memberships: dict[tuple[str, str], ProjectMembership] = {}
        self._resources: dict[str, ProjectScopedResource] = {}
        # Set by the wiring once a Run store exists, so `delete()` refuses a
        # Project that owns Runs. A callable rather than the store itself: this
        # package must not learn the runs package's types, and the dependency
        # already goes the other way (a Run store takes a Project store).
        # PostgreSQL enforces the same rule with a foreign key, which needs no
        # equivalent because the database can see both tables.
        self._owns_runs: Callable[[str], Awaitable[bool]] | None = None
        self._workspace_store: WorkspaceStore | None = None

    def bind_workspace_store(self, workspace_store: WorkspaceStore) -> None:
        self._workspace_store = workspace_store

    def set_run_owner(self, owns_runs: Callable[[str], Awaitable[bool]]) -> None:
        """Register the predicate `delete()` consults for Run ownership."""
        self._owns_runs = owns_runs

    async def create_root(self, workspace_id: str) -> Project:
        """Create or return the Workspace's single Root Project.

        When a Workspace store is bound, the Workspace must exist in it: a
        Root Project is scope *ownership*, and minting one for an id no
        canonical Workspace owns is exactly the orphan-admission hole #37
        closed. An unbound store — bare test wiring, a store not yet paired
        with its Workspace authority — keeps the pre-#37 behaviour, because
        there is no authority to ask; the durable stores enforce the same
        rule against their own tables regardless of binding.
        """

        if not workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty string")
        if self._workspace_store is not None:
            from maistro.workspaces.model import WorkspaceNotFound

            if await self._workspace_store.get(workspace_id) is None:
                raise WorkspaceNotFound(workspace_id)
        existing_id = self._root_by_workspace.get(workspace_id)
        if existing_id is not None:
            return self._projects[existing_id].model_copy(deep=True)

        root = Project(
            workspace_id=workspace_id,
            name="Root",
            parent_project_id=None,
            is_root=True,
        )
        self._projects[root.project_id] = root
        self._root_by_workspace[workspace_id] = root.project_id
        return root.model_copy(deep=True)

    async def root_for_workspace(
        self, workspace_id: str, *, principal_id: str | None = None
    ) -> Project:
        """Return the canonical Root Project for a Workspace."""

        root_id = self._root_by_workspace.get(workspace_id)
        if root_id is None:
            raise ProjectNotFound(f"Root Project for Workspace {workspace_id!r}")
        if principal_id is not None:
            await self._authorize_view(root_id, principal_id)
        return self._projects[root_id].model_copy(deep=True)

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
        """Create a child Project beneath a same-Workspace parent."""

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
        self._projects[project.project_id] = project
        return project.model_copy(deep=True)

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

    async def _resolve_for_authorization(
        self, project_id: str, principal_id: str | None
    ) -> Project:
        """Resolve the Project, collapsing not-found into the scoped denial.

        The store boundary must not be an existence oracle: with an acting
        principal, an unknown Project and one in a foreign Workspace are
        indistinguishable, so both surface as the same `ProjectScopeDenied`.
        """
        try:
            return self._require(project_id)
        except ProjectNotFound:
            if principal_id is None:
                raise
            raise ProjectScopeDenied("Project not found") from None

    async def _authorize_view(self, project_id: str, principal_id: str | None) -> Project:
        """Resolve the Project and enforce VIEW when a principal is supplied."""
        project = await self._resolve_for_authorization(project_id, principal_id)
        if principal_id is not None:
            await self._require_project_view(project, principal_id)
        return project

    async def _authorize_administer(self, project_id: str, principal_id: str | None) -> Project:
        """Resolve the Project and enforce ADMINISTER when a principal is supplied."""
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

    async def get(self, project_id: str, *, principal_id: str | None = None) -> Project | None:
        """Return a detached Project snapshot by ID when present."""

        project = self._projects.get(project_id)
        if project is None:
            return None
        if principal_id is not None:
            await self._require_project_view(project, principal_id)
        return project.model_copy(deep=True)

    async def lineage(self, project_id: str, *, principal_id: str | None = None) -> list[Project]:
        """Return validated ancestry ordered from Root Project to target."""

        await self._authorize_view(project_id, principal_id)
        lineage: list[Project] = []
        seen: set[str] = set()
        current = self._require(project_id)
        workspace_id = current.workspace_id

        while True:
            if current.project_id in seen:
                raise ProjectIntegrityError("Project tree contains a cycle")
            seen.add(current.project_id)
            if current.workspace_id != workspace_id:
                raise ProjectIntegrityError("Project ancestry crossed a Workspace boundary")
            lineage.append(current)
            if current.is_root:
                break
            if current.parent_project_id is None:
                raise ProjectIntegrityError("non-root Project lost its parent")
            current = self._require(current.parent_project_id)

        lineage.reverse()
        return [project.model_copy(deep=True) for project in lineage]

    async def list_children(
        self, project_id: str, *, principal_id: str | None = None
    ) -> list[Project]:
        """Return detached snapshots of the target's direct children."""

        await self._authorize_view(project_id, principal_id)
        children = [
            project.model_copy(deep=True)
            for project in self._projects.values()
            if project.parent_project_id == project_id
        ]
        children.sort(key=lambda item: (item.created_at, item.project_id))
        return children

    async def move_project(
        self,
        project_id: str,
        *,
        parent_project_id: str,
        principal_id: str | None = None,
    ) -> Project:
        """Move a non-root Project without crossing Workspaces or forming a cycle."""

        project = await self._authorize_administer(project_id, principal_id)
        if project.is_root:
            raise ProjectIntegrityError("Root Project cannot be moved")
        parent = self._require(parent_project_id)
        if parent.workspace_id != project.workspace_id:
            raise ProjectIntegrityError("Project cannot move across Workspaces")
        if parent.project_id == project.project_id:
            raise ProjectIntegrityError("Project cannot be its own parent")

        ancestor_ids = {item.project_id for item in await self.lineage(parent_project_id)}
        if project.project_id in ancestor_ids:
            raise ProjectIntegrityError("Project move would create a cycle")

        updated = project.model_copy(
            update={
                "parent_project_id": parent_project_id,
                "updated_at": datetime.now(UTC),
            }
        )
        self._projects[project_id] = updated
        return updated.model_copy(deep=True)

    async def rename_project(
        self,
        project_id: str,
        *,
        name: str,
        principal_id: str | None = None,
    ) -> Project:
        """Rename a non-root Project, preserving every other identity field.

        Renaming changes presentation, not structure: the Project's id,
        parent, workspace, memberships, resources, and defaults all stay.
        The Root Project is refused the same way `move_project` and `delete`
        refuse it -- its name is the Workspace's own scope label, managed
        with the Workspace, so two names for one Workspace identity cannot
        drift apart. Authorization matches every other structure write:
        ADMINISTER at the target Project, enforced inside the store (#1150).
        """

        project = await self._authorize_administer(project_id, principal_id)
        if project.is_root:
            raise ProjectIntegrityError("Root Project cannot be renamed")
        updated = project.model_copy(
            deep=True,
            update={"name": name, "updated_at": datetime.now(UTC)},
        )
        self._projects[project_id] = updated
        return updated.model_copy(deep=True)

    async def update_defaults(
        self,
        project_id: str,
        *,
        defaults: dict[str, Any],
        principal_id: str | None = None,
    ) -> Project:
        """Replace a Project's defaults and advance its update timestamp."""

        project = await self._authorize_administer(project_id, principal_id)
        updated = project.model_copy(
            deep=True,
            update={"defaults": dict(defaults), "updated_at": datetime.now(UTC)},
        )
        self._projects[project_id] = updated
        return updated.model_copy(deep=True)

    async def delete(self, project_id: str, *, principal_id: str | None = None) -> None:
        """Delete an empty non-root Project while preserving owned records."""

        project = await self._authorize_administer(project_id, principal_id)
        if project.is_root:
            raise ProjectIntegrityError("Root Project cannot be deleted")
        if any(item.parent_project_id == project_id for item in self._projects.values()):
            raise ProjectNotEmpty("Project has child Projects")
        if any(item.project_id == project_id for item in self._resources.values()):
            raise ProjectNotEmpty("Project has scoped resources")
        if any(item.project_id == project_id for item in self._memberships.values()):
            raise ProjectNotEmpty("Project has ProjectMembership records")
        if self._owns_runs is not None and await self._owns_runs(project_id):
            raise ProjectNotEmpty("Project has canonical Runs")
        del self._projects[project_id]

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

        This upsert replaces the row wholesale, so a supplied ``principal_id``
        must hold ADMINISTER (#1150); delegated additions go through
        `merge_membership`.
        """

        project = await self._authorize_membership_write(membership, principal_id, replacement=True)
        if project.workspace_id != membership.workspace_id:
            raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
        key = (membership.project_id, membership.principal_id)
        existing = self._memberships.get(key)
        updated = membership.model_copy(
            update={
                "membership_id": existing.membership_id if existing else membership.membership_id,
                "created_at": existing.created_at if existing else membership.created_at,
                "updated_at": datetime.now(UTC),
            }
        )
        self._memberships[key] = updated
        return updated.model_copy(deep=True)

    async def merge_membership(
        self,
        membership: ProjectMembership,
        *,
        principal_id: str | None = None,
    ) -> ProjectMembership:
        """Merge-or-create the canonical membership in one atomic step.

        The in-memory store runs on one event loop and this method has no
        await between reading the existing row and writing the merged one, so
        no other coroutine can interleave a `remove_membership` between the
        two the way it could against the API's read-then-write (#1148).
        """
        project = await self._authorize_membership_write(
            membership, principal_id, replacement=False
        )
        if project.workspace_id != membership.workspace_id:
            raise ProjectIntegrityError("ProjectMembership Workspace does not match Project")
        key = (membership.project_id, membership.principal_id)
        existing = self._memberships.get(key)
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
                    "delegable_grants": (existing.delegable_grants | membership.delegable_grants),
                    "updated_at": datetime.now(UTC),
                }
            )
        self._memberships[key] = updated
        return updated.model_copy(deep=True)

    async def memberships_for(
        self,
        project_id: str,
        *,
        principal_id: str | None = None,
        acting_principal_id: str | None = None,
    ) -> list[ProjectMembership]:
        """List detached memberships at a Project, optionally for one principal."""

        await self._authorize_view(project_id, acting_principal_id)
        memberships = [
            membership.model_copy(deep=True)
            for membership in self._memberships.values()
            if membership.project_id == project_id
            and (principal_id is None or membership.principal_id == principal_id)
        ]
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
        self._memberships.pop((project_id, principal_id), None)

    async def put_resource(
        self, resource: ProjectScopedResource, *, principal_id: str | None = None
    ) -> ProjectScopedResource:
        """Create or replace a Project resource without crossing Workspaces."""

        project = await self._authorize_administer(resource.project_id, principal_id)
        if project.workspace_id != resource.workspace_id:
            raise ProjectIntegrityError("resource Workspace does not match Project")
        existing = self._resources.get(resource.resource_id)
        if existing is not None and existing.workspace_id != resource.workspace_id:
            raise ProjectIntegrityError("resource identity cannot cross Workspaces")
        self._resources[resource.resource_id] = resource.model_copy(deep=True)
        return resource.model_copy(deep=True)

    async def visible_resources(
        self,
        project_id: str,
        *,
        resource_type: str | None = None,
        principal_id: str | None = None,
    ) -> list[ProjectScopedResource]:
        """Return resources owned by the target Project or its ancestors."""

        ancestry = {
            project.project_id
            for project in await self.lineage(project_id, principal_id=principal_id)
        }
        resources = [
            resource.model_copy(deep=True)
            for resource in self._resources.values()
            if resource.project_id in ancestry
            and (resource_type is None or resource.resource_type == resource_type)
        ]
        resources.sort(key=lambda item: (item.resource_type, item.resource_id))
        return resources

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

    async def purge_workspace(self, workspace_id: str) -> None:
        """Internal Workspace teardown helper; not ordinary Project deletion.

        `async` because the durable implementations must be: a contract that is
        sync here and async there cannot be one contract.
        """

        project_ids = {
            project.project_id
            for project in self._projects.values()
            if project.workspace_id == workspace_id
        }
        for key in [
            key
            for key, membership in self._memberships.items()
            if membership.workspace_id == workspace_id
        ]:
            del self._memberships[key]
        for resource_id in [
            resource_id
            for resource_id, resource in self._resources.items()
            if resource.workspace_id == workspace_id
        ]:
            del self._resources[resource_id]
        for project_id in project_ids:
            del self._projects[project_id]
        self._root_by_workspace.pop(workspace_id, None)

    def _require(self, project_id: str) -> Project:
        project = self._projects.get(project_id)
        if project is None:
            raise ProjectNotFound(project_id)
        return project


__all__ = [
    "DurableProjectScopeStore",
    "InMemoryProjectScopeStore",
    "ProjectScopeStore",
    "TransactionalProjectScopeStore",
]
