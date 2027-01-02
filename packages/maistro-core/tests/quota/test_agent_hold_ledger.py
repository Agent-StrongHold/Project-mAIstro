"""Agent spend holds share the Invocation quota ledger on SQLite and PostgreSQL."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from maistro.quota.invocation_quota import InvocationQuotaDenied, QuotaBudget, QuotaEstimate
from maistro.quota.pg_invocation_quota import PgInvocationQuota
from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota

from ..persistence.pg_capability_fixture import isolated_capability_pools

pytestmark = pytest.mark.contract("behavioral")


async def _estimate(_invocation: Any, _binding: Any) -> QuotaEstimate:
    return QuotaEstimate(principal_id="agent-hold")


def _budget(budget_id: str = "agent:owner:money:USD") -> QuotaBudget:
    return QuotaBudget(
        budget_id=budget_id,
        unit="micro_usd",
        limit=1_000,
        period_start=0,
        period_end=2**62,
        coverage_ref="agent-money-budget",
        opening_spend=0,
        principal_id="owner",
    )


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def quota(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Any]:
    if request.param == "sqlite":
        store = SqliteInvocationQuota(tmp_path / "holds.sqlite", estimate=_estimate)
        await store.ensure_schema()
        yield store
        return
    if not os.getenv("MAISTRO_TEST_PG_DSN", "").strip():
        pytest.skip("set MAISTRO_TEST_PG_DSN for the PostgreSQL agent-hold ledger")
    async with isolated_capability_pools(production_codecs=False) as (pool, _peer):
        store = PgInvocationQuota(pool, estimate=_estimate)
        await store.ensure_schema()
        yield store


@pytest.mark.asyncio
async def test_agent_hold_ledger_reserves_settles_releases_and_charges(quota: Any) -> None:
    budget = _budget()
    with pytest.raises(KeyError):
        await quota.balance(budget.budget_id)
    assert await quota.reservation_state("missing") is None

    await quota.hold(budget=budget, hold_id="hold-1", amount=200, ceiling=500)
    assert await quota.reservation_state("hold-1") == "held"
    held = await quota.balance(budget.budget_id)
    assert held.held == 200
    assert held.spent == 0

    await quota.hold(budget=budget, hold_id="hold-1", amount=200, ceiling=500)
    assert (await quota.balance(budget.budget_id)).held == 200

    with pytest.raises(InvocationQuotaDenied):
        await quota.hold(budget=budget, hold_id="hold-2", amount=400, ceiling=500)

    await quota.settle("hold-1")
    settled = await quota.balance(budget.budget_id)
    assert settled.held == 0
    assert settled.spent == 200
    assert await quota.reservation_state("hold-1") == "settled"
    await quota.settle("hold-1", amount=50)
    await quota.settle("missing-hold")
    assert (await quota.balance(budget.budget_id)).spent == 200

    await quota.hold(budget=budget, hold_id="hold-3", amount=100)
    await quota.release("hold-3")
    assert await quota.reservation_state("hold-3") == "released"
    assert (await quota.balance(budget.budget_id)).held == 0
    await quota.release("hold-3")
    await quota.release("missing-hold")

    await quota.hold(budget=budget, hold_id="hold-3", amount=80, ceiling=500)
    assert await quota.reservation_state("hold-3") == "held"
    await quota.settle("hold-3", amount=40)
    assert (await quota.balance(budget.budget_id)).spent == 240

    await quota.charge(budget=budget, charge_id="charge-1", amount=10)
    await quota.charge(budget=budget, charge_id="charge-1", amount=10)
    assert (await quota.balance(budget.budget_id)).spent == 250

    with pytest.raises(ValueError, match="amount"):
        await quota.hold(budget=budget, hold_id="bad", amount=-1)
    with pytest.raises(ValueError, match="ceiling"):
        await quota.hold(budget=budget, hold_id="bad-ceiling", amount=1, ceiling=-1)
    with pytest.raises(ValueError, match="amount"):
        await quota.settle("hold-3", amount=-1)
    with pytest.raises(ValueError, match="amount"):
        await quota.charge(budget=budget, charge_id="bad-charge", amount=-1)
