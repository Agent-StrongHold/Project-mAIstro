"""A Subagent node runs a bounded tool loop inside one graph node (#3382)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import (
    binding_scope_policy,
    new_in_memory_effect_context,
)
from maistro.capabilities.invocation import InvocationStatus
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
)
from maistro.credentials.types import CredentialRecord
from maistro.events.envelope import InMemoryEventStore
from maistro.graph.nodes import NodeContext
from maistro.graph.nodes.agent_subagent import (
    AgentSubagentIn,
    AgentSubagentNode,
    SubagentFailed,
    _arguments,
    _check_array,
    _check_object,
    _finish,
    _message,
    _tool_call,
    _tool_executor,
    _validate,
)
from maistro.graph.subagents import InMemorySubagentDefinitions, SubagentDefinition
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import ModelMetadata
from maistro.workspaces.agent_delegation import InMemoryWorkshopAgentGrantStore
from maistro.workspaces.agent_delegation.enforcement import AgentEffectGate
from maistro.workspaces.agent_delegation.identity import DelegationLimits
from maistro.workspaces.store import InMemoryWorkspaceStore

USER = "alice"
MODEL = "gemini-3.1-flash-lite"


def _limits(**changes: Any) -> DelegationLimits:
    base: dict[str, Any] = {
        "permissions": frozenset({"run", "spend.model", "tool.invoke"}),
        "tools": frozenset({"lookup"}),
        "may_delegate": True,
        "model_budget_cents": 50,
    }
    return DelegationLimits(**{**base, **changes})


def _definition(**changes: Any) -> SubagentDefinition:
    base: dict[str, Any] = {
        "definition_id": "researcher",
        "workspace_id": "pending",
        "instructions": "Look the topic up, then answer.",
        "allowed_tools": ("lookup",),
        "model": MODEL,
        "max_model_calls": 4,
        "model_budget_cents": 20,
        "input_schema": {
            "type": "object",
            "required": ["topic"],
            "properties": {"topic": {"type": "string"}},
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "required": ["answer"],
            "properties": {"answer": {"type": "string"}},
            "additionalProperties": False,
        },
    }
    return SubagentDefinition(**{**base, **changes})


def _ctx(workspace_id: str, *, user_requested: bool = False) -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="graph-1",
        node_id="sub-1",
        node_run_id="nr-1",
        attempt_id="att-1",
        user_id=USER,
        workspace_id=workspace_id,
        project_id="p1",
        user_requested=user_requested,
    )


class _Scene:
    def __init__(self) -> None:
        self.workspaces = InMemoryWorkspaceStore(project_store=InMemoryProjectScopeStore())
        self.definitions = InMemorySubagentDefinitions()
        self.effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
        self.tool_calls: list[dict[str, Any]] = []
        self.workspace_id = ""
        self.agent_id = ""
        self.model_binding = "subagent-model"
        self.tool_binding = "subagent-lookup"

    async def start(self, *, agent_tools: frozenset[str] | None = None) -> None:
        self.workspace_id = (
            await self.workspaces.create(creator_user_id=USER, name="W")
        ).workspace_id
        grants = InMemoryWorkshopAgentGrantStore(workspace_store=self.workspaces)
        parent = await grants.agents.ensure_persistent(USER, self.workspace_id)
        parent = await grants.agents.update(
            USER,
            parent.agent_id,
            _limits(tools=agent_tools or frozenset({"lookup"})),
            expected_revision=parent.revision,
        )
        child = await grants.agents.create_task(
            USER,
            parent_id=parent.agent_id,
            task_id="research",
            limits=_limits(tools=agent_tools or frozenset({"lookup"}), may_delegate=False),
        )
        self.agent_id = child.agent_id
        self.agents = grants.agents
        await self.definitions.put(_definition(workspace_id=self.workspace_id))
        await self.effects.bindings.put(
            Binding(
                created_at=datetime(2026, 10, 1, tzinfo=UTC),
                binding_id=self.model_binding,
                workspace_id=self.workspace_id,
                project_id="p1",
                capability="model.chat",
                credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
            )
        )
        await self.effects.bindings.put(
            Binding(
                created_at=datetime(2026, 10, 1, tzinfo=UTC),
                binding_id=self.tool_binding,
                workspace_id=self.workspace_id,
                project_id="p1",
                capability="extension.tool:lookup",
            )
        )
        self.effects.credentials.add(
            workspace_id=self.workspace_id,
            project_id="p1",
            record=CredentialRecord(
                key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
                provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
                api_key="test-litellm-key",
            ),
        )

    def node(self) -> AgentSubagentNode:
        registry = InMemoryProviderRegistry(
            models=[
                ModelMetadata(
                    name=MODEL,
                    provider="test-gateway",
                    cost_per_1k_input=1.0,
                    cost_per_1k_output=1.0,
                    latency_p50_ms=10,
                )
            ]
        )
        return AgentSubagentNode(
            definitions=self.definitions,
            agents=self.agents,
            effect_context=self.effects,
            registry=registry,
            router=CostAwareRouter(registry),
            tools={"lookup": self._lookup},
        )

    async def _lookup(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.tool_calls.append(arguments)
        return {"found": arguments.get("query", "")}


_GATEWAY_REPLIES: list[dict[str, Any]] = []


def _gateway(monkeypatch: pytest.MonkeyPatch, replies: list[dict[str, Any]]) -> None:
    _GATEWAY_REPLIES[:] = list(replies)

    class _Resp:
        status_code = 200

        def __init__(self, body: dict[str, Any]) -> None:
            self._body = body

        def json(self) -> Any:
            return self._body

    class _Client:
        is_closed = False

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *args: Any) -> None:
            pass

        async def post(self, url: str, *, json: Any = None, headers: Any = None) -> _Resp:
            del url, headers
            assert _GATEWAY_REPLIES, "the model was called more times than the test prepared"
            body = _GATEWAY_REPLIES.pop(0)
            body.setdefault("model", MODEL)
            body.setdefault("usage", {"prompt_tokens": 10, "completion_tokens": 5})
            return _Resp(body)

    monkeypatch.setenv("LITELLM_API_BASE", "http://gateway.test")
    monkeypatch.setenv("LITELLM_API_KEY", "test-key")
    monkeypatch.setattr(httpx, "AsyncClient", _Client)


async def _invocations(scene: _Scene, effect_key: str, binding_id: str) -> list[Any]:
    return await scene.effects.invocation_store.list_effect(
        run_id="run-1",
        node_run_id="nr-1",
        binding_id=binding_id,
        effect_key=effect_key,
    )


@pytest.mark.asyncio
async def test_a_tool_loop_records_every_call_on_the_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    _gateway(
        monkeypatch,
        [
            {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {
                                        "name": "lookup",
                                        "arguments": '{"query": "canvas"}',
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
            {"choices": [{"message": {"content": '{"answer": "durable"}'}}]},
        ],
    )

    result = await scene.node().run(
        {
            "definition_id": "researcher",
            "agent_id": scene.agent_id,
            "binding_id": scene.model_binding,
            "tool_bindings": {"lookup": scene.tool_binding},
            "payload": {"topic": "canvas"},
        },
        _ctx(scene.workspace_id),
    )

    assert result.success is True
    assert result.output is not None
    assert result.output.result == {"answer": "durable"}
    assert scene.tool_calls == [{"query": "canvas"}]
    model_calls = await _invocations(scene, "agent.subagent.model:0", scene.model_binding)
    later = await _invocations(scene, "agent.subagent.model:1", scene.model_binding)
    tools = await _invocations(scene, "agent.subagent.tool:0", scene.tool_binding)
    recorded = [*model_calls, *later, *tools]
    assert len(recorded) == 3
    assert {item.attempt_id for item in recorded} == {"att-1"}
    assert {item.status for item in recorded} == {InvocationStatus.COMPLETED}


@pytest.mark.asyncio
async def test_a_tool_outside_the_approved_set_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    _gateway(
        monkeypatch,
        [
            {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "function": {
                                        "name": "shell",
                                        "arguments": "{}",
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ],
    )

    result = await scene.node().run(
        {
            "definition_id": "researcher",
            "agent_id": scene.agent_id,
            "binding_id": scene.model_binding,
            "tool_bindings": {"lookup": scene.tool_binding},
            "payload": {"topic": "canvas"},
        },
        _ctx(scene.workspace_id),
    )

    assert result.success is False
    assert "shell" in (result.error_message or "")
    assert scene.tool_calls == []


@pytest.mark.asyncio
async def test_invalid_input_fails_before_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    _gateway(monkeypatch, [])

    result = await scene.node().run(
        {
            "definition_id": "researcher",
            "agent_id": scene.agent_id,
            "binding_id": scene.model_binding,
            "tool_bindings": {"lookup": scene.tool_binding},
            "payload": {"topic": 4},
        },
        _ctx(scene.workspace_id),
    )

    assert result.success is False
    assert "input" in (result.error_message or "").lower()


@pytest.mark.asyncio
async def test_spend_beyond_the_subagent_budget_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    await scene.definitions.put(_definition(workspace_id=scene.workspace_id, model_budget_cents=0))
    _gateway(monkeypatch, [{"choices": [{"message": {"content": '{"answer": "no"}'}}]}])

    result = await scene.node().run(
        {
            "definition_id": "researcher",
            "agent_id": scene.agent_id,
            "binding_id": scene.model_binding,
            "tool_bindings": {"lookup": scene.tool_binding},
            "payload": {"topic": "canvas"},
        },
        _ctx(scene.workspace_id),
    )

    assert result.success is False
    assert "budget" in (result.error_message or "").lower()


@pytest.mark.asyncio
async def test_output_that_violates_the_contract_fails_the_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    _gateway(monkeypatch, [{"choices": [{"message": {"content": '{"answer": 3}'}}]}])

    result = await scene.node().run(
        {
            "definition_id": "researcher",
            "agent_id": scene.agent_id,
            "binding_id": scene.model_binding,
            "tool_bindings": {"lookup": scene.tool_binding},
            "payload": {"topic": "canvas"},
        },
        _ctx(scene.workspace_id),
    )

    assert result.success is False
    assert "output" in (result.error_message or "").lower()


@pytest.mark.asyncio
async def test_definition_tools_cannot_exceed_the_task_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start(agent_tools=frozenset({"lookup"}))
    await scene.definitions.put(
        _definition(workspace_id=scene.workspace_id, allowed_tools=("lookup", "shell"))
    )
    _gateway(monkeypatch, [])

    result = await scene.node().run(
        {
            "definition_id": "researcher",
            "agent_id": scene.agent_id,
            "binding_id": scene.model_binding,
            "tool_bindings": {"lookup": scene.tool_binding},
            "payload": {"topic": "canvas"},
        },
        _ctx(scene.workspace_id),
    )

    assert result.success is False
    assert "shell" in (result.error_message or "")


@pytest.mark.asyncio
async def test_a_definition_outlives_the_store_that_wrote_it(tmp_path: Any) -> None:
    from maistro.graph.subagents import SqliteSubagentDefinitions

    path = tmp_path / "subagents.db"
    writer = SqliteSubagentDefinitions(path)
    await writer.put(_definition(workspace_id="ws-1"))
    await writer.close()

    reader = SqliteSubagentDefinitions(path)
    loaded = await reader.get("ws-1", "researcher")
    await reader.close()
    assert loaded is not None
    assert loaded.instructions == "Look the topic up, then answer."
    assert loaded.allowed_tools == ("lookup",)


def _run_inputs(scene: _Scene) -> dict[str, Any]:
    return {
        "definition_id": "researcher",
        "agent_id": scene.agent_id,
        "binding_id": scene.model_binding,
        "tool_bindings": {"lookup": scene.tool_binding},
        "payload": {"topic": "canvas"},
    }


@pytest.mark.asyncio
async def test_contract_refusals_cover_the_schema_subset() -> None:
    with pytest.raises(SubagentFailed, match="allowed set"):
        _validate({"enum": ["a"]}, "b", label="input")
    with pytest.raises(SubagentFailed, match="unsupported"):
        _validate({"type": "string", "pattern": "x"}, "a", label="input")
    with pytest.raises(ValueError, match="items"):
        _check_array({"items": "nope"}, "array", ["a"])
    with pytest.raises(SubagentFailed, match="properties"):
        _validate({"type": "object", "properties": ["topic"]}, {}, label="input")
    with pytest.raises(SubagentFailed, match="missing"):
        _validate({"type": "object", "required": ["topic"]}, {}, label="input")
    with pytest.raises(SubagentFailed, match="unexpected"):
        _validate(
            {"type": "object", "properties": {}, "additionalProperties": False},
            {"extra": 1},
            label="input",
        )
    _validate(
        {"type": "array", "items": {"type": "string"}},
        ["ok"],
        label="input",
    )
    _validate(
        {"type": "object", "additionalProperties": {"type": "string"}},
        {"answer": "ok"},
        label="output",
    )
    with pytest.raises(SubagentFailed, match="expected string"):
        _validate(
            {"type": "object", "additionalProperties": {"type": "string"}},
            {"answer": 123},
            label="output",
        )
    with pytest.raises(SubagentFailed, match="additionalProperties"):
        _validate({"type": "object", "additionalProperties": 1}, {"answer": "x"}, label="output")
    _check_object({"required": ["topic"]}, {"topic": "canvas"})
    message, calls = _message({"choices": [{"message": "nope"}]})
    assert message == {}
    assert calls == []
    assert _arguments({"query": "canvas"}) == {"query": "canvas"}
    assert _arguments("  ") == {}
    with pytest.raises(SubagentFailed, match="object"):
        _arguments("[1]")
    assert _tool_call("nope") == ("", {})
    with pytest.raises(SubagentFailed, match="output"):
        _finish(_definition(), {"content": "not-json"}, 1, 0)
    with pytest.raises(SubagentFailed, match="output"):
        _finish(
            _definition(output_schema={"type": "array", "items": {"type": "string"}}),
            {"content": '["x"]'},
            1,
            0,
        )
    execute = _tool_executor(lambda arguments: _echo(arguments))
    assert await execute(None, "nope") == {"seen": {}}


async def _echo(arguments: dict[str, Any]) -> dict[str, Any]:
    return {"seen": arguments}


@pytest.mark.asyncio
async def test_missing_authority_and_definition_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    _gateway(monkeypatch, [])
    bare = AgentSubagentNode()
    missing_store = await bare.run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert missing_store.success is False
    assert "store" in (missing_store.error_message or "")

    unknown = await scene.node().run(
        {**_run_inputs(scene), "definition_id": "missing"},
        _ctx(scene.workspace_id),
    )
    assert unknown.success is False
    assert "Workspace" in (unknown.error_message or "")

    absent = await scene.node().run(
        {**_run_inputs(scene), "agent_id": "maistro-agent:alice:ws:task:missing"},
        _ctx(scene.workspace_id),
    )
    assert absent.success is False
    assert "authority" in (absent.error_message or "")

    class _NotAnAgent:
        async def get(self, user_id: str, agent_id: str) -> object:
            del user_id, agent_id
            return object()

    impostor = scene.node()
    impostor._agents = _NotAnAgent()
    refused = await impostor.run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert refused.success is False
    assert "authority" in (refused.error_message or "")


@pytest.mark.asyncio
async def test_retired_persistent_and_foreign_agents_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    _gateway(monkeypatch, [])
    parent = next(agent for agent in await scene.agents.list(USER) if agent.kind == "persistent")
    persistent = await scene.node().run(
        {**_run_inputs(scene), "agent_id": parent.agent_id},
        _ctx(scene.workspace_id),
    )
    assert persistent.success is False
    assert "task agent" in (persistent.error_message or "")

    child = await scene.agents.get(USER, scene.agent_id)
    await scene.agents.retire(USER, child.agent_id, expected_revision=child.revision)
    retired = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert retired.success is False
    assert "authority" in (retired.error_message or "")

    other = _Scene()
    await other.start()
    await other.definitions.put(_definition(workspace_id=other.workspace_id))
    foreign = await other.node().run(
        {**_run_inputs(other), "agent_id": scene.agent_id},
        _ctx(other.workspace_id),
    )
    assert foreign.success is False


@pytest.mark.asyncio
async def test_tool_binding_spend_and_call_limit_refusals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    node = scene.node()
    key = node.logical_effect_key(AgentSubagentIn(**_run_inputs(scene)), _ctx(scene.workspace_id))
    other_node = _ctx(scene.workspace_id).model_copy(update={"node_id": "sub-2"})
    other_payload = AgentSubagentIn(**{**_run_inputs(scene), "payload": {"topic": "other"}})
    assert key is not None
    assert key.startswith("agent.subagent:run-1:sub-1:")
    assert key != node.logical_effect_key(AgentSubagentIn(**_run_inputs(scene)), other_node)
    assert key != node.logical_effect_key(other_payload, _ctx(scene.workspace_id))
    assert key == node.logical_effect_key(
        AgentSubagentIn(**_run_inputs(scene)), _ctx(scene.workspace_id)
    )

    _gateway(
        monkeypatch,
        [
            {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "function": {"name": "lookup", "arguments": {"query": "x"}},
                                }
                            ]
                        }
                    }
                ]
            }
        ],
    )
    unbound = await node.run(
        {**_run_inputs(scene), "tool_bindings": {}},
        _ctx(scene.workspace_id),
    )
    assert unbound.success is False
    assert "binding" in (unbound.error_message or "")

    scene = _Scene()
    await scene.start()
    await scene.definitions.put(
        _definition(workspace_id=scene.workspace_id, max_model_calls=1, model_budget_cents=20)
    )
    _gateway(
        monkeypatch,
        [
            {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"function": {"name": "lookup", "arguments": ""}},
                            ]
                        }
                    }
                ]
            }
        ],
    )
    limited = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert limited.success is False
    assert "model-call" in (limited.error_message or "")

    scene = _Scene()
    await scene.start()
    await scene.definitions.put(_definition(workspace_id=scene.workspace_id, model_budget_cents=1))
    _gateway(
        monkeypatch,
        [
            {
                "usage": {"prompt_tokens": 2000, "completion_tokens": 0},
                "choices": [{"message": {"content": '{"answer": "no"}'}}],
            }
        ],
    )
    over = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert over.success is False
    assert "budget" in (over.error_message or "")

    _gateway(
        monkeypatch,
        [{"usage": None, "choices": [{"message": {"content": '{"answer": "no"}'}}]}],
    )
    unpriced = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert unpriced.success is False
    assert "budget" in (unpriced.error_message or "")

    scene = _Scene()
    await scene.start()
    await scene.definitions.put(
        _definition(workspace_id=scene.workspace_id, model_budget_cents=1, max_model_calls=2)
    )
    _gateway(
        monkeypatch,
        [
            {
                "usage": {"prompt_tokens": 1000, "completion_tokens": 0},
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"function": {"name": "lookup", "arguments": "{}"}},
                            ]
                        }
                    }
                ],
            }
        ],
    )
    exhausted = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert exhausted.success is False
    assert "budget" in (exhausted.error_message or "")


@pytest.mark.asyncio
async def test_unlimited_spend_and_missing_gateway_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    child = await scene.agents.get(USER, scene.agent_id)
    parent = await scene.agents.get(USER, str(child.parent_id))
    await scene.agents.update(
        USER,
        parent.agent_id,
        _limits(model_budget_cents=None),
        expected_revision=parent.revision,
    )
    child = await scene.agents.get(USER, scene.agent_id)
    await scene.agents.update(
        USER,
        child.agent_id,
        _limits(model_budget_cents=None, may_delegate=False),
        expected_revision=child.revision,
    )
    await scene.definitions.put(
        _definition(workspace_id=scene.workspace_id, model_budget_cents=None)
    )
    _gateway(monkeypatch, [{"choices": [{"message": {"content": '{"answer": "ok"}'}}]}])
    unlimited = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert unlimited.success is True

    for name in (
        "MAISTRO_LLM_BASE_URL",
        "LITELLM_URL",
        "LITELLM_API_BASE",
        "MAISTRO_LLM_API_KEY",
        "LITELLM_API_KEY",
        "LITELLM_MASTER_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    missing = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert missing.success is False
    assert "base URL" in (missing.error_message or "")


def _tool_loop_replies() -> list[dict[str, Any]]:
    return [
        {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {
                                    "name": "lookup",
                                    "arguments": '{"query": "canvas"}',
                                },
                            }
                        ],
                    }
                }
            ]
        },
        {"choices": [{"message": {"content": '{"answer": "durable"}'}}]},
    ]


@pytest.mark.asyncio
async def test_the_production_gate_allows_an_approved_tool_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    scene.effects.invocations.install_agent_gate(
        AgentEffectGate(scene.agents, InMemoryEventStore())
    )
    _gateway(monkeypatch, _tool_loop_replies())

    asked = await scene.node().run(
        _run_inputs(scene), _ctx(scene.workspace_id, user_requested=True)
    )

    assert asked.success is True
    assert asked.output is not None
    assert asked.output.result == {"answer": "durable"}
    assert scene.tool_calls == [{"query": "canvas"}]

    scene = _Scene()
    await scene.start()
    scene.effects.invocations.install_agent_gate(
        AgentEffectGate(scene.agents, InMemoryEventStore())
    )
    _gateway(monkeypatch, _tool_loop_replies())
    unsolicited = await scene.node().run(_run_inputs(scene), _ctx(scene.workspace_id))
    assert unsolicited.success is False
    assert unsolicited.error_code == "InvocationApprovalRequired"
    assert scene.tool_calls == []


@pytest.mark.asyncio
async def test_the_production_gate_refuses_ungranted_model_and_tool_effects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = _Scene()
    await scene.start()
    child = await scene.agents.get(USER, scene.agent_id)
    await scene.agents.update(
        USER,
        child.agent_id,
        _limits(permissions=frozenset({"run"}), may_delegate=False),
        expected_revision=child.revision,
    )
    scene.effects.invocations.install_agent_gate(
        AgentEffectGate(scene.agents, InMemoryEventStore())
    )
    _gateway(monkeypatch, [{"choices": [{"message": {"content": '{"answer": "no"}'}}]}])
    refused_model = await scene.node().run(
        _run_inputs(scene), _ctx(scene.workspace_id, user_requested=True)
    )
    assert refused_model.success is False

    scene = _Scene()
    await scene.start()
    child = await scene.agents.get(USER, scene.agent_id)
    await scene.agents.update(
        USER,
        child.agent_id,
        _limits(permissions=frozenset({"run", "spend.model"}), may_delegate=False),
        expected_revision=child.revision,
    )
    scene.effects.invocations.install_agent_gate(
        AgentEffectGate(scene.agents, InMemoryEventStore())
    )
    _gateway(monkeypatch, _tool_loop_replies())
    refused_tool = await scene.node().run(
        _run_inputs(scene), _ctx(scene.workspace_id, user_requested=True)
    )
    assert refused_tool.success is False
    assert scene.tool_calls == []
