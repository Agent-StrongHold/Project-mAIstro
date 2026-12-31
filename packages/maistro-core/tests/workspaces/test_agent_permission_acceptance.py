"""Acceptance evidence for always-ask approval and reserved agent spend (#3374)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from maistro.capabilities.approval_store import InMemoryApprovalStore
from maistro.capabilities.binding import Binding
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalPending,
    InvocationDenied,
)
from maistro.capabilities.invocation import (
    InMemoryInvocationStore,
    InvocationExecutionService,
)
from maistro.events.envelope import InMemoryEventStore
from maistro.policy.types import Decision, PolicyVerdict
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.quota.invocation_quota import InvocationQuotaDenied, QuotaEstimate
from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota
from maistro.workspaces.agent_delegation import wire_workshop_agent_grant_store
from maistro.workspaces.agent_delegation.enforcement import ALWAYS_ASK, AgentEffectGate
from maistro.workspaces.agent_delegation.identity import Budget, DelegationLimits
from maistro.workspaces.store import InMemoryWorkspaceStore

pytestmark = pytest.mark.contract("behavioral")

_ASK_PERMISSIONS = tuple(sorted(ALWAYS_ASK | {"run"}))


def _limits(**changes: Any) -> DelegationLimits:
    base: dict[str, Any] = {
        "permissions": (*_ASK_PERMISSIONS, "spend.money", "spend.model"),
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

    async def start(self, quota: SqliteInvocationQuota | None = None) -> Scene:
        projects = InMemoryProjectScopeStore()
        workspaces = InMemoryWorkspaceStore(project_store=projects)
        self.ws = (await workspaces.create(creator_user_id=self.user, name="W")).workspace_id
        store = await wire_workshop_agent_grant_store(
            None, workspace_store=workspaces, event_store=self.events
        )
        self.agents = store.agents
        self.gate = AgentEffectGate(self.agents, self.events, quota=quota)
        return self

    async def agent(self, **changes: Any) -> Any:
        created = await self.agents.ensure_persistent(self.user, self.ws)
        return await self.agents.update(
            self.user, created.agent_id, _limits(**changes), expected_revision=created.revision
        )


async def _quota(path: Path) -> SqliteInvocationQuota:
    async def estimate(invocation: Any, _binding: Any) -> QuotaEstimate:
        return QuotaEstimate(principal_id=invocation.actor_id or "system")

    quota = SqliteInvocationQuota(path, estimate=estimate)
    await quota.ensure_schema()
    return quota


def _service(scene: Scene, approvals: InMemoryApprovalStore) -> GovernedInvocationExecutionService:
    async def policy(*_args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    return GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=scene.events,
        policy_evaluator=policy,
        approval_store=approvals,
        agent_gate=scene.gate,
    )


async def _invoke(
    service: GovernedInvocationExecutionService,
    scene: Scene,
    agent_id: str,
    *,
    action: str,
    payload: dict[str, Any],
    run_id: str,
) -> Any:
    called = {"provider": False}

    class _Provider:
        name = "demo"
        slot = action
        trust_tier = "trusted"

    async def resolver(_binding: Binding) -> Any:
        called["provider"] = True
        return _Provider()

    async def executor(_provider: Any, _request: Any) -> dict[str, str]:
        return {"ok": "yes"}

    result = await service.invoke(
        binding=Binding(
            binding_id=f"binding-{action}",
            workspace_id=scene.ws,
            project_id="p1",
            capability=action,
        ),
        run_id=run_id,
        node_run_id="node-1",
        attempt_id="attempt-1",
        effect_key=action,
        request={"action": action, **payload},
        resolver=resolver,
        executor=executor,
        actor_id=agent_id,
    )
    return result, called


@pytest.mark.asyncio
@pytest.mark.parametrize("action", sorted(ALWAYS_ASK))
async def test_each_always_ask_class_needs_a_fresh_payload_bound_approval(action: str) -> None:
    scene = await Scene().start()
    agent = await scene.agent()
    approvals = InMemoryApprovalStore()
    service = _service(scene, approvals)
    run_id = f"run-{action}"

    with pytest.raises(InvocationApprovalPending):
        await _invoke(
            service,
            scene,
            agent.agent_id,
            action=action,
            payload={"target": "one"},
            run_id=run_id,
        )
    pending = next(iter(approvals._items.values()))
    assert pending.status.value == "pending"

    await approvals.resolve(pending.request.request_id, approved=True, actor=scene.user)
    _result, called = await _invoke(
        service,
        scene,
        agent.agent_id,
        action=action,
        payload={"target": "one"},
        run_id=run_id,
    )
    assert called["provider"] is True

    with pytest.raises(InvocationDenied, match="does not match the current request"):
        await _invoke(
            service,
            scene,
            agent.agent_id,
            action=action,
            payload={"target": "two"},
            run_id=run_id,
        )


@pytest.mark.asyncio
async def test_split_deletion_still_asks_for_each_part() -> None:
    scene = await Scene().start()
    agent = await scene.agent()
    first = await scene.gate.decide(
        agent.agent_id,
        effect_key="data.delete",
        request={"action": "data.delete", "target": "row-1"},
    )
    second = await scene.gate.decide(
        agent.agent_id,
        effect_key="data.delete",
        request={"action": "data.delete", "target": "row-2"},
    )
    assert first.outcome == "ask"
    assert second.outcome == "ask"

    approvals = InMemoryApprovalStore()
    service = _service(scene, approvals)
    with pytest.raises(InvocationApprovalPending):
        await _invoke(
            service,
            scene,
            agent.agent_id,
            action="data.delete",
            payload={"target": "row-1"},
            run_id="run-split-delete",
        )
    pending = next(iter(approvals._items.values()))
    await approvals.resolve(pending.request.request_id, approved=True, actor=scene.user)
    with pytest.raises(InvocationDenied, match="does not match the current request"):
        await _invoke(
            service,
            scene,
            agent.agent_id,
            action="data.delete",
            payload={"target": "row-2"},
            run_id="run-split-delete",
        )


@pytest.mark.asyncio
async def test_money_spend_is_held_on_the_quota_reservation(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()
    first = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 200, "currency": "USD"},
        scope="run-reserve",
    )
    assert first.outcome == "allow"
    assert first.reservation_id
    await scene.gate.record(
        first, agent_id=agent.agent_id, invocation_id="inv-reserve", scope="run-reserve"
    )
    # The reservation ledger, not the event stream, is what the next decision reads.
    scene.events = InMemoryEventStore()
    scene.gate = AgentEffectGate(scene.agents, scene.events, quota=quota)
    second = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 400, "currency": "USD"},
        scope="run-reserve",
    )
    assert second.outcome == "ask"


@pytest.mark.asyncio
async def test_concurrent_holds_cannot_oversubscribe_an_agent_budget(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()

    async def spend(scope: str) -> str:
        decision = await scene.gate.decide(
            agent.agent_id,
            effect_key="pay",
            request={"action": "spend.money", "amount_minor": 300, "currency": "USD"},
            scope=scope,
        )
        return decision.outcome

    outcomes = await asyncio.gather(spend("run-a"), spend("run-b"))
    assert sorted(outcomes) == ["allow", "ask"]
    budget_id = scene.gate.money_budget_id(agent.agent_id, "USD", 500)
    balance = await quota.balance(budget_id)
    assert balance.held + balance.spent <= 500


@pytest.mark.asyncio
async def test_quota_hold_refuses_a_charge_past_the_ceiling(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()
    from maistro.quota.invocation_quota import QuotaBudget

    budget = QuotaBudget(
        budget_id=scene.gate.money_budget_id(agent.agent_id, "USD", 500),
        unit="micro_usd",
        limit=500,
        period_start=0,
        period_end=2**62,
        coverage_ref="agent-money-budget",
        opening_spend=0,
        principal_id=agent.agent_id,
    )
    await quota.hold(budget=budget, hold_id="hold-1", amount=400)
    with pytest.raises(InvocationQuotaDenied):
        await quota.hold(budget=budget, hold_id="hold-2", amount=200)
