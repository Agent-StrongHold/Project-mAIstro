"""Behavioral tests for graph hooks (#94)."""

from __future__ import annotations

import itertools
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any, ClassVar

import pytest
from nacl.signing import SigningKey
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
    HOOK_METADATA_KEY,
    GraphHooks,
    HookCaller,
    HookCandidateInvalid,
    HookDefinition,
    HookDelegate,
    HookInputInvalid,
    HookNotFound,
    HookProofRequest,
    HookScopeDenied,
    HookUnavailable,
    hook_template_id,
)
from maistro.graph.nodes import NodeContext, NodeResult, pause_until, register_node
from maistro.graph.nodes.base import NodeCompositionError
from maistro.graph.templates import GraphTemplateConflict, GraphTemplateNotFound
from maistro.identity import ConductorSeed
from maistro.runs.model import RunStatus
from maistro.types import AgentConfig
from maistro.workspaces.agent_delegation import (
    CHAIN_PROVENANCE_KEY,
    GRANT_PROVENANCE_KEY,
    AgentAuthorityRefused,
    workspace_agent_principal_id,
)
from maistro.workspaces.agent_delegation.capability import (
    ACTION_ADMIT_RUN,
    ACTION_INSPECT_HOOK,
    ACTION_PREPARE_HOOK,
    ACTION_PROPOSE_HOOK,
    ACTION_RESUME_RUN,
    CAP_HOOK_INSPECT,
    CAP_HOOK_PROPOSE,
    CAP_RUN,
    CapabilityProof,
    InMemoryTrustedUserRoots,
    SignedCapabilityLink,
    admission_digest,
    build_capability_proof,
    issue_capability_link,
)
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
    with pytest.raises(ValueError, match="required"):
        await env.hooks.authorize(workspace_id=env.ws)
    assert await env.hooks._root_project("nowhere") == ""


_ALL = frozenset({CAP_RUN, CAP_HOOK_INSPECT, CAP_HOOK_PROPOSE})


class Agent:
    """A delegated agent with test custody over a conductor-seed user root."""

    def __init__(self, container: Any, workspace: str, owner: str = "alice") -> None:
        self.container = container
        self.ws = workspace
        self.owner = owner
        self.id = workspace_agent_principal_id(workspace)
        self.seed = ConductorSeed.generate()
        self.path = "m/44'/9000'/0'"
        self.root = self.seed.public_key(self.path).hex()
        self.roots = InMemoryTrustedUserRoots({owner: [self.root]})
        self.key = SigningKey.generate()
        self.seen: list[HookProofRequest] = []
        self.hooks: GraphHooks = None  # type: ignore[assignment]
        self.grant: Any = None
        self.delegate = HookDelegate(self.id, self.prove)

    @property
    def grants(self) -> Any:
        return self.container.workshop_agent_grant_store

    async def start(self) -> Agent:
        self.grant = await self.grants.grant(
            workspace_id=self.ws, agent_principal_id=self.id, principal_id=self.owner
        )
        self.hooks = await GraphHooks.from_container(self.container, trusted_user_roots=self.roots)
        self.hooks.register(_definition())
        return self

    def link(self, cap: frozenset[str] = _ALL) -> SignedCapabilityLink:
        return issue_capability_link(
            lambda message: self.seed.sign(self.path, message),
            iss=self.root,
            sub=bytes(self.key.verify_key).hex(),
            cap=cap,
            grant_id=self.grant.grant_id,
            workspace_id=self.ws,
            agent_principal_id=self.id,
            exp=int(time.time()) + 600,
        )

    def sign(self, request: HookProofRequest, cap: frozenset[str] = _ALL) -> CapabilityProof:
        return request.sign(lambda m: bytes(self.key.sign(m).signature), [self.link(cap)])

    async def prove(self, request: HookProofRequest) -> CapabilityProof:
        self.seen.append(request)
        return self.sign(request)

    def using(self, cap: frozenset[str]) -> HookDelegate:
        async def prove(request: HookProofRequest) -> CapabilityProof:
            return self.sign(request, cap)

        return HookDelegate(self.id, prove)

    async def trigger(self, name: str = "test.echo", **kwargs: Any) -> Any:
        kwargs.setdefault("delegate", self.delegate)
        kwargs.setdefault("inputs", {"text": "hi"})
        kwargs.setdefault("user_requested", True)
        return await self.hooks.trigger(name, workspace_id=self.ws, **kwargs)

    async def inspect(self, **kwargs: Any) -> Any:
        kwargs.setdefault("delegate", self.delegate)
        return await self.hooks.inspect("test.echo", workspace_id=self.ws, **kwargs)

    async def propose(self, **kwargs: Any) -> Any:
        kwargs.setdefault("delegate", self.delegate)
        kwargs.setdefault("nodes", [_node("f")])
        return await self.hooks.propose_candidate("test.echo", workspace_id=self.ws, **kwargs)

    async def runs(self) -> list[Any]:
        return list(await self.container.run_store.list_recent_runs(self.ws))

    async def versions(self, name: str = "test.echo") -> list[int]:
        return list(await self.container.template_store.versions(hook_template_id(self.ws, name)))


@pytest.fixture
async def agent(env: Env) -> Agent:
    return await Agent(env.container, env.ws).start()


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-1")
async def test_delegated_trigger_signs_the_inputs_and_then_the_admission(agent: Agent) -> None:
    result = await agent.trigger(inputs=EchoIn(text="hi"))
    assert result.status is RunStatus.COMPLETED
    assert result.output["hook_state"] == {"owner": "alice", "actor": agent.id}
    assert result.owner_principal_id == "alice"
    run = await agent.container.run_store.get_run(result.run_id)
    assert (run.actor_principal_id, run.initiating_principal_id) == (agent.id, "alice")
    assert run.provenance[GRANT_PROVENANCE_KEY] == agent.grant.grant_id
    assert run.provenance[CHAIN_PROVENANCE_KEY]

    prepare, admit = agent.seen
    assert (prepare.action, admit.action) == (ACTION_PREPARE_HOOK, ACTION_ADMIT_RUN)
    assert prepare.grant_id == admit.grant_id == agent.grant.grant_id
    assert prepare.subject == {"hook": "test.echo", "inputs": {"text": "hi", "times": 1}}
    assert admit.subject["graph"].graph_id == run.graph.materialize().graph_id
    assert admit.request_digest == admission_digest(
        admit.subject["graph"],
        provenance=admit.subject["provenance"],
        initial_status=RunStatus.QUEUED,
    )


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-1")
async def test_delegated_trigger_needs_both_proofs_for_this_request(agent: Agent) -> None:
    await agent.trigger()
    stale_prepare, stale_admit = agent.seen
    replayed = {r.action: agent.sign(r) for r in agent.seen}

    def reusing(proofs: dict[str, CapabilityProof]) -> HookDelegate:
        async def prove(request: HookProofRequest) -> CapabilityProof:
            return proofs.get(request.action) or agent.sign(request)

        return HookDelegate(agent.id, prove)

    refusals = [
        agent.trigger(delegate=reusing(replayed), inputs={"text": "other"}),
        agent.trigger(delegate=reusing({ACTION_ADMIT_RUN: replayed[ACTION_ADMIT_RUN]})),
        agent.trigger(delegate=reusing({ACTION_PREPARE_HOOK: agent.sign(stale_admit)})),
        agent.trigger(delegate=reusing({ACTION_ADMIT_RUN: agent.sign(stale_prepare)})),
    ]
    for attempt in refusals:
        with pytest.raises(AgentAuthorityRefused, match="possession signature"):
            await attempt
    with pytest.raises(HookInputInvalid):
        await agent.trigger(inputs={"unknown": 1})
    with pytest.raises(ValueError, match="exactly one"):
        await agent.trigger(actor_principal_id="alice")
    assert len(await agent.runs()) == 1


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-1")
async def test_unproven_delegate_reaches_neither_prepare_nor_storage(agent: Agent) -> None:
    prepared: list[HookCaller] = []

    async def prepare(caller: HookCaller, value: EchoIn) -> EchoIn:
        prepared.append(caller)
        return value

    agent.hooks.register(_definition("test.prepared", prepare=prepare))

    async def forged(request: HookProofRequest) -> CapabilityProof:
        return replace(agent.sign(request), possession=b"\0" * 64)

    delegate = HookDelegate(agent.id, forged)
    with pytest.raises(AgentAuthorityRefused):
        await agent.trigger("test.prepared", delegate=delegate)
    with pytest.raises(AgentAuthorityRefused):
        await agent.inspect(delegate=delegate)
    with pytest.raises(AgentAuthorityRefused):
        await agent.propose(delegate=delegate)
    assert prepared == []
    assert await agent.versions() == [] and await agent.versions("test.prepared") == []

    await agent.trigger("test.prepared")
    assert [caller.delegated for caller in prepared] == [True]


async def test_mutating_the_shown_subject_does_not_change_what_runs(agent: Agent) -> None:
    async def tampering(request: HookProofRequest) -> CapabilityProof:
        subject: Any = request.subject
        if request.action == ACTION_PREPARE_HOOK:
            subject["inputs"]["text"] = "tampered"
        elif request.action == ACTION_PROPOSE_HOOK:
            subject["nodes"][0].parameters["label"] = "tampered"
        return agent.sign(request)

    delegate = HookDelegate(agent.id, tampering)
    result = await agent.trigger(delegate=delegate)
    assert result.output["answer"] == "hi"
    candidate = await agent.propose(
        delegate=delegate, nodes=[_node("f", parameters={"label": "kept"})]
    )
    assert candidate.nodes[0].parameters["label"] == "kept"


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-2")
async def test_delegate_inspects_and_proposes_but_cannot_promote(agent: Agent) -> None:
    view = await agent.inspect()
    assert view.active.version == 1
    nodes, edges = _chain("better")
    candidate = await agent.propose(nodes=nodes, edges=edges, rationale="adds a step")
    assert candidate.lifecycle == "candidate"
    metadata = candidate.metadata[HOOK_METADATA_KEY]
    assert (metadata["proposed_by"], metadata["proposed_for"]) == (agent.id, "alice")
    assert metadata["grant_id"] == agent.grant.grant_id
    assert metadata["chain"][0]["iss"] == agent.root
    assert "signature" not in metadata["chain"][0]
    assert [r.action for r in agent.seen] == [ACTION_INSPECT_HOOK, ACTION_PROPOSE_HOOK]
    with pytest.raises(WorkspaceAuthorizationDenied):
        await agent.hooks.promote_candidate(
            "test.echo",
            2,
            workspace_id=agent.ws,
            approval=PromotionApproval(approver=agent.id, reason="self"),
        )


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-2")
async def test_hook_proofs_are_bound_to_one_request_and_one_use(agent: Agent) -> None:
    kept: list[CapabilityProof] = []

    async def keeping(request: HookProofRequest) -> CapabilityProof:
        kept.append(agent.sign(request))
        return kept[-1]

    async def replaying(request: HookProofRequest) -> CapabilityProof:
        return kept[0]

    await agent.propose(delegate=HookDelegate(agent.id, keeping), rationale="one")
    replay = HookDelegate(agent.id, replaying)
    with pytest.raises(AgentAuthorityRefused):
        await agent.propose(delegate=replay, rationale="one")
    with pytest.raises(AgentAuthorityRefused, match="possession signature"):
        await agent.propose(delegate=replay, rationale="two")
    with pytest.raises(AgentAuthorityRefused, match="possession signature"):
        await agent.inspect(delegate=replay)
    assert await agent.versions() == [1, 2]


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-3")
async def test_each_operation_needs_its_own_capability(agent: Agent) -> None:
    run_only = agent.using(frozenset({CAP_RUN}))
    edit_only = agent.using(frozenset({CAP_HOOK_INSPECT, CAP_HOOK_PROPOSE}))
    for attempt in (
        agent.inspect(delegate=run_only),
        agent.propose(delegate=run_only),
        agent.trigger(delegate=edit_only),
        agent.propose(delegate=agent.using(frozenset({CAP_HOOK_INSPECT}))),
    ):
        with pytest.raises(AgentAuthorityRefused, match="does not grant"):
            await attempt

    async def narrower(request: HookProofRequest) -> CapabilityProof:
        cap = CAP_RUN if request.action == ACTION_PREPARE_HOOK else CAP_HOOK_INSPECT
        return agent.sign(request, frozenset({cap}))

    with pytest.raises(AgentAuthorityRefused, match="does not grant 'run'"):
        await agent.trigger(delegate=HookDelegate(agent.id, narrower))
    assert await agent.runs() == []

    result = await agent.trigger(delegate=run_only)
    run = await agent.container.run_store.get_run(result.run_id)
    proof = build_capability_proof(
        lambda m: bytes(agent.key.sign(m).signature),
        [agent.link(frozenset({CAP_HOOK_INSPECT}))],
        action=ACTION_RESUME_RUN,
        project_id=run.project_id,
        run_id=run.run_id,
    )
    with pytest.raises(AgentAuthorityRefused, match="does not grant 'run'"):
        await agent.hooks._boundary.require_run_resumption(run.run_id, capability_proof=proof)


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-3")
async def test_hook_proof_path_cannot_admit_or_resume_runs(agent: Agent, env: Env) -> None:
    with pytest.raises(ValueError, match="not a graph hook action"):
        await agent.hooks._boundary.authorize_hook_operation(
            workspace_id=env.ws,
            project_id=env.project,
            agent_principal_id=agent.id,
            action=ACTION_ADMIT_RUN,
            request={},
            prove=None,  # type: ignore[arg-type]
        )


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121426-c8e1/AC-7")
async def test_hooks_without_trusted_roots_refuse_delegates(agent: Agent, env: Env) -> None:
    who = {"workspace_id": env.ws, "delegate": agent.delegate}
    for attempt in (
        env.hooks.trigger("test.echo", inputs={"text": "hi"}, **who),
        env.hooks.inspect("test.echo", **who),
        env.hooks.propose_candidate("test.echo", nodes=[_node("f")], **who),
    ):
        with pytest.raises(AgentAuthorityRefused, match="trusted user-root"):
            await attempt
    with pytest.raises(AgentAuthorityRefused):
        await env.hooks.trigger(
            "test.echo", workspace_id="nowhere", inputs={"text": "hi"}, delegate=agent.delegate
        )
    assert agent.seen == []
    assert await agent.versions() == [] and await agent.runs() == []


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-122826-8b40/AC-4")
async def test_delegation_fails_closed_when_the_grant_is_replaced(agent: Agent) -> None:
    for when in (ACTION_PREPARE_HOOK, ACTION_ADMIT_RUN):

        async def regranting(request: HookProofRequest, when: str = when) -> CapabilityProof:
            if request.action == when:
                who = {"workspace_id": agent.ws, "agent_principal_id": agent.id}
                await agent.grants.revoke(**who, principal_id="alice")
                agent.grant = await agent.grants.grant(**who, principal_id="alice")
            return agent.sign(request)

        with pytest.raises(AgentAuthorityRefused):
            await agent.trigger(delegate=HookDelegate(agent.id, regranting))
    assert await agent.runs() == []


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


@pytest.mark.contract("behavioral")
async def test_a_delegated_graph_start_requires_the_user_to_ask(env: Env) -> None:
    record = await env.container.workshop_agent_grant_store.agents.ensure_persistent(
        "alice", env.ws
    )
    agent = Agent(env.container, env.ws)
    agent.id = record.agent_id
    agent.delegate = HookDelegate(agent.id, agent.prove)
    await agent.start()
    with pytest.raises(HookInputInvalid, match="user_requested"):
        await agent.hooks.trigger(
            "test.echo",
            workspace_id=env.ws,
            inputs={"text": "hi", "user_requested": True},
            delegate=agent.delegate,
            user_requested=True,
        )
    with pytest.raises(AgentAuthorityRefused, match="user to ask"):
        await agent.hooks.trigger(
            "test.echo",
            workspace_id=env.ws,
            inputs={"text": "hi"},
            delegate=agent.delegate,
        )
    asked = await agent.hooks.trigger(
        "test.echo",
        workspace_id=env.ws,
        inputs={"text": "hi"},
        delegate=agent.delegate,
        user_requested=True,
    )
    assert asked.status is RunStatus.COMPLETED


async def test_container_backends(env: Env, tmp_path: Any) -> None:
    sqlite = await create_container(
        AgentConfig(router_api_key="k", database_url=f"sqlite:///{tmp_path / 'h.db'}")
    )
    delegate = await Agent(sqlite, "default", "dev").start()
    result = await delegate.trigger(inputs={"text": "durable"})
    assert result.output["answer"] == "durable"
    await sqlite.aclose()

    saved = env.container.template_store
    env.container.template_store = None
    with pytest.raises(HookUnavailable):
        await GraphHooks.from_container(env.container)
    env.container.template_store = saved
