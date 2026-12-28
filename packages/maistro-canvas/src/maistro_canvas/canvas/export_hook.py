"""The ``canvas.export`` graph hook (#94).

Export is a graph: by default a preprocessing step composites the pinned
design state and applies the caller's options, and a ``design.export`` step
produces the deliverable through the governed Binding/Invocation boundary.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import resolve_run_scoped_binding
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.graph.definitions import Edge, Node
from maistro.graph.execution_state import thaw_json_value
from maistro.graph.hook_nodes import (
    HookNode,
    HookStep,
    HookStepInput,
    HookStepOutput,
    HookStepResult,
)
from maistro.graph.hooks import (
    GraphHooks,
    HookCaller,
    HookDefinition,
    HookInputInvalid,
    HookResult,
)
from maistro.graph.nodes import (
    NodeContext,
    ReplaySemantics,
    invoke_capability_effect,
    register_node,
)
from maistro.graph.nodes.base import KindCategory, replay_effect_key, resumed_pause
from maistro.runs.model import RunStatus
from maistro_canvas.canvas.export_compositor import ExportCompositor
from maistro_canvas.canvas.publishing import (
    SUPPORTED_EXPORT_FORMATS,
    DesignExportProvider,
    ExportError,
    ExportFormatUnsupported,
    ExportPreprocessing,
    ExportStore,
    ExportVersion,
    GovernedCanvasExporter,
    canvas_state_digest,
)
from maistro_canvas.types import (
    CanvasNotFoundError,
    CanvasRecord,
    CompositeResult,
    LayerRecord,
    TextConfig,
)

CANVAS_EXPORT_HOOK = "canvas.export"
PREPROCESS_KIND = "canvas.export.preprocess"
EXPORT_KIND = "design.export"
EXPORT_CAPABILITY = "design.export"
_OPAQUE_FORMATS = frozenset({"jpg", "jpeg", "pptx"})


class ExportStateChanged(ExportError):
    """The design changed after the export pinned its state."""

    code = "EXPORT_STATE_CHANGED"


class ExportHookFailed(ExportError):
    """A ``canvas.export`` Run did not produce an export."""

    def __init__(self, result: HookResult) -> None:
        super().__init__(result.error or f"export Run ended {result.status.value}")
        self.run_id = result.run_id
        self.status = result.status.value
        self.failure_kind = str(result.failure.get("kind", ""))
        self.code = str(result.failure.get("code") or "EXPORT_FAILED")
        self.invocation_id: str | None = result.failure.get("invocation_id")
        self.invocation_status: str = str(result.failure.get("invocation_status", "unknown"))


class CanvasExportInput(BaseModel):
    """Input contract of ``canvas.export``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    canvas_id: str = Field(min_length=1, max_length=200)
    format: str = Field(default="png", max_length=20)
    #: ``None`` uses the graph's default quality, or 90.
    quality: int | None = Field(default=None, ge=1, le=100)
    preprocessing: ExportPreprocessing = Field(default_factory=ExportPreprocessing)
    published: bool = False
    design_project_id: str = Field(default="", max_length=200)
    #: The accepted state to export. Filled in at admission when omitted.
    state_digest: str = Field(default="", max_length=64)


DEFAULT_QUALITY = 90
_DEFAULTS_KEY = "export_defaults"
_PREPROCESS_STATE_KEYS = (
    "composite_ref",
    "snapshot_ref",
    "width",
    "height",
    "preprocessing",
    _DEFAULTS_KEY,
)


class ExportStepParameters(BaseModel):
    """Default export options a ``canvas.export`` step can set in its graph."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    quality: int | None = Field(default=None, ge=1, le=100)
    preprocessing: ExportPreprocessing = Field(default_factory=ExportPreprocessing)


def _sized(options: ExportPreprocessing) -> bool:
    return options.width is not None or options.height is not None


def _check_sizing(options: ExportPreprocessing) -> None:
    if options.scale is not None and _sized(options):
        raise ValueError("use either scale or width/height, not both")


def _check_options(fmt: str, options: ExportPreprocessing) -> None:
    _check_sizing(options)
    if options.background == "transparent" and fmt in _OPAQUE_FORMATS:
        raise ValueError(f"format {fmt!r} cannot have a transparent background")


def _overlay(base: ExportPreprocessing, top: ExportPreprocessing) -> ExportPreprocessing:
    """``top``'s set options over ``base``'s. Sizing is replaced as one choice."""
    merged = base.model_dump()
    if top.scale is not None or _sized(top):
        merged.update(scale=top.scale, width=top.width, height=top.height)
    if top.background is not None:
        merged["background"] = top.background
    return ExportPreprocessing(**merged)


def _graph_defaults(step: HookStep) -> ExportStepParameters:
    earlier = ExportStepParameters.model_validate(step.state.get(_DEFAULTS_KEY) or {})
    own = ExportStepParameters.model_validate(step.parameters)
    return ExportStepParameters(
        quality=own.quality if own.quality is not None else earlier.quality,
        preprocessing=_overlay(earlier.preprocessing, own.preprocessing),
    )


def effective_request(
    request: CanvasExportInput, defaults: ExportStepParameters
) -> CanvasExportInput:
    """Apply graph defaults beneath the options the caller supplied."""
    options = _overlay(defaults.preprocessing, request.preprocessing)
    _check_options(request.format, options)
    quality = request.quality or defaults.quality or DEFAULT_QUALITY
    return request.model_copy(update={"quality": quality, "preprocessing": options})


def export_binding_id(workspace_id: str, project_id: str) -> str:
    framed = json.dumps([workspace_id, project_id]).encode()
    return f"canvas-design-export@{hashlib.sha256(framed).hexdigest()[:32]}"


def _snapshot(canvas: CanvasRecord, layers: list[LayerRecord]) -> bytes:
    body = {"canvas": asdict(canvas), "layers": [asdict(layer) for layer in layers]}
    return json.dumps(body, default=str, sort_keys=True).encode()


def _times(body: dict[str, Any]) -> dict[str, Any]:
    for key in ("created_at", "updated_at", "archived_at"):
        if body.get(key):
            body[key] = datetime.fromisoformat(body[key])
    return body


def _restore(data: bytes) -> tuple[CanvasRecord, list[LayerRecord]]:
    body = json.loads(data)
    layers = []
    for raw in body["layers"]:
        raw = _times(raw)
        if raw.get("text_config") is not None:
            config = dict(raw["text_config"])
            config["shadow_offset"] = tuple(config["shadow_offset"])
            raw["text_config"] = TextConfig(**config)
        layers.append(LayerRecord(**raw))
    return CanvasRecord(**_times(body["canvas"])), layers


class CanvasExportRuntime:
    """The Canvas services the ``canvas.export`` steps use."""

    def __init__(
        self,
        *,
        canvas_store: Any,
        export_store: ExportStore,
        effects: CapabilityEffectContext,
        compositor: ExportCompositor | None = None,
    ) -> None:
        self.canvas_store = canvas_store
        self.export_store = export_store
        self.effects = effects
        self.compositor = compositor or ExportCompositor(canvas_store)
        self.provider = DesignExportProvider(self.compositor)

    async def load(
        self, canvas_id: str, owner: str, state_digest: str = ""
    ) -> tuple[CanvasRecord, list[LayerRecord]]:
        canvas = await self.canvas_store.get_canvas(canvas_id, org_id=owner)
        if canvas is None or canvas.org_id != owner or canvas.archived_at is not None:
            raise CanvasNotFoundError(f"design {canvas_id!r} not found")
        layers = list(await self.canvas_store.list_layers(canvas_id, org_id=owner))
        if state_digest and canvas_state_digest(canvas, layers) != state_digest:
            raise ExportStateChanged("the design changed after this export pinned its state")
        return canvas, layers

    async def prepare(self, caller: HookCaller, request: CanvasExportInput) -> CanvasExportInput:
        if request.format not in SUPPORTED_EXPORT_FORMATS:
            raise ExportFormatUnsupported(request.format)
        try:
            _check_options(request.format, request.preprocessing)
        except ValueError as exc:
            raise HookInputInvalid(str(exc)) from exc
        canvas, layers = await self.load(
            request.canvas_id, caller.owner_principal_id, request.state_digest
        )
        return request.model_copy(update={"state_digest": canvas_state_digest(canvas, layers)})

    async def preprocess(self, step: HookStep, request: CanvasExportInput) -> dict[str, Any]:
        defaults = _graph_defaults(step)
        effective = effective_request(request, defaults)
        canvas, layers = await self.load(
            request.canvas_id, step.owner_principal_id, request.state_digest
        )
        composite = await self.compositor.composite(
            canvas, layers, workspace_id=step.workspace_id, options=effective.preprocessing
        )
        return {
            "composite_ref": await self.export_store.put_content(composite.image_bytes),
            "snapshot_ref": await self.export_store.put_content(_snapshot(canvas, layers)),
            "width": composite.width,
            "height": composite.height,
            "preprocessing": effective.preprocessing.model_dump(mode="json"),
            _DEFAULTS_KEY: defaults.model_dump(mode="json"),
        }

    async def _content(self, ref: object) -> bytes:
        data = await self.export_store.get_content(str(ref))
        if data is None or hashlib.sha256(data).hexdigest() != ref:
            raise ExportError("preprocessed export content is missing")
        return data

    async def _binding(self, step: HookStep) -> Binding:
        binding_id = export_binding_id(step.workspace_id, step.project_id)
        if step.binding_ids:
            binding_id = step.binding_ids[0]
        elif await self.effects.bindings.get(binding_id) is None:
            # A concurrent first export may register the same Binding first.
            with contextlib.suppress(ValueError):
                await self.effects.bindings.put(
                    Binding(
                        binding_id=binding_id,
                        workspace_id=step.workspace_id,
                        project_id=step.project_id,
                        capability=EXPORT_CAPABILITY,
                        provider_name=self.provider.name,
                    )
                )
        return await resolve_run_scoped_binding(
            self.effects.bindings,
            binding_id,
            workspace_id=step.workspace_id,
            project_id=step.project_id,
            capability=EXPORT_CAPABILITY,
        )

    async def _resolve(self, binding: Binding) -> DesignExportProvider:
        if binding.provider_name not in ("", self.provider.name):
            raise ExportError(f"unknown design.export provider {binding.provider_name!r}")
        return self.provider

    async def export(self, step: HookStep, request: CanvasExportInput) -> ExportVersion:
        state = (
            step.state if "composite_ref" in step.state else await self.preprocess(step, request)
        )
        request = effective_request(request, _graph_defaults(step))
        canvas, layers = _restore(await self._content(state.get("snapshot_ref")))
        if (
            canvas.id != request.canvas_id
            or canvas.org_id != step.owner_principal_id
            or canvas_state_digest(canvas, layers) != request.state_digest
        ):
            raise ExportStateChanged("preprocessed state does not match the pinned design")
        composite = CompositeResult(
            canvas_id=canvas.id,
            image_bytes=await self._content(state["composite_ref"]),
            width=int(state["width"]),
            height=int(state["height"]),
        )
        if state.get("preprocessing") != request.preprocessing.model_dump(mode="json"):
            composite = await self.compositor.composite(
                canvas, layers, workspace_id=step.workspace_id, options=request.preprocessing
            )
        exporter = GovernedCanvasExporter(
            provider=self.provider,
            invocation_service=self.effects.invocations,
            export_store=self.export_store,
            binding=await self._binding(step),
            resolver=self._resolve,
        )
        return await exporter.export_canvas(
            canvas,
            layers,
            composite,
            fmt=request.format,
            run_id=step.ctx.run_id,
            node_run_id=step.ctx.node_run_id,
            attempt_id=step.ctx.attempt_id,
            quality=request.quality or DEFAULT_QUALITY,
            preprocessing=request.preprocessing,
            actor_principal_id=step.acting_principal_id,
            published=request.published,
            design_project_id=request.design_project_id,
        )


def _runtime(node: HookNode) -> CanvasExportRuntime:
    return node.service(CANVAS_EXPORT_HOOK, CanvasExportRuntime)


async def _pin_preprocess(
    runtime: CanvasExportRuntime, step: HookStep, request: CanvasExportInput
) -> HookStep:
    """Keep the composite pinned before the governed export can pause.

    A one-step graph preprocesses inside ``design.export``. Approval pauses
    that step, and the live design may change before the answer arrives.
    The continuation carries the stored refs so resume exports the pinned
    pixels instead of compositing the edited design.
    """
    if "composite_ref" in step.state:
        return step
    carried = resumed_pause(step.ctx)
    if "composite_ref" in carried and "snapshot_ref" in carried:
        pinned = {key: carried[key] for key in _PREPROCESS_STATE_KEYS if key in carried}
        return replace(step, state={**step.state, **pinned})
    return replace(step, state={**step.state, **await runtime.preprocess(step, request)})


class _ExportStep(HookNode):
    hook_names: ClassVar[frozenset[str]] = frozenset({CANVAS_EXPORT_HOOK})
    parameter_model: ClassVar[type[BaseModel] | None] = ExportStepParameters

    @classmethod
    def check_parameters(cls, parameters: Mapping[str, Any]) -> None:
        super().check_parameters(parameters)
        _check_sizing(ExportStepParameters.model_validate(dict(parameters)).preprocessing)


@register_node
class CanvasExportPreprocessNode(_ExportStep):
    """Composite the pinned design and apply preprocessing options."""

    kind: ClassVar[str] = PREPROCESS_KIND
    kind_category: ClassVar[KindCategory] = "sync.tool"
    display_name: ClassVar[str] = "Canvas export preprocessing"
    description: ClassVar[str] = "Composites the pinned design and applies export options."

    async def run_step(self, step: HookStep) -> HookStepResult:
        runtime = _runtime(self)
        request = CanvasExportInput.model_validate(step.request)
        return HookStepResult(state=await runtime.preprocess(step, request))


class CanvasExportOutput(HookStepOutput):
    export_id: str
    invocation_id: str
    format: str
    media_type: str
    sha256: str
    state_digest: str


@register_node
class DesignExportNode(_ExportStep):
    """Produce the deliverable through the governed design.export capability."""

    kind: ClassVar[str] = EXPORT_KIND
    kind_category: ClassVar[KindCategory] = "sync.tool"
    output_schema: ClassVar[type[BaseModel]] = CanvasExportOutput
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    display_name: ClassVar[str] = "Design export"
    description: ClassVar[str] = "Exports the pinned design through design.export."

    hook_capabilities: ClassVar[frozenset[str]] = frozenset({EXPORT_CAPABILITY})

    def logical_effect_key(self, inputs: HookStepInput, ctx: NodeContext) -> str | None:
        return replay_effect_key(ctx, EXPORT_KIND, thaw_json_value(inputs.hook_request))

    async def run_step(self, step: HookStep) -> HookStepResult:
        runtime = _runtime(self)
        request = CanvasExportInput.model_validate(step.request)
        step = await _pin_preprocess(runtime, step, request)
        version = await invoke_capability_effect(
            lambda: runtime.export(step, request),
            effect_key=replay_effect_key(step.ctx, EXPORT_KIND, step.request),
            continuation_metadata={
                key: step.state[key] for key in _PREPROCESS_STATE_KEYS if key in step.state
            },
        )
        return HookStepResult(
            outputs={
                "export_id": version.export_id,
                "invocation_id": version.invocation_id,
                "format": version.format,
                "media_type": version.media_type,
                "sha256": version.sha256,
                "state_digest": version.state_digest,
            }
        )


def canvas_export_hook(runtime: CanvasExportRuntime) -> HookDefinition:
    return HookDefinition(
        name=CANVAS_EXPORT_HOOK,
        description="Export a Canvas design as a governed deliverable.",
        input_model=CanvasExportInput,
        nodes=(
            Node(node_id="preprocess", node_type=PREPROCESS_KIND, name="Preprocess"),
            Node(node_id="export", node_type=EXPORT_KIND, name="Export"),
        ),
        edges=(Edge(edge_id="preprocess-export", from_node="preprocess", to_node="export"),),
        terminal_kinds=frozenset({EXPORT_KIND}),
        required_outputs=frozenset({"export_id", "invocation_id", "sha256"}),
        capabilities=frozenset({EXPORT_CAPABILITY}),
        allowed_kinds=frozenset({PREPROCESS_KIND, EXPORT_KIND}),
        prepare=runtime.prepare,
    )


@dataclass(frozen=True)
class CanvasExportOutcome:
    version: ExportVersion
    result: HookResult


class CanvasExportHook:
    """Trigger ``canvas.export`` and return the stored export version."""

    def __init__(self, hooks: GraphHooks, runtime: CanvasExportRuntime) -> None:
        self.hooks = hooks
        self.runtime = runtime
        hooks.register(canvas_export_hook(runtime))

    @property
    def supported_formats(self) -> tuple[str, ...]:
        return SUPPORTED_EXPORT_FORMATS

    @property
    def export_store(self) -> ExportStore:
        return self.runtime.export_store

    async def run_export(
        self,
        request: Mapping[str, Any],
        *,
        workspace_id: str,
        project_id: str | None = None,
        actor_principal_id: str | None = None,
        delegated_agent_principal_id: str | None = None,
    ) -> CanvasExportOutcome:
        caller = await self.hooks.authorize(
            workspace_id=workspace_id,
            project_id=project_id,
            actor_principal_id=actor_principal_id,
            delegated_agent_principal_id=delegated_agent_principal_id,
        )
        result = await self.hooks.trigger(
            CANVAS_EXPORT_HOOK,
            workspace_id=workspace_id,
            project_id=caller.project_id,
            inputs=request,
            actor_principal_id=actor_principal_id,
            delegated_agent_principal_id=delegated_agent_principal_id,
        )
        if result.status is not RunStatus.COMPLETED or result.output is None:
            raise ExportHookFailed(result)
        version = await self.export_store.get(
            str(request["canvas_id"]),
            str(result.output["export_id"]),
            org_id=caller.owner_principal_id,
        )
        if version is None:
            raise ExportHookFailed(result)
        return CanvasExportOutcome(version, result)


__all__ = [
    "CANVAS_EXPORT_HOOK",
    "DEFAULT_QUALITY",
    "EXPORT_CAPABILITY",
    "EXPORT_KIND",
    "PREPROCESS_KIND",
    "CanvasExportHook",
    "CanvasExportInput",
    "CanvasExportOutcome",
    "CanvasExportOutput",
    "CanvasExportPreprocessNode",
    "CanvasExportRuntime",
    "DesignExportNode",
    "ExportHookFailed",
    "ExportStateChanged",
    "ExportStepParameters",
    "canvas_export_hook",
    "effective_request",
    "export_binding_id",
]
