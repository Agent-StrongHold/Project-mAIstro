"""PostgreSQL parity for user-managed budgets (#3339)."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import Invocation
from maistro.quota.budgets import BudgetScope, BudgetService, BudgetUnit, PgBudgetStore
from maistro.quota.invocation_quota import (
    InvocationQuotaDenied,
    QuotaBudget,
    QuotaEstimate,
    QuotaEvidenceConflict,
)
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
        assert await store.get_price(workspace, "missing-model") is None
        await store.set_price(workspace, "frontier", 7)
        assert await store.get_price(workspace, "frontier") == 7
        assert [
            row.budget_id for row in await store.list_all() if row.workspace_id == workspace
        ] == [created.budget_id]
        fresh = f"{created.budget_id}-fresh"
        await quota.upsert_budget(
            QuotaBudget(
                budget_id=fresh,
                unit="requests",
                limit=2,
                period_start=0,
                period_end=2**62,
                coverage_ref=f"user-budget:{fresh}",
                opening_spend=0,
                workspace_id=workspace,
                user_managed=True,
            )
        )
        assert (await quota.balance(fresh)).ceiling == 2
        with pytest.raises(KeyError):
            await quota.balance(f"missing-{suffix}")
        operator = QuotaBudget(
            budget_id=f"operator-{suffix}",
            unit="requests",
            limit=1,
            period_start=0,
            period_end=2**62,
            coverage_ref="operator",
            opening_spend=0,
            workspace_id=workspace,
        )
        with pytest.raises(ValueError, match="user-managed"):
            await quota.upsert_budget(operator)
        await quota.register_budget(operator)
        with pytest.raises(QuotaEvidenceConflict, match="immutable"):
            await quota.upsert_budget(
                QuotaBudget(
                    budget_id=operator.budget_id,
                    unit="requests",
                    limit=2,
                    period_start=0,
                    period_end=2**62,
                    coverage_ref="operator",
                    opening_spend=0,
                    workspace_id=workspace,
                    user_managed=True,
                )
            )

        async def unbounded(_invocation: Invocation, _binding: Binding) -> QuotaEstimate:
            return QuotaEstimate(principal_id="user-a", run_id=_invocation.run_id)

        money = BudgetService(store, quota, clock=lambda: datetime(2024, 1, 1, tzinfo=UTC))
        priced = await money.create(
            workspace_id=workspace,
            actor_id="user-a",
            unit=BudgetUnit.MONEY,
            limit=50,
            scope=BudgetScope.WORKSPACE,
        )
        bare = PgInvocationQuota(pool, estimate=unbounded, clock=lambda: 1_704_067_200)
        with pytest.raises(
            InvocationQuotaDenied, match=f"missing price for budget {priced.budget_id}"
        ):
            await bare.reserve(
                invocation.model_copy(
                    update={
                        "invocation_id": f"inv-{suffix}-money",
                        "run_id": f"run-{suffix}-money",
                    }
                ),
                binding,
            )
    finally:
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "DELETE FROM invocation_quota_evidence WHERE invocation_id LIKE $1",
                f"inv-{suffix}-%",
            )
            await conn.execute(
                "DELETE FROM invocation_quota_allocations WHERE invocation_id LIKE $1",
                f"inv-{suffix}-%",
            )
            await conn.execute(
                "DELETE FROM invocation_quota_reservations WHERE invocation_id LIKE $1",
                f"inv-{suffix}-%",
            )
            await conn.execute(
                "DELETE FROM invocation_quota_budgets WHERE definition::jsonb ->> 'workspace_id' = $1",
                workspace,
            )
            await conn.execute("DELETE FROM user_budgets WHERE workspace_id = $1", workspace)
            await conn.execute("DELETE FROM user_model_prices WHERE workspace_id = $1", workspace)
        await pool.close()
