"""Workspace composition layouts on maistro-server (H-10).

A member reads the Home or Project composition. A contributor or owner
saves the layout the user authored, or composes the unpinned space. Every
instance must name a widget the host registry already governs. An unknown
widget is refused and is not stored. An outsider, a foreign Project, and a
revoked membership get the same 404 a missing Workspace gets.

Layouts persist through the core ``WorkspaceLayoutStore`` and survive a
process restart. Widget-data readers, undo, and Hive view machinery are
not part of this door.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maistro.projects.scope import ProjectScopeDenied
from maistro.workshop.model import (
    CompositionLayout,
    CompositionRecord,
    CompositionScope,
    LayoutConflictError,
    LayoutPersistenceError,
    PinnedRegionWriteError,
    WidgetInstance,
    WidgetNotAvailable,
)
from maistro.workshop.pg_store import PgWidgetRegistry, PgWorkspaceLayoutStore
from maistro.workshop.runtime import WorkshopCompositionRuntime
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.projects import get_project_scope_store
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

home_router = APIRouter(tags=["workspace-composition"])
project_router = APIRouter(tags=["workspace-composition"])

__all__ = [
    "close_workspace_composition",
    "compose_home_adaptive",
    "compose_project_adaptive",
    "configure_workspace_composition",
    "home_router",
    "open_workspace_composition",
    "project_router",
    "read_home_composition",
    "read_project_composition",
    "save_home_composition",
    "save_project_composition",
]

_runtime: WorkshopCompositionRuntime | None = None
_connections: list[Any] = []


class CompositionWrite(BaseModel):
    """A user-authored layout, bound to the revision the caller last read."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int | None = Field(default=None, ge=0)
    regions: list[WidgetInstance] = Field(default_factory=list)


class AdaptiveCompositionWrite(BaseModel):
    """Unpinned instances the Agent may place. Pinned space stays as saved."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int | None = Field(default=None, ge=0)
    regions: list[WidgetInstance] = Field(default_factory=list)


class CompositionView(BaseModel):
    """The stored composition a host renders."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    project_id: str | None
    host: Literal["home", "project"]
    revision: int
    regions: list[WidgetInstance]


def configure_workspace_composition(runtime: WorkshopCompositionRuntime | None) -> None:
    """Install the composition runtime served by the composition routes."""
    global _runtime
    _runtime = runtime


def _require_runtime() -> WorkshopCompositionRuntime:
    if _runtime is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No composition runtime is configured",
        )
    return _runtime


async def open_workspace_composition(*, data_dir: Path, pg_pool: Any) -> None:
    """Open the durable composition stores and bind them to the routes."""
    await close_workspace_composition()
    if pg_pool is not None:
        layouts: Any = PgWorkspaceLayoutStore(pg_pool)
        registry: Any = PgWidgetRegistry(pg_pool)
    else:
        # aiosqlite is the sqlite extra, not a mandatory server dependency.
        # Importing it at module load would stop a PostgreSQL install that
        # never opens this file.
        import aiosqlite

        from maistro.workshop.sqlite_store import SqliteWidgetRegistry, SqliteWorkspaceLayoutStore

        data_dir.mkdir(parents=True, exist_ok=True)
        path = str(data_dir / "workshop.sqlite")
        layout_conn = await aiosqlite.connect(path)
        registry_conn = await aiosqlite.connect(path)
        _connections.extend((layout_conn, registry_conn))
        layouts = SqliteWorkspaceLayoutStore(layout_conn)
        registry = SqliteWidgetRegistry(registry_conn)
    await layouts.ensure_schema()
    await registry.ensure_schema()
    configure_workspace_composition(WorkshopCompositionRuntime(layouts, registry))


async def close_workspace_composition() -> None:
    """Drop the composition runtime and close any sqlite connections it opened."""
    configure_workspace_composition(None)
    while _connections:
        connection = _connections.pop()
        await connection.close()


def _view(scope: CompositionScope, record: CompositionRecord) -> CompositionView:
    return CompositionView(
        workspace_id=scope.workspace_id,
        project_id=scope.project_id,
        host=scope.host,
        revision=record.revision,
        regions=list(record.layout.regions),
    )


def _layout(regions: list[WidgetInstance]) -> CompositionLayout:
    try:
        return CompositionLayout(regions=regions)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Composition layout is invalid",
        ) from exc


def _write_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (LayoutConflictError, PinnedRegionWriteError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, WidgetNotAvailable):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Composition layout is invalid",
        )
    if isinstance(exc, LayoutPersistenceError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Composition layout could not be stored",
        )
    raise exc


async def _require_contributor(
    store: WorkspaceStore,
    workspace_id: str,
    requester: str,
) -> None:
    membership = await require_workspace_membership(store, workspace_id, requester)
    if not membership.can_contribute:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace contributor permission required",
        )


async def _require_project(
    project_store: Any,
    workspace_id: str,
    project_id: str,
    requester: str,
) -> None:
    try:
        project = await project_store.get(project_id, principal_id=requester)
    except ProjectScopeDenied as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        ) from exc
    if project is None or project.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")


async def _read(scope: CompositionScope) -> CompositionView:
    runtime = _require_runtime()
    try:
        record = await runtime.load_composition(scope)
    except LayoutPersistenceError as exc:
        raise _write_error(exc) from exc
    return _view(scope, record)


async def _save(
    store: WorkspaceStore,
    scope: CompositionScope,
    requester: str,
    body: CompositionWrite,
) -> CompositionView:
    await _require_contributor(store, scope.workspace_id, requester)
    runtime = _require_runtime()
    try:
        record = await runtime.save_composition(
            scope,
            _layout(body.regions),
            expected_revision=body.expected_revision,
        )
    except Exception as exc:
        raise _write_error(exc) from exc
    return _view(scope, record)


async def _compose(
    store: WorkspaceStore,
    scope: CompositionScope,
    requester: str,
    body: AdaptiveCompositionWrite,
) -> CompositionView:
    await _require_contributor(store, scope.workspace_id, requester)
    runtime = _require_runtime()
    try:
        record = await runtime.compose_adaptive(
            scope,
            body.regions,
            expected_revision=body.expected_revision,
        )
    except Exception as exc:
        raise _write_error(exc) from exc
    return _view(scope, record)


@home_router.get("/{workspace_id}/composition")
async def read_home_composition(
    workspace_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
) -> CompositionView:
    """Return the Home composition for a Workspace the caller belongs to."""
    await require_workspace_membership(workspace_store, workspace_id, user_id(auth))
    return await _read(CompositionScope(host="home", workspace_id=workspace_id))


@home_router.put("/{workspace_id}/composition")
async def save_home_composition(
    workspace_id: str,
    body: CompositionWrite,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
) -> CompositionView:
    """Store the user-authored Home composition."""
    requester = user_id(auth)
    await require_workspace_membership(workspace_store, workspace_id, requester)
    return await _save(
        workspace_store,
        CompositionScope(host="home", workspace_id=workspace_id),
        requester,
        body,
    )


@home_router.post("/{workspace_id}/composition/adaptive")
async def compose_home_adaptive(
    workspace_id: str,
    body: AdaptiveCompositionWrite,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
) -> CompositionView:
    """Replace the unpinned Home space and leave pinned instances unchanged."""
    requester = user_id(auth)
    await require_workspace_membership(workspace_store, workspace_id, requester)
    return await _compose(
        workspace_store,
        CompositionScope(host="home", workspace_id=workspace_id),
        requester,
        body,
    )


@project_router.get("/{workspace_id}/projects/{project_id}/composition")
async def read_project_composition(
    workspace_id: str,
    project_id: str,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[Any, Depends(get_project_scope_store)],
) -> CompositionView:
    """Return a Project composition when the caller can see that Project."""
    requester = user_id(auth)
    await require_workspace_membership(workspace_store, workspace_id, requester)
    await _require_project(project_store, workspace_id, project_id, requester)
    return await _read(
        CompositionScope(host="project", workspace_id=workspace_id, project_id=project_id)
    )


@project_router.put("/{workspace_id}/projects/{project_id}/composition")
async def save_project_composition(
    workspace_id: str,
    project_id: str,
    body: CompositionWrite,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[Any, Depends(get_project_scope_store)],
) -> CompositionView:
    """Store the user-authored composition for one Project."""
    requester = user_id(auth)
    await require_workspace_membership(workspace_store, workspace_id, requester)
    await _require_project(project_store, workspace_id, project_id, requester)
    return await _save(
        workspace_store,
        CompositionScope(host="project", workspace_id=workspace_id, project_id=project_id),
        requester,
        body,
    )


@project_router.post("/{workspace_id}/projects/{project_id}/composition/adaptive")
async def compose_project_adaptive(
    workspace_id: str,
    project_id: str,
    body: AdaptiveCompositionWrite,
    auth: RequireAuth,
    workspace_store: Annotated[WorkspaceStore, Depends(get_workspace_store)],
    project_store: Annotated[Any, Depends(get_project_scope_store)],
) -> CompositionView:
    """Replace the unpinned Project space and leave pinned instances unchanged."""
    requester = user_id(auth)
    await require_workspace_membership(workspace_store, workspace_id, requester)
    await _require_project(project_store, workspace_id, project_id, requester)
    return await _compose(
        workspace_store,
        CompositionScope(host="project", workspace_id=workspace_id, project_id=project_id),
        requester,
        body,
    )
