"""Reach the canonical Project scope tree for Hive product surfaces (#2553).

Project tabs are canonical identity: every read and write here delegates to
the ``maistro.projects`` store the process Container already owns — the exact
store paired with the canonical Workspace store through ``bind_workspace_store``
(#37/#1150) — and never to the retired PM onboarding ``/v1/projects`` records
or any Hive-side mirror. There is no second Project identity namespace.

The store enforces VIEW/ADMINISTER itself on every call when an acting
principal is supplied, so this module only renders the canonical refusals as
the HTTP answers the tab surfaces can show honestly:

* unknown Project, foreign-Workspace Project, or a revoked principal's read
  → 404 (no existence oracle);
* a still-member principal's refused structure write → 403;
* tree-rule violations (root mutation, non-empty delete) → 409.
"""

from __future__ import annotations

from dataclasses import dataclass

from maistro.projects.scope import (
    Project,
    ProjectIntegrityError,
    ProjectNotEmpty,
    ProjectNotFound,
    ProjectScopeDenied,
)
from maistro.projects.scope_store import ProjectScopeStore
from maistro.workspaces.model import WorkspaceNotFound
from services.workspace_authority import (
    EmbeddedRuntimeUnavailable,
    canonical_workspace_store,
)

__all__ = [
    "EmbeddedRuntimeUnavailable",
    "ProjectAuthorityUnavailable",
    "ProjectRefusal",
    "canonical_project_store",
    "child_projects",
    "create_project",
    "delete_project",
    "project_lineage",
    "project_refusal",
    "rename_project",
    "root_project",
    "single_project",
]


class ProjectAuthorityUnavailable(RuntimeError):
    """The canonical runtime owning the Project store cannot serve a request.

    M1 product-local projection: Project
    """


@dataclass(frozen=True)
class ProjectRefusal:
    """One canonical refusal rendered for HTTP.

    ``status`` is the answer the tab surfaces show; ``detail`` says why in
    copy a user can act on without leaking whether a foreign id exists.
    """

    status: int
    detail: str


async def canonical_project_store() -> ProjectScopeStore:
    """Return the process's canonical Project store, or refuse honestly.

    The same store the canonical Workspace authority uses, reached through
    the one engine Container this process already owns: a database-backed
    deployment whose Container never started is a 503, not an empty tree —
    an empty tab strip must never read as "this Workspace has no Projects".
    """
    try:
        store = await canonical_workspace_store()
    except EmbeddedRuntimeUnavailable:
        raise ProjectAuthorityUnavailable("the canonical Project store is not reachable") from None
    return store.project_store


def project_refusal(exc: Exception) -> ProjectRefusal:
    """Render one canonical store refusal as the route's HTTP answer.

    Reads refuse a revoked principal exactly like an unknown id (#1150) —
    one 404, never an existence oracle. Structure writes that fail the tree
    rules (root mutation, non-empty delete) are 409s: the Project exists and
    the requester may see it, but the tree forbids the change.
    """
    if isinstance(exc, (ProjectNotFound, WorkspaceNotFound)):
        return ProjectRefusal(404, "Project not found")
    if isinstance(exc, ProjectScopeDenied):
        # The store collapses unknown/foreign/revoked into one denial; the
        # route must keep them indistinguishable.
        return ProjectRefusal(404, "Project not found")
    if isinstance(exc, ProjectNotEmpty):
        return ProjectRefusal(409, str(exc) or "Project is not empty")
    if isinstance(exc, ProjectIntegrityError):
        return ProjectRefusal(409, str(exc) or "Project tree rule refused the change")
    return ProjectRefusal(500, "Project store request failed")


async def root_project(workspace_id: str, principal_id: str) -> Project:
    """The Workspace's canonical Root Project, for a principal who may see it."""
    store = await canonical_project_store()
    return await store.root_for_workspace(workspace_id, principal_id=principal_id)


async def single_project(workspace_id: str, project_id: str, principal_id: str) -> Project:
    """One Project, only when it exists in this Workspace and is visible.

    The Workspace fence is checked here as well as in the store: a Project id
    from another Workspace answers the same 404 as an unknown one, and never
    resolves by id alone — deep links carry the Workspace they were minted in.
    """
    store = await canonical_project_store()
    project = await store.get(project_id, principal_id=principal_id)
    if project is None or project.workspace_id != workspace_id:
        raise ProjectNotFound(project_id)
    return project


async def child_projects(project_id: str, principal_id: str) -> list[Project]:
    """The target Project's direct children, visible to this principal."""
    store = await canonical_project_store()
    return await store.list_children(project_id, principal_id=principal_id)


async def project_lineage(project_id: str, principal_id: str) -> list[Project]:
    """Root-first ancestry for the host's context breadcrumb."""
    store = await canonical_project_store()
    return await store.lineage(project_id, principal_id=principal_id)


async def create_project(
    workspace_id: str,
    *,
    parent_project_id: str,
    name: str,
    principal_id: str,
) -> Project:
    """Create a child Project; generic, with no mandatory type (#2553).

    ``defaults``/``metadata`` stay unset: a new tab is a named scope under
    the existing tree rules, not a template instance.
    """
    store = await canonical_project_store()
    return await store.create(
        workspace_id=workspace_id,
        parent_project_id=parent_project_id,
        name=name,
        principal_id=principal_id,
    )


async def rename_project(
    workspace_id: str,
    project_id: str,
    *,
    name: str,
    principal_id: str,
) -> Project:
    """Rename a Project in place; identity (its id) never changes."""
    project = await single_project(workspace_id, project_id, principal_id)
    del project  # fetched for the workspace fence; the store re-authorizes
    store = await canonical_project_store()
    return await store.rename_project(project_id, name=name, principal_id=principal_id)


async def delete_project(workspace_id: str, project_id: str, principal_id: str) -> None:
    """Delete an empty non-root Project; the store's tree rules refuse the rest."""
    await single_project(workspace_id, project_id, principal_id)
    store = await canonical_project_store()
    await store.delete(project_id, principal_id=principal_id)
