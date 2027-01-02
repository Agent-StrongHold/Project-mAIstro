"""Zero balance refuses at the canonical admission door (#2891, AC-3).

The container owns the door that mints Runs. When a `CreditExchange` is
wired, `_admit_chat_turn` consults the principal's balance *before* admitting:
zero balance → `ExchangeBalanceRefused`, and nothing is minted — no Run, no
provider call, no charge. These tests drive the real production path
(`create_container`, the real `ChatRunAdmitter`, the real run store), so the
"no Run" half of the criterion is proven against the actual admission
machinery, not a stand-in. The adapter's own half — no provider call, no
negative balance — is the exchange conformance suite's (`tests/protocols/
test_exchange_conformance.py`).
"""

from __future__ import annotations

from typing import Any

import pytest

from maistro.container import Container, create_container
from maistro.protocols.exchange import CreditExchange, ExchangeBalanceRefused
from maistro.runs.model import RunStatus
from maistro.types.config import AgentConfig

pytestmark = pytest.mark.scope("unit")


class _Auth:
    user_id = "agent-7"


class _MemoryExchange:
    """Minimal conforming position holder: grant + balance + charge log."""

    def __init__(self, available_sats: int) -> None:
        self._available = available_sats
        self.balance_calls: list[str] = []

    async def quote(
        self, *, model_used: str, provider: str, input_tokens: int, output_tokens: int
    ) -> dict[str, Any]:
        raise AssertionError("a refusal must never reach a quote, let alone a provider call")

    async def balance(self, *, agent_principal_id: str) -> dict[str, Any]:
        self.balance_calls.append(agent_principal_id)
        return {"available_sats": self._available, "cap_sats": max(self._available, 1000)}

    async def exchange_credits(
        self, *, agent_principal_id: str, sats: int, quote: dict[str, Any]
    ) -> dict[str, Any]:
        raise AssertionError("admission refusal must never exchange credits")

    async def credit_earnings(
        self, *, agent_principal_id: str, source: str, sats: int, evidence_ref: str
    ) -> dict[str, Any]:
        raise AssertionError("admission refusal must never credit earnings")

    async def settle_report(self, *, agent_principal_id: str) -> dict[str, Any]:
        raise AssertionError("admission refusal must never settle")


async def _container_with_exchange(exchange: CreditExchange | None) -> Container:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    container.credit_exchange = exchange
    return container


async def _run_count(container: Container) -> int:
    total = 0
    for status in RunStatus:
        total += len(await container.run_store.list_by_status(status))
    return total


async def test_zero_balance_refused_before_any_run() -> None:
    container = await _container_with_exchange(_MemoryExchange(available_sats=0))
    with pytest.raises(ExchangeBalanceRefused) as excinfo:
        await container._admit_chat_turn(
            [{"role": "user", "content": "expand my capabilities"}], auth=_Auth()
        )
    assert excinfo.value.agent_principal_id == "agent-7"
    assert excinfo.value.available_sats == 0
    # The guard consulted the balance for this principal, and nothing else:
    # no Run exists anywhere in the store.
    assert container.credit_exchange is not None
    assert container.credit_exchange.balance_calls == ["agent-7"]  # type: ignore[union-attr]
    assert await _run_count(container) == 0


async def test_funded_balance_admits_normally() -> None:
    container = await _container_with_exchange(_MemoryExchange(available_sats=5000))
    run = await container._admit_chat_turn(
        [{"role": "user", "content": "expand my capabilities"}], auth=_Auth()
    )
    assert await container.run_store.get_run(run.run_id) is not None
    assert await _run_count(container) == 1


async def test_unwired_exchange_admits_normally() -> None:
    """No exchange wired → the guard does not exist, exactly as before."""
    container = await _container_with_exchange(None)
    run = await container._admit_chat_turn([{"role": "user", "content": "hello"}], auth=_Auth())
    assert await container.run_store.get_run(run.run_id) is not None


async def test_identity_free_turn_refuses_fail_closed() -> None:
    """An identity-free turn resolves to the anonymous principal, which holds
    no grant and no balance — so under a wired exchange it refuses, fail
    closed, the same posture the fail-closed permission table takes (armed
    even when empty — it denies, ADR-072726-0d6b). A deployment that wants
    anonymous turns either funds that principal or does not wire an exchange."""
    exchange = _MemoryExchange(available_sats=0)
    container = await _container_with_exchange(exchange)
    with pytest.raises(ExchangeBalanceRefused) as excinfo:
        await container._admit_chat_turn([{"role": "user", "content": "hello"}])
    assert excinfo.value.agent_principal_id == "anonymous"
    assert exchange.balance_calls == ["anonymous"]
