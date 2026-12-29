"""Behavioral tests for graph hooks (#94)."""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel, ConfigDict

from maistro.capabilities.binding import Binding
from maistro.container import create_container
from maistro.governance.promotion import PromotionApproval
from maistro.graph.definitions import Edge, Graph, GraphTemplate, Node
from maistro.graph.hook_nodes import (
    HOOK_PROVENANCE_KEY,
    HookNode,
    HookServices,
    HookServiceUnavailable,
    HookStep,
    HookStepOutput,
    HookStepResult,
)
from maistro.graph.hooks import (
    GraphHooks,
    HookCaller,
    HookCandidateInvalid,
    HookDefinition,
    HookInputInvalid,
    HookNotFound,
    HookScopeDenied,
    HookUnavailable,
    hook_template_id,
)
from maistro.graph.nodes import NodeContext, NodeResult, pause_until, register_node
from maistro.graph.nodes.base import NodeCompositionError
from maistro.graph.templates import GraphTemplateConflict, GraphTemplateNotFound
from maistro.runs.model import RunStatus
from maistro.types import AgentConfig
from maistro.workspaces.agent_delegation import AgentAuthorityRefused
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro.workspaces.model import WorkspaceRole


class EchoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    times: int = 1


class EchoOut(HookStepOutput):
    answer: str


@register_node
class StepNode(HookNode):
    kind: ClassVar[str] = "test.hook.step"

    async def run_step(self, step: HookStep) -> HookStepResult:
        trail = [*step.state.get("trail", []), step.parameters.get("label", "step")]
        return HookStepResult(state={"trail": trail, "seen": step.request["text"]})


@register_node
class FinalNode(HookNode):
    kind: ClassVar[str] = "test.hook.final"
    output_schema: ClassVar[type[BaseModel]] = EchoOut

    async def run_step(self, step: HookStep) -> HookStepResult:
        trail = "-".join(step.state.get("trail", []))
        answer = step.request["text"] * step.request["times"]
        return HookStepResult(
            state={"owner": step.owner_principal_id, "actor": step.acting_principal_id},
            outputs={"answer": f"{answer}|{trail}" if trail else answer},
        )


@register_node
class FailNode(HookNode):
    kind: ClassVar[str] = "test.hook.fail"

    async def run_step(self, step: HookStep) -> HookStepResult:
        error = RuntimeError("step broke")
        error.code = "BROKE"  # type: ignore[attr-defined]
        raise error


@register_node
class EmptyNode(HookNode):
    kind: ClassVar[str] = "test.hook.empty"
    output_schema: ClassVar[type[BaseModel]] = EchoOut

    async def run_step(self, step: HookStep) -> HookStepResult:
        return HookStepResult(outputs={"answer": ""})


@register_node
class ReservedNode(HookNode):
    kind: ClassVar[str] = "test.hook.reserved"
    output_schema: ClassVar[type[BaseModel]] = EchoOut

    async def run_step(self, step: HookStep) -> HookStepResult:
        return HookStepResult(outputs={"hook_request": {}})


@register_node
class ServiceNode(HookNode):
    kind: ClassVar[str] = "test.hook.service"
    output_schema: ClassVar[type[BaseModel]] = EchoOut

    async def run_step(self, step: HookStep) -> HookStepResult:
        return HookStepResult(outputs={"answer": self.service("greeting", str)})


@register_node
class CapableNode(FinalNode):
    kind: ClassVar[str] = "test.hook.capable"
    hook_capabilities: ClassVar[frozenset[str]] = frozenset({"mail.send"})


@register_node
class ScopedNode(FinalNode):
    kind: ClassVar[str] = "test.hook.scoped"
    hook_names: ClassVar[frozenset[str]] = frozenset({"other.hook"})


@register_node
class PauseNode(HookNode):
    kind: ClassVar[str] = "test.hook.pause"
    output_schema: ClassVar[type[BaseModel]] = EchoOut

    async def run_step(self, step: HookStep) -> HookStepResult:
        pause_until("awaiting_human_approval")


def _node(node_id: str, kind: str = "test.hook.final", **kwargs: Any) -> Node:
    return Node(node_id=node_id, node_type=kind, **kwargs)


def _edge(a: str, b: str, **kwargs: Any) -> Edge:
    return Edge(edge_id=f"{a}-{b}", from_node=a, to_node=b, **kwargs)


def _definition(name: str = "test.echo", **kwargs: Any) -> HookDefinition:
    values: dict[str, Any] = {
        "name": name,
        "input_model": EchoIn,
        "nodes": (_node("final"),),
        "terminal_kinds": frozenset({"test.hook.final"}),
        "required_outputs": frozenset({"answer"}),
    }
    values.update(kwargs)
    return HookDefinition(**values)


def _chain(*labels: str) -> tuple[tuple[Node, ...], tuple[Edge, ...]]:
    nodes = [_node(label, "test.hook.step", parameters={"label": label}) for label in labels]
    nodes.append(_node("final"))
    edges = [_edge(a.node_id, b.node_id) for a, b in itertools.pairwise(nodes)]
    return tuple(nodes), tuple(edges)


class Env:
    def __init__(self, container: Any, hooks: GraphHooks, workspace: str, project: str) -> None:
        self.container = container
        self.hooks = hooks
        self.ws = workspace
        self.project = project

    async def trigger(self, name: str = "test.echo", **kwargs: Any) -> Any:
        kwargs.setdefault("inputs", {"text": "hi"})
        if "delegated_agent_principal_id" not in kwargs:
            kwargs.setdefault("actor_principal_id", "alice")
        return await self.hooks.trigger(name, workspace_id=self.ws, **kwargs)


@pytest.fixture
async def env() -> AsyncIterator[Env]:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    workspace = await container.workspace_store.create(creator_user_id="alice", name="W")
    root = await container.project_scope_store.root_for_workspace(workspace.workspace_id)
    hooks = await GraphHooks.from_container(container)
    hooks.register(_definition())
    yield Env(container, hooks, workspace.workspace_id, root.project_id)
    await container.aclose()


def test_template_ids_are_deterministic_and_collision_free() -> None:
    assert hook_template_id("w", "a.b") == hook_template_id("w", "a.b")
    assert hook_template_id("w/a", "b.c") != hook_template_id("w", "a/b.c")
    assert hook_template_id("w:a", "b") != hook_template_id("w", "a:b")
    with pytest.raises(ValueError):
        hook_template_id(" ", "a.b")


@pytest.mark.parametrize(
    "kwargs",
    [{"name": "NoDots"}, {"nodes": ()}, {"terminal_kinds": frozenset()}],
)
def test_invalid_definitions_are_refused(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _definition(**kwargs)


async def test_registration_and_listing(env: Env) -> None:
    env.hooks.register(_definition("test.alpha"))
    assert [d.name for d in env.hooks.list_hooks()] == ["test.alpha", "test.echo"]
    with pytest.raises(ValueError, match="already registered"):
        env.hooks.register(_definition())
    with pytest.raises(HookNotFound):
        await env.trigger("test.missing")


async def test_one_step_hook_runs_on_a_canonical_run(env: Env) -> None:
    result = await env.trigger(inputs=EchoIn(text="ab", times=2))
    assert result.status is RunStatus.COMPLETED
    assert result.template_version == 1
    assert result.output["answer"] == "abab"
    assert result.output["hook_request"] == {"text": "ab", "times": 2}
    run = await env.container.run_store.get_run(result.run_id)
    assert run.provenance[HOOK_PROVENANCE_KEY] == "test.echo"
    assert run.project_id == env.project
    assert run.actor_principal_id == "alice"
    assert run.graph.materialize().source_template.template_id == hook_template_id(
        env.ws, "test.echo"
    )
    record = await env.container.graph_run_store.get(result.run_id)
    assert len(record.node_runs) == 1 and len(record.attempts) == 1


async def test_multi_step_hook_carries_the_request_forward(env: Env) -> None:
    nodes, edges = _chain("one", "two", "three")
    env.hooks.register(_definition("test.chain", nodes=nodes, edges=edges))
    result = await env.trigger("test.chain", project_id=env.project)
    assert result.output["answer"] == "hi|one-two-three"
    assert result.output["hook_state"]["seen"] == "hi"
    record = await env.container.graph_run_store.get(result.run_id)
    assert [n.result["hook_request"] for n in record.node_runs] == [{"text": "hi", "times": 1}] * 4


async def test_input_contract_and_prepare(env: Env) -> None:
    with pytest.raises(HookInputInvalid):
        await env.trigger(inputs={"text": "x", "unknown": 1})

    async def prepare(caller: HookCaller, value: EchoIn) -> EchoIn:
        return value.model_copy(update={"text": f"{value.text}@{caller.owner_principal_id}"})

    env.hooks.register(_definition("test.prepared", prepare=prepare))
    result = await env.trigger("test.prepared")
    assert result.output["answer"] == "hi@alice"


async def test_scope_is_enforced_before_seeding(env: Env) -> None:
    with pytest.raises(WorkspaceAuthorizationDenied):
        await env.trigger(actor_principal_id="mallory")
    store = env.container.template_store
    assert await store.versions(hook_template_id(env.ws, "test.echo")) == []
    other = await env.container.workspace_store.create(creator_user_id="alice", name="O")
    foreign = await env.container.project_scope_store.root_for_workspace(other.workspace_id)
    with pytest.raises(HookScopeDenied):
        await env.trigger(project_id=foreign.project_id)
    with pytest.raises(ValueError, match="exactly one"):
        await env.hooks.authorize(workspace_id=env.ws)
    assert await env.hooks._root_project("nowhere") == ""


async def test_delegated_agent_is_refused_even_with_a_live_grant(env: Env) -> None:
    """A grant alone is not authority (ADR-121426-c8e1): every operation fails closed."""
    grants = env.container.workshop_agent_grant_store
    await grants.grant(workspace_id=env.ws, agent_principal_id="bot", principal_id="alice")
    assert await grants.get_active_for_agent("bot") is not None
    prepared: list[HookCaller] = []

    async def prepare(caller: HookCaller, value: EchoIn) -> EchoIn:
        prepared.append(caller)
        return value

    env.hooks.register(_definition("test.prepared", prepare=prepare))
    agent = {"workspace_id": env.ws, "delegated_agent_principal_id": "bot"}
    with pytest.raises(AgentAuthorityRefused):
        await env.hooks.authorize(**agent)
    with pytest.raises(AgentAuthorityRefused):
        await env.trigger("test.prepared", delegated_agent_principal_id="bot")
    with pytest.raises(AgentAuthorityRefused):
        await env.trigger(project_id=env.project, delegated_agent_principal_id="bot")
    with pytest.raises(AgentAuthorityRefused):
        await env.hooks.inspect("test.echo", **agent)
    with pytest.raises(AgentAuthorityRefused):
        await env.hooks.propose_candidate("test.echo", nodes=[_node("f")], **agent)

    assert prepared == []
    for name in ("test.echo", "test.prepared"):
        assert await env.container.template_store.versions(hook_template_id(env.ws, name)) == []


async def test_candidate_runs_only_after_audited_promotion(env: Env) -> None:
    nodes, edges = _chain("better")
    candidate = await env.hooks.propose_candidate(
        "test.echo",
        workspace_id=env.ws,
        nodes=nodes,
        edges=edges,
        rationale="adds a step",
        actor_principal_id="alice",
    )
    assert candidate.version == 2 and candidate.lifecycle == "candidate"
    assert candidate.metadata["graph_hook"]["proposed_by"] == "alice"
    before = await env.trigger()
    assert (before.template_version, before.output["answer"]) == (1, "hi")

    with pytest.raises(WorkspaceAuthorizationDenied):
        await env.hooks.promote_candidate(
            "test.echo",
            2,
            workspace_id=env.ws,
            approval=PromotionApproval(approver="bot", reason="self"),
        )
    promoted = await env.hooks.promote_candidate(
        "test.echo",
        2,
        workspace_id=env.ws,
        approval=PromotionApproval(approver="alice", reason="looks good"),
    )
    assert promoted.lifecycle == "active"
    after = await env.trigger()
    assert (after.template_version, after.output["answer"]) == (2, "hi|better")

    events = env.container.capability_effects.event_store
    recorded = [e for stream in events._streams.values() for e in stream]
    kinds = [e.type for e in recorded if e.type.startswith("graph_hook.")]
    assert kinds == [
        "graph_hook.template_promotion_attempt",
        "graph_hook.template_promotion_committed",
    ]
    view = await env.hooks.inspect("test.echo", workspace_id=env.ws, actor_principal_id="alice")
    assert view.active.version == 2
    assert [v.version for v in view.versions] == [1, 2]


async def test_promotion_refusals(env: Env) -> None:
    approval = PromotionApproval(approver="alice", reason="ok")
    with pytest.raises(GraphTemplateNotFound):
        await env.hooks.promote_candidate("test.echo", 9, workspace_id=env.ws, approval=approval)
    for _ in range(2):
        await env.hooks.propose_candidate(
            "test.echo", workspace_id=env.ws, nodes=[_node("f")], actor_principal_id="alice"
        )
    await env.hooks.promote_candidate("test.echo", 3, workspace_id=env.ws, approval=approval)
    with pytest.raises(HookCandidateInvalid, match="is active"):
        await env.hooks.promote_candidate("test.echo", 3, workspace_id=env.ws, approval=approval)
    with pytest.raises(HookCandidateInvalid, match="older"):
        await env.hooks.promote_candidate("test.echo", 2, workspace_id=env.ws, approval=approval)
    template_id = hook_template_id(env.ws, "test.echo")
    await env.container.template_store.put(
        GraphTemplate(
            template_id=template_id,
            workspace_id=env.ws,
            version=4,
            lifecycle="candidate",
            name="x",
            nodes=[_node("f")],
            metadata={"entry_node": "f"},
        )
    )
    with pytest.raises(HookCandidateInvalid, match="entry node"):
        await env.hooks.promote_candidate("test.echo", 4, workspace_id=env.ws, approval=approval)


async def test_members_cannot_propose(env: Env) -> None:
    await env.container.workspace_store.set_membership(
        env.ws, user_id="bob", role=WorkspaceRole.MEMBER, principal_id="alice"
    )
    with pytest.raises(WorkspaceAuthorizationDenied):
        await env.hooks.propose_candidate(
            "test.echo", workspace_id=env.ws, nodes=[_node("f")], actor_principal_id="bob"
        )


_F = _node("f")
_S = _node("s", "test.hook.step")


@pytest.mark.parametrize(
    ("nodes", "edges", "message"),
    [
        ([_node("x", "nope.kind")], [], "unknown node kind"),
        ([_node("x", "transform.alias_keys")], [], "does not carry"),
        ([_node("x", "test.hook.scoped")], [], "cannot be used"),
        ([_node("x", "test.hook.capable")], [], "unauthorized capabilities"),
        ([_node("x", parameters={"hook_request": {}})], [], "reserved inputs"),
        ([_S], [], "ends in"),
        ([_F, _node("f")], [], "unique"),
        ([_F], [_edge("f", "zz")], "missing node"),
        ([_F, _node("g")], [], "exactly one entry"),
        (
            [_F, _node("a", "test.hook.step"), _node("b", "test.hook.step")],
            [_edge("a", "b"), _edge("b", "a")],
            "reachable",
        ),
        (
            [_S, _node("t", "test.hook.step"), _F],
            [_edge("s", "t"), _edge("t", "f"), _edge("f", "t")],
            "cycle",
        ),
        ([_S, _F], [_edge("s", "f", condition="true")], "unconditional"),
        ([_node("x", binding_ids=["missing"])], [], "not authorized"),
        ([_node("x", parameters={"binding_id": "missing"})], [], "not authorized"),
        ([_node("x", inputs={"binding_ids": ["missing"]})], [], "not authorized"),
        ([_node("x", metadata={"run_id": "r"})], [], "live execution state"),
        ([], [], "between 1 and"),
    ],
)
async def test_invalid_candidates_are_refused(
    env: Env, nodes: list[Node], edges: list[Edge], message: str
) -> None:
    with pytest.raises(HookCandidateInvalid, match=message):
        await env.hooks.propose_candidate(
            "test.echo",
            workspace_id=env.ws,
            nodes=nodes,
            edges=edges,
            actor_principal_id="alice",
        )


async def test_binding_and_kind_authorization(env: Env) -> None:
    bindings = env.container.capability_effects.bindings
    await bindings.put(
        Binding(
            binding_id="ok", workspace_id=env.ws, project_id=env.project, capability="mail.send"
        )
    )
    await bindings.put(
        Binding(binding_id="bad", workspace_id=env.ws, project_id=env.project, capability="x.y")
    )
    env.hooks.register(
        _definition(
            "test.mail",
            capabilities=frozenset({"mail.send"}),
            allowed_kinds=frozenset({"test.hook.final", "test.hook.capable"}),
            terminal_kinds=frozenset({"test.hook.final", "test.hook.capable"}),
        )
    )

    async def propose(*nodes: Node) -> GraphTemplate:
        return await env.hooks.propose_candidate(
            "test.mail", workspace_id=env.ws, nodes=nodes, actor_principal_id="alice"
        )

    assert (await propose(_node("m", "test.hook.capable", binding_ids=["ok"]))).version == 2
    with pytest.raises(HookCandidateInvalid, match="not authorized"):
        await propose(_node("m", binding_ids=["bad"]))
    with pytest.raises(HookCandidateInvalid, match="not allowed"):
        await propose(_S)


def test_terminal_must_produce_required_outputs() -> None:
    with pytest.raises(HookCandidateInvalid, match="does not produce"):
        from maistro.graph.hooks import _check_terminal

        _check_terminal(_definition(required_outputs=frozenset({"other"})), _F)


async def test_diamond_graph_is_accepted(env: Env) -> None:
    nodes = [_node("a", "test.hook.step"), _node("b", "test.hook.step"), _F]
    edges = [_edge("a", "b", condition="true"), _edge("a", "f"), _edge("b", "f")]
    candidate = await env.hooks.propose_candidate(
        "test.echo", workspace_id=env.ws, nodes=nodes, edges=edges, actor_principal_id="alice"
    )
    assert candidate.lifecycle == "candidate"


async def test_failures_are_reported(env: Env) -> None:
    env.hooks.register(
        _definition(
            "test.fail",
            nodes=(_node("x", "test.hook.fail"), _F),
            edges=(_edge("x", "f"),),
        )
    )
    failed = await env.trigger("test.fail")
    assert failed.status is RunStatus.FAILED and failed.output is None
    assert "step broke" in failed.error
    assert failed.failure == {"kind": "RuntimeError", "code": "BROKE"}

    for kind, expected in (
        ("test.hook.empty", "HookOutputMissing"),
        ("test.hook.reserved", "ValueError"),
        ("test.hook.service", "HookServiceUnavailable"),
    ):
        name = f"{kind}_hook"
        env.hooks.register(
            _definition(name, nodes=(_node("n", kind),), terminal_kinds=frozenset({kind}))
        )
        assert (await env.trigger(name)).failure["kind"] == expected

    services = env.container.hook_services
    services.provide("greeting", "hello")
    assert (await env.trigger("test.hook.service_hook")).output["answer"] == "hello"
    services.provide("greeting", 1)
    assert (await env.trigger("test.hook.service_hook")).status is RunStatus.FAILED

    env.hooks.register(
        _definition(
            "test.pause",
            nodes=(_node("p", "test.hook.pause"),),
            terminal_kinds=frozenset({"test.hook.pause"}),
        )
    )
    paused = await env.trigger("test.pause")
    assert paused.status is RunStatus.PAUSED and paused.output is None and paused.failure == {}


async def test_untyped_failure_is_reported(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(self: Any, inputs: Any, ctx: Any) -> NodeResult:
        return NodeResult(success=False, status="failed", error_code="Odd", error_message="odd")

    monkeypatch.setattr(FinalNode, "run", broken)
    assert (await env.trigger()).failure == {"kind": "Odd"}

    async def silent(self: Any, inputs: Any, ctx: Any) -> NodeResult:
        return NodeResult(success=False, status="failed")

    monkeypatch.setattr(FinalNode, "run", silent)
    assert (await env.trigger()).failure == {}


async def test_tampered_active_templates_are_refused(env: Env) -> None:
    store = env.container.template_store
    template_id = hook_template_id(env.ws, "test.echo")
    await store.put(
        GraphTemplate(template_id=template_id, workspace_id="elsewhere", name="x", nodes=[_F])
    )
    with pytest.raises(HookScopeDenied):
        await env.trigger()
    await store.put(
        GraphTemplate(
            template_id=template_id,
            workspace_id=env.ws,
            version=2,
            name="x",
            nodes=[_F],
            metadata={"entry": "f"},
        )
    )
    with pytest.raises(HookCandidateInvalid, match="entry node"):
        await env.trigger()


async def test_seed_race_keeps_the_stored_version(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = env.container.template_store
    original = store.put

    async def racing(template: GraphTemplate) -> GraphTemplate:
        await original(template)
        raise GraphTemplateConflict("raced")

    monkeypatch.setattr(store, "put", racing)
    assert (await env.trigger()).template_version == 1


async def test_concurrent_first_use_seeds_once(env: Env) -> None:
    import asyncio

    results = await asyncio.gather(env.trigger(), env.trigger())
    assert {r.template_version for r in results} == {1}
    assert await env.container.template_store.versions(results[0].template_id) == [1]


async def test_hook_nodes_refuse_foreign_contexts(env: Env) -> None:
    runs = env.container.run_store
    node = FinalNode(run_store=runs, hook_services=HookServices())

    async def outcome(target: HookNode, run_id: str, node_id: str, request: Any) -> str:
        ctx = NodeContext(run_id=run_id, dag_id="d", node_id=node_id)
        result = await target.run({"hook_request": request}, ctx)
        return str(result.error_message)

    assert "requires run_store" in await outcome(FinalNode(), "r", "n", {})
    assert "canonical Run" in await outcome(node, "missing", "n", {})
    graph = Graph(workspace_id=env.ws, project_id=env.project, name="g", nodes=[_F])
    plain = await runs.create_run(graph, actor_principal_id="alice")
    assert "only runs inside" in await outcome(node, plain.run_id, "f", {})

    result = await env.trigger()
    run = await runs.get_run(result.run_id)
    node_id = run.graph.materialize().nodes[0].node_id
    request = {"text": "hi", "times": 1}
    scoped = ScopedNode(run_store=runs)
    assert "cannot run inside" in await outcome(scoped, run.run_id, node_id, request)
    assert "does not match" in await outcome(node, run.run_id, node_id, {"text": "evil"})
    assert "not part of" in await outcome(node, run.run_id, "elsewhere", request)

    class Anonymous:
        async def get_run(self, run_id: str) -> Any:
            return run.model_copy(
                update={
                    "actor_principal_id": None,
                    "initiating_principal_id": None,
                    "acting_principal_id": None,
                }
            )

    assert "no principal" in await outcome(
        FinalNode(run_store=Anonymous()), run.run_id, node_id, request
    )
    bare = HookNode(run_store=runs)
    assert "not implemented" in await outcome(bare, run.run_id, node_id, request)
    with pytest.raises(HookServiceUnavailable):
        FinalNode().service("x", str)
    with pytest.raises(ValueError):
        HookServices().provide("", object())


async def test_preflight_refuses_uncomposable_nodes(env: Env) -> None:
    def refuse(node_id: str, graph: Any) -> Any:
        raise NodeCompositionError("k", missing=["run_store"])

    env.hooks._resolver = refuse
    with pytest.raises(NodeCompositionError):
        await env.trigger()


async def test_container_backends(env: Env, tmp_path: Any) -> None:
    sqlite = await create_container(
        AgentConfig(router_api_key="k", database_url=f"sqlite:///{tmp_path / 'h.db'}")
    )
    hooks = await GraphHooks.from_container(sqlite)
    hooks.register(_definition())
    result = await hooks.trigger(
        "test.echo",
        workspace_id="default",
        inputs={"text": "durable"},
        actor_principal_id="dev",
    )
    assert result.output["answer"] == "durable"
    await sqlite.aclose()

    saved = env.container.template_store
    env.container.template_store = None
    with pytest.raises(HookUnavailable):
        await GraphHooks.from_container(env.container)
    env.container.template_store = saved
