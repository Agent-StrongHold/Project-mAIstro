"""Canonical Project tree and scoped-authorization API (#38).

The Project store owns structure and scope records. Workspace membership is the
outer access boundary: a caller must first belong to the Workspace, and only a
Workspace owner may mutate Project structure. Project-scoped delegation remains
granular: a non-owner may add a grant only when the canonical authorization
resolver says that exact action is delegable at the target Project.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Annotated, Any, Self, TypeVar, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from maistro.operations import OperationCall, execute_operation
from maistro.projects.authorization import require_delegable_grant
from maistro.projects.scope import (
    Project,
    ProjectIntegrityError,
    ProjectMembership,
    ProjectNotFound,
    ProjectScopeDenied,
)
from maistro.projects.scope_store import ProjectScopeStore
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/projects", tags=["projects"])

_T = TypeVar("_T")


def get_project_scope_store(request: Request) -> ProjectScopeStore:
    """Return the exact Project store selected by the process Container."""
    container = getattr(request.app.state, "container", None)
    store = getattr(container, "project_scope_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Project scope store is configured",
        )
    return cast(ProjectScopeStore, store)


def _project_hidden() -> HTTPException:
    """The route's answer for a Project the requester may not see."""
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")


def _project_write_refused() -> HTTPException:
    """The route's answer for a Project write the requester may not perform."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Workspace owner permission required",
    )


async def _authorized_read(coro: Awaitable[_T]) -> _T:
    """Await a canonical Project read and render its refusal as the route's 404.

    The canonical store is the authority (#1150): it re-resolves the acting
    principal's VIEW authority inside the store call, so a membership that is
    revoked between the route's own check and the store call arrives here as
    a refusal. The route answers it the way it answers an unknown Project id
    -- one 404 -- so a foreign Project id is not an existence oracle and a
    store refusal never escapes as a 500.
    """
    try:
        return await coro
    except ProjectScopeDenied as exc:
        raise _project_hidden() from exc


async def _authorized_write(coro: Awaitable[_T]) -> _T:
    """Await a canonical Project write and render its refusal as the route's 403.

    The write routes already require Workspace ownership, so a refusal from
    the boundary means the requester's ADMINISTER authority was revoked after
    the route's own check. The route's answer to that is its owner-permission
    403, never an unhandled store denial.
    """
    try:
        return await coro
    except ProjectScopeDenied as exc:
        raise _project_write_refused() from exc


async def _require_project(
    store: ProjectScopeStore,
    *,
    workspace_id: str,
    project_id: str,
    principal_id: str | None = None,
) -> Project:
    project = await _authorized_read(store.get(project_id, principal_id=principal_id))
    if project is None or project.workspace_id != workspace_id:
        # Do not disclose cross-Workspace Project identifiers.
        raise _project_hidden()
    return project


class CreateProjectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_project_id: str = Field(min_length=1, pattern=r"\S")
    name: str = Field(min_length=1, pattern=r"\S")
    defaults: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MoveProjectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_project_id: str = Field(min_length=1, pattern=r"\S")


class RenameProjectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, pattern=r"\S")


class UpdateProjectDefaultsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    defaults: dict[str, Any] = Field(default_factory=dict)


class AddProjectMembershipBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    principal_id: str = Field(min_length=1, pattern=r"\S")
    role: str | None = None
    grants: set[str] = Field(default_factory=set)
    denies: set[str] = Field(default_factory=set)
    delegable_grants: set[str] = Field(default_factory=set)

    @field_validator("grants", "denies", "delegable_grants")
    @classmethod
    def _require_non_blank_actions(cls, values: set[str]) -> set[str]:
        if any(not action.strip() for action in values):
            raise ValueError("permission actions must be non-empty strings")
        return values

    @model_validator(mode="after")
    def _delegation_requires_grant(self) -> Self:
        if not self.delegable_grants.issubset(self.grants):
            raise ValueError("delegable_grants must be a subset of grants")
        return self


@router.get("/root", response_model=Project)
async def get_root_project(
    workspace_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> Project:
    requester = user_id(auth)
    result = await execute_operation(
        OperationCall(
            name="projects.root",
            version="1",
            principal_id=requester,
            payload={"workspace_id": workspace_id},
        ),
        workspace_store=workspace_store,
        project_store=project_store,
    )
    if result.status != 200:
        raise HTTPException(status_code=result.status, detail=result.body["detail"])
    return Project.model_validate(result.body)


@router.get("/{project_id}", response_model=Project)
async def get_project(
    workspace_id: str,
    project_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> Project:
    requester = user_id(auth)
    result = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id=requester,
            payload={"workspace_id": workspace_id, "project_id": project_id},
        ),
        workspace_store=workspace_store,
        project_store=project_store,
    )
    if result.status != 200:
        raise HTTPException(status_code=result.status, detail=result.body["detail"])
    return Project.model_validate(result.body)


@router.get("/{project_id}/children", response_model=list[Project])
async def list_project_children(
    workspace_id: str,
    project_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> list[Project]:
    requester = user_id(auth)
    result = await execute_operation(
        OperationCall(
            name="projects.children",
            version="1",
            principal_id=requester,
            payload={"workspace_id": workspace_id, "project_id": project_id},
        ),
        workspace_store=workspace_store,
        project_store=project_store,
    )
    if result.status != 200:
        raise HTTPException(status_code=result.status, detail=result.body["detail"])
    return [Project.model_validate(item) for item in result.body["children"]]


@router.post("", response_model=Project, status_code=status.HTTP_201_CREATED)
async def create_project(
    workspace_id: str,
    body: CreateProjectBody,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> Project:
    requester = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, requester)
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=body.parent_project_id,
        principal_id=requester,
    )
    try:
        return await _authorized_write(
            project_store.create(
                workspace_id=workspace_id,
                parent_project_id=body.parent_project_id,
                name=body.name,
                defaults=body.defaults,
                metadata=body.metadata,
                principal_id=requester,
            )
        )
    except ProjectIntegrityError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch("/{project_id}", response_model=Project)
async def rename_project(
    workspace_id: str,
    project_id: str,
    body: RenameProjectBody,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> Project:
    """Rename a Project in place (#2553 Project tabs).

    Identity-preserving: the route's answer is the same Project id with a new
    name, so a tab that was open across the rename keeps pointing at one
    canonical resource. Structure-write authority, refusal shapes, and
    cross-Workspace masking match `move_project` exactly.
    """
    requester = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, requester)
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=requester,
    )
    try:
        return await _authorized_write(
            project_store.rename_project(project_id, name=body.name, principal_id=requester)
        )
    except (ProjectIntegrityError, ProjectNotFound) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch("/{project_id}/parent", response_model=Project)
async def move_project(
    workspace_id: str,
    project_id: str,
    body: MoveProjectBody,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> Project:
    requester = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, requester)
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=requester,
    )
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=body.parent_project_id,
        principal_id=requester,
    )
    try:
        return await _authorized_write(
            project_store.move_project(
                project_id,
                parent_project_id=body.parent_project_id,
                principal_id=requester,
            )
        )
    except (ProjectIntegrityError, ProjectNotFound) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.put("/{project_id}/defaults", response_model=Project)
async def update_project_defaults(
    workspace_id: str,
    project_id: str,
    body: UpdateProjectDefaultsBody,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> Project:
    requester = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, requester)
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=requester,
    )
    return await _authorized_write(
        project_store.update_defaults(project_id, defaults=body.defaults, principal_id=requester)
    )


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    workspace_id: str,
    project_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> None:
    requester = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, requester)
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=requester,
    )
    try:
        await _authorized_write(project_store.delete(project_id, principal_id=requester))
    except (ProjectIntegrityError, ProjectNotFound) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/{project_id}/memberships", response_model=list[ProjectMembership])
async def list_project_memberships(
    workspace_id: str,
    project_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> list[ProjectMembership]:
    requester = user_id(auth)
    result = await execute_operation(
        OperationCall(
            name="projects.memberships",
            version="1",
            principal_id=requester,
            payload={"workspace_id": workspace_id, "project_id": project_id},
        ),
        workspace_store=workspace_store,
        project_store=project_store,
    )
    if result.status != 200:
        raise HTTPException(status_code=result.status, detail=result.body["detail"])
    return [ProjectMembership.model_validate(item) for item in result.body["memberships"]]


@router.post(
    "/{project_id}/memberships",
    response_model=ProjectMembership,
    status_code=status.HTTP_201_CREATED,
)
async def add_project_membership(
    workspace_id: str,
    project_id: str,
    body: AddProjectMembershipBody,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> ProjectMembership:
    requester = user_id(auth)
    requester_membership = await require_workspace_membership(
        workspace_store,
        workspace_id,
        requester,
    )
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=requester,
    )

    denies = body.denies
    grants = body.grants
    delegable_grants = body.delegable_grants
    role = body.role
    if not requester_membership.can_administer:
        if body.denies:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Workspace owner permission required to issue Project denies",
            )
        # Holding an action is not enough to grant it. Every action this record
        # would *add* must already be explicitly delegable at this scope.
        for action in sorted(body.grants):
            try:
                await require_delegable_grant(
                    project_store,
                    project_id=project_id,
                    principal_id=requester,
                    action=action,
                )
            except PermissionError as exc:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        # A non-owner may only *add* authority they can themselves delegate;
        # everything already on the canonical row survives until the owner
        # revokes it (#1148: revocation is owner-only and explicit). What
        # decides "everything already on the row" must be the store itself,
        # inside the same critical section that writes the row: reading it
        # here with `memberships_for` and merging in Python left a window in
        # which an owner's `remove_membership` committed between the read and
        # the `set_membership` write, and the upsert then resurrected the
        # revoked principal carrying the stale grants the stale read had
        # "preserved".
        try:
            return await project_store.merge_membership(
                ProjectMembership(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    principal_id=body.principal_id,
                    role=role,
                    grants=grants,
                    denies=denies,
                    delegable_grants=delegable_grants,
                ),
                principal_id=requester,
            )
        except ProjectScopeDenied as exc:
            # The boundary re-resolved the requester's delegable authority
            # and refused (#1150) -- an owner's revocation can land after the
            # pre-check above. Answer with the pre-check's own refusal shape
            # rather than letting the store's denial escape as a 500.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(f"principal {requester!r} cannot delegate the requested Project grants"),
            ) from exc

    membership = ProjectMembership(
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=body.principal_id,
        role=role,
        grants=grants,
        denies=denies,
        delegable_grants=delegable_grants,
    )
    try:
        return await project_store.set_membership(membership, principal_id=requester)
    except ProjectScopeDenied as exc:
        # Same rendering as the delegated path: the requester's workspace
        # authority was re-resolved at the boundary and no longer holds, so
        # the answer is the route's owner-permission 403, never a 500.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace owner permission required",
        ) from exc
    except ProjectIntegrityError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.delete("/{project_id}/memberships/{principal_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_project_membership(
    workspace_id: str,
    project_id: str,
    principal_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[ProjectScopeStore, Depends(get_project_scope_store)],
) -> None:
    """Revoke one Project membership without leaving a stale grant row."""
    requester = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, requester)
    await _require_project(
        project_store,
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=requester,
    )
    try:
        await project_store.remove_membership(
            project_id,
            principal_id=principal_id,
            acting_principal_id=requester,
        )
    except ProjectScopeDenied as exc:
        # The boundary re-resolved the requester's ADMINISTER authority and
        # refused (#1150): their ownership was revoked after the route's own
        # check. The route's answer to that is its owner-permission 403, not
        # an unhandled store denial.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace owner permission required",
        ) from exc


__all__ = ["get_project_scope_store", "remove_project_membership", "router"]
