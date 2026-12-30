"""Delegated agent permissions, budgets and always-ask actions (#3374)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationDenied,
)
from maistro.capabilities.invocation import InMemoryInvocationStore, InvocationExecutionService
from maistro.events.envelope import InMemoryEventStore
from maistro.policy.types import Decision, PolicyVerdict
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces.agent_delegation import wire_workshop_agent_grant_store
from maistro.workspaces.agent_delegation.enforcement import AgentEffectGate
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
    agent = await scene.agent()
    for action in ("permission.grant", "credential.read", "data.delete"):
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
    )
    assert inside.outcome == "allow"
    await scene.gate.record(inside, agent_id=agent.agent_id, invocation_id="inv-1", scope="run-1")
    split = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 400, "currency": "USD"},
        scope="run-1",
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
    )
    assert open_spend.outcome == "allow"
    capped = await scene.agent(model_budget_cents=100)
    over = await scene.gate.decide(
        capped.agent_id,
        effect_key="model",
        request={"action": "spend.model", "model_cost_cents": 40},
        scope="run-2",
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
    )
    await scene.gate.record(first, agent_id=parent.agent_id, invocation_id="inv-3", scope="run-3")
    child_spend = await scene.gate.decide(
        child.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 250, "currency": "USD"},
        scope="run-3",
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
