"""The ``canvas.chat`` and ``canvas.image`` graph hooks.

Canvas chat and image generation run the same way as every other product
effect: a hook trigger admits a canonical Run, and each model call crosses
the governed Binding/Invocation boundary on that Run's NodeRun and Attempt.
Callers, including the persistent Workshop Agent, trigger and improve these
hooks through :class:`~maistro.graph.hooks.GraphHooks`.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import BindingResolutionError, resolve_run_scoped_binding
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.image_generation import ImageGenerationEgress, ImageGenerationRequest
from maistro.capabilities.model_chat import ModelChatEgress
from maistro.capabilities.providers.image_gateway import IMAGE_GENERATE_CAPABILITY
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_CHAT_CAPABILITY,
    ModelChatRequest,
)
from maistro.graph.definitions import Node
from maistro.graph.execution_state import thaw_json_value
from maistro.graph.hook_nodes import (
    HookNode,
    HookStep,
    HookStepInput,
    HookStepOutput,
    HookStepResult,
)
from maistro.graph.hooks import GraphHooks, HookAdmission, HookDefinition, HookDelegate, HookResult
from maistro.graph.nodes import (
    NodeContext,
    ReplaySemantics,
    invoke_capability_effect,
    register_node,
)
from maistro.graph.nodes.base import KindCategory, replay_effect_key
from maistro.runs.model import RunStatus
from maistro_canvas.canvas.publishing import ExportError
from maistro_canvas.layers import AssetDefinition, AssetSheet, LayerKind

CANVAS_CHAT_HOOK = "canvas.chat"
CANVAS_IMAGE_HOOK = "canvas.image"
CHAT_KIND = "canvas.chat"
IMAGE_KIND = "canvas.image"
CANVAS_IMAGE_BINDING_ID = "canvas-image-gateway"
_SIZE = r"^[1-9][0-9]{1,3}x[1-9][0-9]{1,3}$"


class GenerationHookFailed(ExportError):
    """A Canvas generation Run did not complete."""

    code = "GENERATION_FAILED"

    def __init__(self, result: HookResult) -> None:
        super().__init__(result.error or f"{result.hook} Run ended {result.status.value}")
        self.run_id = result.run_id
        self.status = result.status.value
        self.failure_kind = str(result.failure.get("kind", ""))


class PromptRefused(ExportError):
    """Warden refused a prompt before any provider call."""

    code = "PROMPT_REFUSED"


class GenerationBindingMissing(ExportError):
    """No authorized Binding covers this Workspace and Project."""

    code = "GENERATION_BINDING_MISSING"


class CanvasChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    messages: list[dict[str, Any]] = Field(min_length=1, max_length=64)
    model: str = Field(default="", max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=32000)


class CanvasImageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt: str = Field(min_length=1, max_length=8000)
    model: str = Field(default="", max_length=200)
    size: str = Field(default="", max_length=20, pattern=r"^$|" + _SIZE[1:])
    n: int = Field(default=1, ge=1, le=4)
    quality: str | None = Field(default=None, max_length=20)


class ChatStepParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    system_prompt: str = Field(default="", max_length=8000)
    model: str = Field(default="", max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=32000)


class ImageStepParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    model: str = Field(default="", max_length=200)
    size: str = Field(default="", max_length=20, pattern=r"^$|" + _SIZE[1:])
    quality: str | None = Field(default=None, max_length=20)


@dataclass
class CanvasGenerationRuntime:
    effects: CapabilityEffectContext
    chat: ModelChatEgress
    images: ImageGenerationEgress
    blobs: Any
    scan: Callable[[str], Any]
    chat_binding_ids: tuple[str, ...]
    default_image_model: str = ""
    ensure_credentials: Callable[[str, str], None] | None = None
    assets: Any = None

    async def chat_binding(self, step: HookStep) -> Binding:
        if step.binding_ids:
            return await self._resolve_chat(step, step.binding_ids[0])
        found: list[Binding] = []
        for binding_id in self.chat_binding_ids:
            binding = await self.effects.bindings.get(binding_id)
            if (
                binding is not None
                and not binding.disabled
                and binding.capability == MODEL_CHAT_CAPABILITY
                and binding.workspace_id == step.workspace_id
                and binding.project_id == step.project_id
            ):
                found.append(binding)
        if len(found) != 1:
            raise GenerationBindingMissing(
                "canvas chat needs exactly one model.chat Binding in the Run's Workspace and Project"
            )
        return await self._resolve_chat(step, found[0].binding_id)

    async def _resolve_chat(self, step: HookStep, binding_id: str) -> Binding:
        try:
            return await resolve_run_scoped_binding(
                self.effects.bindings,
                binding_id,
                workspace_id=step.workspace_id,
                project_id=step.project_id,
                capability=MODEL_CHAT_CAPABILITY,
            )
        except BindingResolutionError as exc:
            raise GenerationBindingMissing(str(exc)) from exc

    async def image_binding(self, step: HookStep) -> Binding:
        if self.ensure_credentials is not None:
            self.ensure_credentials(step.workspace_id, step.project_id)
        binding_id = (
            step.binding_ids[0]
            if step.binding_ids
            else canvas_image_binding_id(step.workspace_id, step.project_id)
        )
        if not step.binding_ids and await self.effects.bindings.get(binding_id) is None:
            with contextlib.suppress(ValueError):
                await self.effects.bindings.put(
                    Binding(
                        binding_id=binding_id,
                        workspace_id=step.workspace_id,
                        project_id=step.project_id,
                        capability=IMAGE_GENERATE_CAPABILITY,
                        credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
                    )
                )
        if await self.effects.bindings.get(binding_id) is None:
            raise GenerationBindingMissing(
                f"no image.generate Binding {binding_id!r} is registered for this scope"
            )
        try:
            return await resolve_run_scoped_binding(
                self.effects.bindings,
                binding_id,
                workspace_id=step.workspace_id,
                project_id=step.project_id,
                capability=IMAGE_GENERATE_CAPABILITY,
            )
        except BindingResolutionError as exc:
            raise GenerationBindingMissing(str(exc)) from exc

    async def scan_prompt(self, text: str) -> None:
        verdict = self.scan(text)
        if hasattr(verdict, "__await__"):
            verdict = await verdict
        if verdict != "ALLOW":
            raise PromptRefused("prompt was refused before any provider call")


def canvas_image_binding_id(workspace_id: str, project_id: str) -> str:
    """The image Binding id ``canvas_runtime`` registers for this scope."""
    framed = "\x1f".join(f"{len(part)}:{part}" for part in (workspace_id, project_id))
    digest = hashlib.sha256(framed.encode()).hexdigest()[:12]
    return f"{CANVAS_IMAGE_BINDING_ID}@{workspace_id}/{project_id}/{digest}"


def _runtime(node: HookNode) -> CanvasGenerationRuntime:
    return node.service(CANVAS_CHAT_HOOK, CanvasGenerationRuntime)


def _text(messages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(
                str(item.get("text", ""))
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            )
    return "\n".join(parts)


def _chosen(request_value: Any, default: Any) -> Any:
    return default if request_value in (None, "") else request_value


def _chat_call(
    step: HookStep,
) -> tuple[CanvasChatInput, ChatStepParameters, list[dict[str, Any]]]:
    raw = {key: step.request[key] for key in CanvasChatInput.model_fields if key in step.request}
    if "messages" not in raw and isinstance(step.request.get("prompt"), str):
        raw["messages"] = [{"role": "user", "content": step.request["prompt"]}]
    request = CanvasChatInput.model_validate(raw)
    params = ChatStepParameters.model_validate(step.parameters)
    messages = list(request.messages)
    if params.system_prompt:
        messages = [{"role": "system", "content": params.system_prompt}, *messages]
    return request, params, messages


def _chat_model(step: HookStep, request: CanvasChatInput, params: ChatStepParameters) -> str:
    requested = request.model if step.hook == CANVAS_CHAT_HOOK else ""
    return str(_chosen(requested, params.model))


def _chat_raw_content(body: Mapping[str, Any]) -> str | list[Any]:
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ExportError("chat response has no message content")
    message = choices[0].get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return content
    raise ExportError("chat response content is not text")


class ChatOutput(HookStepOutput):
    content: str
    raw_content: str | list[Any]
    invocation_id: str
    model: str


@register_node
class CanvasChatNode(HookNode):
    """One governed chat completion inside a Canvas hook Run."""

    kind: ClassVar[str] = CHAT_KIND
    kind_category: ClassVar[KindCategory] = "sync.llm"
    output_schema: ClassVar[type[BaseModel]] = ChatOutput
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    display_name: ClassVar[str] = "Canvas chat"
    description: ClassVar[str] = "Runs one governed chat completion."
    hook_names: ClassVar[frozenset[str]] = frozenset({CANVAS_CHAT_HOOK, CANVAS_IMAGE_HOOK})
    hook_capabilities: ClassVar[frozenset[str]] = frozenset({MODEL_CHAT_CAPABILITY})
    parameter_model: ClassVar[type[BaseModel] | None] = ChatStepParameters

    def logical_effect_key(self, inputs: HookStepInput, ctx: NodeContext) -> str | None:
        return replay_effect_key(ctx, CHAT_KIND, thaw_json_value(inputs.hook_request))

    async def run_step(self, step: HookStep) -> HookStepResult:
        runtime = _runtime(self)
        request, params, messages = _chat_call(step)
        await runtime.scan_prompt(_text(messages))
        binding = await runtime.chat_binding(step)
        model = _chat_model(step, request, params)
        temperature = request.temperature if request.temperature is not None else params.temperature
        max_tokens = request.max_tokens if request.max_tokens is not None else params.max_tokens
        effect_key = replay_effect_key(step.ctx, CHAT_KIND, step.request)
        result = await invoke_capability_effect(
            lambda: runtime.chat.complete(
                binding=binding,
                run_id=step.ctx.run_id,
                node_run_id=step.ctx.node_run_id,
                attempt_id=step.ctx.attempt_id,
                effect_key=effect_key,
                request=ModelChatRequest(
                    model=model,
                    messages=messages,
                    temperature=0.5 if temperature is None else temperature,
                    max_tokens=max_tokens,
                ),
                actor_id=step.acting_principal_id,
            ),
            effect_key=effect_key,
        )
        raw_content = _chat_raw_content(result.body)
        content = raw_content if isinstance(raw_content, str) else json.dumps(raw_content)
        return HookStepResult(
            state={"prompt": content},
            outputs={
                "content": content,
                "raw_content": raw_content,
                "invocation_id": result.invocation_id,
                "model": result.model or model,
            },
        )


class ImageOutput(HookStepOutput):
    blob_refs: list[str]
    invocation_id: str
    model: str
    media_types: list[str]


@register_node
class CanvasImageNode(HookNode):
    """One governed image generation inside a Canvas hook Run."""

    kind: ClassVar[str] = IMAGE_KIND
    kind_category: ClassVar[KindCategory] = "sync.llm"
    output_schema: ClassVar[type[BaseModel]] = ImageOutput
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    display_name: ClassVar[str] = "Canvas image"
    description: ClassVar[str] = "Generates an image through governed image egress."
    hook_names: ClassVar[frozenset[str]] = frozenset({CANVAS_IMAGE_HOOK})
    hook_capabilities: ClassVar[frozenset[str]] = frozenset({IMAGE_GENERATE_CAPABILITY})
    parameter_model: ClassVar[type[BaseModel] | None] = ImageStepParameters

    def logical_effect_key(self, inputs: HookStepInput, ctx: NodeContext) -> str | None:
        return replay_effect_key(ctx, IMAGE_KIND, thaw_json_value(inputs.hook_request))

    async def run_step(self, step: HookStep) -> HookStepResult:
        runtime = _runtime(self)
        raw = dict(step.request)
        refined = step.state.get("prompt")
        if isinstance(refined, str) and refined.strip():
            raw["prompt"] = refined
        request = CanvasImageInput.model_validate(
            {key: raw[key] for key in CanvasImageInput.model_fields if key in raw}
        )
        params = ImageStepParameters.model_validate(step.parameters)
        await runtime.scan_prompt(request.prompt)
        binding = await runtime.image_binding(step)
        model = str(_chosen(request.model, _chosen(params.model, runtime.default_image_model)))
        size = str(_chosen(request.size, params.size) or "1024x1024")
        quality = request.quality if request.quality is not None else params.quality
        effect_payload = {**step.request, "prompt": request.prompt, "model": model, "size": size}
        effect_key = replay_effect_key(step.ctx, IMAGE_KIND, effect_payload)
        result = await invoke_capability_effect(
            lambda: runtime.images.generate(
                binding=binding,
                run_id=step.ctx.run_id,
                node_run_id=step.ctx.node_run_id,
                attempt_id=step.ctx.attempt_id,
                effect_key=effect_key,
                request=ImageGenerationRequest(
                    prompt=request.prompt, model=model, size=size, n=request.n, quality=quality
                ),
                actor_id=step.acting_principal_id,
            ),
            effect_key=effect_key,
        )
        blob_refs = list(result.refs)
        await record_generated_image(
            runtime.assets,
            run_id=step.ctx.run_id,
            workspace_id=step.workspace_id,
            project_id=step.project_id,
            prompt=request.prompt,
            blob_refs=blob_refs,
            invocation_id=result.invocation_id,
        )
        return HookStepResult(
            outputs={
                "blob_refs": blob_refs,
                "invocation_id": result.invocation_id,
                "model": result.model or model,
                "media_types": ["image/png"] * len(blob_refs),
            }
        )


def canvas_chat_hook() -> HookDefinition:
    return HookDefinition(
        name=CANVAS_CHAT_HOOK,
        description="Run Canvas chat through a governed model call.",
        input_model=CanvasChatInput,
        nodes=(Node(node_id="chat", node_type=CHAT_KIND, name="Chat"),),
        terminal_kinds=frozenset({CHAT_KIND}),
        required_outputs=frozenset({"content", "invocation_id", "raw_content"}),
        capabilities=frozenset({MODEL_CHAT_CAPABILITY}),
        allowed_kinds=frozenset({CHAT_KIND}),
    )


def canvas_image_hook() -> HookDefinition:
    return HookDefinition(
        name=CANVAS_IMAGE_HOOK,
        description="Generate a Canvas image through governed image egress.",
        input_model=CanvasImageInput,
        nodes=(Node(node_id="image", node_type=IMAGE_KIND, name="Image"),),
        edges=(),
        terminal_kinds=frozenset({IMAGE_KIND}),
        required_outputs=frozenset({"blob_refs", "invocation_id"}),
        capabilities=frozenset({MODEL_CHAT_CAPABILITY, IMAGE_GENERATE_CAPABILITY}),
        allowed_kinds=frozenset({CHAT_KIND, IMAGE_KIND}),
    )


def generated_asset_id(run_id: str) -> str:
    """Stable asset id for the image one generation Run produces."""
    return f"canvas-image:{run_id}"


async def record_generated_image(
    store: Any,
    *,
    run_id: str,
    workspace_id: str,
    project_id: str,
    prompt: str,
    blob_refs: list[str],
    invocation_id: str,
) -> AssetSheet:
    """Persist the versioned asset one completed image Run produced.

    The asset is scoped to the Run's Workspace. Replaying the same Run
    leaves the recorded revision unchanged.
    """
    if store is None:
        raise ExportError("generated asset store is not configured")
    if not blob_refs:
        raise ExportError("generated image has no stored bytes")
    asset_id = generated_asset_id(run_id)
    existing = await store.get_definition(asset_id, org_id=workspace_id)
    if existing is None:
        await store.register_definition(
            AssetDefinition(
                asset_id=asset_id,
                kind=LayerKind.PROP,
                base_prompt=prompt,
            ),
            org_id=workspace_id,
        )
    sheet = await store.get_sheet(asset_id, org_id=workspace_id)
    params = {
        "run_id": run_id,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "invocation_id": invocation_id,
    }
    if isinstance(sheet, AssetSheet) and sheet.generation_params.get("run_id") == run_id:
        return sheet
    revision = 1 if sheet is None else sheet.revision + 1
    recorded = AssetSheet(
        asset_id=asset_id,
        refs=tuple(blob_refs),
        sheet_image=blob_refs[0],
        revision=revision,
        generation_params=params,
    )
    await store.upsert_sheet(recorded, org_id=workspace_id)
    return recorded


async def admit_generation(
    hooks: GraphHooks,
    name: str,
    inputs: Mapping[str, Any],
    *,
    workspace_id: str,
    project_id: str | None = None,
    actor_principal_id: str | None = None,
    delegate: HookDelegate | None = None,
) -> HookAdmission:
    """Admit a generation hook Run and return before the graph executes."""
    return await hooks.admit(
        name,
        workspace_id=workspace_id,
        project_id=project_id,
        inputs=inputs,
        actor_principal_id=actor_principal_id,
        delegate=delegate,
    )


async def execute_generation(hooks: GraphHooks, admission: HookAdmission) -> HookResult:
    """Execute one admitted generation Run and require a completed output."""
    result = await hooks.execute(admission)
    if result.status is not RunStatus.COMPLETED or result.output is None:
        raise GenerationHookFailed(result)
    return result


async def trigger_generation(
    hooks: GraphHooks,
    name: str,
    inputs: Mapping[str, Any],
    *,
    workspace_id: str,
    project_id: str | None = None,
    actor_principal_id: str | None = None,
    delegate: HookDelegate | None = None,
) -> HookResult:
    admission = await admit_generation(
        hooks,
        name,
        inputs,
        workspace_id=workspace_id,
        project_id=project_id,
        actor_principal_id=actor_principal_id,
        delegate=delegate,
    )
    return await execute_generation(hooks, admission)


def image_output_refs(output: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Read the image hook's stored references and media types."""
    parsed = ImageOutput.model_validate(
        {
            "hook_request": output.get("hook_request") or {},
            "hook_state": output.get("hook_state") or {},
            "blob_refs": list(output.get("blob_refs") or []),
            "invocation_id": str(output.get("invocation_id") or "missing"),
            "model": str(output.get("model") or ""),
            "media_types": list(output.get("media_types") or []),
        }
    )
    return parsed.blob_refs, parsed.media_types


async def first_image_data_url(blobs: Any, refs: list[str]) -> str | None:
    if not refs:
        return None
    data = await blobs.get(refs[0])
    if data is None:
        return None
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


__all__ = [
    "CANVAS_CHAT_HOOK",
    "CANVAS_IMAGE_HOOK",
    "CanvasChatNode",
    "CanvasGenerationRuntime",
    "CanvasImageNode",
    "ChatOutput",
    "GenerationBindingMissing",
    "GenerationHookFailed",
    "ImageOutput",
    "PromptRefused",
    "admit_generation",
    "canvas_chat_hook",
    "canvas_image_binding_id",
    "canvas_image_hook",
    "execute_generation",
    "first_image_data_url",
    "generated_asset_id",
    "image_output_refs",
    "record_generated_image",
    "trigger_generation",
]
