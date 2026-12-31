"""PostgreSQL parity for user-managed budgets (#3339)."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import Invocation
from maistro.quota.budgets import BudgetScope, BudgetService, BudgetUnit, PgBudgetStore
from maistro.quota.invocation_quota import InvocationQuotaDenied, QuotaEstimate
from maistro.quota.pg_invocation_quota import PgInvocationQuota


def _dsn() -> str:
    return os.getenv("MAISTRO_TEST_PG_DSN", "").strip()


pytestmark = pytest.mark.skipif(not _dsn(), reason="set MAISTRO_TEST_PG_DSN to a PostgreSQL DSN")


class Provider:
    name = "provider-a"
    slot = "model.chat"
    trust_tier = "trusted"


@pytest.mark.asyncio
async def test_pg_user_budget_reserves_and_survives_a_limit_change() -> None:
    asyncpg = pytest.importorskip("asyncpg")
    pool = await asyncpg.create_pool(_dsn(), min_size=1, max_size=2)
    suffix = uuid4().hex
    workspace = f"ws-{suffix}"

    async def estimate(invocation: Invocation, _binding: Binding) -> QuotaEstimate:
        return QuotaEstimate(
            principal_id="user-a",
            tokens=10,
            micro_usd=100,
            run_id=invocation.run_id,
            node_run_id=invocation.node_run_id,
        )

    quota = PgInvocationQuota(pool, estimate=estimate, clock=lambda: 1_704_067_200)
    store = PgBudgetStore(pool)
    try:
        await quota.ensure_schema()
        await store.ensure_schema()
        service = BudgetService(store, quota, clock=lambda: datetime(2024, 1, 1, tzinfo=UTC))
        created = await service.create(
            workspace_id=workspace,
            actor_id="user-a",
            unit=BudgetUnit.REQUESTS,
            limit=1,
            scope=BudgetScope.RUN,
            scope_id=f"run-{suffix}",
        )
        binding = Binding(
            binding_id=f"binding-{suffix}",
            workspace_id=workspace,
            project_id="project-a",
            capability="model.chat",
        )
        invocation = Invocation(
            invocation_id=f"inv-{suffix}-1",
            run_id=f"run-{suffix}",
            node_run_id=f"node-{suffix}",
            attempt_id="attempt-a",
            effect_key="call",
            binding=ResolvedBinding.from_provider(binding, Provider()),
            request={"max_tokens": 10},
        )
        await quota.reserve(invocation, binding)
        await service.update(created.budget_id, actor_id="user-a", limit=3)
        usage = await service.usage(created.budget_id)
        assert usage.held == 1
        second = invocation.model_copy(update={"invocation_id": f"inv-{suffix}-2"})
        await quota.reserve(second, binding)
        third = invocation.model_copy(update={"invocation_id": f"inv-{suffix}-3"})
        await quota.reserve(third, binding)
        fourth = invocation.model_copy(update={"invocation_id": f"inv-{suffix}-4"})
        with pytest.raises(InvocationQuotaDenied, match=created.budget_id):
            await quota.reserve(fourth, binding)
        loaded = await BudgetService(
            PgBudgetStore(pool), quota, clock=lambda: datetime(2024, 1, 1, tzinfo=UTC)
        ).get(created.budget_id)
        assert loaded.limit == 3
        balance = await quota.balance(created.budget_id)
        assert balance.held == 3
    finally:
        await pool.close()
