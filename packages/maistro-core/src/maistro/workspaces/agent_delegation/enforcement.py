"""Effect-time permission, budget, always-ask and starting-autonomy checks.

The authority record is re-read before each effect. A narrowed or retired
record refuses the next effect. Real-money spend with no budget asks, and
that missing budget counts as zero. Model spend stays unlimited until a
model budget is set. Splitting a purchase across calls still counts the
earlier charges. In M1 the Agent may answer or start a graph only when the
user asked, and any other autonomous action asks. No autonomy level clears
the always-ask actions (#3374, #3375).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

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
        "answer",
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
    reservation_id: str = ""


def classify_effect(effect_key: str, request: Any, capability: str = "") -> dict[str, Any]:
    """Classify one effect from host metadata, then the caller's declaration."""
    payload = _request_fields(request)
    host_action, host_tool = _host_effect(effect_key, capability)
    declared = str(payload.get("action") or "").strip()
    declared_tool = str(payload.get("tool") or "").strip()
    conflict = _declared_conflict(declared, host_action, declared_tool, host_tool)
    action = "" if conflict else (host_action or declared)
    return {
        "action": action,
        "tool": host_tool or declared_tool,
        "resource": str(payload.get("resource") or "").strip(),
        "memory": str(payload.get("memory") or "").strip(),
        "amount_minor": _nonneg(payload.get("amount_minor")),
        "currency": str(payload.get("currency") or "").strip().upper(),
        "model_cost_cents": _nonneg(payload.get("model_cost_cents")),
        "classified": action in KNOWN_ACTIONS,
        "conflict": conflict,
    }


def _declared_conflict(declared: str, host_action: str, declared_tool: str, host_tool: str) -> bool:
    if declared and host_action and declared != host_action:
        return True
    return bool(declared_tool and host_tool and declared_tool != host_tool)


def _request_fields(request: Any) -> Mapping[str, Any]:
    if isinstance(request, Mapping):
        return request
    dump = getattr(request, "model_dump", None)
    if callable(dump):
        dumped = dump()
        if isinstance(dumped, Mapping):
            return dumped
    return {}


def _host_effect(effect_key: str, capability: str) -> tuple[str, str]:
    cap = capability.strip()
    low = cap.lower()
    if low.startswith("extension.tool:"):
        return "tool.invoke", cap.split(":", 2)[-1]
    if low == "tool.invoke":
        return "tool.invoke", ""
    if "model" in low or effect_key.strip().lower().startswith("model"):
        return "spend.model", ""
    key = effect_key.strip().lower()
    if key in KNOWN_ACTIONS:
        return key, ""
    if low in KNOWN_ACTIONS:
        return low, ""
    return "", ""


def _nonneg(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value if value > 0 else 0


class AgentEffectGate:
    """Decide one delegated effect against the live authority record."""

    def __init__(self, agents: DelegatedAgents, events: EventStore, quota: Any = None) -> None:
        self._agents = agents
        self._events = events
        self._quota = quota if quota is not None and hasattr(quota, "hold") else None

    async def decide(
        self,
        agent_id: str,
        *,
        effect_key: str,
        request: Any,
        capability: str = "",
        scope: str = "",
        hold_key: str = "",
        user_requested: bool = False,
    ) -> AgentEffectDecision:
        if not is_agent_id(agent_id):
            return AgentEffectDecision("allow", "actor is not a delegated agent", "")
        agent = await self._live_agent(agent_id)
        if agent is None:
            return AgentEffectDecision("refuse", "agent authority is not live", "")
        parent = await self._limiting_parent(agent)
        if parent is False:
            return AgentEffectDecision("refuse", "agent authority exceeds its parent", "")
        return await self._decide_live(
            agent,
            parent,
            effect_key,
            request,
            capability,
            scope,
            hold_key,
            user_requested,
        )

    async def _live_agent(self, agent_id: str) -> DelegatedAgent | None:
        agent = await self._agents._rows.load(agent_id)
        if agent is None or agent.retired_at is not None or agent.limits.expired(datetime.now(UTC)):
            return None
        return agent

    async def _decide_live(
        self,
        agent: DelegatedAgent,
        parent: DelegatedAgent | bool | None,
        effect_key: str,
        request: Any,
        capability: str,
        scope: str,
        hold_key: str,
        user_requested: bool,
    ) -> AgentEffectDecision:
        facts = classify_effect(effect_key, request, capability)
        action = str(facts["action"])
        if facts["conflict"]:
            return AgentEffectDecision(
                "refuse", "declared action conflicts with the bound capability", action
            )
        if not facts["classified"]:
            return AgentEffectDecision("ask", "unclassified action requires approval", action)
        refused = _outside_limits(agent, facts)
        if refused:
            return AgentEffectDecision("refuse", refused, action)
        owner = parent if isinstance(parent, DelegatedAgent) else agent
        decision = await self._permitted(agent, owner, action, facts, hold_key)
        if decision.outcome == "allow" and _needs_approval(agent, parent, action):
            return _approval_ask(decision, action, facts)
        if decision.outcome == "allow" and not user_requested:
            return _approval_ask(decision, action, facts)
        return decision

    async def _permitted(
        self,
        agent: DelegatedAgent,
        owner: DelegatedAgent,
        action: str,
        facts: Mapping[str, Any],
        hold_key: str,
    ) -> AgentEffectDecision:
        if action == "spend.money":
            return await self._money(agent, owner, facts, hold_key)
        if action == "spend.model":
            return await self._model(agent, owner, facts, hold_key)
        return AgentEffectDecision("allow", f"{action} is within the live authority", action)

    async def record(
        self,
        decision: AgentEffectDecision,
        *,
        agent_id: str,
        invocation_id: str,
        scope: str,
    ) -> None:
        if not _records_spend(decision):
            return
        agent = await self._agents._rows.load(agent_id)
        if agent is None:
            return
        await self._persist_quota_charge(decision, invocation_id)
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

    async def _persist_quota_charge(
        self, decision: AgentEffectDecision, invocation_id: str
    ) -> None:
        if self._quota is None:
            return
        charge = (
            decision.model_cost_cents if decision.action == "spend.model" else decision.amount_minor
        )
        if decision.reservation_id:
            await self._quota.settle(decision.reservation_id, amount=charge or None)
            return
        if charge > 0:
            await self._charge(decision, charge, invocation_id)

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
        hold_key: str,
    ) -> AgentEffectDecision:
        amount = int(facts["amount_minor"])
        currency = str(facts["currency"])
        budget = _tighter(agent.limits.budget, owner.limits.budget)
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
        replayed = await self._replayed_hold(
            owner.agent_id, currency=currency, model=False, hold_key=hold_key
        )
        if replayed:
            return AgentEffectDecision(
                "allow",
                "real-money spend is within budget",
                "spend.money",
                budget_owner=owner.agent_id,
                amount_minor=amount,
                currency=currency,
                reservation_id=replayed,
            )
        spent = await self._spent(owner, currency=currency, model=False)
        if budget is None or budget.currency != currency or spent + amount > budget.amount_minor:
            return decision
        reservation_id = await self._hold(
            owner.agent_id,
            currency=currency,
            limit=budget.amount_minor,
            amount=amount,
            model=False,
            hold_key=hold_key,
        )
        if reservation_id is None:
            return decision
        return AgentEffectDecision(
            "allow",
            "real-money spend is within budget",
            "spend.money",
            budget_owner=owner.agent_id,
            amount_minor=amount,
            currency=currency,
            reservation_id=reservation_id,
        )

    async def _model(
        self,
        agent: DelegatedAgent,
        owner: DelegatedAgent,
        facts: Mapping[str, Any],
        hold_key: str,
    ) -> AgentEffectDecision:
        cost = int(facts["model_cost_cents"])
        limit = _tighter_model(agent.limits.model_budget_cents, owner.limits.model_budget_cents)
        if limit is None:
            return AgentEffectDecision("allow", "model spend has no budget", "spend.model")
        replayed = await self._replayed_hold(
            owner.agent_id, currency="", model=True, hold_key=hold_key
        )
        if replayed:
            return AgentEffectDecision(
                "allow",
                "model spend is within budget",
                "spend.model",
                budget_owner=owner.agent_id,
                model_cost_cents=cost,
                reservation_id=replayed,
            )
        spent = await self._spent(owner, currency="", model=True)
        if spent >= limit or (cost > 0 and spent + cost > limit):
            return AgentEffectDecision("refuse", "model budget is exhausted", "spend.model")
        reservation_id = ""
        if cost > 0:
            held = await self._hold(
                owner.agent_id,
                currency="",
                limit=limit,
                amount=cost,
                model=True,
                hold_key=hold_key,
            )
            if held is None:
                return AgentEffectDecision("refuse", "model budget is exhausted", "spend.model")
            reservation_id = held
        return AgentEffectDecision(
            "allow",
            "model spend is within budget",
            "spend.model",
            budget_owner=owner.agent_id,
            model_cost_cents=cost,
            reservation_id=reservation_id,
        )

    async def remaining_model_cents(self, agent_id: str) -> int | None:
        """Cents still available on the binding model budget, or None if unset."""
        agent = await self._live_agent(agent_id)
        if agent is None:
            return 0
        parent = await self._limiting_parent(agent)
        owner = parent if isinstance(parent, DelegatedAgent) else agent
        limit = _tighter_model(agent.limits.model_budget_cents, owner.limits.model_budget_cents)
        if limit is None:
            return None
        spent = await self._spent(owner, currency="", model=True)
        return max(0, limit - spent)

    def money_budget_id(self, owner_id: str, currency: str) -> str:
        return f"agent:{owner_id}:money:{currency}"

    def model_budget_id(self, owner_id: str) -> str:
        return f"agent:{owner_id}:model"

    def _ledger_budget(self, owner_id: str, *, currency: str, model: bool) -> Any:
        from maistro.quota.invocation_quota import SQLITE_MAX_INTEGER, QuotaBudget

        budget_id = (
            self.model_budget_id(owner_id) if model else self.money_budget_id(owner_id, currency)
        )
        return QuotaBudget(
            budget_id=budget_id,
            unit="micro_usd",
            limit=SQLITE_MAX_INTEGER,
            period_start=0,
            period_end=2**62,
            coverage_ref="agent-model-budget" if model else "agent-money-budget",
            opening_spend=0,
            principal_id=owner_id,
        )

    async def _replayed_hold(
        self, owner_id: str, *, currency: str, model: bool, hold_key: str
    ) -> str:
        if self._quota is None or not hold_key or not hasattr(self._quota, "reservation_state"):
            return ""
        budget = self._ledger_budget(owner_id, currency=currency, model=model)
        hold_id = f"{budget.budget_id}:{hold_key}"
        state = await self._quota.reservation_state(hold_id)
        return hold_id if state in {"held", "settled"} else ""

    async def release(self, decision: AgentEffectDecision) -> None:
        """Drop a hold whose effect will not dispatch."""
        if self._quota is None or not decision.reservation_id:
            return
        release = getattr(self._quota, "release", None)
        if release is not None:
            await release(decision.reservation_id)

    async def _charge(self, decision: AgentEffectDecision, amount: int, invocation_id: str) -> None:
        model = decision.action == "spend.model"
        budget = self._ledger_budget(decision.budget_owner, currency=decision.currency, model=model)
        charge = getattr(self._quota, "charge", None)
        if charge is None:
            return
        charge_id = f"{budget.budget_id}:charge:{invocation_id}"
        await charge(budget=budget, charge_id=charge_id, amount=amount)

    async def _hold(
        self,
        owner_id: str,
        *,
        currency: str,
        limit: int,
        amount: int,
        model: bool,
        hold_key: str,
    ) -> str | None:
        if self._quota is None:
            return ""
        from maistro.quota.invocation_quota import InvocationQuotaDenied

        budget = self._ledger_budget(owner_id, currency=currency, model=model)
        hold_id = f"{budget.budget_id}:{hold_key or uuid4().hex}"
        try:
            await self._quota.hold(budget=budget, hold_id=hold_id, amount=amount, ceiling=limit)
        except InvocationQuotaDenied:
            return None
        return hold_id

    async def _spent(self, owner: DelegatedAgent, *, currency: str, model: bool) -> int:
        if self._quota is not None:
            return await self._quota_spent(owner, currency=currency, model=model)
        total = 0
        after = 0
        stream = f"scope:delegated-agents:{owner.user_id}"
        while True:
            page = await self._events.list_stream(stream, after_sequence=after, limit=100)
            if not page:
                return total
            for event in page:
                after = max(after, int(getattr(event, "sequence", 0) or 0))
                total += _charge(event, owner.agent_id, currency=currency, model=model)
            if len(page) < 100:
                return total

    async def _quota_spent(self, owner: DelegatedAgent, *, currency: str, model: bool) -> int:
        budget_id = _quota_budget_id(self, owner, currency=currency, model=model)
        if self._quota is None or not budget_id:
            return 0
        try:
            balance = await self._quota.balance(budget_id)
        except KeyError:
            return 0
        return int(balance.spent) + int(balance.held)


def _quota_budget_id(
    gate: AgentEffectGate, owner: DelegatedAgent, *, currency: str, model: bool
) -> str:
    if model:
        return (
            "" if owner.limits.model_budget_cents is None else gate.model_budget_id(owner.agent_id)
        )
    budget = owner.limits.budget
    if budget is None or budget.currency != currency:
        return ""
    return gate.money_budget_id(owner.agent_id, currency)


def _records_spend(decision: AgentEffectDecision) -> bool:
    if decision.outcome == "refuse":
        return False
    return decision.amount_minor > 0 or decision.model_cost_cents > 0


def _approval_ask(
    decision: AgentEffectDecision, action: str, facts: Mapping[str, Any]
) -> AgentEffectDecision:
    return AgentEffectDecision(
        "ask",
        f"{action} requires the user's approval",
        action,
        budget_owner=decision.budget_owner,
        amount_minor=decision.amount_minor or int(facts["amount_minor"]),
        currency=decision.currency or str(facts["currency"]),
        model_cost_cents=decision.model_cost_cents or int(facts["model_cost_cents"]),
        reservation_id=decision.reservation_id,
    )


def _needs_approval(
    agent: DelegatedAgent, parent: DelegatedAgent | bool | None, action: str
) -> bool:
    if action in ALWAYS_ASK or action in agent.limits.approvals:
        return True
    return isinstance(parent, DelegatedAgent) and action in parent.limits.approvals


def _charge(event: Any, owner_id: str, *, currency: str, model: bool) -> int:
    if event.type != SPEND_EVENT:
        return 0
    payload = event.payload
    if payload.get("budget_owner") != owner_id:
        return 0
    if model:
        return int(payload.get("model_cost_cents") or 0)
    if payload.get("currency") != currency:
        return 0
    return int(payload.get("amount_minor") or 0)


def _outside_limits(agent: DelegatedAgent, facts: Mapping[str, Any]) -> str:
    action = str(facts["action"])
    checks = (
        (
            action != "answer" and action not in agent.limits.permissions,
            f"{action} is outside the agent's permissions",
        ),
        (
            action == "tool.invoke" and not str(facts["tool"]),
            "tool is outside the agent's tools",
        ),
        (_named_outside(facts, "tool", agent.limits.tools), "tool is outside the agent's tools"),
        (
            _named_outside(facts, "resource", agent.limits.resources),
            "resource is outside the agent's resources",
        ),
        (
            _memory_outside(agent, facts, "memory.read", agent.limits.memory_read),
            "memory is outside the agent's read access",
        ),
        (
            _memory_outside(agent, facts, "memory.write", agent.limits.memory_write),
            "memory is outside the agent's write access",
        ),
    )
    for failed, reason in checks:
        if failed:
            return reason
    return ""


def _named_outside(facts: Mapping[str, Any], key: str, allowed: tuple[str, ...]) -> bool:
    value = str(facts[key])
    return bool(value) and value not in allowed


def _memory_outside(
    agent: DelegatedAgent, facts: Mapping[str, Any], action: str, allowed: tuple[str, ...]
) -> bool:
    del agent
    return str(facts["action"]) == action and _named_outside(
        {"tool": facts["memory"]}, "tool", allowed
    )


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
