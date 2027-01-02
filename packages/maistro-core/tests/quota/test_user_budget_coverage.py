"""Cover the remaining user-budget admission and store branches (#3339)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import Invocation
from maistro.quota.budgets import (
    BudgetAwareQuota,
    BudgetService,
    BudgetUnit,
    InMemoryBudgetStore,
    UserBudget,
    bind_budget_enforcement,
    wire_budget_store,
)
from maistro.quota.invocation_quota import (
    QuotaBudget,
    QuotaEstimate,
    QuotaEvidenceConflict,
    applicable_budgets,
)
from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota


def _quota_budget(**overrides: Any) -> QuotaBudget:
    values: dict[str, Any] = {
        "budget_id": "child",
        "unit": "requests",
        "limit": 4,
        "period_start": 0,
        "period_end": 100,
        "coverage_ref": "user-budget:child",
        "opening_spend": 0,
        "user_managed": True,
        "parent_budget_id": "parent",
        "run_id": "run-a",
    }
    values.update(overrides)
    return QuotaBudget(**values)


def test_unknown_budget_unit_and_scope_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown budget unit"):
        UserBudget("b", "ws", "coins", 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="unknown budget scope"):
        UserBudget("b", "ws", BudgetUnit.REQUESTS, 1, scope="planet")  # type: ignore[arg-type]


def test_quota_budget_rejects_non_boolean_flags() -> None:
    with pytest.raises(ValueError, match="booleans"):
        _quota_budget(user_managed=1)
    with pytest.raises(ValueError, match="booleans"):
        _quota_budget(active="yes")


def test_child_match_holds_a_live_parent_and_skips_a_dead_one() -> None:
    parent = _quota_budget(budget_id="parent", parent_budget_id=None, run_id=None)
    child = _quota_budget()
    held = applicable_budgets(
        [parent, child],
        now=10,
        provider_name="provider-a",
        workspace_id="ws-a",
        principal_id="user-a",
        capability="model.chat",
        run_id="run-a",
        node_run_id=None,
        graph_id=None,
        goal_id=None,
    )
    assert {budget.budget_id for budget in held} == {"child", "parent"}

    inactive = _quota_budget(budget_id="parent", parent_budget_id=None, run_id=None, active=False)
    expired = _quota_budget(
        budget_id="parent", parent_budget_id=None, run_id=None, period_start=0, period_end=5
    )
    missing_parent = applicable_budgets(
        [child],
        now=10,
        provider_name="provider-a",
        workspace_id="ws-a",
        principal_id="user-a",
        capability="model.chat",
        run_id="run-a",
        node_run_id=None,
        graph_id=None,
        goal_id=None,
    )
    assert [budget.budget_id for budget in missing_parent] == ["child"]
    for parent_row in (inactive, expired):
        held_without = applicable_budgets(
            [parent_row, child],
            now=10,
            provider_name="provider-a",
            workspace_id="ws-a",
            principal_id="user-a",
            capability="model.chat",
            run_id="run-a",
            node_run_id=None,
            graph_id=None,
            goal_id=None,
        )
        assert [budget.budget_id for budget in held_without] == ["child"]

    already = applicable_budgets(
        [parent, child, _quota_budget(budget_id="other", parent_budget_id="parent")],
        now=10,
        provider_name="provider-a",
        workspace_id="ws-a",
        principal_id="user-a",
        capability="model.chat",
        run_id="run-a",
        node_run_id=None,
        graph_id=None,
        goal_id=None,
    )
    assert {budget.budget_id for budget in already} == {"child", "other", "parent"}


@pytest.mark.asyncio
async def test_sqlite_upsert_refuses_operator_budgets(tmp_path: Path) -> None:
    quota = SqliteInvocationQuota(tmp_path / "quota.sqlite", estimate=_estimate)
    await quota.ensure_schema()
    operator = _quota_budget(
        budget_id="operator", user_managed=False, parent_budget_id=None, run_id=None
    )
    with pytest.raises(ValueError, match="user-managed"):
        await quota.upsert_budget(operator)
    await quota.register_budget(operator)
    managed = _quota_budget(
        budget_id="operator", user_managed=True, parent_budget_id=None, run_id=None
    )
    with pytest.raises(QuotaEvidenceConflict, match="immutable"):
        await quota.upsert_budget(managed)
    fresh = _quota_budget(budget_id="fresh", parent_budget_id=None, run_id=None)
    await quota.upsert_budget(fresh)
    assert (await quota.balance("fresh")).ceiling == 4


async def _estimate(invocation: Invocation, _binding: Binding) -> QuotaEstimate:
    return QuotaEstimate(principal_id="user-a", tokens=10, run_id=invocation.run_id)


@pytest.mark.asyncio
async def test_usage_republishes_a_missing_quota_row(tmp_path: Path) -> None:
    quota = SqliteInvocationQuota(tmp_path / "quota.sqlite", estimate=_estimate)
    await quota.ensure_schema()
    store = InMemoryBudgetStore()
    service = BudgetService(store, quota, clock=lambda: datetime(2024, 1, 1, tzinfo=UTC))
    created = await service.create(
        workspace_id="ws-a", actor_id="user-a", unit=BudgetUnit.REQUESTS, limit=3
    )
    quota_id = created.budget_id
    # Drop the published row so usage has to publish it again.
    import sqlite3

    conn = sqlite3.connect(tmp_path / "quota.sqlite")
    conn.execute("DELETE FROM invocation_quota_budgets WHERE budget_id = ?", (quota_id,))
    conn.commit()
    conn.close()
    usage = await service.usage(created.budget_id)
    assert usage.limit == 3
    assert usage.spent == 0


@pytest.mark.asyncio
async def test_enrichment_leaves_money_unbound_without_a_model_or_run(tmp_path: Path) -> None:
    store = InMemoryBudgetStore()
    service = BudgetService(store, None, clock=lambda: datetime(2024, 1, 1, tzinfo=UTC))

    class Runs:
        async def get_run(self, run_id: str) -> None:
            return None

    service._runs = Runs()
    binding = Binding(
        binding_id="binding-a",
        workspace_id="ws-a",
        project_id="project-a",
        capability="model.chat",
    )
    invocation = Invocation(
        invocation_id="inv-gap",
        run_id="missing-run",
        node_run_id="node-a",
        attempt_id="attempt-a",
        effect_key="call",
        binding=ResolvedBinding.from_provider(
            binding,
            type("P", (), {"name": "provider-a", "slot": "model.chat", "trust_tier": "trusted"})(),
        ),
        request={"max_tokens": 0},
    )
    enriched = await service.enrich_estimate(
        invocation, binding, QuotaEstimate(principal_id="user-a")
    )
    assert enriched.micro_usd is None
    assert enriched.tokens is None
    assert enriched.graph_id is None


@pytest.mark.asyncio
async def test_deleted_parent_keeps_the_stored_parent_id() -> None:
    store = InMemoryBudgetStore()
    service = BudgetService(store, None)
    parent = await service.create(
        workspace_id="ws-a", actor_id="user-a", unit=BudgetUnit.REQUESTS, limit=5
    )
    child = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=2,
        parent_budget_id=parent.budget_id,
    )
    await service.delete(parent.budget_id, actor_id="user-a")
    compiled = await service._compile(child)
    assert compiled.parent_budget_id == parent.budget_id


def test_budget_aware_quota_forwards_unknown_attributes() -> None:
    class Inner:
        marker = "quota"

    wrapped = BudgetAwareQuota(Inner(), BudgetService(InMemoryBudgetStore(), None))
    assert wrapped.marker == "quota"


@pytest.mark.asyncio
async def test_wire_budget_store_uses_postgres_when_a_pool_is_present() -> None:
    class Pool:
        def acquire(self) -> Any:
            raise AssertionError("schema setup should be the only call")

    class Store:
        def __init__(self, pool: Any) -> None:
            self.pool = pool
            self.ready = False

        async def ensure_schema(self) -> None:
            self.ready = True

    import maistro.quota.budgets as budgets

    original = budgets.PgBudgetStore
    budgets.PgBudgetStore = Store  # type: ignore[misc, assignment]
    try:
        store = await wire_budget_store(pg_pool=Pool(), db_pool=None, database_url="postgresql://x")
    finally:
        budgets.PgBudgetStore = original
    assert isinstance(store, Store)
    assert store.ready is True


def test_a_user_budget_does_not_cover_an_operator_policy_gap() -> None:
    from maistro.quota.invocation_quota import admission_reason

    operator = _quota_budget(
        budget_id="operator",
        parent_budget_id=None,
        run_id=None,
        user_managed=False,
        workspace_id="ws-other",
    )
    user = _quota_budget(budget_id="user", parent_budget_id=None, run_id=None)
    assert admission_reason([operator, user], [user]) == "missing applicable quota policy"
    assert admission_reason([user], [user]) == ""


def test_binding_without_invocations_keeps_the_context() -> None:
    class Context:
        quota = None
        invocations = None

    service = BudgetService(InMemoryBudgetStore(), None)
    context = Context()
    assert bind_budget_enforcement(context, service) is context
