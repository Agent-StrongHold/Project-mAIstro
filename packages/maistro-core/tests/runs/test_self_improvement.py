"""Self-improvement evaluation and its standing approval (ADR-122826-b452)."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

import pytest

from maistro.capabilities.approval_store import InMemoryApprovalStore
from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import (
    CapabilityEffectContext,
    binding_scope_policy,
    new_in_memory_effect_context,
)
from maistro.capabilities.governed_invocation import (
    InvocationApprovalPending,
    InvocationApprovalRequired,
    InvocationDenied,
    InvocationPolicyContext,
    PolicyEvaluator,
    StandingApproval,
)
from maistro.capabilities.model_chat import ModelChatEgress
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    GatewayEndpoint,
    ModelChatRequest,
)
from maistro.container import create_container
from maistro.credentials.types import CredentialRecord
from maistro.graph import Graph, Node
from maistro.observability.correlation import bind_execution_context, bind_run_scoped
from maistro.policy.types import Decision, PolicyVerdict
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import ModelMetadata
from maistro.runs import self_improvement
from maistro.runs.model import AcceptedNodeOutcome, AttemptResult, AttemptStatus, Run, RunStatus
from maistro.runs.self_improvement import (
    EVALUATION_EFFECT_KEY,
    EVALUATION_EFFECT_KEYS,
    EVALUATION_EVENT_TYPE,
    MALFORMED_EVALUATION_EVENT_TYPE,
    MAX_EVALUATION_ATTEMPTS,
    EvaluationAttemptsExhausted,
    EvaluationRunNotFinished,
    EvaluationRunNotFound,
    EvaluatorBindings,
    EvaluatorUnavailable,
    MalformedEvaluation,
    RunEvaluator,
    SelfImprovementApproval,
    configured_evaluator_bindings,
    install_self_improvement_approval,
)
from maistro.runs.store import InMemoryRunStore
from maistro.types.config import AgentConfig, ModelBindingConfig
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.self_improvement import SELF_IMPROVEMENT_FLAG, SelfImprovementSettings
from maistro.workspaces.store import InMemoryWorkspaceStore

pytestmark = pytest.mark.contract("behavioral")

GOOD = {
    "score": 72,
    "rationale": "The run produced a usable answer.",
    "improvement_suggestion": {
        "summary": "Drop the redundant node",
        "target_node_id": "node-2",
        "expected_improvement": "Lower latency",
    },
}


def _reply(content: Any) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content}}]}


@dataclass
class _World:
    workspaces: InMemoryWorkspaceStore
    settings: SelfImprovementSettings
    runs: InMemoryRunStore
    effects: CapabilityEffectContext
    approvals: InMemoryApprovalStore
    egress: ModelChatEgress
    evaluator: RunEvaluator
    binding: Binding
    workspace_id: str
    project_id: str
    calls: list[ModelChatRequest] = field(default_factory=list)
    reply: dict[str, Any] = field(default_factory=lambda: _reply(json.dumps(GOOD)))

    def resolver(self, binding_ids: list[str]) -> SelfImprovementApproval:
        return SelfImprovementApproval(
            settings=self.settings,
            runs=self.runs,
            bindings=EvaluatorBindings(self.effects.bindings, binding_ids),
            events=self.effects.event_store,
        )

    def evaluator_for(self, binding_ids: list[str]) -> RunEvaluator:
        return RunEvaluator(
            settings=self.settings,
            runs=self.runs,
            effects=self.effects,
            egress=self.egress,
            evaluator_bindings=binding_ids,
        )

    async def enable(self) -> None:
        await self.settings.set_enabled(self.workspace_id, enabled=True, principal_id="owner")

    async def run(self, *, finish: bool = True, result: Any = None) -> Run:
        graph = Graph(
            graph_id="graph-1",
            workspace_id=self.workspace_id,
            project_id=self.project_id,
            name="pipeline",
            nodes=[
                Node(node_id="node-1", node_type="agent"),
                Node(node_id="node-2", node_type="agent"),
            ],
        )
        run = await self.runs.create_run(
            graph, actor_principal_id="agent", initial_status=RunStatus.QUEUED
        )
        await self.runs.transition_run(run.run_id, RunStatus.RUNNING)
        node = await self.runs.create_node_run(run.run_id, node_id="node-1")
        await self.runs.transition_node_run(node.node_run_id, RunStatus.QUEUED)
        await self.runs.transition_node_run(node.node_run_id, RunStatus.RUNNING)
        attempt = await self.runs.create_attempt(node.node_run_id)
        await self.runs.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
        attempt = await self.runs.transition_attempt(
            attempt.attempt_id, AttemptStatus.COMPLETED, result={"answer": 42}
        )
        await self.runs.transition_node_run(
            node.node_run_id,
            RunStatus.COMPLETED,
            result={"answer": 42},
            accepted_outcome=AcceptedNodeOutcome(
                node_run_id=node.node_run_id,
                attempt_result=AttemptResult.from_attempt(attempt),
            ),
        )
        await self.runs.create_node_run(run.run_id, node_id="node-2")
        if finish:
            await self.runs.transition_run(
                run.run_id, RunStatus.COMPLETED, result=result or {"answer": 42}
            )
        stored = await self.runs.get_run(run.run_id)
        assert stored is not None
        return stored

    async def events(self, event_type: str) -> list[Any]:
        stream = await self.effects.event_store.list_stream(
            f"workspace:{self.workspace_id}", limit=1000
        )
        return [event for event in stream if event.type == event_type]


def _approval_policy(**terms: Any) -> PolicyEvaluator:
    async def policy(_b: Binding, _r: Any, context: InvocationPolicyContext) -> PolicyVerdict:
        if context.approved:
            return PolicyVerdict(Decision.ALLOW, reason="approved", rule="review")
        return PolicyVerdict(Decision.REQUIRE_APPROVAL, reason="ask", rule="review", **terms)

    return policy


async def _world(
    monkeypatch: pytest.MonkeyPatch, policy: PolicyEvaluator = binding_scope_policy
) -> _World:
    workspaces = InMemoryWorkspaceStore()
    workspace = await workspaces.create(creator_user_id="owner", name="ws")
    project = await workspaces.project_store.root_for_workspace(workspace.workspace_id)
    runs = InMemoryRunStore(project_store=workspaces.project_store)
    settings = SelfImprovementSettings(workspaces)
    approvals = InMemoryApprovalStore()
    effects = new_in_memory_effect_context(policy_evaluator=policy, approval_store=approvals)
    binding = await effects.bindings.put(
        Binding(
            binding_id="judge",
            workspace_id=workspace.workspace_id,
            project_id=project.project_id,
            capability="model.chat",
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    effects.credentials.add(
        workspace_id=workspace.workspace_id,
        project_id=project.project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="key",
        ),
    )
    install_self_improvement_approval(
        effects, settings=settings, runs=runs, evaluator_bindings=["judge"]
    )
    registry = InMemoryProviderRegistry(
        models=[
            ModelMetadata(
                name="judge-model",
                provider="test-gw",
                cost_per_1k_input=0.5,
                cost_per_1k_output=1.0,
                latency_p50_ms=50,
            )
        ]
    )
    egress = ModelChatEgress(
        effects,
        registry=registry,
        router=CostAwareRouter(registry),
        endpoint=GatewayEndpoint(base_url="http://gateway", api_key="key"),
    )
    world = _World(
        workspaces=workspaces,
        settings=settings,
        runs=runs,
        effects=effects,
        approvals=approvals,
        egress=egress,
        evaluator=RunEvaluator(
            settings=settings,
            runs=runs,
            effects=effects,
            egress=egress,
            evaluator_bindings=["judge"],
        ),
        binding=binding,
        workspace_id=workspace.workspace_id,
        project_id=project.project_id,
    )

    async def execute(_provider: Any, payload: Any, **_kwargs: Any) -> dict[str, Any]:
        world.calls.append(payload)
        await asyncio.sleep(0)
        return world.reply

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)
    return world


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_flag_off_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    world = await _world(monkeypatch)
    run = await world.run()

    assert (
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id) is None
    )
    assert world.calls == []
    assert await world.effects.event_store.list_stream(f"workspace:{world.workspace_id}") == []


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_flag_on_evaluates_canonical_evidence_and_records_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run(result={"answer": 42, "api_key": "sk-secret-value"})

    with bind_execution_context(run_id="outer", node_run_id="outer-node", attempt_id="outer-a"):
        evaluation = await world.evaluator.evaluate(
            workspace_id=world.workspace_id, run_id=run.run_id
        )

    assert evaluation is not None
    assert (evaluation.run_id, evaluation.graph_id, evaluation.score) == (run.run_id, "graph-1", 72)
    assert evaluation.rationale == GOOD["rationale"]
    assert evaluation.improvement_suggestion is not None
    assert evaluation.improvement_suggestion.target_node_id == "node-2"

    invocation = await world.effects.invocation_store.get(evaluation.invocation_id)
    assert invocation is not None
    assert (invocation.scope_kind, invocation.run_id, invocation.actor_id) == (
        "run",
        run.run_id,
        "agent",
    )
    assert invocation.effect_key == EVALUATION_EFFECT_KEY

    (call,) = world.calls
    content = str(call.messages[1]["content"])
    assert "sk-secret-value" not in content
    evidence = json.loads(content)
    assert evidence["graph"]["graph_id"] == "graph-1"
    assert evidence["run"]["status"] == "completed"
    nodes = {node["node_id"]: node for node in evidence["node_runs"]}
    assert nodes["node-1"]["outcome"]["result"] == {"answer": 42}
    assert nodes["node-2"]["outcome"] is None

    (event,) = await world.events(EVALUATION_EVENT_TYPE)
    assert (event.run_id, event.invocation_id, event.node_run_id) == (
        run.run_id,
        evaluation.invocation_id,
        "",
    )
    assert await world.evaluator.get(workspace_id=world.workspace_id, run_id=run.run_id) == (
        evaluation
    )
    # No child Run and no change to the evaluated Run.
    assert [r.run_id for r in await world.runs.list_recent_runs(world.workspace_id)] == [run.run_id]
    assert await world.runs.get_run(run.run_id) == run


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_revoking_the_flag_takes_effect_on_the_next_evaluation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    first, second = await world.run(), await world.run()
    assert await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=first.run_id)

    await world.settings.set_enabled(world.workspace_id, enabled=False, principal_id="owner")

    assert (
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=second.run_id)
        is None
    )
    assert len(world.calls) == 1


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_revocation_while_gathering_evidence_stops_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    original = world.runs.list_node_runs

    async def revoke_then_list(run_id: str) -> Any:
        await world.settings.set_enabled(world.workspace_id, enabled=False, principal_id="owner")
        return await original(run_id)

    monkeypatch.setattr(world.runs, "list_node_runs", revoke_then_list)

    assert (
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id) is None
    )
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_owner_loss_stops_evaluation(monkeypatch: pytest.MonkeyPatch) -> None:
    world = await _world(monkeypatch)
    await world.workspaces.set_membership(
        world.workspace_id, user_id="second", role=WorkspaceRole.OWNER
    )
    await world.enable()
    run = await world.run()
    await world.workspaces.set_membership(
        world.workspace_id, user_id="owner", role=WorkspaceRole.MEMBER
    )

    assert (
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id) is None
    )
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_foreign_missing_and_unfinished_runs_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    other = await world.workspaces.create(creator_user_id="owner", name="other")
    await world.settings.set_enabled(other.workspace_id, enabled=True, principal_id="owner")
    await world.enable()
    run = await world.run()
    live = await world.run(finish=False)

    with pytest.raises(EvaluationRunNotFound):
        await world.evaluator.evaluate(workspace_id=other.workspace_id, run_id=run.run_id)
    with pytest.raises(EvaluationRunNotFound):
        await world.evaluator.get(workspace_id=other.workspace_id, run_id=run.run_id)
    with pytest.raises(EvaluationRunNotFound):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id="missing")
    with pytest.raises(EvaluationRunNotFinished):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=live.run_id)
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-2")
@pytest.mark.parametrize("binding_id", ["", "unregistered"])
async def test_missing_evaluator_binding_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, binding_id: str
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    evaluator = RunEvaluator(
        settings=world.settings,
        runs=world.runs,
        effects=world.effects,
        egress=world.egress,
        evaluator_bindings=[binding_id],
    )

    with pytest.raises(EvaluatorUnavailable):
        await evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-2")
@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"choices": []},
        _reply(None),
        _reply(""),
        _reply("I think it went well"),
        _reply(f"Here you go: {json.dumps(GOOD)}"),
        _reply("[]"),
        _reply(json.dumps({"rationale": "no score"})),
        _reply(json.dumps({"score": 101, "rationale": "high"})),
        _reply(json.dumps({"score": -1, "rationale": "low"})),
        _reply(json.dumps({"score": "80", "rationale": "text"})),
        _reply(json.dumps({"score": 80.5, "rationale": "fraction"})),
        _reply(json.dumps({"score": True, "rationale": "bool"})),
        _reply(json.dumps({"score": 80, "rationale": "  "})),
        _reply(json.dumps({"score": 80, "rationale": "ok", "extra": 1})),
        _reply(json.dumps({"score": 80, "rationale": "ok", "improvement_suggestion": "fix it"})),
        _reply('{"score": 80, "rationale": "\\ud800"}'),
    ],
)
async def test_malformed_judge_output_is_an_error(
    monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any]
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    world.reply = reply

    with pytest.raises(MalformedEvaluation):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    assert await world.evaluator.get(workspace_id=world.workspace_id, run_id=run.run_id) is None

    (failure,) = await world.events(MALFORMED_EVALUATION_EVENT_TYPE)
    assert failure.payload["effect_key"] == EVALUATION_EFFECT_KEY


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_unrecordable_output_is_malformed(monkeypatch: pytest.MonkeyPatch) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    monkeypatch.setattr("maistro.events.envelope.MAX_EVENT_FIELD_BYTES", 2000)
    world.reply = _reply(json.dumps({"score": 50, "rationale": "x" * 3000}))

    with pytest.raises(MalformedEvaluation, match="cannot be recorded"):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_fenced_reply_without_suggestion_and_oversized_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run(result={"blob": "y" * 500})
    monkeypatch.setattr(self_improvement, "_MAX_EVIDENCE_CHARS", 100)
    world.reply = _reply('```json\n{"score": 0, "rationale": "Failed outright"}\n```')

    evaluation = await world.evaluator.with_egress(world.egress).evaluate(
        workspace_id=world.workspace_id, run_id=run.run_id, actor_id="contributor"
    )

    assert evaluation is not None
    assert evaluation.score == 0 and evaluation.improvement_suggestion is None
    assert str(world.calls[0].messages[1]["content"]).endswith("[evidence truncated]")
    (event,) = await world.events(EVALUATION_EVENT_TYPE)
    assert event.actor_id == "contributor"


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_repeated_and_concurrent_evaluations_bill_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()

    first, joined = await asyncio.gather(
        world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id),
        world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id),
    )
    again = await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)

    assert first is not None and first == joined == again
    assert len(world.calls) == 1
    assert len(await world.events(EVALUATION_EVENT_TYPE)) == 1
    assert world.evaluator._inflight == {}


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_retry_after_a_lost_record_replays_the_paid_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    store = world.effects.event_store
    append = store.append

    async def failing_append(event: Any) -> Any:
        if event.type == EVALUATION_EVENT_TYPE:
            raise OSError("event store down")
        return await append(event)

    monkeypatch.setattr(store, "append", failing_append)
    with pytest.raises(OSError):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    monkeypatch.setattr(store, "append", append)

    evaluation = await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)

    assert evaluation is not None and evaluation.score == 72
    assert len(world.calls) == 1


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_cancelled_evaluation_releases_its_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    started = asyncio.Event()

    async def hang(*_args: Any, **_kwargs: Any) -> Any:
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(world.runs, "list_node_runs", hang)
    caller = asyncio.create_task(
        world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    )
    await started.wait()
    (task,) = world.evaluator._inflight.values()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert world.evaluator._inflight == {}


async def _run_scoped(world: _World, run_id: str, *, binding: Binding, effect_key: str) -> Any:
    with bind_run_scoped(
        run_id=run_id, workspace_id=binding.workspace_id, project_id=binding.project_id
    ):
        return await world.egress.complete(
            binding=binding,
            run_id=run_id,
            effect_key=effect_key,
            request=ModelChatRequest(messages=[{"role": "user", "content": "x"}]),
        )


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_flag_approves_the_evaluation_effect_and_audits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch, _approval_policy())
    await world.enable()
    run = await world.run()

    evaluation = await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)

    assert evaluation is not None
    decisions = await world.events("capability.invocation.policy_decision")
    assert [(e.payload["decision"], e.payload["approved"]) for e in decisions] == [
        ("require_approval", False),
        ("allow", True),
    ]
    (audit,) = await world.events("capability.invocation.standing_approval_satisfied")
    assert audit.payload["flag"] == SELF_IMPROVEMENT_FLAG
    assert audit.payload["enabled_by"] == "owner"
    assert audit.actor_id == "owner"
    assert audit.causation_id == decisions[1].event_id
    assert world.approvals._items == {}


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_flag_off_refuses_the_evaluation_effect(monkeypatch: pytest.MonkeyPatch) -> None:
    world = await _world(monkeypatch, _approval_policy())
    run = await world.run()

    with pytest.raises(InvocationApprovalRequired):
        await _run_scoped(
            world, run.run_id, binding=world.binding, effect_key=EVALUATION_EFFECT_KEY
        )
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_owner_loss_withdraws_the_standing_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch, _approval_policy())
    await world.workspaces.set_membership(
        world.workspace_id, user_id="second", role=WorkspaceRole.OWNER
    )
    await world.enable()
    run = await world.run()
    await world.workspaces.remove_membership(world.workspace_id, user_id="owner")

    with pytest.raises(InvocationApprovalRequired):
        await _run_scoped(
            world, run.run_id, binding=world.binding, effect_key=EVALUATION_EFFECT_KEY
        )
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_deny_verdict_is_still_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def deny(*_args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.DENY, reason="no", rule="deny")

    world = await _world(monkeypatch, deny)
    await world.enable()
    run = await world.run()

    with pytest.raises(InvocationDenied, match="no"):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
@pytest.mark.parametrize("second", ["deny", "require", "raise"])
async def test_policy_must_accept_the_approved_effect(
    monkeypatch: pytest.MonkeyPatch, second: str
) -> None:
    async def policy(_b: Binding, _r: Any, context: InvocationPolicyContext) -> PolicyVerdict:
        if context.approved and second == "raise":
            raise RuntimeError("policy down")
        if context.approved and second == "deny":
            return PolicyVerdict(Decision.DENY, rule="review")
        return PolicyVerdict(Decision.REQUIRE_APPROVAL, rule="review")

    world = await _world(monkeypatch, policy)
    await world.enable()
    run = await world.run()

    with pytest.raises(InvocationDenied):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    assert world.calls == []
    assert await world.events("capability.invocation.standing_approval_satisfied") == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
@pytest.mark.parametrize(
    "terms",
    [
        {"require_distinct_approver": True},
        {"required_assurance": "mfa"},
        {"required_assurance": "password"},
        {"required_assurance": "unknown-level"},
    ],
)
async def test_verdicts_the_flag_cannot_satisfy_are_refused(
    monkeypatch: pytest.MonkeyPatch, terms: dict[str, Any]
) -> None:
    world = await _world(monkeypatch, _approval_policy(**terms))
    await world.enable()
    run = await world.run()

    with pytest.raises(InvocationApprovalRequired):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_non_evaluation_run_scoped_effects_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch, _approval_policy())
    await world.enable()
    run = await world.run()
    other_binding = world.binding.model_copy(update={"binding_id": "other"})

    with pytest.raises(InvocationApprovalRequired):
        await _run_scoped(world, run.run_id, binding=world.binding, effect_key="eval-judge")
    with pytest.raises(InvocationApprovalRequired):
        await _run_scoped(
            world, run.run_id, binding=other_binding, effect_key=EVALUATION_EFFECT_KEY
        )
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_resolver_only_covers_finished_runs_in_the_binding_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    live = await world.run(finish=False)
    resolver = world.resolver(["judge"])
    unconfigured = world.resolver([""])
    other = await world.workspaces.create(creator_user_id="owner", name="other")
    await world.settings.set_enabled(other.workspace_id, enabled=True, principal_id="owner")

    assert await resolver(world.binding, run.run_id, EVALUATION_EFFECT_KEY) is not None
    for binding, run_id in [
        (world.binding, live.run_id),
        (world.binding, "missing"),
        (world.binding.model_copy(update={"capability": "external_write"}), run.run_id),
        (world.binding.model_copy(update={"project_id": "elsewhere"}), run.run_id),
        (world.binding.model_copy(update={"workspace_id": other.workspace_id}), run.run_id),
    ]:
        assert await resolver(binding, run_id, EVALUATION_EFFECT_KEY) is None
    assert await unconfigured(world.binding, run.run_id, EVALUATION_EFFECT_KEY) is None


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_resolver_outage_refuses_and_installed_resolver_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch, _approval_policy())
    await world.enable()
    run = await world.run()

    async def broken(*_args: Any) -> StandingApproval | None:
        raise OSError("store down")

    service = world.effects.invocations
    service.install_standing_approval(broken)
    assert isinstance(service._standing_approval, SelfImprovementApproval)
    narrowed = service.with_policy_evaluator(_approval_policy())
    assert narrowed._standing_approval is service._standing_approval

    monkeypatch.setattr(world.workspaces, "get", broken)
    with pytest.raises(InvocationApprovalRequired):
        await _run_scoped(
            world, run.run_id, binding=world.binding, effect_key=EVALUATION_EFFECT_KEY
        )
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_node_bound_approval_is_unchanged_with_the_flag_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch, _approval_policy())
    await world.enable()
    run = await world.run()

    with pytest.raises(InvocationApprovalPending):
        await world.egress.complete(
            binding=world.binding,
            run_id=run.run_id,
            node_run_id="node-run",
            attempt_id="attempt",
            effect_key=EVALUATION_EFFECT_KEY,
            request=ModelChatRequest(messages=[{"role": "user", "content": "x"}]),
        )
    assert len(world.approvals._items) == 1
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_container_composes_the_evaluator_and_its_approval() -> None:
    plain = await create_container(AgentConfig(router_api_key="k", database_url="memory://"))
    try:
        assert plain.run_evaluator is not None
        assert plain.capability_effects.invocations._standing_approval is None
    finally:
        await plain.aclose()

    container = await create_container(
        AgentConfig(router_api_key="k", database_url="memory://", evaluator_binding="judge")
    )
    try:
        assert isinstance(
            container.capability_effects.invocations._standing_approval, SelfImprovementApproval
        )
        assert container.run_evaluator is not None
        assert container.run_evaluator._egress is container.model_chat_egress
    finally:
        await container.aclose()


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_malformed_output_allows_a_bounded_number_of_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch, _approval_policy())
    await world.enable()
    run = await world.run()
    world.reply = _reply("not json")

    for _ in range(MAX_EVALUATION_ATTEMPTS):
        with pytest.raises(MalformedEvaluation):
            await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    with pytest.raises(EvaluationAttemptsExhausted):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)

    failures = await world.events(MALFORMED_EVALUATION_EVENT_TYPE)
    assert [event.payload["effect_key"] for event in failures] == list(EVALUATION_EFFECT_KEYS)
    assert len({event.invocation_id for event in failures}) == MAX_EVALUATION_ATTEMPTS
    assert len(world.calls) == MAX_EVALUATION_ATTEMPTS
    resolver = world.resolver(["judge"])
    for key in EVALUATION_EFFECT_KEYS:
        assert await resolver(world.binding, run.run_id, key) is None


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_retry_after_malformed_output_is_approved_and_then_final(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch, _approval_policy())
    await world.enable()
    run = await world.run()
    resolver = world.resolver(["judge"])
    first, retry = EVALUATION_EFFECT_KEYS[:2]
    assert await resolver(world.binding, run.run_id, retry) is None
    assert await resolver(world.binding, run.run_id, f"{first}:retry-99") is None

    world.reply = _reply("not json")
    with pytest.raises(MalformedEvaluation):
        await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    assert await resolver(world.binding, run.run_id, first) is None
    assert await resolver(world.binding, run.run_id, retry) is not None

    world.reply = _reply(json.dumps(GOOD))
    evaluation = await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    again = await world.evaluator.evaluate(workspace_id=world.workspace_id, run_id=run.run_id)

    assert evaluation is not None and again == evaluation
    invocation = await world.effects.invocation_store.get(evaluation.invocation_id)
    assert invocation is not None and invocation.effect_key == retry
    assert len(world.calls) == 2
    assert await resolver(world.binding, run.run_id, retry) is None


@pytest.mark.ac("ADR-122826-b452/AC-2")
def test_configured_evaluator_bindings_combine_both_declarations() -> None:
    config = AgentConfig(
        router_api_key="k",
        evaluator_binding="legacy",
        model_bindings=[
            ModelBindingConfig(binding_id="legacy", project_id="p1", evaluator=True),
            ModelBindingConfig(binding_id="second", project_id="p2", evaluator=True),
            ModelBindingConfig(binding_id="plain", project_id="p3"),
        ],
    )

    assert configured_evaluator_bindings(config) == ("legacy", "second")
    assert configured_evaluator_bindings(AgentConfig(router_api_key="k")) == ()


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_each_scope_uses_its_own_evaluator_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    elsewhere = await world.effects.bindings.put(
        world.binding.model_copy(update={"binding_id": "elsewhere", "project_id": "other"})
    )
    ids = ["elsewhere", "judge"]

    evaluation = await world.evaluator_for(ids).evaluate(
        workspace_id=world.workspace_id, run_id=run.run_id
    )
    assert evaluation is not None
    invocation = await world.effects.invocation_store.get(evaluation.invocation_id)
    assert invocation is not None and invocation.binding.binding_id == "judge"

    selector = EvaluatorBindings(world.effects.bindings, ids)
    assert (await selector.select(world.workspace_id, "other")).binding_id == "elsewhere"
    fresh = await world.run()
    resolver = world.resolver(ids)
    assert await resolver(world.binding, fresh.run_id, EVALUATION_EFFECT_KEY) is not None
    assert await resolver(elsewhere, fresh.run_id, EVALUATION_EFFECT_KEY) is None


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_several_evaluator_bindings_for_one_scope_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    await world.effects.bindings.put(world.binding.model_copy(update={"binding_id": "twin"}))
    ids = ["judge", "twin"]

    with pytest.raises(EvaluatorUnavailable, match="several"):
        await world.evaluator_for(ids).evaluate(workspace_id=world.workspace_id, run_id=run.run_id)
    assert await world.resolver(ids)(world.binding, run.run_id, EVALUATION_EFFECT_KEY) is None
    assert world.calls == []


@pytest.mark.ac("ADR-122826-b452/AC-2")
async def test_disabled_evaluator_binding_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    world = await _world(monkeypatch)
    await world.enable()
    run = await world.run()
    await world.effects.bindings.put(
        world.binding.model_copy(update={"binding_id": "off", "disabled": True})
    )

    with pytest.raises(EvaluatorUnavailable, match="refused"):
        await world.evaluator_for(["off"]).evaluate(
            workspace_id=world.workspace_id, run_id=run.run_id
        )


@pytest.mark.ac("ADR-122826-b452/AC-3")
async def test_container_installs_approval_for_marked_model_bindings() -> None:
    container = await create_container(
        AgentConfig(
            router_api_key="k",
            database_url="memory://",
            model_bindings=[
                ModelBindingConfig(binding_id="marked", project_id="p", evaluator=True)
            ],
        )
    )
    try:
        assert isinstance(
            container.capability_effects.invocations._standing_approval, SelfImprovementApproval
        )
        assert container.run_evaluator is not None
        assert container.run_evaluator._binding_ids == ("marked",)
    finally:
        await container.aclose()
