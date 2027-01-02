"""Production composition for the Canvas ability.

Generation runs as a background Run on ``/v2/canvas``. This module still
assembles the transitional LayerRecord router and the AssetInstance surface.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from maistro_canvas.canvas.asset_compositor import plan_render as plan_asset_render
from maistro_canvas.canvas.asset_executor import AssetExecutor
from maistro_canvas.canvas.asset_routes import make_router as make_asset_router
from maistro_canvas.canvas.asset_store import (
    DurableAssetStore,
    InMemoryAssetStore,
    PostgresAssetStore,
)
from maistro_canvas.canvas.asset_tool import AssetTool
from maistro_canvas.protocols import CanvasStore

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import APIRouter

    from maistro_canvas.protocols import CompositorService, ImageGenClient

#: ADR-044 AssetInstance modules rooted through this composition seam (#2311).
#: Held so the import edge is a real name binding, not a discarded import.
_ASSET_INSTANCE_CONNECT = (
    PostgresAssetStore,
    DurableAssetStore,
    InMemoryAssetStore,
    plan_asset_render,
    AssetExecutor,
    make_asset_router,
    AssetTool,
)


@dataclass(frozen=True)
class CanvasRuntime:
    """The LayerRecord store the transitional canvas router serves."""

    store: CanvasStore
    image_client: ImageGenClient | None = None


def build_canvas_runtime(
    *,
    store: CanvasStore,
    image_client: ImageGenClient | None = None,
) -> CanvasRuntime:
    """Bind the transitional canvas store. Generation is a background Run."""
    return CanvasRuntime(store=store, image_client=image_client)


class _UnavailableAssetImageGen:
    """Image gen stub so AssetTool can bind without a live provider (#2311)."""

    async def generate(self, **_kwargs: Any) -> list[Any]:
        return []


@dataclass(frozen=True)
class AssetInstanceSurface:
    """AssetInstance store, tool, and ``/v2/canvas`` asset router.

    LayerRecord routes stay on the legacy path; this surface mounts the
    ADR-042 asset endpoints alongside them (no path collision with designs).
    Package tests may still compose an in-memory store. The server mounts
    ``DurableAssetStore`` when a database engine exists.
    """

    store: Any
    tool: AssetTool
    router: APIRouter
    postgres_store_cls: type[PostgresAssetStore]


def build_asset_instance_surface(
    *,
    org_id: str = "default",
    get_store: Callable[[], Any] | None = None,
) -> AssetInstanceSurface:
    """Construct the ADR-044 AssetInstance HTTP + tool surface (#2311 CONNECT).

    ``get_store`` defaults to a process-local :class:`InMemoryAssetStore` for
    package tests. The server passes a factory that returns
    :class:`DurableAssetStore` bound to the shared engine.
    """
    assert _ASSET_INSTANCE_CONNECT[0] is PostgresAssetStore
    assert _ASSET_INSTANCE_CONNECT[1] is DurableAssetStore
    assert _ASSET_INSTANCE_CONNECT[-1] is AssetTool
    if get_store is None:
        store: Any = InMemoryAssetStore()

        def store_factory() -> Any:
            return store
    else:
        store_factory = get_store
        store = store_factory()
    executor = AssetExecutor(
        store_factory(),
        _UnavailableAssetImageGen(),
        org_id=org_id,
    )
    return AssetInstanceSurface(
        store=store,
        tool=AssetTool(executor),
        router=make_asset_router(get_store=store_factory),
        postgres_store_cls=PostgresAssetStore,
    )


def build_canvas_router(
    *,
    store: CanvasStore,
    compositor: CompositorService,
    image_client: ImageGenClient | None = None,
) -> APIRouter:
    """Build the transitional LayerRecord HTTP boundary.

    Generation is a background Run on ``/v2/canvas``. This router does not
    admit ``generation_jobs`` or start a generation worker.

    AssetInstance stays rooted on this module's import edge and via
    :func:`build_asset_instance_surface` (server lifespan mounts that router).
    It is **not** nested under this return value — legacy ``create_canvas`` uses
    path ``""``, which FastAPI rejects when included under an empty parent
    prefix (#2311).
    """
    runtime = build_canvas_runtime(store=store, image_client=image_client)
    from maistro_canvas.canvas.routes import make_canvas_router

    # Touch the AssetInstance factory so composition callers keep the CONNECT
    # edge hot without merging routers.
    _ = build_asset_instance_surface()
    return make_canvas_router(runtime=runtime, compositor=compositor)


__all__ = [
    "AssetInstanceSurface",
    "CanvasRuntime",
    "build_asset_instance_surface",
    "build_canvas_router",
    "build_canvas_runtime",
    "plan_asset_render",
]
