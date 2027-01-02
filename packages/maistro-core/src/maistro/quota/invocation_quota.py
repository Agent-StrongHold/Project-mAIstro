"""Invocation-scoped quota contracts, not another provider execution authority.

The trusted composition root resolves the principal from the canonical Run and
bounds from an adapter that enforces those bounds on its physical request. Never
resolve identity, limits, or exemption from untrusted request fields. An estimate
is not an enforceable provider maximum by itself; overages remain real spend.

SQLite implementation: :mod:`maistro.quota.sqlite_invocation_quota`. This slice
is opt-in pending canonical backend composition, PostgreSQL parity, and audited
opening balances. The legacy tracker is not an input to enforcement.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, fields
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from maistro.capabilities.binding import Binding
    from maistro.capabilities.invocation import Invocation

QuotaUnit = Literal["tokens", "micro_usd", "requests"]
Outcome = Literal["completed", "not_applied", "unknown"]
SQLITE_MAX_INTEGER = (1 << 63) - 1


def require_identifier(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty")


def require_amount(value: int, name: str) -> None:
    if type(value) is not int or not 0 <= value <= SQLITE_MAX_INTEGER:
        raise ValueError(f"{name} must be a nonnegative signed-64-bit integer")


@dataclass(frozen=True)
class QuotaBudget:
    """Immutable, explicitly initialized budget for the half-open [start, end) period.

    None on a scope selector means all values. All matching budgets apply, not
    just the most specific one. ``reserve`` is protected headroom, so the usable
    ceiling is ``limit - reserve``. A new policy version needs a new budget_id.
    ``opening_spend`` must include verified prior/ambient spend; coverage_ref is
    an operator's evidence reference, not a claim that this class verified it.
    """

    budget_id: str
    unit: QuotaUnit
    limit: int
    period_start: int
    period_end: int
    coverage_ref: str
    opening_spend: int
    reserve: int = 0
    provider_name: str | None = None
    workspace_id: str | None = None
    principal_id: str | None = None
    capability: str | None = None
    run_id: str | None = None
    node_run_id: str | None = None
    graph_id: str | None = None
    goal_id: str | None = None
    user_managed: bool = False
    parent_budget_id: str | None = None
    active: bool = True

    def __post_init__(self) -> None:
        require_identifier(self.budget_id, "budget_id")
        require_identifier(self.coverage_ref, "coverage_ref")
        if self.unit not in {"tokens", "micro_usd", "requests"}:
            raise ValueError("unknown quota unit")
        for name in ("limit", "reserve", "opening_spend", "period_start", "period_end"):
            require_amount(getattr(self, name), name)
        if self.reserve > self.limit or self.period_start >= self.period_end:
            raise ValueError("invalid reserve or billing period")
        for name in (
            "provider_name",
            "workspace_id",
            "principal_id",
            "capability",
            "run_id",
            "node_run_id",
            "graph_id",
            "goal_id",
            "parent_budget_id",
        ):
            value = getattr(self, name)
            if value is not None:
                require_identifier(value, name)
        if type(self.user_managed) is not bool or type(self.active) is not bool:
            raise ValueError("user_managed and active must be booleans")


@dataclass(frozen=True)
class QuotaEstimate:
    """Host-resolved identity and upper bounds for this single physical Invocation."""

    principal_id: str
    tokens: int | None = None
    micro_usd: int | None = None
    run_id: str | None = None
    node_run_id: str | None = None
    graph_id: str | None = None
    goal_id: str | None = None
    run_lineage: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        require_identifier(self.principal_id, "principal_id")
        for name in ("tokens", "micro_usd"):
            value = getattr(self, name)
            if value is not None:
                require_amount(value, name)
        for name in ("run_id", "node_run_id", "graph_id", "goal_id"):
            value = getattr(self, name)
            if value is not None:
                require_identifier(value, name)
        for ancestor in self.run_lineage:
            require_identifier(ancestor, "run_lineage")

    def maximum(self, unit: str) -> int | None:
        if unit == "requests":
            return 1
        if unit == "tokens":
            return self.tokens
        if unit == "micro_usd":
            return self.micro_usd
        raise ValueError("unknown quota unit")


EstimateResolver = Callable[["Invocation", "Binding"], Awaitable[QuotaEstimate]]


@dataclass(frozen=True)
class QuotaObservation:
    """An absolute, versioned observation, never an additive usage delta.

    Revision zero belongs to the canonical Invocation terminal record. Positive
    revisions are for a trusted provider/administrative reconciliation adapter.
    Missing dimensions remain held; later revisions cannot erase a measurement
    by substituting None. Corrections may reduce spend only with a newer revision.
    """

    invocation_id: str
    provider_name: str
    evidence_id: str
    revision: int
    outcome: Outcome
    tokens: int | None = None
    micro_usd: int | None = None

    def __post_init__(self) -> None:
        for name in ("invocation_id", "provider_name", "evidence_id"):
            require_identifier(getattr(self, name), name)
        require_amount(self.revision, "revision")
        if self.outcome not in {"completed", "not_applied", "unknown"}:
            raise ValueError("invalid provider outcome")
        for name in ("tokens", "micro_usd"):
            value = getattr(self, name)
            if value is not None:
                require_amount(value, name)
        if self.outcome != "completed" and (self.tokens is not None or self.micro_usd is not None):
            raise ValueError("usage needs a confirmed completed outcome")

    def actual(self, unit: str) -> int | None:
        if self.outcome == "not_applied":
            return 0
        if self.outcome == "unknown":
            return None
        if unit == "requests":
            return 1
        if unit == "tokens":
            return self.tokens
        if unit == "micro_usd":
            return self.micro_usd
        raise ValueError("unknown quota unit")

    def payload(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class QuotaBalance:
    budget_id: str
    ceiling: int
    spent: int
    held: int

    @property
    def available(self) -> int:
        # Negative availability is truthful provider overage, not clamped away.
        return self.ceiling - self.spent - self.held


def budget_from_mapping(data: Mapping[str, Any]) -> QuotaBudget:
    """Load a budget, ignoring unknown keys and filling fields older rows omit."""

    known = {item.name for item in fields(QuotaBudget)}
    return QuotaBudget(**{key: value for key, value in data.items() if key in known})


def budget_governs(
    budget: QuotaBudget,
    *,
    now: float,
    provider_name: str,
    workspace_id: str | None,
    principal_id: str | None,
    capability: str,
    run_id: str | None,
    node_run_id: str | None,
    graph_id: str | None,
    goal_id: str | None,
    run_lineage: tuple[str, ...] = (),
) -> bool:
    """Whether one budget covers this Invocation. ``None`` on a selector means any."""

    if not budget.active or not budget.period_start <= now < budget.period_end:
        return False
    selectors = (
        (budget.provider_name, provider_name),
        (budget.workspace_id, workspace_id),
        (budget.principal_id, principal_id),
        (budget.capability, capability),
        (budget.node_run_id, node_run_id),
        (budget.graph_id, graph_id),
        (budget.goal_id, goal_id),
    )
    if not all(expected is None or expected == actual for expected, actual in selectors):
        return False
    if budget.run_id is None:
        return True
    return budget.run_id == run_id or budget.run_id in run_lineage


def applicable_budgets(
    budgets: list[QuotaBudget],
    *,
    now: float,
    provider_name: str,
    workspace_id: str | None,
    principal_id: str | None,
    capability: str,
    run_id: str | None,
    node_run_id: str | None,
    graph_id: str | None,
    goal_id: str | None,
    run_lineage: tuple[str, ...] = (),
) -> list[QuotaBudget]:
    """Budgets that cover this call, plus every parent a matching child draws from."""

    matched = [
        budget
        for budget in budgets
        if budget_governs(
            budget,
            now=now,
            provider_name=provider_name,
            workspace_id=workspace_id,
            principal_id=principal_id,
            capability=capability,
            run_id=run_id,
            node_run_id=node_run_id,
            graph_id=graph_id,
            goal_id=goal_id,
            run_lineage=run_lineage,
        )
    ]
    return _with_parent_budgets(budgets, matched, now=now)


def _with_parent_budgets(
    budgets: list[QuotaBudget], matched: list[QuotaBudget], *, now: float
) -> list[QuotaBudget]:
    by_id = {budget.budget_id: budget for budget in budgets}
    seen = {budget.budget_id for budget in matched}
    pending = list(matched)
    while pending:
        parent = _live_parent(by_id, pending.pop().parent_budget_id, seen, now)
        if parent is None:
            continue
        seen.add(parent.budget_id)
        matched.append(parent)
        pending.append(parent)
    return matched


def _live_parent(
    by_id: dict[str, QuotaBudget],
    parent_id: str | None,
    seen: set[str],
    now: float,
) -> QuotaBudget | None:
    if parent_id is None or parent_id in seen:
        return None
    parent = by_id.get(parent_id)
    if parent is None or not parent.active:
        return None
    if not parent.period_start <= now < parent.period_end:
        return None
    return parent


def admission_reason(budgets: list[QuotaBudget], applicable: list[QuotaBudget]) -> str:
    """Why this call is refused before any budget is checked, or ``""``.

    An empty registry admits. A populated operator registry that covers nothing
    applicable is a policy gap. User-managed budgets constrain only what they
    cover, so a call outside every user budget still admits.
    """

    live = [budget for budget in budgets if budget.active]
    if _operator_gap(live, applicable):
        return "missing applicable quota policy"
    if applicable or not live or all(budget.user_managed for budget in live):
        return ""
    return "missing applicable quota policy"


def _operator_gap(live: list[QuotaBudget], applicable: list[QuotaBudget]) -> bool:
    operator_live = any(not budget.user_managed for budget in live)
    operator_applicable = any(not budget.user_managed for budget in applicable)
    return operator_live and not operator_applicable


def missing_bound_reason(budget: QuotaBudget) -> str:
    """Name the missing ceiling. Money without a price is a price gap."""

    if budget.unit == "micro_usd" and budget.user_managed:
        return f"missing price for budget {budget.budget_id}"
    return f"missing upper bound for budget {budget.budget_id}"


class InvocationQuotaDenied(RuntimeError):
    """No quota policy, an unbounded request, or insufficient remaining budget."""


class QuotaEvidenceConflict(RuntimeError):
    """A reservation/evidence identity was reused with different facts."""
