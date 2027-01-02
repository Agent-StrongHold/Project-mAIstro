"""Workspace graph authoring over versioned GraphTemplates.

A contributor writes a candidate version. Nodes and edges change by writing
the next candidate; a stored version stays as it was. Only a Workspace owner
activates a candidate, and activation goes through the audited promotion
gate. A registered version is immutable, so delete refuses rather than
erasing a version a Run may already cite.
"""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.events.envelope import EventEnvelope, EventStore
from maistro.governance.promotion import PromotionApproval
from maistro.graph.definitions import Edge, GraphTemplate, Node
from maistro.graph.templates import (
    GraphTemplateConflict,
    GraphTemplateNotFound,
    GraphTemplateStore,
    promote_audited,
)
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/graphs", tags=["graphs"])

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


class GraphWrite(BaseModel):
    """A graph name, description, nodes, and edges. Extra fields are refused."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)


class ActivateBody(BaseModel):
    """The owner reason recorded when a candidate version is activated."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000, pattern=r"\S")


class GraphPromotionAudit:
    """Record one graph-template promotion on the canonical event store."""

    def __init__(
        self,
        events: EventStore,
        *,
        workspace_id: str,
        approval: PromotionApproval,
    ) -> None:
        """Bind the promotion audit to one Workspace and one approval."""
        self._events = events
        self._workspace_id = workspace_id
        self._approval = approval

    async def record(self, event: str, template_id: str, version: int) -> None:
        """Append the promotion event for this template version."""
        await self._events.append(
            EventEnvelope(
                type=f"graph_template.{event}",
                workspace_id=self._workspace_id,
                correlation_id=template_id,
                source="maistro_server.api.graphs",
                actor_id=self._approval.approver,
                payload={
                    "template_id": template_id,
                    "version": version,
                    "approver": self._approval.approver,
                    "reason": self._approval.reason,
                    "policy_id": self._approval.policy_id,
                },
            )
        )


def _container(request: Request) -> Any:
    """Return the app container, or 503 when the server has not attached one."""
    try:
        return request.app.state.container
    except AttributeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No graph template store is configured",
        ) from exc


def get_template_store(request: Request) -> GraphTemplateStore:
    """Return the graph template store, or 503 when it is not configured."""
    store = getattr(_container(request), "template_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No graph template store is configured",
        )
    return cast(GraphTemplateStore, store)


def get_event_store(request: Request) -> EventStore:
    """Return the event store used to record graph promotions."""
    container = _container(request)
    store = getattr(container, "event_store", None)
    if store is None:
        effects = getattr(container, "capability_effects", None)
        store = getattr(effects, "event_store", None) if effects is not None else None
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No event store is configured",
        )
    return cast(EventStore, store)


Templates = Annotated[GraphTemplateStore, Depends(get_template_store)]
Events = Annotated[EventStore, Depends(get_event_store)]


def _view(template: GraphTemplate) -> dict[str, Any]:
    """Return the stored template together with its content hash."""
    return {**template.model_dump(mode="json"), "content_hash": template.content_hash}


def _missing() -> HTTPException:
    """Return the 404 used for a missing graph and for a foreign Workspace."""
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph not found")


def _require_unique_nodes(nodes: list[Node]) -> None:
    """Refuse a graph whose node ids are not unique."""
    node_ids = [node.node_id for node in nodes]
    if len(node_ids) != len(set(node_ids)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="node_id values must be unique within a Graph",
        )


def _refuse_hook_template(template_id: str) -> None:
    """Refuse a hook template, which is authored through the hook API."""
    if template_id.startswith("hook/"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Hook templates are authored through the hook API",
        )


def _metadata_without_missing_entry(template: GraphTemplate) -> dict[str, Any]:
    """Drop an entry-node reference that no longer names a node on the graph."""
    metadata = dict(template.metadata)
    present = {node.node_id for node in template.nodes}
    for key in ("entry_node", "entry"):
        reference = metadata.get(key)
        if isinstance(reference, str) and reference not in present:
            metadata.pop(key, None)
    return metadata


async def _contributor(store: WorkspaceStore, workspace_id: str, principal: str) -> None:
    """Require Workspace contributor permission before a graph write."""
    membership = await require_workspace_membership(store, workspace_id, principal)
    if not membership.can_contribute:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace contributor permission required",
        )


async def _latest(
    templates: GraphTemplateStore, workspace_id: str, template_id: str
) -> GraphTemplate:
    """Return the latest version of a graph that belongs to this Workspace."""
    versions = await templates.versions(template_id)
    if not versions:
        raise _missing()
    found = await templates.get(template_id, version=versions[-1])
    if found is None or found.workspace_id != workspace_id:
        raise _missing()
    return found


async def _version(
    templates: GraphTemplateStore,
    workspace_id: str,
    template_id: str,
    version: int | None,
) -> GraphTemplate:
    """Return one graph version, or the latest version when none is named."""
    if version is None:
        return await _latest(templates, workspace_id, template_id)
    found = await templates.get(template_id, version=version)
    if found is None or found.workspace_id != workspace_id:
        raise _missing()
    return found


async def _next_candidate(
    templates: GraphTemplateStore,
    current: GraphTemplate,
    *,
    name: str | None = None,
    description: str | None = None,
    nodes: list[Node] | None = None,
    edges: list[Edge] | None = None,
) -> GraphTemplate:
    """Write the next candidate version, and refuse the write if the graph moved."""
    versions = await templates.versions(current.template_id)
    if not versions or versions[-1] != current.version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Graph changed; reload and retry",
        )
    next_nodes = current.nodes if nodes is None else nodes
    _require_unique_nodes(next_nodes)
    draft = current.model_copy(
        update={
            "version": current.version + 1,
            "lifecycle": "candidate",
            "name": current.name if name is None else name,
            "description": current.description if description is None else description,
            "nodes": next_nodes,
            "edges": current.edges if edges is None else edges,
        }
    )
    draft = draft.model_copy(update={"metadata": _metadata_without_missing_entry(draft)})
    try:
        return await templates.put(GraphTemplate.model_validate(draft.model_dump()))
    except GraphTemplateConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.get("")  # noqa: V103
async def list_graphs(
    workspace_id: str,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> list[dict[str, Any]]:
    """List the latest version of each graph in the Workspace."""
    await require_workspace_membership(workspaces, workspace_id, user_id(auth))
    latest: dict[str, GraphTemplate] = {}
    for template in await templates.list_for_workspace(workspace_id):
        held = latest.get(template.template_id)
        if held is None or template.version > held.version:
            latest[template.template_id] = template
    return [_view(template) for template in latest.values()]


@router.post("", status_code=status.HTTP_201_CREATED)  # noqa: V103
async def create_graph(
    workspace_id: str,
    body: GraphWrite,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> dict[str, Any]:
    """Create a candidate graph. A contributor may write; activation is separate."""
    await _contributor(workspaces, workspace_id, user_id(auth))
    _require_unique_nodes(body.nodes)
    try:
        created = GraphTemplate(
            workspace_id=workspace_id,
            name=body.name,
            description=body.description,
            nodes=body.nodes,
            edges=body.edges,
            lifecycle="candidate",
        )
        stored = await templates.put(created)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return _view(stored)


@router.get("/{template_id}")  # noqa: V103
async def get_graph(
    workspace_id: str,
    template_id: str,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    """Read one graph version from this Workspace."""
    await require_workspace_membership(workspaces, workspace_id, user_id(auth))
    return _view(await _version(templates, workspace_id, template_id, version))


@router.put("/{template_id}")  # noqa: V103
async def update_graph(
    workspace_id: str,
    template_id: str,
    body: GraphWrite,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> dict[str, Any]:
    """Write the next candidate with a replaced name, nodes, and edges."""
    await _contributor(workspaces, workspace_id, user_id(auth))
    _refuse_hook_template(template_id)
    current = await _latest(templates, workspace_id, template_id)
    updated = await _next_candidate(
        templates,
        current,
        name=body.name,
        description=body.description,
        nodes=body.nodes,
        edges=body.edges,
    )
    return _view(updated)


@router.delete("/{template_id}")  # noqa: V103
async def delete_graph(
    workspace_id: str,
    template_id: str,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> None:
    """Refuse deletion. A stored graph version stays immutable."""
    await _contributor(workspaces, workspace_id, user_id(auth))
    _refuse_hook_template(template_id)
    await _latest(templates, workspace_id, template_id)
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Graph template versions are immutable",
    )


@router.post("/{template_id}/nodes")  # noqa: V103
async def add_node(
    workspace_id: str,
    template_id: str,
    body: Node,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> dict[str, Any]:
    """Add one node by writing the next candidate version."""
    await _contributor(workspaces, workspace_id, user_id(auth))
    _refuse_hook_template(template_id)
    current = await _latest(templates, workspace_id, template_id)
    if any(node.node_id == body.node_id for node in current.nodes):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Node already exists")
    return _view(await _next_candidate(templates, current, nodes=[*current.nodes, body]))


@router.delete("/{template_id}/nodes/{node_id}")  # noqa: V103
async def remove_node(
    workspace_id: str,
    template_id: str,
    node_id: str,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> dict[str, Any]:
    """Remove one node and its edges by writing the next candidate version."""
    await _contributor(workspaces, workspace_id, user_id(auth))
    _refuse_hook_template(template_id)
    current = await _latest(templates, workspace_id, template_id)
    if not any(node.node_id == node_id for node in current.nodes):
        raise _missing()
    nodes = [node for node in current.nodes if node.node_id != node_id]
    edges = [
        edge for edge in current.edges if edge.from_node != node_id and edge.to_node != node_id
    ]
    return _view(await _next_candidate(templates, current, nodes=nodes, edges=edges))


@router.post("/{template_id}/edges")  # noqa: V103
async def add_edge(
    workspace_id: str,
    template_id: str,
    body: Edge,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> dict[str, Any]:
    """Add one edge by writing the next candidate version."""
    await _contributor(workspaces, workspace_id, user_id(auth))
    _refuse_hook_template(template_id)
    current = await _latest(templates, workspace_id, template_id)
    if any(edge.edge_id == body.edge_id for edge in current.edges):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Edge already exists")
    return _view(await _next_candidate(templates, current, edges=[*current.edges, body]))


@router.delete("/{template_id}/edges/{edge_id}")  # noqa: V103
async def remove_edge(
    workspace_id: str,
    template_id: str,
    edge_id: str,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
) -> dict[str, Any]:
    """Remove one edge by writing the next candidate version."""
    await _contributor(workspaces, workspace_id, user_id(auth))
    _refuse_hook_template(template_id)
    current = await _latest(templates, workspace_id, template_id)
    if not any(edge.edge_id == edge_id for edge in current.edges):
        raise _missing()
    edges = [edge for edge in current.edges if edge.edge_id != edge_id]
    return _view(await _next_candidate(templates, current, edges=edges))


@router.post("/{template_id}/versions/{version}/activate")  # noqa: V103
async def activate_graph(
    workspace_id: str,
    template_id: str,
    version: int,
    body: ActivateBody,
    auth: RequireAuth,
    workspaces: Workspaces,
    templates: Templates,
    events: Events,
) -> dict[str, Any]:
    """Activate one candidate version through the audited promotion gate."""
    principal = user_id(auth)
    await require_workspace_owner(workspaces, workspace_id, principal)
    _refuse_hook_template(template_id)
    candidate = await _version(templates, workspace_id, template_id, version)
    if candidate.lifecycle != "candidate":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"version {version} is {candidate.lifecycle}",
        )
    try:
        approval = PromotionApproval(approver=principal, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    audit = GraphPromotionAudit(events, workspace_id=workspace_id, approval=approval)
    try:
        await promote_audited(templates, template_id, version, audit=audit, approval=approval)
    except GraphTemplateNotFound as exc:
        raise _missing() from exc
    return _view(await _version(templates, workspace_id, template_id, version))
