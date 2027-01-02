"""Acceptance evidence for always-ask approval and reserved agent spend (#3374)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from maistro.capabilities.approval_store import InMemoryApprovalStore
from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalPending,
    InvocationDenied,
)
from maistro.capabilities.invocation import (
    InMemoryInvocationStore,
    Invocation,
    InvocationExecutionService,
    InvocationUsage,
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
        user_requested=True,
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
        user_requested=True,
    )
    second = await scene.gate.decide(
        agent.agent_id,
        effect_key="data.delete",
        request={"action": "data.delete", "target": "row-2"},
        user_requested=True,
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
        user_requested=True,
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
        user_requested=True,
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
            user_requested=True,
        )
        return decision.outcome

    outcomes = await asyncio.gather(spend("run-a"), spend("run-b"))
    assert sorted(outcomes) == ["allow", "ask"]
    budget_id = scene.gate.money_budget_id(agent.agent_id, "USD")
    balance = await quota.balance(budget_id)
    assert balance.held + balance.spent <= 500


@pytest.mark.asyncio
async def test_quota_hold_refuses_a_charge_past_the_ceiling(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()
    from maistro.quota.invocation_quota import QuotaBudget

    budget = QuotaBudget(
        budget_id=scene.gate.money_budget_id(agent.agent_id, "USD"),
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


class _Provider:
    name = "demo"
    slot = "model.chat"
    trust_tier = "trusted"


def _bound(scene: Scene, capability: str = "model.chat") -> Binding:
    return Binding(
        binding_id=f"binding-{capability}",
        workspace_id=scene.ws,
        project_id="p1",
        capability=capability,
    )


@pytest.mark.asyncio
async def test_an_agent_hold_does_not_become_an_invocation_admission_policy(
    tmp_path: Path,
) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()
    held = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 100, "currency": "USD"},
        scope="run-admit",
        user_requested=True,
    )
    assert held.outcome == "allow"
    bound = _bound(scene)
    invocation = Invocation(
        invocation_id="inv-after-agent-hold",
        run_id="run-admit",
        node_run_id="node-1",
        attempt_id="attempt-1",
        actor_id=agent.agent_id,
        binding=ResolvedBinding.from_provider(bound, _Provider()),
        effect_key="chat",
    )
    await quota.reserve(invocation, bound)
    other = invocation.model_copy(
        update={"invocation_id": "inv-other-principal", "actor_id": "user:someone-else"}
    )
    await quota.reserve(other, bound)


@pytest.mark.asyncio
async def test_completed_model_usage_reduces_the_quota_budget(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent(model_budget_cents=50)

    async def policy(*_args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    async def resolver(_binding: Binding) -> Any:
        return _Provider()

    async def executor(_provider: Any, _request: Any) -> dict[str, str]:
        return {"ok": "yes"}

    def usage_from(_body: Any) -> InvocationUsage:
        return InvocationUsage(input_units=3, output_units=2, cost_cents=40)

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore(), quota=quota),
        event_store=scene.events,
        policy_evaluator=policy,
        agent_gate=scene.gate,
    )
    await service.invoke(
        binding=_bound(scene),
        run_id="run-model-quota",
        node_run_id="node-1",
        attempt_id="attempt-1",
        effect_key="chat",
        request={"messages": [{"role": "user", "content": "hi"}]},
        resolver=resolver,
        executor=executor,
        usage_from=usage_from,
        actor_id=agent.agent_id,
        user_requested=True,
    )
    assert await scene.gate.remaining_model_cents(agent.agent_id) == 10
    exhausted = await scene.gate.decide(
        agent.agent_id,
        effect_key="chat",
        request={"action": "spend.model", "model_cost_cents": 20},
        capability="model.chat",
        user_requested=True,
    )
    assert exhausted.outcome == "refuse"


@pytest.mark.asyncio
async def test_narrowing_a_budget_keeps_the_spend_already_recorded(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()
    first = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 400, "currency": "USD"},
        scope="run-narrow",
        user_requested=True,
    )
    assert first.outcome == "allow"
    await scene.gate.record(
        first, agent_id=agent.agent_id, invocation_id="inv-narrow", scope="run-narrow"
    )
    narrowed = await scene.agents.update(
        scene.user,
        agent.agent_id,
        _limits(budget=Budget(amount_minor=450, currency="USD")),
        expected_revision=agent.revision,
    )
    later = await scene.gate.decide(
        narrowed.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 100, "currency": "USD"},
        scope="run-narrow-2",
        user_requested=True,
    )
    assert later.outcome == "ask"


@pytest.mark.asyncio
async def test_a_child_hold_counts_against_the_parent_ceiling(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    parent = await scene.agent()
    child = await scene.agents.create_task(
        scene.user,
        parent_id=parent.agent_id,
        task_id="pay",
        limits=_limits(budget=Budget(amount_minor=300, currency="USD")),
    )
    spent = await scene.gate.decide(
        child.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 200, "currency": "USD"},
        scope="run-child",
        user_requested=True,
    )
    assert spent.outcome == "allow"
    await scene.gate.record(
        spent, agent_id=child.agent_id, invocation_id="inv-child", scope="run-child"
    )
    parent_later = await scene.gate.decide(
        parent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 350, "currency": "USD"},
        scope="run-parent",
        user_requested=True,
    )
    assert parent_later.outcome == "ask"


@pytest.mark.asyncio
async def test_replaying_a_completed_spend_does_not_charge_again(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()
    approvals = InMemoryApprovalStore()

    async def policy(*_args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore(), quota=quota),
        event_store=scene.events,
        policy_evaluator=policy,
        approval_store=approvals,
        agent_gate=scene.gate,
    )
    first, called = await _invoke(
        service,
        scene,
        agent.agent_id,
        action="spend.money",
        payload={"amount_minor": 200, "currency": "USD"},
        run_id="run-replay",
    )
    assert called["provider"] is True
    replay, replayed = await _invoke(
        service,
        scene,
        agent.agent_id,
        action="spend.money",
        payload={"amount_minor": 200, "currency": "USD"},
        run_id="run-replay",
    )
    assert replay.invocation_id == first.invocation_id
    assert replayed["provider"] is False
    balance = await quota.balance(scene.gate.money_budget_id(agent.agent_id, "USD"))
    assert balance.spent == 200
    assert balance.held == 0


@pytest.mark.asyncio
async def test_a_denied_policy_releases_the_agent_hold(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()

    async def policy(*_args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.DENY, reason="no", rule="deny")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore(), quota=quota),
        event_store=scene.events,
        policy_evaluator=policy,
        agent_gate=scene.gate,
    )
    with pytest.raises(InvocationDenied):
        await _invoke(
            service,
            scene,
            agent.agent_id,
            action="spend.money",
            payload={"amount_minor": 200, "currency": "USD"},
            run_id="run-denied",
        )
    balance = await quota.balance(scene.gate.money_budget_id(agent.agent_id, "USD"))
    assert balance.held == 0
    assert balance.spent == 0
    later = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 400, "currency": "USD"},
        scope="run-after-deny",
        user_requested=True,
    )
    assert later.outcome == "allow"


@pytest.mark.asyncio
async def test_quota_hold_branches_cover_replay_charge_and_release(tmp_path: Path) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent(model_budget_cents=50)

    first = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 100, "currency": "USD"},
        hold_key="run-replay-hold",
        user_requested=True,
    )
    assert first.outcome == "allow" and first.reservation_id
    replay = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 100, "currency": "USD"},
        hold_key="run-replay-hold",
        user_requested=True,
    )
    assert replay.reservation_id == first.reservation_id

    model = await scene.gate.decide(
        agent.agent_id,
        effect_key="chat",
        request={"action": "spend.model", "model_cost_cents": 10},
        hold_key="run-model-hold",
        user_requested=True,
    )
    assert model.outcome == "allow" and model.reservation_id
    model_replay = await scene.gate.decide(
        agent.agent_id,
        effect_key="chat",
        request={"action": "spend.model", "model_cost_cents": 10},
        hold_key="run-model-hold",
        user_requested=True,
    )
    assert model_replay.reservation_id == model.reservation_id

    await scene.gate.record(
        first, agent_id=agent.agent_id, invocation_id="inv-replay-hold", scope="run-replay-hold"
    )
    unheld = type(first)(
        "allow",
        "recorded without a hold",
        "spend.money",
        budget_owner=agent.agent_id,
        amount_minor=25,
        currency="USD",
    )
    await scene.gate.record(
        unheld, agent_id=agent.agent_id, invocation_id="inv-charge", scope="run-charge"
    )
    balance = await quota.balance(scene.gate.money_budget_id(agent.agent_id, "USD"))
    assert balance.spent == 125

    await scene.gate.release(first)
    await scene.gate.release(type(first)("allow", "no hold", "spend.money"))

    class _NoLedger:
        pass

    bare = AgentEffectGate(scene.agents, scene.events, quota=_NoLedger())
    assert (
        await bare._hold(
            agent.agent_id, currency="USD", limit=500, amount=10, model=False, hold_key="k"
        )
        == ""
    )
    assert (
        await bare._replayed_hold(agent.agent_id, currency="USD", model=False, hold_key="k") == ""
    )
    await bare.release(first)
    await bare._charge(unheld, 25, "inv-bare")
    assert await bare._quota_spent(agent, currency="EUR", model=False) == 0

    refused = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 400, "currency": "USD"},
        hold_key="run-over",
        user_requested=True,
    )
    assert refused.outcome == "ask"

    original_hold = quota.hold

    async def deny_hold(**_kwargs: Any) -> None:
        raise InvocationQuotaDenied("budget cannot hold")

    quota.hold = deny_hold  # type: ignore[method-assign]
    raced = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 50, "currency": "USD"},
        hold_key="run-raced",
        user_requested=True,
    )
    assert raced.outcome == "ask"
    model_raced = await scene.gate.decide(
        agent.agent_id,
        effect_key="chat",
        request={"action": "spend.model", "model_cost_cents": 5},
        hold_key="run-model-raced",
        user_requested=True,
    )
    assert model_raced.outcome == "refuse"
    quota.hold = original_hold  # type: ignore[method-assign]
    unlimited = await scene.agent(model_budget_cents=None)
    assert await scene.gate._quota_spent(unlimited, currency="", model=True) == 0


@pytest.mark.asyncio
async def test_failed_invocation_releases_the_hold_and_a_gate_without_release_is_safe(
    tmp_path: Path,
) -> None:
    quota = await _quota(tmp_path / "quota.sqlite")
    scene = await Scene().start(quota)
    agent = await scene.agent()
    service = _service(scene, InMemoryApprovalStore())

    async def resolver(_binding: Binding) -> Any:
        class _Provider:
            name = "demo"
            slot = "spend.money"
            trust_tier = "trusted"

        return _Provider()

    async def boom(_provider: Any, _request: Any) -> dict[str, str]:
        raise RuntimeError("provider failed")

    with pytest.raises(RuntimeError, match="provider failed"):
        await service.invoke(
            binding=Binding(
                binding_id="binding-fail",
                workspace_id=scene.ws,
                project_id="p1",
                capability="spend.money",
            ),
            run_id="run-fail",
            node_run_id="node-1",
            attempt_id="attempt-1",
            effect_key="pay",
            request={"action": "spend.money", "amount_minor": 100, "currency": "USD"},
            resolver=resolver,
            executor=boom,
            actor_id=agent.agent_id,
            user_requested=True,
        )
    balance = await quota.balance(scene.gate.money_budget_id(agent.agent_id, "USD"))
    assert balance.held == 0
    assert balance.spent == 0

    async def ok(_provider: Any, _request: Any) -> dict[str, str]:
        return {"ok": "yes"}

    completed = await service.invoke(
        binding=Binding(
            binding_id="binding-ok",
            workspace_id=scene.ws,
            project_id="p1",
            capability="spend.money",
        ),
        run_id="run-ok",
        node_run_id="node-1",
        attempt_id="attempt-1",
        effect_key="pay-ok",
        request={"action": "spend.money", "amount_minor": 50, "currency": "USD"},
        resolver=resolver,
        executor=ok,
        actor_id=agent.agent_id,
        user_requested=True,
    )
    from maistro.capabilities.invocation import InvocationStatus

    settled = await service._settle_governed_invocation(
        completed,
        agent_decision=None,
        actor_id=agent.agent_id,
        run_id="run-ok",
        causation_id="cause-ok",
    )
    assert settled.invocation_id == completed.invocation_id
    failed_invocation = completed.model_copy(update={"status": InvocationStatus.FAILED})
    released = await service._settle_governed_invocation(
        failed_invocation,
        agent_decision=None,
        actor_id=agent.agent_id,
        run_id="run-ok",
        causation_id="cause-fail",
    )
    assert released.status is InvocationStatus.FAILED
    unknown = completed.model_copy(update={"status": InvocationStatus.UNKNOWN})
    untouched = await service._settle_governed_invocation(
        unknown,
        agent_decision=None,
        actor_id=agent.agent_id,
        run_id="run-ok",
        causation_id="cause-unknown",
    )
    assert untouched.status is InvocationStatus.UNKNOWN

    class _Gate:
        pass

    service._agent_gate = _Gate()
    await service._release_agent_hold(object())
    await service._release_agent_hold(None)
