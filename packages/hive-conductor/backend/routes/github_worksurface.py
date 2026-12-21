"""Project-scoped GitHub `issue -> PR -> checks` worksurface routes (#2808).

Mounted under `/v1/workspaces` alongside `routes/composition.py` and
`routes/project_widgets.py`, so the existing `/v1/workspaces` permission
policy (`workspaces.write` on mutations, membership-scoped reads) governs
every route with no new prefix and no new exemption.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from services import github_worksurface, project_composition
from services.request_principal import require_actor_id
from services.workspace_authority import visible_view

from maistro.tools.git.github_worksurface import GitHubWorksurfaceReadError

router = APIRouter(tags=["github-worksurface"])
_PROJECT_NOT_FOUND = "project not found"


class BindGitHubRepoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_full_name: str = Field(min_length=3, max_length=201)
    verify_remote: bool = True


class AdaptiveGitHubRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=500)
    issue_number: int | None = Field(default=None, ge=1)
    pr_number: int | None = Field(default=None, ge=1)
    head_sha: str | None = Field(default=None, min_length=7, max_length=64)


class WebhookInvalidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delivery_id: str | None = Field(default=None, max_length=128)
    event: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


def _correlation_id(request: Request) -> str | None:
    req_id = getattr(request.state, "request_id", None)
    return str(req_id) if req_id else None


async def _authorize(
    request: Request,
    workspace_id: str,
    project_id: str,
    *,
    write: bool,
) -> str:
    user_id = require_actor_id(request)
    if await visible_view(user_id, workspace_id) is None:
        raise HTTPException(status_code=404, detail=_PROJECT_NOT_FOUND)
    try:
        _project, can_write = await project_composition.authorize_composition(
            user_id, workspace_id, project_id
        )
    except project_composition.ProjectCompositionDenied:
        raise HTTPException(status_code=404, detail=_PROJECT_NOT_FOUND) from None
    if write and not can_write:
        raise HTTPException(
            status_code=403,
            detail="read-only Workspace members cannot change GitHub worksurface bindings",
        )
    return user_id


@router.get("/{workspace_id}/projects/{project_id}/github/binding")
async def get_project_github_binding(
    workspace_id: str, project_id: str, request: Request
) -> dict[str, Any]:
    """Return this Project's authorized GitHub repository binding (or unbound state)."""
    await _authorize(request, workspace_id, project_id, write=False)
    binding = github_worksurface.get_project_binding(workspace_id, project_id)
    return {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "bound": binding is not None,
        "binding": binding.model_dump(mode="json") if binding is not None else None,
    }


@router.put("/{workspace_id}/projects/{project_id}/github/binding")
async def put_project_github_binding(
    workspace_id: str,
    project_id: str,
    body: BindGitHubRepoBody,
    request: Request,
) -> dict[str, Any]:
    """Bind an authorized `owner/name` GitHub repository to this Project."""
    user_id = await _authorize(request, workspace_id, project_id, write=True)
    try:
        binding = await github_worksurface.bind_project_repo(
            user_id,
            workspace_id,
            project_id,
            body.repo_full_name,
            verify_remote=body.verify_remote,
            correlation_id=_correlation_id(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GitHubWorksurfaceReadError as exc:
        status_code = 429 if exc.kind == "rate_limited" else 502
        if exc.kind == "disconnected_credential":
            status_code = 401
        elif exc.kind == "restricted_object":
            status_code = 403
        raise HTTPException(status_code=status_code, detail=exc.message) from exc
    return {
        "ok": True,
        "bound": True,
        "binding": binding.model_dump(mode="json"),
    }


@router.delete("/{workspace_id}/projects/{project_id}/github/binding")
async def delete_project_github_binding(
    workspace_id: str, project_id: str, request: Request
) -> dict[str, Any]:
    """Revoke this Project's GitHub binding and purge its cached projections."""
    user_id = await _authorize(request, workspace_id, project_id, write=True)
    try:
        revoked = await github_worksurface.revoke_project_binding(
            user_id,
            workspace_id,
            project_id,
            correlation_id=_correlation_id(request),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"ok": True, "revoked": revoked}


@router.get("/{workspace_id}/projects/{project_id}/github/worksurface")
async def get_project_github_worksurface(
    workspace_id: str,
    project_id: str,
    request: Request,
    state: Literal["open", "closed", "all"] = Query(default="open"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=50),
    issue_number: int | None = Query(default=None, ge=1),
    pr_number: int | None = Query(default=None, ge=1),
    head_sha: str | None = Query(default=None, min_length=7, max_length=64),
    only_failing: bool = Query(default=False),
    force_refresh: bool = Query(default=False),
) -> dict[str, Any]:
    """Read-only live GitHub `issue -> PR -> checks` projection for this Project."""
    user_id = await _authorize(request, workspace_id, project_id, write=False)
    try:
        projection = await github_worksurface.read_worksurface(
            user_id,
            workspace_id,
            project_id,
            state=state,
            page=page,
            per_page=per_page,
            issue_number=issue_number,
            pr_number=pr_number,
            expected_head_sha=head_sha,
            only_failing=only_failing,
            force_refresh=force_refresh,
            correlation_id=_correlation_id(request),
        )
    except project_composition.ProjectCompositionDenied:
        raise HTTPException(status_code=404, detail=_PROJECT_NOT_FOUND) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return projection.model_dump(mode="json")


@router.post("/{workspace_id}/projects/{project_id}/github/adaptive-request")
async def post_project_github_adaptive_request(
    workspace_id: str,
    project_id: str,
    body: AdaptiveGitHubRequestBody,
    request: Request,
) -> dict[str, Any]:
    """Typed read-only worksurface request: composes/reuses adaptive regions without GitHub writes."""
    user_id = await _authorize(request, workspace_id, project_id, write=False)
    try:
        return await github_worksurface.resolve_adaptive_request(
            user_id,
            workspace_id,
            project_id,
            body.prompt,
            issue_number=body.issue_number,
            pr_number=body.pr_number,
            head_sha=body.head_sha,
            correlation_id=_correlation_id(request),
        )
    except github_worksurface.WriteIntentRefused as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except project_composition.ProjectCompositionDenied:
        raise HTTPException(status_code=404, detail=_PROJECT_NOT_FOUND) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{workspace_id}/projects/{project_id}/github/webhook-invalidate")
async def post_project_github_webhook_invalidate(
    workspace_id: str,
    project_id: str,
    body: WebhookInvalidateBody,
    request: Request,
) -> dict[str, Any]:
    """Deduplicate delivery ID and invalidate only this Project's authorized GitHub cache."""
    await _authorize(request, workspace_id, project_id, write=True)
    return github_worksurface.invalidate_from_webhook(
        delivery_id=body.delivery_id,
        event=body.event,
        payload=body.payload,
        scope_workspace_id=workspace_id,
        scope_project_id=project_id,
    )
