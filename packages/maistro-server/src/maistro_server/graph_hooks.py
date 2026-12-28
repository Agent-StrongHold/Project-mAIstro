"""Composition of graph hooks and the Canvas export hook for maistro-server (#94)."""

from __future__ import annotations

from typing import Any

import structlog

from maistro.graph.hooks import GraphHooks

logger = structlog.get_logger()


async def wire_graph_hooks(app: Any, container: Any, engine: Any = None) -> GraphHooks | None:
    """Install the hook runtime, and the Canvas export hook when Canvas is wired."""
    if container.template_store is None or container.graph_run_store is None:
        logger.info("graph_hooks_unavailable", detail="container has no graph stores")
        return None
    hooks = await GraphHooks.from_container(container)
    app.state.graph_hooks = hooks
    store = getattr(app.state, "canvas_store", None)
    if store is None or getattr(app.state, "canvas_exporter", None) is not None:
        return hooks
    exports = getattr(app.state, "canvas_exports", None)
    if exports is None and engine is None:
        logger.info("canvas_export_unavailable", detail="no durable export storage")
        return hooks
    try:
        from maistro_canvas.canvas.export_hook import (
            CANVAS_EXPORT_HOOK,
            CanvasExportHook,
            CanvasExportRuntime,
        )
        from maistro_canvas.canvas.pg_export_store import PgExportStore
    except ImportError as exc:  # pragma: no cover - shipped envs always have it
        logger.error("canvas_export_unavailable", detail=f"maistro-canvas is missing ({exc})")
        return hooks
    app.state.canvas_exports_owned = exports is None
    if exports is None:
        exports = PgExportStore(engine)
    runtime = CanvasExportRuntime(
        canvas_store=store, export_store=exports, effects=container.capability_effects
    )
    container.hook_services.provide(CANVAS_EXPORT_HOOK, runtime)
    app.state.canvas_exports = exports
    app.state.canvas_compositor = runtime.compositor
    app.state.canvas_exporter = CanvasExportHook(hooks, runtime)
    app.state.canvas_export_wired = True
    logger.info("canvas_export_wired", store=type(exports).__name__)
    return hooks


def unwire_graph_hooks(app: Any) -> None:
    """Drop what :func:`wire_graph_hooks` installed."""
    app.state.graph_hooks = None
    if getattr(app.state, "canvas_export_wired", False):
        app.state.canvas_exporter = None
        app.state.canvas_compositor = None
        if app.state.canvas_exports_owned:
            app.state.canvas_exports = None
        app.state.canvas_export_wired = False


__all__ = ["unwire_graph_hooks", "wire_graph_hooks"]
