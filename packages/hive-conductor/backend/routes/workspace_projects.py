"""Canonical Project routes for the Hive Project tab strip (#2553).

Primary tabs are canonical Projects in the active Workspace. Every route here
delegates to the one ``maistro.projects`` store the process Container owns
(``services.project_authority``); there is no second Project store, and the
retired PM onboarding records under ``/v1/projects`` are not consulted.

Reads are Workspace-scoped in-route: the store re-resolves the acting
principal's VIEW authority on every call (#1150), and a non-member, a revoked
principal, and an unknown id all get the same 404. Writes carry the
middleware's ``workspaces.write`` gate (the existing ledger row for this
prefix) and then the store's own ADMINISTER enforcement, so a stale session
that passes the middleware after a revocation still meets the store's refusal.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from services import project_authority
from services.project_authority import ProjectAuthorityUnavailable
from services.request_principal import optional_actor_id, require_actor_id

from maistro.projects.scope import Project

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/projects", tags=["projects"])

_T = TypeVar("_T")


def _user_id(request: Request) -> str:
    return optional_actor_id(request, default="dev")


async def _serve(op: Callable[[], Awaitable[_T]]) -> _T:
    """Run one canonical Project operation and render its refusals.

    The mapping lives in `project_authority.project_refusal`: store denials
    are 404s (no existence oracle), tree-rule refusals are 409s, and an
    unreachable canonical runtime is a 503 — never a raw 500.
    """
    try:
        return await op()
    except ProjectAuthorityUnavailable:
        raise HTTPException(
            status_code=503,
            detail="the canonical Project store is not reachable; try again shortly",
        ) from None
    except Exception as exc:
        # One controlled answer for every refusal and failure: canonical
        # denials carry their own status (404/409), and anything outside that
        # vocabulary renders as `project_refusal`'s generic 500 — the detail
        # never carries the underlying exception's internals, which stay in
        # the server log via the `from` chain.
        refusal = project_authority.project_refusal(exc)
        raise HTTPException(status_code=refusal.status, detail=refusal.detail) from exc


class CreateProjectBody(BaseModel):
    """A generic named Project. No type, template, or persona is required."""

    model_config = ConfigDict(extra="forbid")

    parent_project_id: str = Field(min_length=1, pattern=r"\S")
    name: str = Field(min_length=1, pattern=r"\S")


class RenameProjectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, pattern=r"\S")


@router.get("/root", response_model=Project)
async def get_root_project(workspace_id: str, request: Request) -> Project:
    """The Workspace's canonical Root Project — the tab strip's anchor."""

    principal = _user_id(request)
    return await _serve(
        lambda: project_authority.root_project(workspace_id, principal),
    )


@router.get("/{project_id}", response_model=Project)
async def get_project(workspace_id: str, project_id: str, request: Request) -> Project:
    """Resolve one deep-linked Project id against canonical identity.

    A foreign Workspace's id answers the same 404 as an unknown one: tabs
    reflect canonical identity, never whatever a URL carries (#2553).
    """

    principal = _user_id(request)
    return await _serve(
        lambda: project_authority.single_project(workspace_id, project_id, principal),
    )


@router.get("/{project_id}/children", response_model=list[Project])
async def list_project_children(
    workspace_id: str, project_id: str, request: Request
) -> list[Project]:
    """The direct children of one Project — the next level of the tab tree."""

    principal = _user_id(request)

    async def op() -> list[Project]:
        # The workspace fence first: the store would refuse the read anyway,
        # but the fence keeps a foreign (workspace, project) pair from ever
        # reaching the store as two separately-valid halves.
        await project_authority.single_project(workspace_id, project_id, principal)
        return await project_authority.child_projects(project_id, principal)

    return await _serve(op)


@router.get("/{project_id}/lineage", response_model=list[Project])
async def get_project_lineage(
    workspace_id: str, project_id: str, request: Request
) -> list[Project]:
    """Root-first ancestry for the Project host's context breadcrumb."""

    principal = _user_id(request)

    async def op() -> list[Project]:
        await project_authority.single_project(workspace_id, project_id, principal)
        return await project_authority.project_lineage(project_id, principal)

    return await _serve(op)


@router.post("", response_model=Project, status_code=201)
async def create_project(workspace_id: str, body: CreateProjectBody, request: Request) -> Project:
    """Create a generic nested Project under an existing parent (#2553).

    The parent must live in this Workspace; the canonical tree rules decide
    everything else. No type field exists to get wrong.
    """

    principal = require_actor_id(request)
    return await _serve(
        lambda: project_authority.create_project(
            workspace_id,
            parent_project_id=body.parent_project_id,
            name=body.name,
            principal_id=principal,
        ),
    )


@router.patch("/{project_id}", response_model=Project)
async def rename_project(
    workspace_id: str, project_id: str, body: RenameProjectBody, request: Request
) -> Project:
    """Rename a Project in place. Tabs re-read the canonical name; links keep working."""

    principal = require_actor_id(request)
    return await _serve(
        lambda: project_authority.rename_project(
            workspace_id, project_id, name=body.name, principal_id=principal
        ),
    )


@router.delete("/{project_id}", status_code=204)
async def delete_project(workspace_id: str, project_id: str, request: Request) -> None:
    """Delete an empty non-root Project; the tree rules refuse everything else."""

    principal = require_actor_id(request)
    return await _serve(
        lambda: project_authority.delete_project(workspace_id, project_id, principal),
    )
