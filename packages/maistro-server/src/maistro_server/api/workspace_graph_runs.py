"""Start a Workspace graph as a canonical Run (H-27).

A member starts the active version of a GraphTemplate. The champion start
runs the one active template the Workspace has marked as its champion.
Admission goes through ``RunStoreBoundary`` and execution through the durable
Graph executor. A candidate version never runs.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.graph.definitions import GraphTemplate
from maistro.graph.durable_runs import run_durable_graph
from maistro.graph.durable_runs.launch import durable_graph_launch_provenance
from maistro.graph.nodes.base import NodeCompositionError
from maistro.graph.templates import GraphTemplateNotFound, GraphTemplateStore, require_template
from maistro.projects.scope import ProjectNotFound
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.runs.model import RunStatus
from maistro.runs.store import RunIntegrityError
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.workspaces import WorkspaceAuthorizationDenied, WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
    workspace_denial,
)

router = APIRouter(prefix="/{workspace_id}", tags=["graph-runs"])

RUN_ID_HEADER = "X-Maistro-Run-Id"
CHAMPION_METADATA_KEY = "champion"

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


class GraphRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str = Field(min_length=1, max_length=200)
    version: int | None = Field(default=None, ge=1)
    project_id: str | None = Field(default=None, min_length=1)
    inputs: dict[str, Any] = Field(default_factory=dict)


class ChampionRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = Field(default=None, min_length=1)
    inputs: dict[str, Any] = Field(default_factory=dict)


def _container(request: Request) -> Any:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No runtime container is configured",
        )
    return container


def _templates(container: Any) -> GraphTemplateStore:
    store = getattr(container, "template_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Graph template store is configured",
        )
    return cast(GraphTemplateStore, store)


def _require_execution_stores(container: Any) -> None:
    if getattr(container, "run_store", None) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    if getattr(container, "graph_run_store", None) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No durable Graph store is configured",
        )
    if getattr(container, "project_scope_store", None) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Project store is configured",
        )
    if getattr(container, "workspace_store", None) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Workspace store is configured",
        )


def _resolver(container: Any) -> Callable[[str, Any], Any]:
    factory = getattr(container, "node_resolver", None)
    if callable(factory):
        return cast(Callable[[str, Any], Any], factory())
    from maistro.container import build_node_resolver

    return build_node_resolver(
        run_store=container.run_store,
        graph_run_store=container.graph_run_store,
    )


def _boundary(container: Any) -> RunStoreBoundary:
    return RunStoreBoundary(
        container.run_store,
        container.workspace_store,
        container.project_scope_store,
    )


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    except GraphTemplateNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RunConcurrencyExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"too many active runs for this {exc.scope}; retry shortly",
        ) from exc
    except NodeCompositionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc.args[0]) if exc.args else "unknown graph node",
        ) from exc
    except RunIntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


async def _project_id(
    container: Any,
    workspace_id: str,
    requested: str | None,
) -> str:
    projects = container.project_scope_store
    if requested is None:
        try:
            root = await projects.root_for_workspace(workspace_id)
        except ProjectNotFound as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Project not found"
            ) from exc
        return str(root.project_id)
    project = await projects.get(requested)
    if project is None or project.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return requested


async def _owned_template(
    store: GraphTemplateStore,
    workspace_id: str,
    template_id: str,
    *,
    version: int | None,
) -> GraphTemplate:
    owned = any(
        item.template_id == template_id for item in await store.list_for_workspace(workspace_id)
    )
    if not owned:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph not found")
    template = await require_template(store, template_id, version=version)
    if template.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph not found")
    return template


def _require_entry_node(graph: Any) -> None:
    explicit = graph.metadata.get("entry_node") or graph.metadata.get("entry")
    if not explicit:
        return
    node_id = str(explicit)
    if any(node.node_id == node_id for node in graph.nodes):
        return
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Graph entry node {node_id!r} does not exist",
    )


async def _champion_template(store: GraphTemplateStore, workspace_id: str) -> GraphTemplate:
    latest: dict[str, GraphTemplate] = {}
    for template in await store.list_for_workspace(workspace_id):
        if template.lifecycle != "active":
            continue
        held = latest.get(template.template_id)
        if held is None or template.version > held.version:
            latest[template.template_id] = template
    champions = [
        template
        for template in latest.values()
        if template.metadata.get(CHAMPION_METADATA_KEY) is True
    ]
    if not champions:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no champion graph")
    if len(champions) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace has more than one champion graph",
        )
    return champions[0]


def _receipt(
    record: Any,
    template: GraphTemplate,
    *,
    champion: bool,
) -> dict[str, Any]:
    output: dict[str, Any] | None = None
    if record.run.status is RunStatus.COMPLETED and isinstance(record.run.result, dict):
        output = dict(record.run.result)
    return {
        "run_id": record.run_id,
        "status": record.run.status.value,
        "template_id": template.template_id,
        "template_version": template.version,
        "project_id": record.run.project_id,
        "champion": champion,
        "output": output,
        "error": record.run.error,
    }


async def _start(
    *,
    container: Any,
    workspace_id: str,
    actor: str,
    template: GraphTemplate,
    project_id: str | None,
    inputs: dict[str, Any],
    champion: bool,
    response: Response,
) -> dict[str, Any]:
    _require_execution_stores(container)
    if not template.nodes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Graph has no nodes",
        )
    resolved_project = await _project_id(container, workspace_id, project_id)
    graph = template.instantiate(project_id=resolved_project, workspace_id=workspace_id)
    _require_entry_node(graph)
    resolver = _resolver(container)
    with _refusals():
        for node in graph.nodes:
            resolver(node.node_id, graph)
        provenance = {
            **durable_graph_launch_provenance(inputs=inputs),
            "graph_template_id": template.template_id,
            "graph_template_version": template.version,
        }
        if champion:
            provenance["champion"] = True
        run = await _boundary(container).create_run(
            graph,
            actor_principal_id=actor,
            provenance=provenance,
            initial_status=RunStatus.QUEUED,
        )
        record = await run_durable_graph(
            graph,
            store=container.graph_run_store,
            node_resolver=resolver,
            inputs=inputs,
            run_id=run.run_id,
            run_store=container.run_store,
            run_boundary=_boundary(container),
        )
    response.headers[RUN_ID_HEADER] = record.run_id
    return _receipt(record, template, champion=champion)


@router.post("/graph-runs")  # noqa: V103
async def start_graph_run(
    workspace_id: str,
    body: GraphRunBody,
    response: Response,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
) -> dict[str, Any]:
    caller = user_id(auth)
    await require_workspace_membership(workspaces, workspace_id, caller)
    container = _container(request)
    store = _templates(container)
    with _refusals():
        template = await _owned_template(
            store, workspace_id, body.template_id, version=body.version
        )
    return await _start(
        container=container,
        workspace_id=workspace_id,
        actor=caller,
        template=template,
        project_id=body.project_id,
        inputs=body.inputs,
        champion=False,
        response=response,
    )


@router.post("/champion-runs")  # noqa: V103
async def start_champion_run(
    workspace_id: str,
    body: ChampionRunBody,
    response: Response,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
) -> dict[str, Any]:
    caller = user_id(auth)
    await require_workspace_membership(workspaces, workspace_id, caller)
    container = _container(request)
    store = _templates(container)
    template = await _champion_template(store, workspace_id)
    return await _start(
        container=container,
        workspace_id=workspace_id,
        actor=caller,
        template=template,
        project_id=body.project_id,
        inputs=body.inputs,
        champion=True,
        response=response,
    )


__all__ = [
    "CHAMPION_METADATA_KEY",
    "ChampionRunBody",
    "GraphRunBody",
    "router",
    "start_champion_run",
    "start_graph_run",
]
