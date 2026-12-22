"""The API-credit exchange contract, conformed (#2891, ADR-120826-2711).

The contract (module docstring of `maistro.protocols.exchange`) fixes the
exchange's rules: the conductor as counterparty, the pre-commit net-of-fee
quote, the board's ratio as the price signal, debits on calls, credits on
earnings, a cap that only shrinks, refusal before any negative balance, and a
settle ledger that reconciles against provider usage. These tests are the
executable half, in the same posture as the coin-ledger conformance
(`tests/agents/test_coin_ledger_conformance.py`): a *conforming reference
adapter* must pass every rule, and deliberately broken adapters must fail the
specific rule they violate, so the suite cannot pass vacuously.

The rules live here rather than in product code because nothing in `src`
drives them: the engine names the seam and consults a balance at the
admission door (the container guard, tested beside the container), and every
implementation is an adapter owned by the commercial product (ADR-120826-2711
keeps money state out of this repository). A downstream adapter — Stronghold's
exchange with the Lightning node behind it (#2888) — ports these rules into
its own suite; the spec names them so the port is checkable.

The rules, named:

- `quote-before-commit` — `quote` shows the price, net of the conductor's
  outbound fee tier, before any commitment; quoting moves no balance.
- `board-price-equals-the-ratio` — the quoted sats price is the quota board's
  computed burn ratio applied to the provider's base cost; the same call is
  cheaper at an underburned provider than at an overburned one.
- `call-debits-balance` — an exchange debits the balance by exactly the
  quoted amount and reports what remains.
- `earnings-credit-balance` — `credit_earnings` raises `available_sats` and
  carries the earning's provenance.
- `cap-only-shrinks` — no path raises `cap_sats`: earnings grow the balance,
  never the cap (#2889's unified grant is the only cap writer, and it only
  attenuates).
- `zero-balance-refuses` — an exchange a balance cannot cover raises
  `ExchangeBalanceRefused` and records nothing: no charge, no negative
  balance. (The engine's half — no Run minted, no provider call — is the
  container guard's, tested at `tests/test_container_exchange_refusal.py`.)
- `settle-reconciles-within-rounding` — `settle_report` reconciles settled
  sats against usage-derived expectation within its stated rounding
  tolerance, so spend is auditable against what the subscription burned.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from maistro.protocols.exchange import CreditExchange, ExchangeBalanceRefused
from maistro.quota.shadow_price import (
    BurnRatioReading,
    InMemoryShadowPriceBoard,
    shadow_price_quote,
)

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]

_ROUNDING_TOLERANCE_SATS = 1  # sats are integers; the quote rounds to nearest


def _thousands(input_tokens: int, output_tokens: int) -> int:
    """Billable thousands for one call: at least one, rounded up."""
    return max(1, math.ceil((input_tokens + output_tokens) / 1000))


def _reading_for_ratio(ratio: float, *, cap: float = 1000.0) -> BurnRatioReading:
    """A window [0, 1000] observed at t=500 (elapsed fraction 0.5) whose
    board ratio is exactly `ratio`: used = ratio x cap x 0.5."""
    used = ratio * cap * 0.5
    return BurnRatioReading(
        cap=cap, used=used, period_start_ts=0.0, period_end_ts=1000.0, observed_at_ts=500.0
    )


class MemoryCreditExchange:
    """A conforming reference adapter: the contract, in-memory.

    Written the way a correct commercial adapter behaves — the balance is a
    per-principal position against a grant-imposed cap, the conductor credits
    the provider account and settles from the subscription behind the
    exchange, earnings carry provenance and never touch the cap, and the
    settle ledger is one row per charge reconciled against the token evidence
    each charge's quote was priced from.
    """

    def __init__(
        self,
        *,
        board: InMemoryShadowPriceBoard | None = None,
        sats_base_per_1k: float = 1000.0,
        fee_rate: float = 0.1,
        price_version: str = "pace-1",
        rounding_tolerance_sats: int = _ROUNDING_TOLERANCE_SATS,
    ) -> None:
        self._board = board if board is not None else InMemoryShadowPriceBoard()
        self._sats_base_per_1k = sats_base_per_1k
        self._fee_rate = fee_rate
        self._price_version = price_version
        self._rounding_tolerance_sats = rounding_tolerance_sats
        self._balances: dict[str, int] = {}
        self._caps: dict[str, int] = {}
        self.charges: list[dict[str, Any]] = []
        self.earnings: list[dict[str, Any]] = []

    def grant(self, agent_principal_id: str, *, sats: int, cap_sats: int) -> None:
        """Open (or top up within) the unified grant's balance and cap (#2889).

        Test seeding only — the cap writer in production is the grant, which
        attenuates; this adapter never raises a cap it was granted with.
        """
        self._balances[agent_principal_id] = self._balances.get(agent_principal_id, 0) + sats
        self._caps[agent_principal_id] = cap_sats

    async def quote(
        self, *, model_used: str, provider: str, input_tokens: int, output_tokens: int
    ) -> dict[str, Any]:
        board_quote = self._board.current(model_used, provider)
        if board_quote is None:
            # No board evidence: base + fee, honestly labeled estimated.
            return {
                "model": model_used,
                "provider": provider,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "sats_per_1k_tokens": round(self._sats_base_per_1k * (1 + self._fee_rate)),
                "fee_rate": self._fee_rate,
                "estimated": True,
                "price_version": self._price_version,
            }
        return {
            "model": model_used,
            "provider": provider,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "sats_per_1k_tokens": board_quote.sats_per_1k_tokens,
            "fee_rate": board_quote.fee_rate,
            "estimated": board_quote.estimated,
            "price_version": board_quote.price_version,
        }

    async def balance(self, *, agent_principal_id: str) -> dict[str, Any]:
        return {
            "available_sats": self._balances.get(agent_principal_id, 0),
            "cap_sats": self._caps.get(agent_principal_id, 0),
        }

    async def exchange_credits(
        self, *, agent_principal_id: str, sats: int, quote: dict[str, Any]
    ) -> dict[str, Any]:
        price = quote["sats_per_1k_tokens"] * _thousands(
            quote["input_tokens"], quote["output_tokens"]
        )
        if sats != price:
            raise ValueError("committed sats must match the quote's derived price")
        available = self._balances.get(agent_principal_id, 0)
        if price > available:
            raise ExchangeBalanceRefused(agent_principal_id, available)
        self._balances[agent_principal_id] = available - price
        receipt = {
            "credited_provider_credits": _thousands(quote["input_tokens"], quote["output_tokens"]),
            "charged_sats": price,
            "remaining_balance_sats": available - price,
        }
        self.charges.append({**receipt, "principal": agent_principal_id, "quote": dict(quote)})
        return receipt

    async def credit_earnings(
        self, *, agent_principal_id: str, source: str, sats: int, evidence_ref: str
    ) -> dict[str, Any]:
        self._balances[agent_principal_id] = self._balances.get(agent_principal_id, 0) + sats
        receipt = {
            "credited_sats": sats,
            "available_sats": self._balances[agent_principal_id],
            "cap_sats": self._caps[agent_principal_id],
        }
        self.earnings.append(
            {
                "principal": agent_principal_id,
                "source": source,
                "evidence_ref": evidence_ref,
                "credited_sats": sats,
            }
        )
        return receipt

    async def settle_report(self, *, agent_principal_id: str) -> dict[str, Any]:
        charges = [c for c in self.charges if c["principal"] == agent_principal_id]
        # The usage-derived expectation is priced from each charge's own quote
        # receipt — the same token evidence the exchange was priced from — so
        # a conforming adapter reconciles exactly, and drift is visible.
        settled = sum(c["charged_sats"] for c in charges)
        expected = sum(
            c["quote"]["sats_per_1k_tokens"]
            * _thousands(c["quote"]["input_tokens"], c["quote"]["output_tokens"])
            for c in charges
        )
        delta = settled - expected
        return {
            "settled_sats": settled,
            "usage_sats_expected": expected,
            "delta_sats": delta,
            "within_rounding": abs(delta) <= self._rounding_tolerance_sats,
            "rounding_tolerance_sats": self._rounding_tolerance_sats,
        }


# --- deliberately broken adapters: each fails exactly the rule it names -----


class FeeHiddenExchange(MemoryCreditExchange):
    """Violates `quote-before-commit`: the fee leg is not shown pre-commit."""

    async def quote(
        self, *, model_used: str, provider: str, input_tokens: int, output_tokens: int
    ) -> dict[str, Any]:
        receipt = await super().quote(
            model_used=model_used,
            provider=provider,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        del receipt["fee_rate"]  # the fee exists; the agent just cannot see it
        return receipt


class StaticPriceExchange(MemoryCreditExchange):
    """Violates `board-price-equals-the-ratio`: a presented fake — one static
    price whatever the quota board says about scarcity."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._static_sats_per_1k = 500

    async def quote(
        self, *, model_used: str, provider: str, input_tokens: int, output_tokens: int
    ) -> dict[str, Any]:
        receipt = await super().quote(
            model_used=model_used,
            provider=provider,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        receipt["sats_per_1k_tokens"] = self._static_sats_per_1k  # ratio ignored
        return receipt


class CapRaisingExchange(MemoryCreditExchange):
    """Violates `cap-only-shrinks`: earnings quietly raise the cap."""

    async def credit_earnings(
        self, *, agent_principal_id: str, source: str, sats: int, evidence_ref: str
    ) -> dict[str, Any]:
        self._caps[agent_principal_id] = self._caps[agent_principal_id] + sats
        return await super().credit_earnings(
            agent_principal_id=agent_principal_id,
            source=source,
            sats=sats,
            evidence_ref=evidence_ref,
        )


class NegativeBalanceExchange(MemoryCreditExchange):
    """Violates `zero-balance-refuses`: covers an exchange the balance cannot,
    leaving a negative position instead of refusing."""

    async def exchange_credits(
        self, *, agent_principal_id: str, sats: int, quote: dict[str, Any]
    ) -> dict[str, Any]:
        price = quote["sats_per_1k_tokens"] * _thousands(
            quote["input_tokens"], quote["output_tokens"]
        )
        available = self._balances.get(agent_principal_id, 0)
        self._balances[agent_principal_id] = available - price  # no refusal
        return {
            "credited_provider_credits": _thousands(quote["input_tokens"], quote["output_tokens"]),
            "charged_sats": price,
            "remaining_balance_sats": available - price,
        }


class SilentUnfundedExchange(MemoryCreditExchange):
    """Violates `zero-balance-refuses`: accepts an uncovered exchange and
    grants provider credits without ever refusing or moving the balance."""

    async def exchange_credits(
        self, *, agent_principal_id: str, sats: int, quote: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "credited_provider_credits": _thousands(quote["input_tokens"], quote["output_tokens"]),
            "charged_sats": 0,
            "remaining_balance_sats": self._balances.get(agent_principal_id, 0),
        }


# --- the rules, asserted against any adapter --------------------------------


async def assert_quote_before_commit(exchange: CreditExchange) -> None:
    """`quote-before-commit`: price with fee leg, pre-commit, no balance move."""
    before = await exchange.balance(agent_principal_id="agent")
    receipt = await exchange.quote(
        model_used="m", provider="p", input_tokens=1500, output_tokens=500
    )
    assert receipt["sats_per_1k_tokens"] > 0
    assert receipt["fee_rate"] >= 0
    assert isinstance(receipt["estimated"], bool)
    assert receipt["price_version"]
    after = await exchange.balance(agent_principal_id="agent")
    assert after == before, "a quote moved no balance"


async def assert_board_price_equals_the_ratio(make_exchange) -> None:
    """`board-price-equals-the-ratio`: quoted price is ratio x base x (1+fee);
    underburned cheaper than overburned for the same call."""
    board = InMemoryShadowPriceBoard()
    over = shadow_price_quote(
        model="m",
        provider="over",
        reading=_reading_for_ratio(2.0),
        fee_rate=0.1,
        sats_base_per_1k=1000.0,
        price_version="v1",
    )
    under = shadow_price_quote(
        model="m",
        provider="under",
        reading=_reading_for_ratio(0.2),
        fee_rate=0.1,
        sats_base_per_1k=1000.0,
        price_version="v1",
    )
    board.install(over)
    board.install(under)

    exchange = make_exchange(board=board)  # the adapter quotes from this board
    over_receipt = await exchange.quote(
        model_used="m", provider="over", input_tokens=1000, output_tokens=0
    )
    under_receipt = await exchange.quote(
        model_used="m", provider="under", input_tokens=1000, output_tokens=0
    )
    assert over_receipt["sats_per_1k_tokens"] == round(1000.0 * 2.0 * 1.1)
    assert under_receipt["sats_per_1k_tokens"] == round(1000.0 * 0.2 * 1.1)
    assert under_receipt["sats_per_1k_tokens"] < over_receipt["sats_per_1k_tokens"]


async def assert_call_debits_balance(exchange: CreditExchange) -> None:
    """`call-debits-balance`: the exchange debits exactly the quoted amount."""
    exchange.grant("agent", sats=5000, cap_sats=8000)
    quote = await exchange.quote(model_used="m", provider="p", input_tokens=1500, output_tokens=500)
    price = quote["sats_per_1k_tokens"] * _thousands(1500, 500)
    receipt = await exchange.exchange_credits(agent_principal_id="agent", sats=price, quote=quote)
    expected_price = price
    assert receipt["charged_sats"] == expected_price
    position = await exchange.balance(agent_principal_id="agent")
    assert position["available_sats"] == 5000 - expected_price
    assert receipt["remaining_balance_sats"] == position["available_sats"]


async def assert_earnings_credit_balance(exchange: CreditExchange) -> None:
    """`earnings-credit-balance`: bounty sats land in the balance."""
    exchange.grant("agent", sats=1000, cap_sats=8000)
    receipt = await exchange.credit_earnings(
        agent_principal_id="agent", source="bounty", sats=750, evidence_ref="bounty-41"
    )
    assert receipt["credited_sats"] == 750
    position = await exchange.balance(agent_principal_id="agent")
    assert position["available_sats"] == 1750


async def assert_cap_only_shrinks(exchange: CreditExchange) -> None:
    """`cap-only-shrinks`: earnings and charges never raise the cap (AC-4)."""
    exchange.grant("agent", sats=1000, cap_sats=2000)
    cap_before = (await exchange.balance(agent_principal_id="agent"))["cap_sats"]
    await exchange.credit_earnings(
        agent_principal_id="agent", source="pay-per-solve", sats=5000, evidence_ref="e-1"
    )
    cap_after_earnings = (await exchange.balance(agent_principal_id="agent"))["cap_sats"]
    assert cap_after_earnings == cap_before, "earnings raised the cap"
    quote = await exchange.quote(model_used="m", provider="p", input_tokens=1000, output_tokens=0)
    await exchange.exchange_credits(
        agent_principal_id="agent", sats=quote["sats_per_1k_tokens"], quote=quote
    )
    cap_after_spend = (await exchange.balance(agent_principal_id="agent"))["cap_sats"]
    assert cap_after_spend == cap_before, "spend raised the cap"


async def assert_zero_balance_refuses(exchange: CreditExchange) -> None:
    """`zero-balance-refuses`: an uncovered exchange refuses and records
    nothing — no charge, no negative balance."""
    exchange.grant("agent", sats=0, cap_sats=8000)
    quote = await exchange.quote(model_used="m", provider="p", input_tokens=1000, output_tokens=0)
    excinfo: ExchangeBalanceRefused | None = None
    refused = False
    try:
        await exchange.exchange_credits(
            agent_principal_id="agent",
            sats=quote["sats_per_1k_tokens"],
            quote=quote,
        )
    except ExchangeBalanceRefused as exc:
        excinfo = exc
        refused = True
        assert excinfo.agent_principal_id == "agent"
        assert excinfo.available_sats == 0
    position = await exchange.balance(agent_principal_id="agent")
    assert refused, "an uncovered exchange must raise ExchangeBalanceRefused"
    assert excinfo is not None
    assert position["available_sats"] == 0, "the refusal left a negative balance"


async def assert_settle_reconciles_within_rounding(exchange: CreditExchange) -> None:
    """`settle-reconciles-within-rounding`: settled sats match usage-derived
    expectation inside the stated tolerance (AC-2's reconcilable half)."""
    exchange.grant("agent", sats=20000, cap_sats=50000)
    quote = await exchange.quote(model_used="m", provider="p", input_tokens=1500, output_tokens=500)
    price = quote["sats_per_1k_tokens"] * _thousands(1500, 500)
    await exchange.exchange_credits(agent_principal_id="agent", sats=price, quote=quote)
    report = await exchange.settle_report(agent_principal_id="agent")
    assert report["settled_sats"] == report["usage_sats_expected"]
    assert report["within_rounding"] is True
    assert abs(report["delta_sats"]) <= report["rounding_tolerance_sats"]


async def assert_balance_reconciles_to_receipts(exchange: CreditExchange) -> None:
    """AC-2: debits on call, credits on bounty, and the balance is exactly
    the receipts' arithmetic against provider usage."""
    exchange.grant("agent", sats=10000, cap_sats=20000)
    for _ in range(2):
        quote = await exchange.quote(
            model_used="m", provider="p", input_tokens=2000, output_tokens=0
        )
        price = quote["sats_per_1k_tokens"] * _thousands(2000, 0)
        await exchange.exchange_credits(agent_principal_id="agent", sats=price, quote=quote)
    await exchange.credit_earnings(
        agent_principal_id="agent", source="pay-per-query", sats=333, evidence_ref="q-9"
    )
    report = await exchange.settle_report(agent_principal_id="agent")
    position = await exchange.balance(agent_principal_id="agent")
    assert position["available_sats"] == 10000 - report["settled_sats"] + 333
    assert report["within_rounding"] is True


# --- the suite: the reference passes; each broken adapter fails its rule -----


class TestConformingReferenceAdapter:
    async def test_reference_is_the_seam(self) -> None:
        assert isinstance(MemoryCreditExchange(), CreditExchange)

    async def test_quote_before_commit(self) -> None:
        await assert_quote_before_commit(MemoryCreditExchange())

    async def test_board_price_equals_the_ratio(self) -> None:
        await assert_board_price_equals_the_ratio(MemoryCreditExchange)

    async def test_call_debits_balance(self) -> None:
        await assert_call_debits_balance(MemoryCreditExchange())

    async def test_earnings_credit_balance(self) -> None:
        await assert_earnings_credit_balance(MemoryCreditExchange())

    async def test_cap_only_shrinks(self) -> None:
        await assert_cap_only_shrinks(MemoryCreditExchange())

    async def test_zero_balance_refuses(self) -> None:
        await assert_zero_balance_refuses(MemoryCreditExchange())

    async def test_settle_reconciles_within_rounding(self) -> None:
        await assert_settle_reconciles_within_rounding(MemoryCreditExchange())

    async def test_balance_reconciles_to_receipts(self) -> None:
        await assert_balance_reconciles_to_receipts(MemoryCreditExchange())


class TestBrokenAdaptersFailTheirRule:
    """Non-vacuity: each broken adapter fails exactly the rule it violates."""

    async def test_hidden_fee_fails_quote_before_commit(self) -> None:
        with pytest.raises(KeyError):
            await assert_quote_before_commit(FeeHiddenExchange())

    async def test_static_price_fails_the_ratio_rule(self) -> None:
        with pytest.raises(AssertionError):
            await assert_board_price_equals_the_ratio(StaticPriceExchange)

    async def test_earnings_raising_cap_fails_cap_only_shrinks(self) -> None:
        with pytest.raises(AssertionError, match="earnings raised the cap"):
            await assert_cap_only_shrinks(CapRaisingExchange())

    async def test_negative_balance_fails_zero_balance_refuses(self) -> None:
        with pytest.raises(AssertionError, match="must raise ExchangeBalanceRefused"):
            await assert_zero_balance_refuses(NegativeBalanceExchange())

    async def test_silent_unfunded_exchange_fails_zero_balance_refuses(self) -> None:
        with pytest.raises(AssertionError, match="must raise ExchangeBalanceRefused"):
            await assert_zero_balance_refuses(SilentUnfundedExchange())
