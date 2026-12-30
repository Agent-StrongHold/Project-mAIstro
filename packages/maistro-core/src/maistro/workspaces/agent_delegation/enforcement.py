"""Effect-time permission, budget and always-ask checks for delegated agents (#3374).

The authority record is re-read before each effect. A narrowed or retired
record refuses the next effect. Real-money spend with no budget asks, and
that missing budget counts as zero. Model spend stays unlimited until a
model budget is set. Splitting a purchase across calls still counts the
earlier charges.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from maistro.events.envelope import EventEnvelope, EventStore
from maistro.workspaces.agent_delegation.agents import DelegatedAgents
from maistro.workspaces.agent_delegation.identity import Budget, DelegatedAgent, is_agent_id

Outcome = Literal["allow", "refuse", "ask"]

ALWAYS_ASK = frozenset(
    {
        "permission.grant",
        "access.change",
        "limits.raise",
        "credential.read",
        "credential.change",
        "data.delete",
        "workspace.delete",
    }
)
KNOWN_ACTIONS = ALWAYS_ASK | frozenset(
    {
        "run",
        "hook.inspect",
        "hook.propose",
        "tool.invoke",
        "memory.read",
        "memory.write",
        "spend.money",
        "spend.model",
    }
)
SPEND_EVENT = "delegated_agent.spend"


@dataclass(frozen=True)
class AgentEffectDecision:
    outcome: Outcome
    reason: str
    action: str
    budget_owner: str = ""
    amount_minor: int = 0
    currency: str = ""
    model_cost_cents: int = 0


def classify_effect(effect_key: str, request: Any, capability: str = "") -> dict[str, Any]:
    """Read the action a caller declared, or mark it unclassified."""
    payload = request if isinstance(request, Mapping) else {}
    action = str(payload.get("action") or "").strip()
    if not action:
        capability_name = capability.strip().lower()
        key = effect_key.strip().lower()
        if "model" in capability_name or key.startswith("model"):
            action = "spend.model"
        elif key in KNOWN_ACTIONS:
            action = key
    return {
        "action": action,
        "tool": str(payload.get("tool") or "").strip(),
        "resource": str(payload.get("resource") or "").strip(),
        "memory": str(payload.get("memory") or "").strip(),
        "amount_minor": _nonneg(payload.get("amount_minor")),
        "currency": str(payload.get("currency") or "").strip().upper(),
        "model_cost_cents": _nonneg(payload.get("model_cost_cents")),
        "classified": action in KNOWN_ACTIONS,
    }


def _nonneg(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value if value > 0 else 0


class AgentEffectGate:
    """Decide one delegated effect against the live authority record."""

    def __init__(self, agents: DelegatedAgents, events: EventStore) -> None:
        self._agents = agents
        self._events = events

    async def decide(
        self,
        agent_id: str,
        *,
        effect_key: str,
        request: Any,
        capability: str = "",
        scope: str = "",
    ) -> AgentEffectDecision:
        if not is_agent_id(agent_id):
            return AgentEffectDecision("allow", "actor is not a delegated agent", "")
        agent = await self._agents._rows.load(agent_id)
        if agent is None or agent.retired_at is not None or agent.limits.expired(datetime.now(UTC)):
            return AgentEffectDecision("refuse", "agent authority is not live", "")
        parent = await self._limiting_parent(agent)
        if parent is False:
            return AgentEffectDecision("refuse", "agent authority exceeds its parent", "")
        facts = classify_effect(effect_key, request, capability)
        action = str(facts["action"])
        if not facts["classified"]:
            return AgentEffectDecision("ask", "unclassified action requires approval", action)
        refused = _outside_limits(agent, facts)
        if refused:
            return AgentEffectDecision("refuse", refused, action)
        owner = parent if isinstance(parent, DelegatedAgent) else agent
        if action == "spend.money":
            return await self._money(agent, owner, facts, scope)
        if action == "spend.model":
            return await self._model(agent, owner, facts, scope)
        if (
            action in ALWAYS_ASK
            or action in agent.limits.approvals
            or (isinstance(parent, DelegatedAgent) and action in parent.limits.approvals)
        ):
            return AgentEffectDecision("ask", f"{action} requires the user's approval", action)
        return AgentEffectDecision("allow", f"{action} is within the live authority", action)

    async def record(
        self,
        decision: AgentEffectDecision,
        *,
        agent_id: str,
        invocation_id: str,
        scope: str,
    ) -> None:
        if decision.outcome != "allow" or (
            decision.amount_minor <= 0 and decision.model_cost_cents <= 0
        ):
            return
        agent = await self._agents._rows.load(agent_id)
        if agent is None:
            return
        await self._events.append(
            EventEnvelope(
                type=SPEND_EVENT,
                event_id=f"{SPEND_EVENT}:{invocation_id}",
                stream_scope=f"delegated-agents:{agent.user_id}",
                correlation_id=decision.budget_owner or agent_id,
                source="maistro.workspaces.agent_delegation",
                actor_id=agent_id,
                payload={
                    "agent_id": agent_id,
                    "budget_owner": decision.budget_owner or agent_id,
                    "scope": scope,
                    "amount_minor": decision.amount_minor,
                    "currency": decision.currency,
                    "model_cost_cents": decision.model_cost_cents,
                    "invocation_id": invocation_id,
                },
            )
        )

    async def _limiting_parent(self, agent: DelegatedAgent) -> DelegatedAgent | bool | None:
        """Return the Workspace parent whose limits bind this agent.

        The user's persistent agent above all Workspaces is identity only. Its
        empty limits are not a ceiling on the Workspace agent.
        """
        if not agent.parent_id:
            return None
        parent = await self._agents._rows.load(agent.parent_id)
        if parent is None or parent.workspace_id is None:
            return None
        if (
            parent.retired_at is not None
            or parent.limits.expired(datetime.now(UTC))
            or not parent.limits.may_delegate
            or agent.limits.excess_over(parent.limits)
        ):
            return False
        return parent

    async def _money(
        self,
        agent: DelegatedAgent,
        owner: DelegatedAgent,
        facts: Mapping[str, Any],
        scope: str,
    ) -> AgentEffectDecision:
        amount = int(facts["amount_minor"])
        currency = str(facts["currency"])
        budget = _tighter(agent.limits.budget, owner.limits.budget)
        spent = await self._spent(owner, scope, currency=currency, model=False)
        decision = AgentEffectDecision(
            "ask",
            "real-money spend needs approval",
            "spend.money",
            budget_owner=owner.agent_id,
            amount_minor=amount,
            currency=currency,
        )
        if amount <= 0 or not currency:
            return decision
        if budget is None or budget.currency != currency or spent + amount > budget.amount_minor:
            return decision
        return AgentEffectDecision(
            "allow",
            "real-money spend is within budget",
            "spend.money",
            budget_owner=owner.agent_id,
            amount_minor=amount,
            currency=currency,
        )

    async def _model(
        self,
        agent: DelegatedAgent,
        owner: DelegatedAgent,
        facts: Mapping[str, Any],
        scope: str,
    ) -> AgentEffectDecision:
        cost = int(facts["model_cost_cents"])
        limit = _tighter_model(agent.limits.model_budget_cents, owner.limits.model_budget_cents)
        if limit is None:
            return AgentEffectDecision("allow", "model spend has no budget", "spend.model")
        if cost <= 0:
            return AgentEffectDecision("refuse", "model cost is unmeasured", "spend.model")
        spent = await self._spent(owner, scope, currency="", model=True)
        if spent + cost > limit:
            return AgentEffectDecision("refuse", "model budget is exhausted", "spend.model")
        return AgentEffectDecision(
            "allow",
            "model spend is within budget",
            "spend.model",
            budget_owner=owner.agent_id,
            model_cost_cents=cost,
        )

    async def _spent(self, owner: DelegatedAgent, scope: str, *, currency: str, model: bool) -> int:
        total = 0
        after = 0
        stream = f"scope:delegated-agents:{owner.user_id}"
        while True:
            page = await self._events.list_stream(stream, after_sequence=after, limit=100)
            if not page:
                return total
            for event in page:
                after = max(after, int(getattr(event, "sequence", 0) or 0))
                if event.type != SPEND_EVENT:
                    continue
                payload = event.payload
                if payload.get("budget_owner") != owner.agent_id:
                    continue
                if scope and payload.get("scope") not in ("", scope):
                    continue
                if model:
                    total += int(payload.get("model_cost_cents") or 0)
                elif payload.get("currency") == currency:
                    total += int(payload.get("amount_minor") or 0)
            if len(page) < 100:
                return total


def _outside_limits(agent: DelegatedAgent, facts: Mapping[str, Any]) -> str:
    action = str(facts["action"])
    if action not in agent.limits.permissions:
        return f"{action} is outside the agent's permissions"
    tool = str(facts["tool"])
    if tool and tool not in agent.limits.tools:
        return "tool is outside the agent's tools"
    resource = str(facts["resource"])
    if resource and resource not in agent.limits.resources:
        return "resource is outside the agent's resources"
    memory = str(facts["memory"])
    if action == "memory.read" and memory and memory not in agent.limits.memory_read:
        return "memory is outside the agent's read access"
    if action == "memory.write" and memory and memory not in agent.limits.memory_write:
        return "memory is outside the agent's write access"
    return ""


def _tighter(left: Budget | None, right: Budget | None) -> Budget | None:
    if left is None:
        return right
    if right is None:
        return left
    if left.currency != right.currency:
        return Budget(amount_minor=0, currency=left.currency)
    return left if left.amount_minor <= right.amount_minor else right


def _tighter_model(left: int | None, right: int | None) -> int | None:
    if left is None:
        return right
    if right is None:
        return left
    return min(left, right)
