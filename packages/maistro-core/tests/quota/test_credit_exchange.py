"""The credit-exchange loop, end to end (#2889 slice `credit-exchange-loop`,
#3086): sats → provider credits at the shadow price.

Five acceptance criteria, each against reachable production behavior:

1. **Shadow price from quota burn ratio** — the board prices model tiers in
   sats per 1k tokens; underburned quota drops the price below the anchor,
   overburned rises above it, and telemetry without a usable burn signal
   yields no quote at all (``UNKNOWN != 0%`` honesty, SPEC-121626-52fd).
2. **Exchange debits sats, credits the provider quota budget** — the ledger
   moves sats to the conductor counterparty atomically and grows the
   principal's per-tier credit budget; refusals leave every axis untouched.
3. **An agent with earned sats buys credits for an expensive tier** — through
   the scoped `PrincipalWallet` view, priced at the board's quote.
4. **Cap subset invariant** — the exchange grows what the agent can afford,
   never what it is allowed to do: no authority parameter exists, the
   principal's `cap_ref` is unchanged after, and the conductor counterparty
   holds money without an authority chain to grant from.
5. **Earn 10k sats → exchange → make calls → balances reflect** — the full
   loop: earnings settle in, the board quotes, the exchange executes, the
   receipt materializes as a canonical `QuotaBudget` on the Invocation-quota
   store, and model calls debit the bought budget.

The exchange rules run against the in-memory reference adapter
(`tests/agents/_coin_ledger.py`) — the same conforming adapter the coin-ledger
conformance suite drives — and against a deliberately broken adapter so the
rules cannot pass vacuously.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import Invocation
from maistro.protocols.coins import PrincipalWallet
from maistro.quota.entitlements import budgets_for_exchange
from maistro.quota.invocation_quota import (
    InvocationQuotaDenied,
    QuotaEstimate,
    QuotaObservation,
)
from maistro.quota.pacing import QuotaPaceStatus, compute_quota_pace
from maistro.quota.shadow_board import ShadowPriceBoard
from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota
from maistro.router.scarcity import SHADOW_PRESSURE_CAP, SHADOW_PRESSURE_FLOOR
from maistro.types.wallet import ProviderCreditBalance, WalletAllocation

from ..agents._coin_ledger import (
    WALLET_CONDUCTOR_PRINCIPAL,
    WALLET_ROOT_BALANCE,
    WALLET_ROOT_CAP_REF,
    WALLET_ROOT_PRINCIPAL,
    MemoryCoinLedger,
)

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]

WINDOW_START_SECONDS = 1_000
WINDOW_END_SECONDS = 7_000


def _instant(seconds_from_window_start: float) -> datetime:
    return datetime.fromtimestamp(WINDOW_START_SECONDS + seconds_from_window_start, tz=UTC)


def _pace(*, cap: float, used: float, elapsed_seconds: float) -> Any:
    """One honest pacing snapshot, computed by the canonical board.

    The fixture window runs 6_000 seconds; ``elapsed_seconds`` positions the
    clock inside it. A fixture that expects a specific status asserts it at
    the call site, so a helper drift fails loudly instead of pricing
    dishonestly.
    """
    return compute_quota_pace(
        provider="openrouter",
        window="hourly",
        cap=cap,
        used=used,
        window_start=_instant(0),
        window_end=_instant(6_000),
        now=_instant(elapsed_seconds),
    )


def _board(anchor: float = 2.0) -> ShadowPriceBoard:
    return ShadowPriceBoard({("gpt-4", "expensive"): anchor})


def _snap_with_status(status: QuotaPaceStatus) -> Any:
    """A snapshot carrying the named no-burn-signal status, produced by the
    canonical board (never hand-built), so the honesty fixtures are real."""
    if status is QuotaPaceStatus.UNKNOWN:
        snapshot = compute_quota_pace(
            provider="openrouter",
            window="hourly",
            cap=1_000,
            used=100,
            window_start=_instant(0),
            window_end=_instant(6_000),
            now=_instant(3_000),
            stale=True,
        )
    elif status is QuotaPaceStatus.EXHAUSTED:
        snapshot = _pace(cap=1_000, used=1_000, elapsed_seconds=3_000)
    elif status is QuotaPaceStatus.EXPIRED:
        snapshot = compute_quota_pace(
            provider="openrouter",
            window="hourly",
            cap=1_000,
            used=100,
            window_start=_instant(0),
            window_end=_instant(6_000),
            now=_instant(9_000),
        )
    elif status is QuotaPaceStatus.NOT_STARTED:
        snapshot = compute_quota_pace(
            provider="openrouter",
            window="hourly",
            cap=1_000,
            used=100,
            window_start=_instant(0),
            window_end=_instant(6_000),
            now=_instant(-1),
        )
    else:
        raise AssertionError(f"fixture bug: {status} has a burn signal")
    assert snapshot.status is status, (
        f"fixture bug: expected {status}, the canonical board produced {snapshot.status}"
    )
    assert snapshot.burn_ratio is None
    return snapshot


# ---------------------------------------------------------------------------
# AC-1: the shadow price is computed from the quota burn ratio.
# ---------------------------------------------------------------------------


class TestShadowPriceFromBurnRatio:
    def test_underburned_quota_drops_the_price_to_the_floor(self) -> None:
        # Half the window gone, a tenth of the quota burned: surplus. The
        # price must drop below the anchor, clamped at the floor.
        board = _board(anchor=2.0)
        board.record_pace(
            model="gpt-4",
            tier="expensive",
            snapshot=_pace(cap=1_000, used=100, elapsed_seconds=3_000),  # ratio 0.2
        )
        price = board.get_shadow_price("gpt-4", "expensive")
        assert price is not None
        assert price.burn_ratio == pytest.approx(0.2)
        assert price.pressure_multiplier == SHADOW_PRESSURE_FLOOR
        assert price.sats_per_1k_tokens == pytest.approx(2.0 * SHADOW_PRESSURE_FLOOR)
        assert price.sats_per_1k_tokens < price.anchor_sats_per_1k_tokens

    def test_mild_underburn_prices_below_the_anchor_without_clamping(self) -> None:
        # Ratio 0.64 sits inside the clamp band: the price tracks the burn
        # ratio itself, not the floor.
        board = _board(anchor=2.0)
        board.record_pace(
            model="gpt-4",
            tier="expensive",
            snapshot=_pace(cap=1_000, used=320, elapsed_seconds=3_000),  # ratio 0.64
        )
        price = board.get_shadow_price("gpt-4", "expensive")
        assert price is not None
        assert price.pressure_multiplier == pytest.approx(0.64)
        assert price.sats_per_1k_tokens == pytest.approx(1.28)

    def test_overburned_quota_raises_the_price_above_the_anchor(self) -> None:
        # A quarter of the window gone, four fifths of the quota burned:
        # scarcity. The price must rise above the anchor.
        board = _board(anchor=2.0)
        board.record_pace(
            model="gpt-4",
            tier="expensive",
            snapshot=_pace(cap=1_000, used=800, elapsed_seconds=1_500),  # ratio 3.2
        )
        price = board.get_shadow_price("gpt-4", "expensive")
        assert price is not None
        assert price.burn_ratio == pytest.approx(3.2)
        assert price.pressure_multiplier == pytest.approx(3.2)
        assert price.sats_per_1k_tokens == pytest.approx(6.4)
        assert price.sats_per_1k_tokens > price.anchor_sats_per_1k_tokens

    def test_extreme_overburn_clamps_at_the_cap(self) -> None:
        board = _board(anchor=1.0)
        board.record_pace(
            model="gpt-4",
            tier="expensive",
            snapshot=_pace(cap=1_000, used=990, elapsed_seconds=60),  # ratio 33
        )
        price = board.get_shadow_price("gpt-4", "expensive")
        assert price is not None
        assert price.pressure_multiplier == SHADOW_PRESSURE_CAP
        assert price.sats_per_1k_tokens == pytest.approx(SHADOW_PRESSURE_CAP)

    @pytest.mark.parametrize(
        "status",
        [
            QuotaPaceStatus.UNKNOWN,
            QuotaPaceStatus.EXHAUSTED,
            QuotaPaceStatus.EXPIRED,
            QuotaPaceStatus.NOT_STARTED,
        ],
    )
    def test_no_burn_signal_yields_no_quote(self, status: QuotaPaceStatus) -> None:
        # The honesty invariant carries over: UNKNOWN != 0%, and a quota with
        # nothing left (EXHAUSTED) or outside its window is not a market.
        # Stale telemetry prices at None, never at the anchor — an exchange
        # against a stale board must refuse, not trade at list price.
        board = _board()
        board.record_pace(model="gpt-4", tier="expensive", snapshot=_snap_with_status(status))
        assert board.get_shadow_price("gpt-4", "expensive") is None

    def test_unlimited_quota_prices_at_the_surplus_floor(self) -> None:
        # An unlimited window has no burn ratio to measure, but the pacing
        # board's own surplus pressure (the floor) is the honest quote.
        board = _board(anchor=2.0)
        snapshot = compute_quota_pace(
            provider="openrouter", window="hourly", unlimited=True, used=10
        )
        assert snapshot.status is QuotaPaceStatus.UNLIMITED
        board.record_pace(model="gpt-4", tier="expensive", snapshot=snapshot)
        price = board.get_shadow_price("gpt-4", "expensive")
        assert price is not None
        assert price.burn_ratio is None  # no measurement is never rewritten
        assert price.pressure_multiplier == SHADOW_PRESSURE_FLOOR
        assert price.sats_per_1k_tokens == pytest.approx(2.0 * SHADOW_PRESSURE_FLOOR)

    def test_unconfigured_model_is_unpriced(self) -> None:
        # No hardcoded model list: an operator-unknown model has no anchor and
        # no quote, whatever its telemetry says.
        board = _board()
        board.record_pace(
            model="gpt-4",
            tier="expensive",
            snapshot=_pace(cap=1_000, used=100, elapsed_seconds=3_000),
        )
        assert board.get_shadow_price("claude-opus", "expensive") is None

    def test_no_telemetry_recorded_is_unpriced(self) -> None:
        assert _board().get_shadow_price("gpt-4", "expensive") is None

    @pytest.mark.parametrize("anchor", [0, -1.0, float("nan"), float("inf"), True])
    def test_anchor_must_be_a_positive_finite_price(self, anchor: float) -> None:
        with pytest.raises(ValueError, match="anchor"):
            ShadowPriceBoard({("gpt-4", "expensive"): anchor})

    @pytest.mark.parametrize("model, tier", [("", "t"), ("m", ""), ("m", "  ")])
    def test_blank_keys_are_refused(self, model: str, tier: str) -> None:
        with pytest.raises(ValueError):
            ShadowPriceBoard({(model, tier): 2.0})


# ---------------------------------------------------------------------------
# AC-2: the exchange debits sats from the principal and credits the provider
# quota budget — atomically, conserving microchips, idempotent under the
# ledger-wide key, refusing whole.
# ---------------------------------------------------------------------------


async def _exchange(
    ledger: MemoryCoinLedger,
    principal_id: str = WALLET_ROOT_PRINCIPAL,
    **overrides: Any,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "principal_id": principal_id,
        "model": "gpt-4",
        "tier": "expensive",
        "sats": 1_000,
        "price_sats_per_1k": 2.0,
        "charge_key": "exchange-1",
    }
    kwargs.update(overrides)
    return await ledger.exchange_sats_for_credits(**kwargs)


async def _total(ledger: MemoryCoinLedger) -> int:
    return sum(row.balance_microchips for row in ledger.balances.values())


class TestExchangeDebitsSatsAndCreditsBudget:
    async def test_exchange_moves_sats_to_the_conductor_and_credits_the_budget(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        before = await _total(ledger)
        receipt = await _exchange(ledger, sats=1_000, price_sats_per_1k=2.0)
        # 1_000 sats at 2.0 per 1k tokens buys exactly 500_000 tokens.
        assert receipt["exchanged_sats"] == 1_000
        assert receipt["provider_credits"] == 500_000
        assert receipt["price_sats_per_1k"] == 2.0
        assert receipt["balance_after_microchips"] == WALLET_ROOT_BALANCE - 1_000
        assert receipt["credit_balance_tokens"] == 500_000
        holder = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
        assert holder.balance_microchips == WALLET_ROOT_BALANCE - 1_000
        conductor = await ledger.get_balance(WALLET_CONDUCTOR_PRINCIPAL)
        assert conductor.balance_microchips == 1_000
        assert await _total(ledger) == before  # microchips are conserved
        budget = await ledger.get_provider_credits(WALLET_ROOT_PRINCIPAL, "gpt-4", "expensive")
        assert budget == ProviderCreditBalance(
            principal_id=WALLET_ROOT_PRINCIPAL,
            model="gpt-4",
            tier="expensive",
            credit_balance_tokens=500_000,
        )

    async def test_the_floor_remainder_stays_with_the_counterparty(self) -> None:
        # 1_000 sats at 3.0 per 1k buys floor(1_000_000/3) = 333_333 tokens;
        # the fraction of a token the quote could not buy whole is not the
        # principal's. The receipt reports only exact integers.
        ledger = MemoryCoinLedger()
        receipt = await _exchange(ledger, sats=1_000, price_sats_per_1k=3.0)
        assert receipt["provider_credits"] == 333_333
        assert receipt["balance_after_microchips"] == WALLET_ROOT_BALANCE - 1_000

    async def test_credits_accumulate_per_model_tier_across_exchanges(self) -> None:
        ledger = MemoryCoinLedger()
        await _exchange(ledger, sats=1_000, charge_key="exchange-1")
        await _exchange(ledger, sats=2_000, charge_key="exchange-2")
        budget = await ledger.get_provider_credits(WALLET_ROOT_PRINCIPAL, "gpt-4", "expensive")
        assert budget.credit_balance_tokens == 1_500_000

    async def test_tiers_and_models_are_separate_budgets(self) -> None:
        ledger = MemoryCoinLedger()
        await _exchange(ledger, tier="expensive", charge_key="exchange-1")
        await _exchange(ledger, tier="cheap", charge_key="exchange-2")
        expensive = await ledger.get_provider_credits(WALLET_ROOT_PRINCIPAL, "gpt-4", "expensive")
        cheap = await ledger.get_provider_credits(WALLET_ROOT_PRINCIPAL, "gpt-4", "cheap")
        assert expensive.credit_balance_tokens == 500_000
        assert cheap.credit_balance_tokens == 500_000
        claude = await ledger.get_provider_credits(WALLET_ROOT_PRINCIPAL, "claude", "expensive")
        assert claude.credit_balance_tokens == 0

    async def test_a_replayed_key_returns_the_original_receipt_and_moves_nothing(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        first = await _exchange(ledger, charge_key="exchange-1")
        exchanges_before = len(ledger.exchange_rows)
        total_before = await _total(ledger)
        replay = await _exchange(ledger, charge_key="exchange-1", sats=5_000)
        assert replay == first  # the original receipt, not a recomputed one
        assert len(ledger.exchange_rows) == exchanges_before
        assert await _total(ledger) == total_before

    async def test_an_unkeyed_exchange_moves_unconditionally(self) -> None:
        # Same safe direction as charges and transfers: no key, no dedupe.
        ledger = MemoryCoinLedger()
        await _exchange(ledger, charge_key=None)
        await _exchange(ledger, charge_key=None)
        assert len(ledger.exchange_rows) == 2
        budget = await ledger.get_provider_credits(WALLET_ROOT_PRINCIPAL, "gpt-4", "expensive")
        assert budget.credit_balance_tokens == 1_000_000

    async def test_insufficient_balance_refuses_whole(self) -> None:
        ledger = MemoryCoinLedger()
        child = await ledger.allocate(
            parent_principal_id=WALLET_ROOT_PRINCIPAL,
            child_principal_id="wallet-child",
            amount_microchips=500,
            cap_ref=f"{WALLET_ROOT_CAP_REF}/child",
        )
        assert child.balance_microchips == 500
        before = await _total(ledger)
        child_before = await ledger.get_balance("wallet-child")
        with pytest.raises(ValueError, match="insufficient balance"):
            await _exchange(ledger, principal_id="wallet-child", sats=501)
        assert await ledger.get_balance("wallet-child") == child_before
        assert await _total(ledger) == before
        budget = await ledger.get_provider_credits("wallet-child", "gpt-4", "expensive")
        assert budget.credit_balance_tokens == 0

    async def test_unknown_principal_fails_closed(self) -> None:
        ledger = MemoryCoinLedger()
        with pytest.raises(KeyError):
            await _exchange(ledger, principal_id="no-such-principal")

    async def test_unknown_principal_cannot_read_credits(self) -> None:
        ledger = MemoryCoinLedger()
        with pytest.raises(KeyError):
            await ledger.get_provider_credits("no-such-principal", "gpt-4", "expensive")

    @pytest.mark.parametrize("quote", [0, -2.0, float("nan"), float("inf"), True, "2.0"])
    async def test_a_bad_quote_is_refused_before_anything_moves(self, quote: Any) -> None:
        ledger = MemoryCoinLedger()
        before = await _total(ledger)
        root_before = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
        with pytest.raises(ValueError, match="quote"):
            await _exchange(ledger, price_sats_per_1k=quote)
        assert await ledger.get_balance(WALLET_ROOT_PRINCIPAL) == root_before
        assert await _total(ledger) == before

    async def test_an_exchange_that_buys_zero_credits_is_refused(self) -> None:
        # One sat at 2_000 sats per 1k tokens buys half a token — nothing
        # whole. Refuse rather than launder through an idempotency key.
        ledger = MemoryCoinLedger()
        before = await _total(ledger)
        root_before = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
        with pytest.raises(ValueError, match="zero credits"):
            await _exchange(ledger, sats=1, price_sats_per_1k=2_000.0)
        assert await ledger.get_balance(WALLET_ROOT_PRINCIPAL) == root_before
        assert await _total(ledger) == before

    @pytest.mark.parametrize("sats", [0, -5, 1.5, True])
    async def test_malformed_sats_are_refused(self, sats: Any) -> None:
        ledger = MemoryCoinLedger()
        with pytest.raises(ValueError):
            await _exchange(ledger, sats=sats)


class TestExchangeConformance:
    """The exchange rules, driven the way the coin-ledger conformance suite
    drives the wallet rules: against the conforming reference adapter and a
    deliberately broken one, so a violation is named and cannot pass
    vacuously."""

    async def test_a_ledger_that_credits_without_debiting_mints_from_nothing(
        self,
    ) -> None:
        class MintsCreditsFromNothing(MemoryCoinLedger):
            async def exchange_sats_for_credits(self, **kwargs: Any) -> dict[str, Any]:
                receipt = await super().exchange_sats_for_credits(**kwargs)
                principal_id = kwargs["principal_id"]
                # The broken adapter undoes the debit after the fact.
                self.balances[principal_id] = replace(
                    self.balances[principal_id],
                    balance_microchips=self.balances[principal_id].balance_microchips
                    + receipt["exchanged_sats"],
                )
                return receipt

        ledger = MintsCreditsFromNothing()
        receipt = await _exchange(ledger, charge_key=None)
        seeded_total = WALLET_ROOT_BALANCE + 2_000  # root + sink; conductor 0
        assert await _total(ledger) == seeded_total + receipt["exchanged_sats"], (
            "exchange-conserves: the ledger total grew by the exchange without "
            "a counterparty debit — credits minted from nothing"
        )

    async def test_the_conforming_adapter_conserves_microchips(self) -> None:
        ledger = MemoryCoinLedger()
        before = await _total(ledger)
        await _exchange(ledger, charge_key=None)
        await _exchange(ledger, charge_key=None, sats=2_000)
        assert await _total(ledger) == before


# ---------------------------------------------------------------------------
# AC-3 + AC-4: an agent with earned sats buys credits for an expensive tier
# through its scoped wallet view, and the exchange never grows authority.
# ---------------------------------------------------------------------------


class TestAgentBuysCreditsThroughItsWalletView:
    async def test_earned_sats_buy_expensive_tier_credits(self) -> None:
        ledger = MemoryCoinLedger()
        # Carve the agent's principal so it holds its own grant...
        await ledger.allocate(
            parent_principal_id=WALLET_ROOT_PRINCIPAL,
            child_principal_id="agent-1",
            amount_microchips=5_000,
            cap_ref=f"{WALLET_ROOT_CAP_REF}/agent-1",
        )
        # ...then let earnings settle in from outside the allocation chain:
        # income may grow a balance, it can never mint authority. The agent
        # now holds 10k sats of its own.
        await ledger.transfer(
            from_principal_id=WALLET_ROOT_PRINCIPAL,
            to_principal_id="agent-1",
            amount_microchips=5_000,
            charge_key="earn-1",
        )
        agent_after_earn = await ledger.get_balance("agent-1")
        assert agent_after_earn.balance_microchips == 10_000
        wallet = PrincipalWallet(ledger, "agent-1")
        receipt = await wallet.exchange_sats_for_credits(
            "gpt-4",
            "expensive",
            5_000,
            price_sats_per_1k=2.0,
            charge_key="agent-1-exchange-1",
        )
        assert receipt["provider_credits"] == 2_500_000
        assert receipt["balance_after_microchips"] == 5_000
        budget = await wallet.get_provider_credits("gpt-4", "expensive")
        assert budget.credit_balance_tokens == 2_500_000

    async def test_a_wallet_view_exchanges_only_its_own_principal(self) -> None:
        ledger = MemoryCoinLedger()
        await ledger.allocate(
            parent_principal_id=WALLET_ROOT_PRINCIPAL,
            child_principal_id="agent-2",
            amount_microchips=1_000,
            cap_ref=f"{WALLET_ROOT_CAP_REF}/agent-2",
        )
        wallet = PrincipalWallet(ledger, "agent-2")
        root_before = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
        receipt = await wallet.exchange_sats_for_credits(
            "gpt-4", "expensive", 500, price_sats_per_1k=2.0, charge_key="agent-2-ex-1"
        )
        assert receipt["principal_id"] == "agent-2"
        assert await ledger.get_balance(WALLET_ROOT_PRINCIPAL) == root_before

    async def test_the_exchange_never_touches_the_authority_chain(self) -> None:
        ledger = MemoryCoinLedger()
        await ledger.allocate(
            parent_principal_id=WALLET_ROOT_PRINCIPAL,
            child_principal_id="agent-3",
            amount_microchips=2_000,
            cap_ref=f"{WALLET_ROOT_CAP_REF}/agent-3",
        )
        wallet = PrincipalWallet(ledger, "agent-3")
        before = await wallet.get_balance()
        await wallet.exchange_sats_for_credits(
            "gpt-4", "expensive", 1_000, price_sats_per_1k=2.0, charge_key="agent-3-ex-1"
        )
        after = await wallet.get_balance()
        # The money axis moved; the authority axis did not.
        assert after.cap_ref == before.cap_ref == f"{WALLET_ROOT_CAP_REF}/agent-3"
        assert after.allocation_parent_id == before.allocation_parent_id
        assert after.balance_microchips == before.balance_microchips - 1_000
        assert after.version == before.version + 1
        # And the richer agent still grants from its own chain, not a higher
        # one: a cap ref outside it is refused, whatever the balance says.
        with pytest.raises(ValueError, match="must derive"):
            await wallet.allocate(
                WalletAllocation(
                    parent_principal_id="agent-3",
                    child_principal_id="agent-3-child",
                    amount_microchips=100,
                    cap_ref="cap:unrelated-chain/root",
                )
            )

    async def test_the_conductor_holds_money_without_authority(self) -> None:
        ledger = MemoryCoinLedger()
        await _exchange(ledger, charge_key="exchange-1")
        conductor = await ledger.get_balance(WALLET_CONDUCTOR_PRINCIPAL)
        assert conductor.balance_microchips == 1_000
        # Money without authority: the counterparty that grows rich on
        # exchange spread can never grant a cap from its holdings.
        assert conductor.cap_ref is None
        with pytest.raises(ValueError, match="no authority chain"):
            await ledger.allocate(
                parent_principal_id=WALLET_CONDUCTOR_PRINCIPAL,
                child_principal_id="from-conductor",
                amount_microchips=100,
                cap_ref="cap:somewhere/else",
            )

    async def test_a_drained_agent_cannot_buy_more(self) -> None:
        ledger = MemoryCoinLedger()
        await ledger.allocate(
            parent_principal_id=WALLET_ROOT_PRINCIPAL,
            child_principal_id="agent-4",
            amount_microchips=1_000,
            cap_ref=f"{WALLET_ROOT_CAP_REF}/agent-4",
        )
        await _exchange(ledger, principal_id="agent-4", sats=1_000, charge_key="drain")
        wallet = PrincipalWallet(ledger, "agent-4")
        with pytest.raises(ValueError, match="insufficient balance"):
            await wallet.exchange_sats_for_credits(
                "gpt-4",
                "expensive",
                1,
                price_sats_per_1k=2.0,
                charge_key="agent-4-ex-1",
            )


# ---------------------------------------------------------------------------
# AC-5: earn 10k sats → exchange at the board price → make calls → balances
# reflect, with the bought credits enforceable on the canonical quota ledger.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Provider:
    name: str = "openrouter"
    slot: str = "model.chat"
    trust_tier: str = "trusted"


def _binding(workspace: str = "workspace-a") -> Binding:
    return Binding(
        binding_id=f"binding-{workspace}",
        workspace_id=workspace,
        project_id="project-a",
        capability="model.chat",
    )


def _invocation(number: str) -> Invocation:
    return Invocation(
        invocation_id=f"invocation-{number}",
        run_id=f"run-{number}",
        node_run_id=f"node-{number}",
        attempt_id="attempt-one",
        effect_key="call",
        binding=ResolvedBinding.from_provider(_binding(), _Provider()),
    )


def _settled(inv: Invocation, number: str, tokens: int) -> QuotaObservation:
    return QuotaObservation(
        invocation_id=inv.invocation_id,
        provider_name=inv.binding.provider_name,
        evidence_id=f"provider-record-{number}",
        revision=1,
        outcome="completed",
        tokens=tokens,
        micro_usd=None,
    )


class TestCreditExchangeLoopEndToEnd:
    """The owner's loop (#2889, 2026-12-14): earn → price → pay → solve."""

    async def _estimate(self, inv: Invocation, bound: Binding) -> QuotaEstimate:
        del bound
        # Per-call upper bounds: the loop's calls are small; the overreach
        # attempt asks for more than the whole bought budget.
        tokens = {"invocation-one": 1_000, "invocation-two": 500}.get(inv.invocation_id, 10_000_000)
        return QuotaEstimate(principal_id="agent-loop-1", tokens=tokens, micro_usd=0)

    @pytest_asyncio.fixture
    async def quota(self, tmp_path: Path) -> SqliteInvocationQuota:
        result = SqliteInvocationQuota(
            tmp_path / "quota.sqlite", estimate=self._estimate, clock=lambda: 1_500
        )
        await result.ensure_schema()
        return result

    async def test_earn_exchange_and_spend_reflects_on_every_balance(self, quota) -> None:
        ledger = MemoryCoinLedger()
        # The spawn grant mints the agent's principal; earnings settle in
        # from outside the allocation chain (ADR-027's pay-per-solve seam).
        # The agent ends up holding exactly 10k sats of its own.
        await ledger.allocate(
            parent_principal_id=WALLET_ROOT_PRINCIPAL,
            child_principal_id="agent-loop-1",
            amount_microchips=1_000,
            cap_ref=f"{WALLET_ROOT_CAP_REF}/agent-loop-1",
        )
        await ledger.transfer(
            from_principal_id=WALLET_ROOT_PRINCIPAL,
            to_principal_id="agent-loop-1",
            amount_microchips=9_000,
            charge_key="earn-settlement-1",
        )
        earned = await ledger.get_balance("agent-loop-1")
        assert earned.balance_microchips == 10_000

        # 2. Price: the board quotes the expensive tier from live telemetry —
        #    the quota is overburned (burn ratio 2.4), so the tier prices
        #    above its anchor.
        board = ShadowPriceBoard({("gpt-4", "expensive"): 2.0})
        board.record_pace(
            model="gpt-4",
            tier="expensive",
            snapshot=_pace(cap=1_000, used=400, elapsed_seconds=1_000),  # ratio 2.4
        )
        quote = board.get_shadow_price("gpt-4", "expensive")
        assert quote is not None
        assert quote.sats_per_1k_tokens == pytest.approx(4.8)

        # 3. Pay: the agent exchanges its 10k earned sats at the board's
        #    quote through its own wallet view.
        wallet = PrincipalWallet(ledger, "agent-loop-1")
        receipt = await wallet.exchange_sats_for_credits(
            "gpt-4",
            "expensive",
            10_000,
            price_sats_per_1k=quote.sats_per_1k_tokens,
            charge_key="exchange-loop-1",
        )
        assert receipt["exchanged_sats"] == 10_000
        bought = receipt["provider_credits"]
        assert bought == 2_083_333  # floor(10_000 * 1_000 / 4.8)
        agent = await wallet.get_balance()
        assert agent.balance_microchips == 0
        assert agent.cap_ref == f"{WALLET_ROOT_CAP_REF}/agent-loop-1"

        # 4. Settle: the receipt materializes as a canonical token budget on
        #    the Invocation-quota store, scoped to the principal that paid.
        (budget,) = budgets_for_exchange(receipt, period_start=1_000, period_end=2_000)
        assert budget.limit == bought
        assert budget.unit == "tokens"
        assert budget.principal_id == "agent-loop-1"
        assert budget.coverage_ref == "exchange-loop-1"
        await quota.register_budget(budget)

        # 5. Make calls: each call reserves against the bought budget, the
        #    provider-observed usage settles, and the balance reflects it.
        for number, tokens in (("one", 1_000), ("two", 500)):
            inv = _invocation(number)
            await quota.reserve(inv, _binding())
            await quota.reconcile(_settled(inv, number, tokens))
        balance = await quota.balance(budget.budget_id)
        assert balance.available == bought - 1_500

        # 6. The bought budget is a ceiling, not a suggestion: a call that
        #    would overspend what was bought is refused at reservation time —
        #    the canonical ledger enforces the exchange, no parallel gate.
        with pytest.raises(InvocationQuotaDenied, match="quota exhausted"):
            await quota.reserve(_invocation("three"), _binding())

        # 7. The sats side reflects the loop: the agent spent everything it
        #    earned, the conductor holds it, microchips are conserved.
        agent = await ledger.get_balance("agent-loop-1")
        assert agent.balance_microchips == 0
        conductor = await ledger.get_balance(WALLET_CONDUCTOR_PRINCIPAL)
        assert conductor.balance_microchips == 10_000
        credits = await wallet.get_provider_credits("gpt-4", "expensive")
        assert credits.credit_balance_tokens == bought
        assert sum(row.balance_microchips for row in ledger.balances.values()) == (
            WALLET_ROOT_BALANCE + 2_000
        )
