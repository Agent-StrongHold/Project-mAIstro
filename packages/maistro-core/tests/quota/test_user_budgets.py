"""User-managed budgets persist, reserve atomically, and refuse before spend (#3339)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from maistro.capabilities.binding import Binding, ResolvedBinding, ResolvedCapabilityProvider
from maistro.capabilities.invocation import (
    InMemoryInvocationStore,
    Invocation,
    InvocationExecutionService,
)
from maistro.quota.budgets import (
    BudgetLimitRaiseDenied,
    BudgetScope,
    BudgetService,
    BudgetUnit,
    InMemoryBudgetStore,
    SqliteBudgetStore,
)
from maistro.quota.invocation_quota import (
    InvocationQuotaDenied,
    QuotaEstimate,
    applicable_budgets,
)
from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota
from maistro.security.sentinel.audit import InMemoryAuditLog
from maistro.workspaces.agent_delegation.enforcement import AgentEffectGate
from maistro.workspaces.agent_delegation.identity import DelegationLimits


class Provider:
    name = "provider-a"
    slot = "model.chat"
    trust_tier = "trusted"


def _binding() -> Binding:
    return Binding(
        binding_id="binding-a",
        workspace_id="ws-a",
        project_id="project-a",
        capability="model.chat",
    )


def _invocation(number: str, *, run_id: str = "run-a", node_run_id: str = "node-a") -> Invocation:
    return Invocation(
        invocation_id=f"inv-{number}",
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id="attempt-a",
        effect_key="call",
        binding=ResolvedBinding.from_provider(_binding(), Provider()),
        request={
            "model": "frontier",
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )


async def _estimate(invocation: Invocation, _binding: Binding) -> QuotaEstimate:
    return QuotaEstimate(
        principal_id="user-a",
        tokens=10,
        micro_usd=100,
        run_id=invocation.run_id,
        node_run_id=invocation.node_run_id,
        graph_id="graph-a",
        goal_id="goal-a",
    )


async def _service(tmp_path: Path) -> tuple[BudgetService, SqliteInvocationQuota, InMemoryAuditLog]:
    quota = SqliteInvocationQuota(
        tmp_path / "quota.sqlite", estimate=_estimate, clock=lambda: 1_704_067_200
    )
    await quota.ensure_schema()
    audit = InMemoryAuditLog()
    service = BudgetService(
        InMemoryBudgetStore(),
        quota,
        audit_log=audit,
        clock=lambda: datetime(2024, 1, 1, tzinfo=UTC),
    )
    return service, quota, audit


@pytest.mark.asyncio
async def test_user_can_create_read_change_and_remove_a_budget(tmp_path: Path) -> None:
    service, _quota, audit = await _service(tmp_path)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=5,
        scope=BudgetScope.RUN,
        scope_id="run-a",
    )
    listed = await service.list_workspace("ws-a")
    assert [row.budget_id for row in listed] == [created.budget_id]
    assert (await service.get(created.budget_id)).limit == 5
    assert (await service.usage(created.budget_id)).spent == 0

    updated = await service.update(created.budget_id, actor_id="user-a", limit=8)
    assert updated.limit == 8
    await service.delete(created.budget_id, actor_id="user-a")
    assert await service.list_workspace("ws-a") == []
    assert any(entry.action == "budget.create" for entry in audit._entries)
    assert any(entry.action == "budget.update" for entry in audit._entries)
    assert any(entry.action == "budget.delete" for entry in audit._entries)


@pytest.mark.asyncio
async def test_changing_a_limit_keeps_recorded_spend(tmp_path: Path) -> None:
    service, quota, _audit = await _service(tmp_path)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=5,
        scope=BudgetScope.RUN,
        scope_id="run-a",
    )
    await quota.reserve(_invocation("one"), _binding())
    await service.update(created.budget_id, actor_id="user-a", limit=9)
    usage = await service.usage(created.budget_id)
    assert usage.held == 1
    assert (await service.get(created.budget_id)).limit == 9


@pytest.mark.asyncio
async def test_applicable_budgets_reserve_atomically_and_name_the_exhausted_budget(
    tmp_path: Path,
) -> None:
    service, quota, _audit = await _service(tmp_path)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=1,
        scope=BudgetScope.RUN,
        scope_id="run-a",
    )
    calls = 0

    async def provider(*_args: Any) -> dict[str, str]:
        nonlocal calls
        calls += 1
        return {"ok": "yes"}

    execution = InvocationExecutionService(store=InMemoryInvocationStore(), quota=quota)

    async def resolve(_: Binding) -> ResolvedCapabilityProvider:
        return Provider()

    await execution.invoke(
        binding=_binding(),
        run_id="run-a",
        node_run_id="node-a",
        attempt_id="attempt-a",
        effect_key="first",
        request={"max_tokens": 10},
        resolver=resolve,
        executor=provider,
    )
    with pytest.raises(InvocationQuotaDenied, match=created.budget_id):
        await execution.invoke(
            binding=_binding(),
            run_id="run-a",
            node_run_id="node-a",
            attempt_id="attempt-b",
            effect_key="second",
            request={"max_tokens": 10},
            resolver=resolve,
            executor=provider,
        )
    assert calls == 1


@pytest.mark.asyncio
async def test_a_budget_constrains_only_what_it_covers(tmp_path: Path) -> None:
    service, quota, _audit = await _service(tmp_path)
    await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=1,
        scope=BudgetScope.NODE,
        scope_id="node-a",
    )
    await quota.reserve(_invocation("covered", node_run_id="node-a"), _binding())
    await quota.reserve(_invocation("other", node_run_id="node-b"), _binding())


@pytest.mark.asyncio
async def test_a_child_budget_draws_from_its_parent(tmp_path: Path) -> None:
    service, quota, _audit = await _service(tmp_path)
    parent = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=1,
        scope=BudgetScope.GRAPH,
        scope_id="graph-a",
    )
    await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=5,
        scope=BudgetScope.RUN,
        scope_id="run-a",
        parent_budget_id=parent.budget_id,
    )
    await quota.reserve(_invocation("one"), _binding())
    with pytest.raises(InvocationQuotaDenied, match=parent.budget_id):
        await quota.reserve(_invocation("two"), _binding())


@pytest.mark.asyncio
async def test_the_agent_cannot_raise_its_own_limit(tmp_path: Path) -> None:
    service, _quota, _audit = await _service(tmp_path)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=3,
    )
    with pytest.raises(BudgetLimitRaiseDenied):
        await service.update(
            created.budget_id,
            actor_id="maistro-agent:user-a:ws-a:persistent:abc",
            limit=30,
        )
    assert (await service.get(created.budget_id)).limit == 3


@pytest.mark.asyncio
async def test_an_unpriced_model_needs_a_price_or_a_token_or_request_limit(
    tmp_path: Path,
) -> None:
    service, quota, _audit = await _service(tmp_path)
    await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.MONEY,
        limit=1_000,
        scope=BudgetScope.RUN,
        scope_id="run-a",
    )

    async def unpriced(invocation: Invocation, _binding: Binding) -> QuotaEstimate:
        return QuotaEstimate(
            principal_id="user-a",
            tokens=10,
            micro_usd=None,
            run_id=invocation.run_id,
            node_run_id=invocation.node_run_id,
            graph_id="graph-a",
            goal_id="goal-a",
        )

    quota._estimate = unpriced
    with pytest.raises(InvocationQuotaDenied, match="price"):
        await quota.reserve(_invocation("unpriced"), _binding())

    await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=2,
        scope=BudgetScope.RUN,
        scope_id="run-b",
    )
    await quota.reserve(_invocation("priced-by-requests", run_id="run-b"), _binding())


@pytest.mark.asyncio
async def test_skipping_the_setup_limit_leaves_model_spend_unlimited(tmp_path: Path) -> None:
    quota = SqliteInvocationQuota(tmp_path / "quota.sqlite", estimate=_estimate, clock=lambda: 100)
    await quota.ensure_schema()
    await quota.reserve(_invocation("free"), _binding())


@pytest.mark.asyncio
async def test_real_money_spend_with_no_budget_asks() -> None:
    gate = AgentEffectGate.__new__(AgentEffectGate)

    async def _spent(*_args: object, **_kwargs: object) -> int:
        return 0

    gate._spent = _spent  # type: ignore[method-assign]
    decision = await AgentEffectGate._money(
        gate,
        agent=type("A", (), {"limits": DelegationLimits(), "agent_id": "agent"})(),
        owner=type("O", (), {"limits": DelegationLimits(), "agent_id": "owner"})(),
        facts={"amount_minor": 100, "currency": "USD"},
    )
    assert decision.outcome == "ask"


@pytest.mark.asyncio
async def test_budget_settings_survive_sqlite_restart(tmp_path: Path) -> None:
    path = tmp_path / "budgets.sqlite"
    store = SqliteBudgetStore(path)
    await store.ensure_schema()
    quota = SqliteInvocationQuota(tmp_path / "quota.sqlite", estimate=_estimate)
    await quota.ensure_schema()
    service = BudgetService(store, quota, clock=lambda: datetime(2024, 1, 1, tzinfo=UTC))
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.TOKENS,
        limit=50,
        period="day",
        timezone="America/Denver",
    )
    restarted = BudgetService(
        SqliteBudgetStore(path),
        quota,
        clock=lambda: datetime(2024, 1, 1, tzinfo=UTC),
    )
    loaded = await restarted.get(created.budget_id)
    assert loaded.limit == 50
    assert loaded.period == "day"
    assert loaded.timezone == "America/Denver"


@pytest.mark.asyncio
async def test_combined_scope_and_period_stop_at_the_first_exhausted_budget(
    tmp_path: Path,
) -> None:
    service, quota, _audit = await _service(tmp_path)
    day = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=1,
        period="day",
        timezone="UTC",
    )
    await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.TOKENS,
        limit=100,
        scope=BudgetScope.GOAL,
        scope_id="goal-a",
    )
    await quota.reserve(_invocation("one"), _binding())
    with pytest.raises(InvocationQuotaDenied, match=day.budget_id):
        await quota.reserve(_invocation("two"), _binding())


@pytest.mark.asyncio
async def test_a_deleted_budget_stops_constraining_spend(tmp_path: Path) -> None:
    service, quota, _audit = await _service(tmp_path)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=1,
    )
    await quota.reserve(_invocation("one"), _binding())
    await service.delete(created.budget_id, actor_id="user-a")
    await quota.reserve(_invocation("two"), _binding())


@pytest.mark.asyncio
async def test_the_agent_may_lower_a_limit(tmp_path: Path) -> None:
    service, _quota, _audit = await _service(tmp_path)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=4,
    )
    lowered = await service.update(
        created.budget_id,
        actor_id="maistro-agent:user-a:ws-a:persistent:abc",
        limit=2,
    )
    assert lowered.limit == 2


@pytest.mark.asyncio
async def test_a_user_price_bounds_money_spend(tmp_path: Path) -> None:
    service, quota, _audit = await _service(tmp_path)
    await service.set_price("ws-a", "frontier", 7, actor_id="user-a")
    invocation = _invocation("priced")

    async def bare(inv: Invocation, bound: Binding) -> QuotaEstimate:
        return QuotaEstimate(principal_id="user-a")

    enriched = await service.enrich_estimate(
        invocation, _binding(), await bare(invocation, _binding())
    )
    assert enriched.tokens is None
    assert enriched.micro_usd is None
    bounded = await service.enrich_estimate(
        invocation,
        _binding(),
        QuotaEstimate(principal_id="user-a", tokens=10),
    )
    assert bounded.tokens == 10
    assert bounded.micro_usd == 70
    await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.MONEY,
        limit=100,
    )
    quota._estimate = lambda inv, bound: service.enrich_estimate(
        inv, bound, QuotaEstimate(principal_id="user-a", tokens=10)
    )
    await quota.reserve(invocation, _binding())


@pytest.mark.asyncio
async def test_period_windows_follow_the_users_timezone() -> None:
    from datetime import datetime

    from maistro.quota.budgets import period_window

    start, end = period_window("day", "America/Denver", datetime(2024, 1, 1, 8, tzinfo=UTC))
    assert end - start == 86400
    week_start, week_end = period_window("week", "UTC", datetime(2024, 1, 3, tzinfo=UTC))
    assert week_end - week_start == 7 * 86400
    month_start, month_end = period_window("month", "UTC", datetime(2024, 1, 15, tzinfo=UTC))
    assert month_start < month_end
    with pytest.raises(ValueError, match="timezone"):
        period_window("day", "Not/AZone", datetime(2024, 1, 1, tzinfo=UTC))


@pytest.mark.asyncio
async def test_budget_enforcement_binds_to_the_quota_door(tmp_path: Path) -> None:
    from maistro.capabilities.effect_context import new_effect_context
    from maistro.quota.budgets import BudgetAwareQuota, bind_budget_enforcement

    service, quota, _audit = await _service(tmp_path)
    context = new_effect_context(quota=quota)
    bound = bind_budget_enforcement(context, service)
    wrapped = bound.invocations._invocations._quota
    assert isinstance(wrapped, BudgetAwareQuota)
    await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=1,
        scope=BudgetScope.RUN,
        scope_id="run-a",
    )
    await wrapped.reserve(_invocation("bound"), _binding())
    with pytest.raises(InvocationQuotaDenied):
        await wrapped.reserve(_invocation("bound-2"), _binding())
    from maistro.capabilities.invocation import InvocationStatus

    await wrapped.observe(
        _invocation("bound").model_copy(update={"status": InvocationStatus.FAILED})
    )


@pytest.mark.asyncio
async def test_memory_budget_store_lists_only_live_rows() -> None:
    store = InMemoryBudgetStore()
    service = BudgetService(store, None)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=3,
    )
    assert (await service.usage(created.budget_id)).available == 3
    await service.delete(created.budget_id, actor_id="user-a")
    assert await store.list_all() == []
    with pytest.raises(ValueError, match="SQLite file"):
        SqliteBudgetStore(":memory:")


@pytest.mark.asyncio
async def test_create_container_wires_the_budget_service(tmp_path: Path) -> None:
    from maistro.container import create_container
    from maistro.quota.budgets import BudgetAwareQuota
    from maistro.types.config import AgentConfig

    container = await create_container(
        AgentConfig(
            router_api_key="test-key",
            database_url=f"sqlite:///{tmp_path / 'budgets.db'}",
        )
    )
    try:
        assert container.budget_service is not None
        created = await container.budget_service.create(
            workspace_id="default",
            actor_id="dev",
            unit=BudgetUnit.REQUESTS,
            limit=2,
        )
        assert created.limit == 2
        assert isinstance(
            container.capability_effects.invocations._invocations._quota, BudgetAwareQuota
        )
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_budget_validation_and_missing_rows(tmp_path: Path) -> None:
    from maistro.quota.budgets import BudgetNotFound, UserBudget, wire_budget_store

    with pytest.raises(ValueError, match="workspace budget"):
        UserBudget("b", "ws", BudgetUnit.REQUESTS, 1, scope_id="nope")
    with pytest.raises(ValueError, match="scope_id"):
        UserBudget("b", "ws", BudgetUnit.REQUESTS, 1, scope=BudgetScope.RUN)
    with pytest.raises(ValueError, match="period"):
        UserBudget("b", "ws", BudgetUnit.REQUESTS, 1, period="year")
    service, _quota, _audit = await _service(tmp_path)
    with pytest.raises(BudgetNotFound):
        await service.get("missing")
    parent = await service.create(
        workspace_id="ws-a", actor_id="user-a", unit=BudgetUnit.REQUESTS, limit=2
    )
    with pytest.raises(ValueError, match="another Workspace"):
        await service.create(
            workspace_id="ws-b",
            actor_id="user-a",
            unit=BudgetUnit.REQUESTS,
            limit=1,
            parent_budget_id=parent.budget_id,
        )
    memory = await wire_budget_store(pg_pool=None, db_pool=None, database_url="memory://")
    assert await memory.list_workspace("ws-a") == []
    sqlite = await wire_budget_store(
        pg_pool=None, db_pool=object(), database_url=f"sqlite:///{tmp_path / 'wired.sqlite'}"
    )
    await sqlite.put(parent)
    assert (await sqlite.get(parent.budget_id)) is not None
    assert [row.budget_id for row in await sqlite.list_workspace("ws-a")] == [parent.budget_id]
    assert await sqlite.get("missing") is None
    await sqlite.set_price("ws-a", "frontier", 4)
    assert await sqlite.get_price("ws-a", "frontier") == 4
    assert await sqlite.get_price("ws-a", "other") is None


@pytest.mark.asyncio
async def test_enrichment_reads_graph_and_goal_from_the_run(tmp_path: Path) -> None:
    service, _quota, _audit = await _service(tmp_path)

    class Run:
        def __init__(self) -> None:
            self.run_id = "run-a"
            self.parent_run_id = None
            self.graph = type("G", (), {"graph_id": "graph-z"})()
            self.provenance = {"goal_id": "goal-z", "goal_revision": "1"}

    class Runs:
        async def get_run(self, run_id: str) -> Run:
            return Run()

    service._runs = Runs()
    invocation = _invocation("enrich")
    bare = await service.enrich_estimate(
        invocation, _binding(), QuotaEstimate(principal_id="user-a")
    )
    assert bare.graph_id == "graph-z"
    assert bare.goal_id == "goal-z"
    assert bare.tokens is None


@pytest.mark.asyncio
async def test_quota_without_upsert_still_registers(tmp_path: Path) -> None:
    quota = SqliteInvocationQuota(tmp_path / "quota.sqlite", estimate=_estimate)
    await quota.ensure_schema()

    class RegisterOnly:
        def __init__(self, inner: SqliteInvocationQuota) -> None:
            self._inner = inner

        async def register_budget(self, budget: object) -> None:
            await self._inner.register_budget(budget)  # type: ignore[arg-type]

        async def balance(self, budget_id: str) -> object:
            return await self._inner.balance(budget_id)

    service = BudgetService(InMemoryBudgetStore(), RegisterOnly(quota))
    created = await service.create(
        workspace_id="ws-a", actor_id="user-a", unit=BudgetUnit.REQUESTS, limit=2
    )
    assert (await service.usage(created.budget_id)).limit == 2


@pytest.mark.asyncio
async def test_december_month_window_and_invalid_period() -> None:
    from maistro.quota.budgets import period_window

    start, end = period_window("month", "UTC", datetime(2024, 12, 15, tzinfo=UTC))
    assert end > start
    with pytest.raises(ValueError, match="period"):
        period_window("year", "UTC", datetime(2024, 1, 1, tzinfo=UTC))


@pytest.mark.asyncio
async def test_binding_without_quota_is_a_noop() -> None:
    from maistro.capabilities.effect_context import new_effect_context
    from maistro.quota.budgets import bind_budget_enforcement

    context = new_effect_context()
    service = BudgetService(InMemoryBudgetStore(), None)
    assert bind_budget_enforcement(context, service) is context


@pytest.mark.asyncio
async def test_changing_the_period_retires_the_previous_quota_row(tmp_path: Path) -> None:
    service, _quota, _audit = await _service(tmp_path)
    service._clock = lambda: datetime(2024, 1, 2, tzinfo=UTC)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=2,
        period="day",
    )
    previous = service._quota_id(created)
    updated = await service.update(created.budget_id, actor_id="user-a", period="month")
    assert service._quota_id(updated) != previous
    import json
    import sqlite3

    conn = sqlite3.connect(tmp_path / "quota.sqlite")
    retired = json.loads(
        conn.execute(
            "SELECT definition FROM invocation_quota_budgets WHERE budget_id = ?",
            (previous,),
        ).fetchone()[0]
    )
    live = json.loads(
        conn.execute(
            "SELECT definition FROM invocation_quota_budgets WHERE budget_id = ?",
            (service._quota_id(updated),),
        ).fetchone()[0]
    )
    conn.close()
    assert retired["active"] is False
    assert live["active"] is True


@pytest.mark.asyncio
async def test_a_typed_model_request_uses_the_user_price(tmp_path: Path) -> None:
    from pydantic import BaseModel

    class ModelChatRequest(BaseModel):
        model: str
        max_tokens: int

    service, _quota, _audit = await _service(tmp_path)
    await service.set_price("ws-a", "frontier", 7, actor_id="user-a")
    invocation = _invocation("typed")
    invocation = invocation.model_copy(
        update={"request": ModelChatRequest(model="frontier", max_tokens=10)}
    )
    enriched = await service.enrich_estimate(
        invocation,
        _binding(),
        QuotaEstimate(principal_id="user-a", tokens=10),
    )
    assert enriched.micro_usd == 70


@pytest.mark.asyncio
async def test_a_child_run_draws_from_the_parent_run_budget(tmp_path: Path) -> None:
    service, _quota, _audit = await _service(tmp_path)
    created = await service.create(
        workspace_id="ws-a",
        actor_id="user-a",
        unit=BudgetUnit.REQUESTS,
        limit=1,
        scope="run",
        scope_id="run-parent",
    )

    class Child:
        run_id = "run-child"
        parent_run_id = "run-parent"
        goal_id = None
        graph = type("G", (), {"graph_id": "graph-child"})()
        provenance: dict[str, str] = {}  # noqa: RUF012

    class Parent:
        run_id = "run-parent"
        parent_run_id = None
        goal_id = "goal-bound"
        graph = type("G", (), {"graph_id": "graph-parent"})()
        provenance: dict[str, str] = {}  # noqa: RUF012

    class Runs:
        async def get_run(self, run_id: str) -> Child | Parent | None:
            if run_id == "run-child":
                return Child()
            if run_id == "run-parent":
                return Parent()
            return None

    service._runs = Runs()
    invocation = _invocation("child-spend").model_copy(update={"run_id": "run-child"})
    enriched = await service.enrich_estimate(
        invocation, _binding(), QuotaEstimate(principal_id="user-a")
    )
    assert enriched.run_lineage == ("run-parent",)
    assert enriched.goal_id is None
    import json
    import sqlite3

    conn = sqlite3.connect(tmp_path / "quota.sqlite")
    definition = json.loads(
        conn.execute(
            "SELECT definition FROM invocation_quota_budgets WHERE budget_id = ?",
            (service._quota_id(created),),
        ).fetchone()[0]
    )
    conn.close()
    from maistro.quota.invocation_quota import budget_from_mapping

    held = applicable_budgets(
        [budget_from_mapping(definition)],
        now=datetime.now(UTC).timestamp(),
        provider_name="provider-a",
        workspace_id="ws-a",
        principal_id="user-a",
        capability="model.chat",
        run_id="run-child",
        node_run_id=None,
        graph_id=None,
        goal_id=None,
        run_lineage=enriched.run_lineage,
    )
    assert [budget.budget_id for budget in held] == [service._quota_id(created)]


@pytest.mark.asyncio
async def test_goal_scope_prefers_the_run_goal_id(tmp_path: Path) -> None:
    service, _quota, _audit = await _service(tmp_path)

    class Run:
        run_id = "run-goal"
        parent_run_id = None
        goal_id = "goal-bound"
        graph = type("G", (), {"graph_id": "graph-goal"})()
        provenance = {"goal_id": "goal-stale", "goal_revision": "1"}  # noqa: RUF012

    class Runs:
        async def get_run(self, run_id: str) -> Run:
            return Run()

    service._runs = Runs()
    enriched = await service.enrich_estimate(
        _invocation("goal"), _binding(), QuotaEstimate(principal_id="user-a")
    )
    assert enriched.goal_id == "goal-bound"
