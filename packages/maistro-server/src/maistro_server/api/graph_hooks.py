"""Graph hooks over HTTP (#94).

Members list, read and trigger hooks. Contributors propose candidate graphs,
and only a Workspace owner promotes one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.governance.promotion import PromotionApproval
from maistro.graph.definitions import Edge, GraphTemplate, Node
from maistro.graph.hooks import (
    MAX_HOOK_NODES,
    GraphHooks,
    HookCandidateInvalid,
    HookDefinition,
    HookInputInvalid,
    HookNotFound,
    HookScopeDenied,
)
from maistro.graph.nodes.base import NodeCompositionError
from maistro.graph.templates import GraphTemplateConflict, GraphTemplateNotFound
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.types.errors import AgentError
from maistro.workspaces import WorkspaceAuthorizationDenied, WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
    workspace_denial,
)

router = APIRouter(prefix="/{workspace_id}/hooks", tags=["hooks"])

RUN_ID_HEADER = "X-Maistro-Run-Id"

#: Domain refusals raised while preparing a hook input.
_DOMAIN_STATUS = {
    "CANVAS_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "EXPORT_FORMAT_UNSUPPORTED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "EXPORT_STATE_CHANGED": status.HTTP_409_CONFLICT,
}


def get_graph_hooks(request: Request) -> GraphHooks:
    hooks = getattr(request.app.state, "graph_hooks", None)
    if hooks is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Graph hooks are not configured",
        )
    return cast(GraphHooks, hooks)


Hooks = Annotated[GraphHooks, Depends(get_graph_hooks)]
Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    except (HookNotFound, GraphTemplateNotFound, HookScopeDenied) as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except (HookInputInvalid, HookCandidateInvalid) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GraphTemplateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RunConcurrencyExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NodeCompositionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AgentError as exc:
        code = str(getattr(exc, "code", ""))
        mapped = _DOMAIN_STATUS.get(code)
        if mapped is None:
            raise
        raise HTTPException(status_code=mapped, detail={"code": code, "reason": str(exc)}) from exc


class TriggerHookBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict[str, Any]
    project_id: str | None = Field(default=None, min_length=1)


class ProposeCandidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nodes: list[Node] = Field(min_length=1, max_length=MAX_HOOK_NODES)
    edges: list[Edge] = Field(default_factory=list, max_length=MAX_HOOK_NODES * 2)
    rationale: str = Field(default="", max_length=2000)


class PromoteCandidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000, pattern=r"\S")


def _summary(definition: HookDefinition) -> dict[str, Any]:
    return {
        "name": definition.name,
        "description": definition.description,
        "input_schema": definition.input_model.model_json_schema(),
        "terminal_kinds": sorted(definition.terminal_kinds),
        "required_outputs": sorted(definition.required_outputs),
        "capabilities": sorted(definition.capabilities),
        "allowed_kinds": None
        if definition.allowed_kinds is None
        else sorted(definition.allowed_kinds),
    }


def _template(template: GraphTemplate) -> dict[str, Any]:
    return {**template.model_dump(mode="json"), "content_hash": template.content_hash}


@router.get("")
async def list_hooks(
    workspace_id: str, auth: RequireAuth, workspaces: Workspaces, hooks: Hooks
) -> list[dict[str, Any]]:
    await require_workspace_membership(workspaces, workspace_id, user_id(auth))
    return [_summary(definition) for definition in hooks.list_hooks()]


@router.get("/{hook_name}")
async def get_hook(
    workspace_id: str, hook_name: str, auth: RequireAuth, workspaces: Workspaces, hooks: Hooks
) -> dict[str, Any]:
    caller = user_id(auth)
    await require_workspace_membership(workspaces, workspace_id, caller)
    with _refusals():
        view = await hooks.inspect(hook_name, workspace_id=workspace_id, actor_principal_id=caller)
    return {
        **_summary(view.definition),
        "active": _template(view.active),
        "versions": [_template(version) for version in view.versions],
    }


@router.post("/{hook_name}/trigger")
async def trigger_hook(
    workspace_id: str,
    hook_name: str,
    body: TriggerHookBody,
    response: Response,
    auth: RequireAuth,
    workspaces: Workspaces,
    hooks: Hooks,
) -> dict[str, Any]:
    caller = user_id(auth)
    await require_workspace_membership(workspaces, workspace_id, caller)
    with _refusals():
        result = await hooks.trigger(
            hook_name,
            workspace_id=workspace_id,
            project_id=body.project_id,
            inputs=body.inputs,
            actor_principal_id=caller,
        )
    response.headers[RUN_ID_HEADER] = result.run_id
    return {
        "hook": result.hook,
        "run_id": result.run_id,
        "status": result.status.value,
        "template_id": result.template_id,
        "template_version": result.template_version,
        "output": result.output,
        "error": result.error,
        "failure": result.failure,
    }


@router.post("/{hook_name}/candidates", status_code=status.HTTP_201_CREATED)
async def propose_hook_candidate(
    workspace_id: str,
    hook_name: str,
    body: ProposeCandidateBody,
    auth: RequireAuth,
    workspaces: Workspaces,
    hooks: Hooks,
) -> dict[str, Any]:
    caller = user_id(auth)
    membership = await require_workspace_membership(workspaces, workspace_id, caller)
    if not membership.can_contribute:
        raise HTTPException(status_code=403, detail="Workspace contributor permission required")
    with _refusals():
        candidate = await hooks.propose_candidate(
            hook_name,
            workspace_id=workspace_id,
            nodes=body.nodes,
            edges=body.edges,
            rationale=body.rationale,
            actor_principal_id=caller,
        )
    return _template(candidate)


@router.post("/{hook_name}/candidates/{version}/promote")
async def promote_hook_candidate(
    workspace_id: str,
    hook_name: str,
    version: int,
    body: PromoteCandidateBody,
    auth: RequireAuth,
    workspaces: Workspaces,
    hooks: Hooks,
) -> dict[str, Any]:
    caller = user_id(auth)
    await require_workspace_owner(workspaces, workspace_id, caller)
    approval = PromotionApproval(approver=caller, reason=body.reason)
    with _refusals():
        promoted = await hooks.promote_candidate(
            hook_name, version, workspace_id=workspace_id, approval=approval
        )
    return _template(promoted)


__all__ = [
    "get_graph_hooks",
    "get_hook",
    "list_hooks",
    "promote_hook_candidate",
    "propose_hook_candidate",
    "router",
    "trigger_hook",
]
