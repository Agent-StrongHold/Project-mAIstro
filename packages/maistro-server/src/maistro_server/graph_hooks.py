"""Composition of graph hooks and the Canvas export hook for maistro-server (#94)."""

from __future__ import annotations

import os
from typing import Any

import structlog

from maistro.graph.hooks import GraphHooks
from maistro.observability.correlation import current_execution_context

logger = structlog.get_logger()


class _ScopedCanvasBlobs:
    """Stamp each generated blob with the Run's Workspace and Project."""

    def __init__(self, store: Any) -> None:
        self._store = store

    async def put(self, data: bytes, *, media_type: str) -> str:
        from maistro_server.canvas_runtime import CanvasImageBlobStore

        context = current_execution_context()
        blobs = CanvasImageBlobStore(
            self._store, workspace_id=context.workspace_id, project_id=context.project_id
        )
        return await blobs.put(data, media_type=media_type)

    async def get(self, ref: str) -> bytes | None:
        data: bytes | None = await self._store.get_blob(ref)
        return data


async def wire_graph_hooks(app: Any, container: Any, engine: Any = None) -> GraphHooks | None:
    """Install the hook runtime, and the Canvas export hook when Canvas is wired."""
    if container.template_store is None or container.graph_run_store is None:
        logger.info("graph_hooks_unavailable", detail="container has no graph stores")
        return None
    custody = getattr(container, "delegation_custody", None)
    hooks = await GraphHooks.from_container(
        container, trusted_user_roots=custody, delegation_custody=custody
    )
    app.state.graph_hooks = hooks
    store = getattr(app.state, "canvas_store", None)
    if store is None:
        return hooks
    if getattr(app.state, "canvas_exporter", None) is None:
        _wire_export(app, container, hooks, store, engine)
    _wire_generation(app, container, hooks, store)
    return hooks


def _wire_export(app: Any, container: Any, hooks: GraphHooks, store: Any, engine: Any) -> None:
    exports = getattr(app.state, "canvas_exports", None)
    if exports is None and engine is None:
        logger.info("canvas_export_unavailable", detail="no durable export storage")
        return
    try:
        from maistro_canvas.canvas.export_hook import (
            CANVAS_EXPORT_HOOK,
            CanvasExportHook,
            CanvasExportRuntime,
        )
        from maistro_canvas.canvas.pg_export_store import PgExportStore
    except ImportError as exc:  # pragma: no cover - shipped envs always have it
        logger.error("canvas_export_unavailable", detail=f"maistro-canvas is missing ({exc})")
        return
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


def _generation_gateway(container: Any) -> tuple[Any, str, str] | None:
    """Return chat egress and string gateway credentials, or None when unwired."""
    chat = container.model_chat_egress
    config = getattr(container, "config", None)
    base_url = getattr(config, "litellm_url", None)
    api_key = getattr(config, "litellm_key", None)
    if chat is None or not isinstance(base_url, str) or not base_url.strip():
        return None
    if not isinstance(api_key, str):
        return None
    return chat, base_url, api_key


def _chat_binding_ids(config: Any) -> tuple[str, ...]:
    declared = getattr(config, "model_bindings", ())
    return tuple(
        item.binding_id for item in declared if isinstance(getattr(item, "binding_id", None), str)
    )


def _wire_generation(app: Any, container: Any, hooks: GraphHooks, store: Any) -> None:
    """Register canvas.chat and canvas.image when governed egress is available."""
    if getattr(app.state, "canvas_generation_wired", False):
        return
    gateway = _generation_gateway(container)
    if gateway is None:
        logger.info(
            "canvas_generation_unavailable", detail="governed model egress is not configured"
        )
        return
    chat, base_url, api_key = gateway
    try:
        from maistro.capabilities.image_generation import ImageGenerationEgress
        from maistro.capabilities.providers.llm_gateway import (
            DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            GatewayEndpoint,
        )
        from maistro.credentials.types import CredentialRecord
        from maistro_canvas.canvas.generation_hook import (
            CANVAS_CHAT_HOOK,
            CanvasGenerationRuntime,
            canvas_chat_hook,
            canvas_image_hook,
        )
        from maistro_server.canvas_runtime import WardenPromptScan
    except ImportError as exc:  # pragma: no cover - shipped envs always have it
        logger.error("canvas_generation_unavailable", detail=f"generation hook missing ({exc})")
        return

    blobs = _ScopedCanvasBlobs(store)
    images = ImageGenerationEgress(
        container.capability_effects,
        endpoint=GatewayEndpoint(base_url=base_url, api_key=api_key),
        blobs=blobs,
    )
    bindings = _chat_binding_ids(getattr(container, "config", None))

    def ensure_credentials(workspace_id: str, project_id: str) -> None:
        if not api_key:
            return
        container.capability_effects.credentials.add(
            workspace_id=workspace_id,
            project_id=project_id,
            record=CredentialRecord(
                key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
                provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
                api_key=api_key,
            ),
        )

    runtime = CanvasGenerationRuntime(
        effects=container.capability_effects,
        chat=chat,
        images=images,
        blobs=blobs,
        scan=WardenPromptScan(getattr(container, "warden", None)).scan_prompt,
        chat_binding_ids=bindings,
        default_image_model=os.environ.get("MAISTRO_CANVAS_DEFAULT_DRAFT_MODEL", ""),
        ensure_credentials=ensure_credentials,
        assets=getattr(app.state, "canvas_asset_store", None),
    )
    container.hook_services.provide(CANVAS_CHAT_HOOK, runtime)
    names = {definition.name for definition in hooks.list_hooks()}
    if canvas_chat_hook().name not in names:
        hooks.register(canvas_chat_hook())
    if canvas_image_hook().name not in names:
        hooks.register(canvas_image_hook())
    app.state.canvas_generation = runtime
    app.state.canvas_generation_wired = True
    logger.info("canvas_generation_wired", chat_bindings=len(bindings))


def unwire_graph_hooks(app: Any) -> None:
    """Drop what :func:`wire_graph_hooks` installed."""
    app.state.graph_hooks = None
    if getattr(app.state, "canvas_export_wired", False):
        app.state.canvas_exporter = None
        app.state.canvas_compositor = None
        if app.state.canvas_exports_owned:
            app.state.canvas_exports = None
        app.state.canvas_export_wired = False
    if getattr(app.state, "canvas_generation_wired", False):
        app.state.canvas_generation = None
        app.state.canvas_generation_wired = False


__all__ = ["unwire_graph_hooks", "wire_graph_hooks"]
