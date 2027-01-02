"""`agent.subagent` — one bounded model-and-tool loop inside a graph node (#3382)."""

from __future__ import annotations

import json
import os
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import CapabilityEffectContext, default_effect_context
from maistro.capabilities.model_chat import ModelChatEgress
from maistro.capabilities.providers.llm_gateway import GatewayEndpoint, ModelChatRequest
from maistro.graph.subagents import SubagentDefinition, SubagentDefinitionStore
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.workspaces.agent_delegation.identity import AgentNotFound, DelegatedAgent

from . import register_node
from .base import BaseNode, NodeContext, ReplaySemantics, replay_effect_key

ToolHandler = Callable[[dict[str, Any]], Awaitable[Any]]


class SubagentFailed(RuntimeError):
    """The Subagent refused the work or broke its contract."""


class AgentSubagentIn(BaseModel):
    definition_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    binding_id: str = Field(min_length=1)
    tool_bindings: dict[str, str] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)


class AgentSubagentOut(BaseModel):
    result: dict[str, Any]
    model_calls: int
    tool_calls: int


class _ToolProvider:
    def __init__(self, name: str, slot: str) -> None:
        self._name = name
        self._slot = slot

    @property
    def name(self) -> str:
        return self._name

    @property
    def slot(self) -> str:
        return self._slot

    @property
    def trust_tier(self) -> str:
        return "local"


def _gateway_endpoint() -> GatewayEndpoint:
    base_url = ""
    for name in ("MAISTRO_LLM_BASE_URL", "LITELLM_URL", "LITELLM_API_BASE"):
        value = os.environ.get(name, "").strip()
        if value:
            base_url = value.rstrip("/")
            break
    if not base_url:
        raise SubagentFailed("agent.subagent: no LLM base URL configured")
    api_key = ""
    for name in ("MAISTRO_LLM_API_KEY", "LITELLM_API_KEY", "LITELLM_MASTER_KEY"):
        value = os.environ.get(name, "").strip()
        if value:
            api_key = value
            break
    return GatewayEndpoint(base_url=base_url, api_key=api_key, timeout_s=60.0)


_SCHEMA_KEYS = frozenset(
    {"type", "required", "properties", "additionalProperties", "items", "enum"}
)


def _validate(schema: Mapping[str, Any], value: Any, *, label: str) -> None:
    try:
        _check_schema(schema, value)
    except ValueError as exc:
        raise SubagentFailed(f"subagent {label} violates its contract: {exc}") from exc


def _check_schema(schema: Mapping[str, Any], value: Any) -> None:
    _reject_unknown(schema)
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("value is outside the allowed set")
    expected = schema.get("type")
    if expected is not None and not _matches_type(expected, value):
        raise ValueError(f"expected {expected}")
    if expected == "object" or (expected is None and isinstance(value, dict)):
        _check_object(schema, value)
    _check_array(schema, expected, value)


def _reject_unknown(schema: Mapping[str, Any]) -> None:
    unknown = sorted(set(schema) - _SCHEMA_KEYS)
    if unknown:
        raise ValueError("unsupported contract keyword: " + ", ".join(unknown))


def _check_array(schema: Mapping[str, Any], expected: Any, value: Any) -> None:
    if expected != "array" or not isinstance(value, list) or "items" not in schema:
        return
    item_schema = schema["items"]
    if not isinstance(item_schema, Mapping):
        raise ValueError("array items must be an object schema")
    for item in value:
        _check_schema(item_schema, item)


def _matches_type(expected: Any, value: Any) -> bool:
    checks = {
        "object": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
        "string": lambda item: isinstance(item, str),
        "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
        "number": lambda item: isinstance(item, (int, float)) and not isinstance(item, bool),
        "boolean": lambda item: isinstance(item, bool),
        "null": lambda item: item is None,
    }
    check = checks.get(expected)
    return bool(check and check(value))


def _check_object(schema: Mapping[str, Any], value: Any) -> None:
    _require_fields(schema, value)
    properties = schema.get("properties") or {}
    if not isinstance(properties, Mapping):
        raise ValueError("properties must be an object")
    _check_extra(schema, value, properties)
    for name, item in value.items():
        nested = properties.get(name)
        if isinstance(nested, Mapping):
            _check_schema(nested, item)


def _require_fields(schema: Mapping[str, Any], value: Mapping[str, Any]) -> None:
    missing = [name for name in schema.get("required") or [] if name not in value]
    if missing:
        raise ValueError("missing " + ", ".join(missing))


def _check_extra(
    schema: Mapping[str, Any], value: Mapping[str, Any], properties: Mapping[str, Any]
) -> None:
    extra = set(value) - set(properties)
    additional = schema.get("additionalProperties", True)
    if additional is False and extra:
        raise ValueError("unexpected " + ", ".join(sorted(extra)))
    if additional is True or additional is False:
        return
    if not isinstance(additional, Mapping):
        raise ValueError("additionalProperties must be a boolean or a schema")
    for name in extra:
        _check_schema(additional, value[name])


def _tool_specs(names: tuple[str, ...]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {"name": name, "parameters": {"type": "object"}},
        }
        for name in names
    ]


def _message(body: Mapping[str, Any]) -> tuple[dict[str, Any], list[Any]]:
    choices = body.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else {}
    message = choice.get("message") if isinstance(choice, Mapping) else {}
    if not isinstance(message, dict):
        message = {}
    calls = message.get("tool_calls")
    return message, calls if isinstance(calls, list) else []


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise SubagentFailed("subagent tool arguments must be an object")
    return parsed


def _budget_ceiling(definition: SubagentDefinition, agent: DelegatedAgent) -> int | None:
    present = [
        value
        for value in (definition.model_budget_cents, agent.limits.model_budget_cents)
        if value is not None
    ]
    return min(present) if present else None


@register_node
class AgentSubagentNode(BaseNode[AgentSubagentIn, AgentSubagentOut]):
    """Run one Subagent definition as a governed loop on this Attempt."""

    kind: ClassVar[str] = "agent.subagent"
    kind_category: ClassVar = "sync.llm"
    input_schema: ClassVar[type[BaseModel]] = AgentSubagentIn
    output_schema: ClassVar[type[BaseModel]] = AgentSubagentOut
    cost_hint: ClassVar[float] = 3.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    external_io: ClassVar[bool] = True
    display_name: ClassVar[str] = "Agent: subagent"
    description: ClassVar[str] = (
        "Run one reusable Subagent definition: a bounded model loop whose tool "
        "calls are governed Invocations on this Attempt."
    )
    required_authorities: ClassVar[Mapping[str, str]] = {
        "definitions": "subagent_definitions",
        "agents": "delegated_agents",
    }
    optional_authorities: ClassVar[Mapping[str, str]] = {
        "effect_context": "effect_context",
        "registry": "provider_registry",
        "router": "llm_router",
        "tools": "subagent_tools",
    }

    def __init__(
        self,
        *,
        definitions: SubagentDefinitionStore | None = None,
        agents: Any = None,
        effect_context: CapabilityEffectContext | None = None,
        registry: Any = None,
        router: Any = None,
        tools: Mapping[str, ToolHandler] | None = None,
    ) -> None:
        self._definitions = definitions
        self._agents = agents
        self._effects = effect_context or default_effect_context()
        self._registry = registry if registry is not None else InMemoryProviderRegistry()
        self._router = router if router is not None else CostAwareRouter(self._registry)
        self._tools = {} if tools is None else tools

    def logical_effect_key(self, inputs: AgentSubagentIn, ctx: NodeContext) -> str | None:
        return replay_effect_key(ctx, "agent.subagent", inputs.model_dump(mode="json"))

    async def _execute(self, inputs: AgentSubagentIn, ctx: NodeContext) -> AgentSubagentOut:
        definition, agent = await self._admit(inputs, ctx)
        _validate(definition.input_schema, inputs.payload, label="input")
        ceiling = _budget_ceiling(definition, agent)
        if ceiling == 0:
            raise SubagentFailed("subagent spend exceeds its budget")
        return await self._loop(inputs, ctx, definition, agent, ceiling)

    async def _admit(
        self, inputs: AgentSubagentIn, ctx: NodeContext
    ) -> tuple[SubagentDefinition, DelegatedAgent]:
        if self._definitions is None or self._agents is None:
            raise SubagentFailed("agent.subagent has no definition or authority store")
        workspace_id = str(ctx.workspace_id or "")
        definition = await self._definitions.get(workspace_id, inputs.definition_id)
        if definition is None:
            raise SubagentFailed("subagent definition is not in this Workspace")
        agent = await self._load_agent(str(ctx.user_id or ""), inputs.agent_id)
        _require_task_scope(definition, agent, workspace_id)
        return definition, agent

    async def _load_agent(self, user_id: str, agent_id: str) -> DelegatedAgent:
        try:
            agent = await self._agents.get(user_id, agent_id)
            if not isinstance(agent, DelegatedAgent):
                raise SubagentFailed("subagent authority record is missing")
            return agent
        except AgentNotFound as exc:
            raise SubagentFailed("subagent authority record is missing") from exc

    async def _loop(
        self,
        inputs: AgentSubagentIn,
        ctx: NodeContext,
        definition: SubagentDefinition,
        agent: DelegatedAgent,
        ceiling: int | None,
    ) -> AgentSubagentOut:
        binding = await self._effects.bindings.resolve(
            inputs.binding_id,
            workspace_id=str(ctx.workspace_id or ""),
            project_id=str(ctx.project_id or ""),
            node_id=ctx.node_id,
            capability="model.chat",
        )
        egress = ModelChatEgress(
            self._effects,
            registry=self._registry,
            router=self._router,
            endpoint=_gateway_endpoint(),
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": definition.instructions},
            {"role": "user", "content": json.dumps(inputs.payload, sort_keys=True)},
        ]
        spent = 0.0
        tool_calls = 0
        for index in range(definition.max_model_calls):
            if ceiling is not None and spent >= ceiling:
                raise SubagentFailed("subagent spend exceeds its budget")
            result = await egress.complete(
                binding=binding,
                run_id=ctx.run_id,
                node_run_id=ctx.node_run_id,
                attempt_id=ctx.attempt_id,
                effect_key=f"agent.subagent.model:{index}",
                request=ModelChatRequest(
                    model=definition.model,
                    messages=messages,
                    tools=_tool_specs(definition.allowed_tools),
                    temperature=0.0,
                ),
                actor_id=agent.agent_id,
                user_requested=ctx.user_requested,
            )
            spent = _add_spend(spent, result.usage.cost_cents if result.usage else None, ceiling)
            message, calls = _message(result.body)
            if not calls:
                return _finish(definition, message, index + 1, tool_calls)
            messages.append(message)
            for call in calls:
                tool_calls += 1
                messages.append(
                    await self._run_tool(inputs, ctx, definition, agent, call, tool_calls - 1)
                )
        raise SubagentFailed("subagent exceeded its model-call limit")

    async def _run_tool(
        self,
        inputs: AgentSubagentIn,
        ctx: NodeContext,
        definition: SubagentDefinition,
        agent: DelegatedAgent,
        call: Any,
        index: int,
    ) -> dict[str, Any]:
        name, raw_arguments = _tool_call(call)
        if name not in definition.allowed_tools or name not in agent.limits.tools:
            raise SubagentFailed(f"subagent tool {name!r} is outside its approved set")
        handler, binding_id = self._tool_binding(inputs, name)
        arguments = _arguments(raw_arguments)
        binding = await self._effects.bindings.resolve(
            binding_id,
            workspace_id=str(ctx.workspace_id or ""),
            project_id=str(ctx.project_id or ""),
            node_id=ctx.node_id,
            capability=f"extension.tool:{name}",
        )
        invocation = await self._effects.invocations.invoke(
            binding=binding,
            run_id=ctx.run_id,
            node_run_id=ctx.node_run_id,
            attempt_id=ctx.attempt_id,
            effect_key=f"agent.subagent.tool:{index}",
            request=arguments,
            resolver=_tool_resolver(name, binding),
            executor=_tool_executor(handler),
            actor_id=agent.agent_id,
            user_requested=ctx.user_requested,
        )
        return {
            "role": "tool",
            "tool_call_id": str(call.get("id") or f"call-{index}"),
            "content": json.dumps(invocation.result, sort_keys=True),
        }

    def _tool_binding(self, inputs: AgentSubagentIn, name: str) -> tuple[Any, str]:
        handler = self._tools.get(name)
        binding_id = inputs.tool_bindings.get(name, "")
        if handler is None or not binding_id:
            raise SubagentFailed(f"subagent tool {name!r} has no governed binding")
        return handler, binding_id


def _require_task_scope(
    definition: SubagentDefinition, agent: DelegatedAgent, workspace_id: str
) -> None:
    if agent.kind != "task" or agent.retired_at is not None:
        raise SubagentFailed("subagent authority must be a live task agent")
    if agent.workspace_id != workspace_id:
        raise SubagentFailed("subagent authority belongs to another Workspace")
    extra = sorted(set(definition.allowed_tools) - set(agent.limits.tools))
    if extra:
        raise SubagentFailed("subagent tools exceed the task agent: " + ", ".join(extra))


def _tool_call(call: Any) -> tuple[str, Any]:
    function = call.get("function") if isinstance(call, Mapping) else None
    if not isinstance(function, Mapping):
        return "", {}
    return str(function.get("name") or ""), function.get("arguments")


def _tool_resolver(name: str, binding: Binding) -> Callable[[Binding], Awaitable[_ToolProvider]]:
    async def resolve(candidate: Binding) -> _ToolProvider:
        del candidate
        return _ToolProvider(name, binding.capability)

    return resolve


def _tool_executor(
    handler: ToolHandler,
) -> Callable[[Any, Any], Awaitable[Any]]:
    async def execute(provider: Any, payload: Any) -> Any:
        del provider
        arguments = payload if isinstance(payload, dict) else {}
        return await handler(arguments)

    return execute


def _add_spend(spent: float, cost: float | None, ceiling: int | None) -> float:
    if ceiling is None:
        return spent
    if cost is None:
        raise SubagentFailed("subagent spend exceeds its budget")
    total = spent + float(cost)
    if total > ceiling:
        raise SubagentFailed("subagent spend exceeds its budget")
    return total


def _finish(
    definition: SubagentDefinition,
    message: Mapping[str, Any],
    model_calls: int,
    tool_calls: int,
) -> AgentSubagentOut:
    content = str(message.get("content") or "")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise SubagentFailed("subagent output violates its contract") from exc
    _validate(definition.output_schema, parsed, label="output")
    if not isinstance(parsed, dict):
        raise SubagentFailed("subagent output violates its contract")
    return AgentSubagentOut(result=parsed, model_calls=model_calls, tool_calls=tool_calls)
