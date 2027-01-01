"""Delegated agent permissions, budgets and always-ask actions (#3374)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalRequired,
    InvocationDenied,
    _agent_verdict,
)
from maistro.capabilities.invocation import (
    InMemoryInvocationStore,
    InvocationExecutionService,
    InvocationUsage,
)
from maistro.capabilities.providers.llm_gateway import ModelChatRequest
from maistro.events.envelope import InMemoryEventStore
from maistro.policy.types import Decision, PolicyVerdict
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces.agent_delegation import wire_workshop_agent_grant_store
from maistro.workspaces.agent_delegation.enforcement import (
    AgentEffectDecision,
    AgentEffectGate,
    classify_effect,
)
from maistro.workspaces.agent_delegation.identity import Budget, DelegationLimits
from maistro.workspaces.store import InMemoryWorkspaceStore

pytestmark = pytest.mark.contract("behavioral")


def _limits(**changes: Any) -> DelegationLimits:
    base: dict[str, Any] = {
        "permissions": (
            "run",
            "tool.invoke",
            "memory.read",
            "spend.money",
            "spend.model",
            "data.delete",
            "credential.read",
            "permission.grant",
        ),
        "tools": ("git",),
        "resources": ("repo/a",),
        "memory_read": ("project",),
        "may_delegate": True,
        "budget": Budget(amount_minor=500, currency="USD"),
    }
    return DelegationLimits(**{**base, **changes})


class Scene:
    def __init__(self) -> None:
        self.user = f"user:{uuid4().hex[:8]}"
        self.events = InMemoryEventStore()
        self.gate: AgentEffectGate
        self.agents: Any
        self.ws = ""

    async def start(self) -> Scene:
        projects = InMemoryProjectScopeStore()
        workspaces = InMemoryWorkspaceStore(project_store=projects)
        self.ws = (await workspaces.create(creator_user_id=self.user, name="W")).workspace_id
        store = await wire_workshop_agent_grant_store(
            None, workspace_store=workspaces, event_store=self.events
        )
        self.agents = store.agents
        self.gate = AgentEffectGate(self.agents, self.events)
        return self

    async def agent(self, **changes: Any) -> Any:
        created = await self.agents.ensure_persistent(self.user, self.ws)
        return await self.agents.update(
            self.user, created.agent_id, _limits(**changes), expected_revision=created.revision
        )


@pytest.fixture
async def scene() -> Scene:
    return await Scene().start()


async def test_effect_outside_permissions_tools_or_memory_is_refused(scene: Scene) -> None:
    agent = await scene.agent()
    denied = await scene.gate.decide(
        agent.agent_id,
        effect_key="write",
        request={"action": "tool.invoke", "tool": "shell", "resource": "repo/a"},
    )
    memory = await scene.gate.decide(
        agent.agent_id,
        effect_key="read",
        request={"action": "memory.read", "memory": "private"},
    )
    missing = await scene.gate.decide(
        agent.agent_id, effect_key="hook", request={"action": "hook.inspect"}
    )
    assert denied.outcome == "refuse"
    assert memory.outcome == "refuse"
    assert missing.outcome == "refuse"


async def test_always_ask_actions_ask_even_when_permitted(scene: Scene) -> None:
    agent = await scene.agent(
        permissions=(
            "run",
            "permission.grant",
            "access.change",
            "limits.raise",
            "credential.read",
            "credential.change",
            "data.delete",
            "workspace.delete",
        )
    )
    for action in (
        "permission.grant",
        "access.change",
        "limits.raise",
        "credential.read",
        "credential.change",
        "data.delete",
        "workspace.delete",
    ):
        decision = await scene.gate.decide(
            agent.agent_id, effect_key=action, request={"action": action}
        )
        assert decision.outcome == "ask"


async def test_user_added_approval_rule_asks(scene: Scene) -> None:
    agent = await scene.agent(approvals=("tool.invoke",))
    decision = await scene.gate.decide(
        agent.agent_id,
        effect_key="write",
        request={"action": "tool.invoke", "tool": "git", "resource": "repo/a"},
    )
    assert decision.outcome == "ask"


async def test_money_within_budget_proceeds_and_missing_budget_asks(scene: Scene) -> None:
    agent = await scene.agent()
    inside = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 200, "currency": "USD"},
        scope="run-1",
        user_requested=True,
    )
    assert inside.outcome == "allow"
    await scene.gate.record(inside, agent_id=agent.agent_id, invocation_id="inv-1", scope="run-1")
    split = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 400, "currency": "USD"},
        scope="run-1",
        user_requested=True,
    )
    assert split.outcome == "ask"
    bare = await scene.agent(budget=None)
    none = await scene.gate.decide(
        bare.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 1, "currency": "USD"},
    )
    assert none.outcome == "ask"


async def test_model_spend_is_unlimited_until_a_budget_is_set(scene: Scene) -> None:
    agent = await scene.agent()
    open_spend = await scene.gate.decide(
        agent.agent_id,
        effect_key="model",
        request={"action": "spend.model", "model_cost_cents": 900},
        user_requested=True,
    )
    assert open_spend.outcome == "allow"
    capped = await scene.agent(model_budget_cents=100)
    over = await scene.gate.decide(
        capped.agent_id,
        effect_key="model",
        request={"action": "spend.model", "model_cost_cents": 40},
        scope="run-2",
        user_requested=True,
    )
    assert over.outcome == "allow"
    await scene.gate.record(over, agent_id=capped.agent_id, invocation_id="inv-2", scope="run-2")
    refused = await scene.gate.decide(
        capped.agent_id,
        effect_key="model",
        request={"action": "spend.model", "model_cost_cents": 70},
        scope="run-2",
    )
    assert refused.outcome == "refuse"


async def test_unclassified_action_asks(scene: Scene) -> None:
    agent = await scene.agent()
    decision = await scene.gate.decide(agent.agent_id, effect_key="mystery", request={})
    assert decision.outcome == "ask"


async def test_narrowing_stops_the_next_effect(scene: Scene) -> None:
    agent = await scene.agent()
    allowed = await scene.gate.decide(
        agent.agent_id,
        effect_key="write",
        request={"action": "tool.invoke", "tool": "git", "resource": "repo/a"},
        user_requested=True,
    )
    assert allowed.outcome == "allow"
    narrowed = await scene.agents.update(
        scene.user,
        agent.agent_id,
        _limits(tools=()),
        expected_revision=agent.revision,
    )
    stopped = await scene.gate.decide(
        narrowed.agent_id,
        effect_key="write",
        request={"action": "tool.invoke", "tool": "git", "resource": "repo/a"},
    )
    assert stopped.outcome == "refuse"


async def test_child_spend_draws_from_the_parent_budget(scene: Scene) -> None:
    parent = await scene.agent()
    child = await scene.agents.create_task(
        scene.user,
        parent_id=parent.agent_id,
        task_id="pay",
        limits=_limits(budget=Budget(amount_minor=500, currency="USD")),
    )
    first = await scene.gate.decide(
        parent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 300, "currency": "USD"},
        scope="run-3",
        user_requested=True,
    )
    await scene.gate.record(first, agent_id=parent.agent_id, invocation_id="inv-3", scope="run-3")
    child_spend = await scene.gate.decide(
        child.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 250, "currency": "USD"},
        scope="run-3",
        user_requested=True,
    )
    assert first.outcome == "allow"
    assert child_spend.outcome == "ask"
    assert child_spend.budget_owner == parent.agent_id


async def test_governed_invocation_refuses_before_the_provider_runs(scene: Scene) -> None:
    agent = await scene.agent(tools=())
    called = False

    async def policy(*args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    async def resolver(binding: Binding) -> Any:
        nonlocal called
        called = True
        raise AssertionError("authority must be checked before provider resolution")

    async def executor(provider: Any, request: Any) -> Any:
        raise AssertionError("provider must not be called")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=scene.events,
        policy_evaluator=policy,
        agent_gate=scene.gate,
    )
    with pytest.raises(InvocationDenied, match="tool"):
        await service.invoke(
            binding=Binding(
                binding_id="binding-1",
                workspace_id=scene.ws,
                project_id="p1",
                capability="tool.invoke",
            ),
            run_id="run-9",
            node_run_id="node-1",
            attempt_id="attempt-1",
            effect_key="write",
            request={"action": "tool.invoke", "tool": "git"},
            resolver=resolver,
            executor=executor,
            actor_id=agent.agent_id,
        )
    assert called is False


async def test_spend_approval_rule_asks_even_inside_budget(scene: Scene) -> None:
    agent = await scene.agent(approvals=("spend.money", "spend.model"))
    money = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 20, "currency": "USD"},
    )
    model = await scene.gate.decide(
        agent.agent_id,
        effect_key="model",
        request={"action": "spend.model", "model_cost_cents": 4},
        capability="model.chat",
    )
    assert money.outcome == "ask"
    assert money.amount_minor == 20
    assert model.outcome == "ask"
    assert model.model_cost_cents == 4


async def test_budget_counts_spend_from_earlier_runs(scene: Scene) -> None:
    agent = await scene.agent()
    first = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 400, "currency": "USD"},
        scope="run-a",
        user_requested=True,
    )
    await scene.gate.record(first, agent_id=agent.agent_id, invocation_id="inv-a", scope="run-a")
    second = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 200, "currency": "USD"},
        scope="run-b",
        user_requested=True,
    )
    assert first.outcome == "allow"
    assert second.outcome == "ask"


async def test_approved_over_budget_spend_is_recorded(scene: Scene) -> None:
    agent = await scene.agent()
    asked = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 600, "currency": "USD"},
        scope="run-c",
    )
    assert asked.outcome == "ask"
    await scene.gate.record(asked, agent_id=agent.agent_id, invocation_id="inv-c", scope="run-c")
    later = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 1, "currency": "USD"},
        scope="run-d",
        user_requested=True,
    )
    assert later.outcome == "ask"


async def test_extension_tool_arguments_cannot_choose_the_action(scene: Scene) -> None:
    agent = await scene.agent(permissions=("run",), tools=())
    decision = await scene.gate.decide(
        agent.agent_id,
        effect_key="extension.tool:writer:abc",
        request={"action": "run"},
        capability="extension.tool:writer",
    )
    assert decision.outcome == "refuse"


async def test_model_chat_request_uses_the_model_budget(scene: Scene) -> None:
    agent = await scene.agent(model_budget_cents=50)
    request = ModelChatRequest(model="demo", messages=[{"role": "user", "content": "hi"}])
    open_call = await scene.gate.decide(
        agent.agent_id,
        effect_key="chat",
        request=request,
        capability="model.chat",
        user_requested=True,
    )
    assert open_call.outcome == "allow"
    assert open_call.reason != "model cost is unmeasured"
    await scene.gate.record(
        AgentEffectDecision(
            "allow",
            "model spend is within budget",
            "spend.model",
            budget_owner=agent.agent_id,
            model_cost_cents=40,
        ),
        agent_id=agent.agent_id,
        invocation_id="inv-model",
        scope="run-model",
    )
    exhausted = await scene.gate.decide(
        agent.agent_id,
        effect_key="chat",
        request={"action": "spend.model", "model_cost_cents": 20},
        capability="model.chat",
    )
    assert exhausted.outcome == "refuse"


async def test_completed_model_usage_is_charged(scene: Scene) -> None:
    agent = await scene.agent(model_budget_cents=50)

    async def policy(*args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    class _Provider:
        name = "demo"
        slot = "model.chat"
        trust_tier = "trusted"

    async def resolver(binding: Binding) -> Any:
        return _Provider()

    async def executor(provider: Any, request: Any) -> dict[str, str]:
        return {"ok": "yes"}

    def usage_from(body: Any) -> InvocationUsage:
        return InvocationUsage(input_units=10, output_units=4, cost_cents=40)

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=scene.events,
        policy_evaluator=policy,
        agent_gate=scene.gate,
    )
    await service.invoke(
        binding=Binding(
            binding_id="binding-model",
            workspace_id=scene.ws,
            project_id="p1",
            capability="model.chat",
        ),
        run_id="run-model",
        node_run_id="node-1",
        attempt_id="attempt-1",
        effect_key="chat",
        request=ModelChatRequest(messages=[{"role": "user", "content": "hi"}]),
        resolver=resolver,
        executor=executor,
        usage_from=usage_from,
        actor_id=agent.agent_id,
        user_requested=True,
    )
    exhausted = await scene.gate.decide(
        agent.agent_id,
        effect_key="chat",
        request={"action": "spend.model", "model_cost_cents": 20},
        capability="model.chat",
    )
    assert exhausted.outcome == "refuse"


def test_agent_ask_keeps_the_policy_approval_floor() -> None:
    policy = PolicyVerdict(
        Decision.REQUIRE_APPROVAL,
        reason="policy asks",
        rule="policy.step-up",
        required_assurance="webauthn",
        approval_window_seconds=120,
        require_distinct_approver=True,
    )
    kept = _agent_verdict(
        AgentEffectDecision("ask", "agent asks", "data.delete"),
        policy,
    )
    assert kept.decision is Decision.REQUIRE_APPROVAL
    assert kept.required_assurance == "webauthn"
    assert kept.approval_window_seconds == 120
    assert kept.require_distinct_approver is True
    assert kept.rule == "policy.step-up"


def test_child_model_budget_cannot_exceed_its_parent() -> None:
    parent = _limits(model_budget_cents=20)
    unlimited = _limits(model_budget_cents=None)
    higher = _limits(model_budget_cents=40)
    within = _limits(model_budget_cents=10)
    assert "model_budget_cents" in unlimited.excess_over(parent)
    assert "model_budget_cents" in higher.excess_over(parent)
    assert "model_budget_cents" not in within.excess_over(parent)
    assert "model_budget_cents" not in _limits(model_budget_cents=10).excess_over(_limits())


async def test_gate_refuses_a_dead_or_overreaching_agent(scene: Scene) -> None:
    stranger = await scene.gate.decide("user:someone", effect_key="run", request={"action": "run"})
    missing = await scene.gate.decide(
        f"maistro-agent:{scene.user}:{scene.ws}:persistent:{uuid4().hex}",
        effect_key="run",
        request={"action": "run"},
    )
    parent = await scene.agent()
    child = await scene.agents.create_task(
        scene.user,
        parent_id=parent.agent_id,
        task_id="pay",
        limits=_limits(),
    )
    retired = await scene.agents.create_task(
        scene.user,
        parent_id=parent.agent_id,
        task_id="old",
        limits=_limits(),
    )
    await scene.agents._rows.replace(
        parent.model_copy(update={"limits": _limits(may_delegate=False)})
    )
    over = await scene.gate.decide(child.agent_id, effect_key="run", request={"action": "run"})
    await scene.agents.retire(scene.user, retired.agent_id, expected_revision=retired.revision)
    dead = await scene.gate.decide(retired.agent_id, effect_key="run", request={"action": "run"})
    expired_agent = await scene.agent()
    past = expired_agent.model_copy(
        update={
            "limits": expired_agent.limits.model_copy(
                update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)}
            )
        }
    )
    await scene.agents._rows.replace(past)
    expired = await scene.gate.decide(
        expired_agent.agent_id, effect_key="run", request={"action": "run"}
    )
    assert stranger.outcome == "allow"
    assert missing.outcome == "refuse"
    assert over.outcome == "refuse"
    assert dead.outcome == "refuse"
    assert expired.outcome == "refuse"


async def test_classification_edges_and_unmeasured_money(scene: Scene) -> None:
    class _Dump:
        def model_dump(self) -> str:
            return "not-a-mapping"

    agent = await scene.agent()
    by_capability = classify_effect("other", {}, "spend.money")
    dumped = classify_effect("mystery", _Dump())
    bare = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": True, "currency": "USD"},
    )
    foreign = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 10, "currency": "EUR"},
    )
    named = await scene.gate.decide(
        agent.agent_id,
        effect_key="write",
        request={"action": "tool.invoke", "tool": "shell"},
        capability="extension.tool:git",
    )
    empty = await scene.gate.decide(
        agent.agent_id,
        effect_key="write",
        request={"action": "tool.invoke"},
        capability="tool.invoke",
    )
    assert by_capability["action"] == "spend.money"
    assert dumped["classified"] is False
    assert bare.outcome == "ask"
    assert foreign.outcome == "ask"
    assert named.outcome == "refuse"
    assert empty.outcome == "refuse"


async def test_spend_ledger_ignores_refused_or_missing_charges(scene: Scene) -> None:
    agent = await scene.agent(budget=Budget(amount_minor=200, currency="USD"))
    refused = AgentEffectDecision("refuse", "no", "spend.money", amount_minor=5, currency="USD")
    await scene.gate.record(
        refused, agent_id=agent.agent_id, invocation_id="inv-refuse", scope="run"
    )
    charged = AgentEffectDecision(
        "allow",
        "ok",
        "spend.money",
        budget_owner=agent.agent_id,
        amount_minor=1,
        currency="USD",
    )
    await scene.gate.record(
        charged, agent_id="maistro-agent:missing", invocation_id="inv-missing", scope="run"
    )
    for index in range(100):
        await scene.gate.record(
            charged,
            agent_id=agent.agent_id,
            invocation_id=f"inv-page-{index}",
            scope="run",
        )
    later = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 101, "currency": "USD"},
    )
    assert later.outcome == "ask"


async def test_remaining_model_budget_tracks_the_live_agent(scene: Scene) -> None:
    agent = await scene.agent(model_budget_cents=40)
    assert await scene.gate.remaining_model_cents(agent.agent_id) == 40
    assert await scene.gate.remaining_model_cents("maistro-agent:missing") == 0
    open_agent = await scene.agent()
    assert await scene.gate.remaining_model_cents(open_agent.agent_id) is None


async def test_unmeasured_model_usage_consumes_the_remaining_budget(scene: Scene) -> None:
    agent = await scene.agent(model_budget_cents=30)

    async def policy(*args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    class _Provider:
        name = "demo"
        slot = "model.chat"
        trust_tier = "trusted"

    async def resolver(binding: Binding) -> Any:
        return _Provider()

    async def executor(provider: Any, request: Any) -> dict[str, str]:
        return {"ok": "yes"}

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=scene.events,
        policy_evaluator=policy,
        agent_gate=scene.gate,
    )

    async def standing(binding: Binding, run_id: str, effect_key: str) -> None:
        return None

    service.install_standing_approval(standing)
    service.install_standing_approval(standing)
    service.install_agent_gate(scene.gate)
    await service.invoke(
        binding=Binding(
            binding_id="binding-open",
            workspace_id=scene.ws,
            project_id="p1",
            capability="model.chat",
        ),
        run_id="run-open",
        node_run_id="node-1",
        attempt_id="attempt-1",
        effect_key="chat",
        request=ModelChatRequest(messages=[{"role": "user", "content": "hi"}]),
        resolver=resolver,
        executor=executor,
        actor_id=agent.agent_id,
        user_requested=True,
    )
    assert await scene.gate.remaining_model_cents(agent.agent_id) == 0

    other = await Scene().start()
    zero = await other.agent(model_budget_cents=30)

    def usage_from(body: Any) -> InvocationUsage:
        return InvocationUsage(cost_cents=0)

    measured = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=other.events,
        policy_evaluator=policy,
        agent_gate=other.gate,
    )
    await measured.invoke(
        binding=Binding(
            binding_id="binding-zero",
            workspace_id=other.ws,
            project_id="p1",
            capability="model.chat",
        ),
        run_id="run-zero",
        node_run_id="node-1",
        attempt_id="attempt-1",
        effect_key="chat",
        request=ModelChatRequest(messages=[{"role": "user", "content": "hi"}]),
        resolver=resolver,
        executor=executor,
        usage_from=usage_from,
        actor_id=zero.agent_id,
        user_requested=True,
    )
    assert await other.gate.remaining_model_cents(zero.agent_id) == 30
    await measured._record_agent_spend(
        AgentEffectDecision("allow", "ok", "spend.model", model_cost_cents=4),
        SimpleNamespace(status=SimpleNamespace(value="failed"), usage=None, invocation_id="failed"),
        zero.agent_id,
        "run-zero",
    )
    assert await other.gate.remaining_model_cents(zero.agent_id) == 30


async def test_agent_ask_requires_approval_when_policy_allows(scene: Scene) -> None:
    agent = await scene.agent()

    async def policy(*args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    async def resolver(binding: Binding) -> Any:
        raise AssertionError("approval must be requested before the provider runs")

    async def executor(provider: Any, request: Any) -> Any:
        raise AssertionError("provider must not be called")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=scene.events,
        policy_evaluator=policy,
        agent_gate=scene.gate,
    )
    with pytest.raises(InvocationApprovalRequired):
        await service.invoke(
            binding=Binding(
                binding_id="binding-delete",
                workspace_id=scene.ws,
                project_id="p1",
                capability="data.delete",
            ),
            run_id="run-delete",
            node_run_id="node-1",
            attempt_id="attempt-1",
            effect_key="data.delete",
            request={"action": "data.delete"},
            resolver=resolver,
            executor=executor,
            actor_id=agent.agent_id,
        )
    asked = _agent_verdict(
        AgentEffectDecision("ask", "agent asks", "data.delete"),
        PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow"),
    )
    assert asked.decision is Decision.REQUIRE_APPROVAL
    assert asked.rule == "agent.always-ask"
