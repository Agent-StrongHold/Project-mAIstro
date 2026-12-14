"""The conductor fee contract, conformed (#2893, ADR-120826-2711).

The contract (module docstring of `maistro.protocols.conductor_fee`) fixes the
conductor transaction fee's rules: three tiers priced free in / mild up /
larger out, rates advertised before any commit, a cut that settles with the
transfer it prices (a fee, never a hold), the system conductor wallet as a
first-class principal, single-user fees recycled into channel liquidity,
pass-through at cost, and the coin-ledger idempotency discipline. These tests
are the executable half, in the same posture as the coin-ledger conformance
(`tests/agents/test_coin_ledger_conformance.py`): a *conforming reference
adapter* must pass every rule, and deliberately broken adapters must fail the
specific rule they violate, so the suite cannot pass vacuously.

The rules live here rather than in product code because nothing in `src`
drives them: the engine declares the seam and owns the tier policy and tariff
arithmetic (tested beside them in `test_conductor_fee_schedule.py`), and every
implementation is an adapter owned by the commercial product (ADR-120826-2711
keeps money state out of this repository). A downstream adapter — Stronghold's
settle ledger with the Lightning node behind it (#2888) — ports these rules
into its own suite; the rules are named here so the port is checkable.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from maistro.protocols.conductor_fee import (
    ConductorFeeLedger,
    ConductorFeeSchedule,
    FeeExceedsAmount,
    FeeLeg,
    FeeTier,
    FeeTierRate,
    leg_tier,
    price_with_outbound_fee,
)

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]

_SYSTEM_WALLET = "system-conductor-wallet"
_USER = "user-1"
_MAISTRO = "maistro-1"
_SUBAGENT = "subagent-1"
_CUSTOMER = "customer-1"


def _loaded_schedule() -> ConductorFeeSchedule:
    """Nonzero mild and larger tiers, so a wrong tier cannot hide behind zero."""
    return ConductorFeeSchedule(
        in_tier=FeeTierRate(),
        up_tier=FeeTierRate(base_sats=10, ppm=10_000),
        out_tier=FeeTierRate(base_sats=50, ppm=50_000),
        version="loaded-1",
    )


class MemoryConductorFeeLedger:
    """A conforming reference adapter: the contract, in-memory.

    Written the way a correct commercial adapter behaves — principals with
    balances, one settle row per fee (idempotent on the server-controlled
    `fee_key`, audit-only on `request_id`), the conductor's cut credited to
    the system wallet in the same settlement that nets the receiver, and
    pass-through costs carried verbatim as their own decomposition lines.
    """

    def __init__(
        self,
        *,
        schedule: ConductorFeeSchedule | None = None,
        single_user: bool = False,
        system_wallet_principal_id: str = _SYSTEM_WALLET,
    ) -> None:
        self._schedule = schedule if schedule is not None else _loaded_schedule()
        self._single_user = single_user
        self._system_wallet = system_wallet_principal_id
        self._balances: dict[str, int] = {}
        self.rows: list[dict[str, Any]] = []
        self._receipts_by_key: dict[str, dict[str, Any]] = {}
        self._request_ids_seen: set[str] = set()

    def grant(self, principal_id: str, *, sats: int) -> None:
        """Open (or top up) a principal's balance. Test seeding only — the
        unified grant (#2889) is the production cap writer, never this seam."""
        self._balances[principal_id] = self._balances.get(principal_id, 0) + sats

    def balance(self, principal_id: str) -> int:
        return self._balances.get(principal_id, 0)

    async def fee_schedule(self) -> dict[str, Any]:
        return self._schedule.advertisement()

    def _tier_fee(self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int) -> int:
        """The schedule's fee for one leg — the single point a broken adapter
        twists, so each violation below is one override."""
        return self._schedule.rate_for(leg_tier(leg)).fee_for(fee_basis_sats)

    def _refuse_when_unpayable(
        self, *, leg: FeeLeg, amount_sats: int, fee_sats: int, pass_through_sats: int
    ) -> None:
        """The guard a conforming adapter keeps: a transfer its cut and
        pass-through exceed is refused with nothing recorded."""
        if fee_sats + pass_through_sats > amount_sats:
            raise FeeExceedsAmount(
                leg=leg,
                amount_sats=amount_sats,
                fee_sats=fee_sats,
                pass_through_sats=pass_through_sats,
            )

    async def settle_transfer(
        self,
        *,
        leg: FeeLeg,
        amount_sats: int,
        from_principal_id: str,
        to_principal_id: str,
        fee_key: str | None = None,
        request_id: str = "",
        fee_basis_sats: int | None = None,
        pass_through_sats: int = 0,
        pass_through_reason: str = "",
    ) -> dict[str, Any]:
        if fee_key is not None and fee_key in self._receipts_by_key:
            return self._receipts_by_key[fee_key]
        fee_basis = amount_sats if fee_basis_sats is None else fee_basis_sats
        fee_sats = self._tier_fee(leg, amount_sats, fee_basis)
        self._refuse_when_unpayable(
            leg=leg,
            amount_sats=amount_sats,
            fee_sats=fee_sats,
            pass_through_sats=pass_through_sats,
        )
        net_to_receiver = amount_sats - fee_sats - pass_through_sats
        fee_lines: list[dict[str, Any]] = [
            {"kind": "conductor_fee", "tier": leg_tier(leg).value, "sats": fee_sats}
        ]
        if pass_through_sats:
            fee_lines.append(
                {
                    "kind": "pass_through",
                    "sats": pass_through_sats,
                    "reason": pass_through_reason,
                }
            )
        receipt: dict[str, Any] = {
            "fee_sats": fee_sats,
            "fee_tier": leg_tier(leg).value,
            "fee_lines": fee_lines,
            "payer_debits_sats": amount_sats,
            "net_to_receiver_sats": net_to_receiver,
            "system_wallet_principal_id": self._system_wallet,
            "system_wallet_credit_sats": fee_sats,
            "recycled_into_channel_liquidity": self._single_user,
            "schedule_version": self._schedule.version,
            "fee_key": fee_key,
            "request_id": request_id,
        }
        self._balances[from_principal_id] = self._balances.get(from_principal_id, 0) - amount_sats
        self._balances[to_principal_id] = self._balances.get(to_principal_id, 0) + net_to_receiver
        self._balances[self._system_wallet] = self._balances.get(self._system_wallet, 0) + fee_sats
        self.rows.append({**receipt, "leg": leg.value})
        if fee_key is not None:
            self._receipts_by_key[fee_key] = receipt
        if request_id:
            self._request_ids_seen.add(request_id)
        return receipt


# --- the rules, as checks a conforming adapter passes -----------------------


def _grant_chain(ledger: MemoryConductorFeeLedger, *, sats: int) -> None:
    ledger.grant(_USER, sats=sats)
    ledger.grant(_MAISTRO, sats=sats)
    ledger.grant(_SUBAGENT, sats=sats)
    ledger.grant(_CUSTOMER, sats=sats)


async def _check_allocation_debits_zero(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.ALLOCATION,
        amount_sats=100_000,
        from_principal_id=_USER,
        to_principal_id=_MAISTRO,
    )
    assert receipt["fee_sats"] == 0
    assert receipt["net_to_receiver_sats"] == 100_000
    assert receipt["fee_tier"] == "in"


async def _check_inbound_earning_debits_zero(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.INBOUND_EARNING,
        amount_sats=100_000,
        from_principal_id=_CUSTOMER,
        to_principal_id=_MAISTRO,
    )
    assert receipt["fee_sats"] == 0
    assert receipt["net_to_receiver_sats"] == 100_000


async def _check_consolidation_debits_mild(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=50_000)
    expected = ledger._schedule.rate_for(FeeTier.UP).fee_for(50_000)
    down = await ledger.settle_transfer(
        leg=FeeLeg.CONSOLIDATION,
        amount_sats=50_000,
        from_principal_id=_SUBAGENT,
        to_principal_id=_MAISTRO,
    )
    up = await ledger.settle_transfer(
        leg=FeeLeg.CONSOLIDATION,
        amount_sats=50_000 - expected,
        from_principal_id=_MAISTRO,
        to_principal_id=_USER,
    )
    assert down["fee_sats"] == expected
    assert up["fee_sats"] == ledger._schedule.rate_for(FeeTier.UP).fee_for(50_000 - expected)
    assert down["fee_tier"] == "up"


async def _check_stable_swap_debits_mild(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=50_000)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.STABLE_SWAP,
        amount_sats=50_000,
        from_principal_id=_USER,
        to_principal_id=_USER,
    )
    assert receipt["fee_sats"] == ledger._schedule.rate_for(FeeTier.UP).fee_for(50_000)
    assert receipt["fee_tier"] == "up"


async def _check_external_spend_debits_larger(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    expected = ledger._schedule.rate_for(FeeTier.OUT).fee_for(40_000)
    provider = await ledger.settle_transfer(
        leg=FeeLeg.PROVIDER_SPEND,
        amount_sats=40_000,
        from_principal_id=_MAISTRO,
        to_principal_id="provider-account",
    )
    peer = await ledger.settle_transfer(
        leg=FeeLeg.PEER_RELAY,
        amount_sats=40_000,
        from_principal_id=_MAISTRO,
        to_principal_id="peer-conductor",
    )
    assert provider["fee_sats"] == expected
    assert peer["fee_sats"] == expected
    assert provider["fee_tier"] == "out"
    # The quota board's composed price settles cleanly: the agent commits
    # cost + larger fee, the tier prices the provider cost (not the fee), and
    # the external counterparty nets its exact invoice.
    cost = 40_000
    price = price_with_outbound_fee(cost, ledger._schedule)
    composed = await ledger.settle_transfer(
        leg=FeeLeg.PROVIDER_SPEND,
        amount_sats=price,
        from_principal_id=_MAISTRO,
        to_principal_id="provider-account",
        fee_basis_sats=cost,
    )
    assert composed["fee_sats"] == expected
    assert composed["net_to_receiver_sats"] == cost


async def _check_zero_cost_spend_keeps_explicit_zero_basis(
    ledger: MemoryConductorFeeLedger,
) -> None:
    """A zero-cost provider purchase composes a nonzero price, and the explicit
    `fee_basis_sats=0` must be honored: the fee prices the zero basis, never
    the composed price (a fee on the fee)."""
    _grant_chain(ledger, sats=100_000)
    price = price_with_outbound_fee(0, ledger._schedule)
    expected = ledger._schedule.rate_for(FeeTier.OUT).fee_for(0)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.PROVIDER_SPEND,
        amount_sats=price,
        from_principal_id=_MAISTRO,
        to_principal_id="provider-account",
        fee_basis_sats=0,
    )
    assert receipt["fee_sats"] == expected
    assert receipt["net_to_receiver_sats"] == price - expected


async def _check_rates_advertised_before_commit(ledger: MemoryConductorFeeLedger) -> None:
    ad = await ledger.fee_schedule()
    assert ad["fee_schedule_version"]
    for tier in ("in", "up", "out"):
        assert tier in ad["tiers"], f"tier {tier!r} must be advertised"
        assert "base_sats" in ad["tiers"][tier]
        assert "ppm" in ad["tiers"][tier]
    assert "allocation" in ad["legs"]
    assert "peer_relay" in ad["legs"]


async def _check_fee_equals_the_advertised_rate(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    ad = await ledger.fee_schedule()
    for leg, amount in (
        (FeeLeg.CONSOLIDATION, 50_000),
        (FeeLeg.PROVIDER_SPEND, 40_000),
        (FeeLeg.ALLOCATION, 100_000),
    ):
        tier = ad["legs"][leg.value]
        advertised = FeeTierRate(**ad["tiers"][tier]).fee_for(amount)
        receipt = await ledger.settle_transfer(
            leg=leg,
            amount_sats=amount,
            from_principal_id=_USER,
            to_principal_id=_MAISTRO,
        )
        assert receipt["fee_sats"] == advertised, f"{leg.value} off its advertised rate"


async def _check_a_fee_never_a_hold(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    wallet_before = ledger.balance(_SYSTEM_WALLET)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.CONSOLIDATION,
        amount_sats=50_000,
        from_principal_id=_SUBAGENT,
        to_principal_id=_MAISTRO,
    )
    fee = receipt["fee_sats"]
    assert fee > 0  # a loaded schedule: the rule must bite on real money
    assert receipt["system_wallet_credit_sats"] == fee
    # The cut is credited in the same settlement — no pending, no hold.
    assert ledger.balance(_SYSTEM_WALLET) == wallet_before + fee


async def _check_system_wallet_first_class(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.CONSOLIDATION,
        amount_sats=50_000,
        from_principal_id=_SUBAGENT,
        to_principal_id=_MAISTRO,
    )
    assert receipt.get("system_wallet_principal_id"), "the receipt names the system wallet"
    assert receipt.get("system_wallet_credit_sats") == receipt["fee_sats"]
    conductor_lines = [line for line in receipt["fee_lines"] if line["kind"] == "conductor_fee"]
    assert conductor_lines and conductor_lines[0]["sats"] == receipt["fee_sats"]


async def _check_single_user_recycles(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.CONSOLIDATION,
        amount_sats=50_000,
        from_principal_id=_SUBAGENT,
        to_principal_id=_MAISTRO,
    )
    assert receipt["recycled_into_channel_liquidity"] is True
    assert receipt["fee_sats"] > 0


async def _check_multi_user_keeps_the_cut(ledger: MemoryConductorFeeLedger) -> None:
    """Cross-node deployments keep the cut in the system wallet: the flag says
    where the cut went, honestly, either way."""
    _grant_chain(ledger, sats=100_000)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.CONSOLIDATION,
        amount_sats=50_000,
        from_principal_id=_SUBAGENT,
        to_principal_id=_MAISTRO,
    )
    assert receipt["recycled_into_channel_liquidity"] is False


async def _check_pass_through_at_cost(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    receipt = await ledger.settle_transfer(
        leg=FeeLeg.ONCHAIN_BTC_DEPOSIT,
        amount_sats=100_000,
        from_principal_id=_CUSTOMER,
        to_principal_id=_USER,
        pass_through_sats=483,
        pass_through_reason="on-chain miner fee",
    )
    assert receipt["fee_sats"] == 0  # in leg: the conductor takes no cut
    assert receipt["net_to_receiver_sats"] == 100_000 - 483
    pass_through = [line for line in receipt["fee_lines"] if line["kind"] == "pass_through"]
    assert pass_through, "the decomposition must carry the pass-through line"
    assert pass_through[0]["sats"] == 483  # at cost, verbatim — no markup
    assert pass_through[0]["reason"] == "on-chain miner fee"


async def _check_fee_never_negative_net(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    rows_before = len(ledger.rows)
    balances_before = dict(ledger._balances)
    refused: FeeExceedsAmount | None = None
    try:
        await ledger.settle_transfer(
            leg=FeeLeg.PROVIDER_SPEND,
            amount_sats=50,
            from_principal_id=_USER,
            to_principal_id="provider-account",  # out tier: 50 + 2 sats > 50
        )
    except FeeExceedsAmount as exc:
        refused = exc
    assert refused is not None, "a transfer its fee exceeds must be refused, not settled"
    assert refused.leg is FeeLeg.PROVIDER_SPEND
    assert len(ledger.rows) == rows_before, "a refused transfer records nothing"
    assert ledger._balances == balances_before, "a refused transfer moves nothing"
    for row in ledger.rows:
        assert row["net_to_receiver_sats"] >= 0, "no settle ever nets a negative receiver"


async def _check_replay_is_one_fee(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    kwargs: dict[str, Any] = {
        "leg": FeeLeg.CONSOLIDATION,
        "amount_sats": 50_000,
        "from_principal_id": _SUBAGENT,
        "to_principal_id": _MAISTRO,
        "fee_key": "transfer-1",
    }
    first = await ledger.settle_transfer(**kwargs)
    rows_after_first = len(ledger.rows)
    second = await ledger.settle_transfer(**kwargs)
    assert second == first, "a replayed key returns the original receipt"
    assert len(ledger.rows) == rows_after_first, "a replay records nothing new"
    # An absent key is not dedupable: record unconditionally, the safe direction.
    await ledger.settle_transfer(**{**kwargs, "fee_key": None})
    await ledger.settle_transfer(**{**kwargs, "fee_key": None})
    assert len(ledger.rows) == rows_after_first + 2


async def _check_request_id_is_audit_only(ledger: MemoryConductorFeeLedger) -> None:
    _grant_chain(ledger, sats=100_000)
    rows_before = len(ledger.rows)
    one = await ledger.settle_transfer(
        leg=FeeLeg.CONSOLIDATION,
        amount_sats=50_000,
        from_principal_id=_SUBAGENT,
        to_principal_id=_MAISTRO,
        fee_key="t-a",
        request_id="req-9",
    )
    two = await ledger.settle_transfer(
        leg=FeeLeg.STABLE_SWAP,
        amount_sats=10_000,
        from_principal_id=_USER,
        to_principal_id=_USER,
        fee_key="t-b",
        request_id="req-9",
    )
    assert one["request_id"] == "req-9" and two["request_id"] == "req-9"
    assert len(ledger.rows) == rows_before + 2, "same request_id, both recorded"


_RULES = {
    "allocation-debits-zero": _check_allocation_debits_zero,
    "inbound-earning-debits-zero": _check_inbound_earning_debits_zero,
    "consolidation-debits-mild": _check_consolidation_debits_mild,
    "stable-swap-debits-mild": _check_stable_swap_debits_mild,
    "external-spend-debits-larger": _check_external_spend_debits_larger,
    "zero-cost-spend-keeps-explicit-zero-basis": _check_zero_cost_spend_keeps_explicit_zero_basis,
    "rates-advertised-before-commit": _check_rates_advertised_before_commit,
    "fee-equals-the-advertised-rate": _check_fee_equals_the_advertised_rate,
    "a-fee-never-a-hold": _check_a_fee_never_a_hold,
    "system-wallet-first-class": _check_system_wallet_first_class,
    "single-user-recycles-into-liquidity": _check_single_user_recycles,
    "pass-through-at-cost": _check_pass_through_at_cost,
    "fee-never-negative-net": _check_fee_never_negative_net,
    "replay-is-one-fee": _check_replay_is_one_fee,
    "request-id-is-audit-only": _check_request_id_is_audit_only,
}


def test_reference_adapter_matches_the_seam() -> None:
    """The reference adapter satisfies the runtime protocol check."""
    assert isinstance(MemoryConductorFeeLedger(), ConductorFeeLedger)


@pytest.mark.parametrize("rule", sorted(_RULES))
def test_conforming_single_user_adapter_passes_every_rule(rule: str) -> None:
    """A single-user deployment: every rule holds, the cut recycled."""
    asyncio.run(_RULES[rule](MemoryConductorFeeLedger(single_user=True)))


@pytest.mark.parametrize(
    "rule",
    sorted(r for r in _RULES if r != "single-user-recycles-into-liquidity"),
)
def test_conforming_multi_user_adapter_passes_the_other_rules(rule: str) -> None:
    """Cross-node deployments obey every rule; the cut stays the conductor's,
    and the receipt says so honestly."""
    asyncio.run(_RULES[rule](MemoryConductorFeeLedger(single_user=False)))


async def _multi_user_posture(ledger: MemoryConductorFeeLedger) -> None:
    # The recycle rule is the single-user posture's rule; the multi-user
    # adapter obeys every other rule and keeps the cut, honestly flagged.
    for rule in sorted(_RULES):
        if rule == "single-user-recycles-into-liquidity":
            continue
        await _RULES[rule](ledger)
    await _check_multi_user_keeps_the_cut(ledger)


def test_multi_user_posture_keeps_the_cut_and_stays_conforming() -> None:
    asyncio.run(_multi_user_posture(MemoryConductorFeeLedger(single_user=False)))


# --- deliberately broken adapters: each fails exactly the rule it names -----


class InboundTaxedLedger(MemoryConductorFeeLedger):
    """Violates `allocation-debits-zero`: the user's own chain is taxed."""

    def _tier_fee(self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int) -> int:
        if leg is FeeLeg.ALLOCATION:
            return self._schedule.rate_for(FeeTier.UP).fee_for(fee_basis_sats)
        return super()._tier_fee(leg, amount_sats, fee_basis_sats)


class IncomeTaxedLedger(MemoryConductorFeeLedger):
    """Violates `inbound-earning-debits-zero`: income is taxed at the door."""

    def _tier_fee(self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int) -> int:
        if leg is FeeLeg.INBOUND_EARNING:
            return self._schedule.rate_for(FeeTier.UP).fee_for(fee_basis_sats)
        return super()._tier_fee(leg, amount_sats, fee_basis_sats)


class FlatFeeLedger(MemoryConductorFeeLedger):
    """Violates `external-spend-debits-larger`: one rate for every tier —
    the spread that discourages waste is collapsed."""

    def _tier_fee(self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int) -> int:
        return self._schedule.rate_for(FeeTier.UP).fee_for(fee_basis_sats)


class OffScheduleLedger(MemoryConductorFeeLedger):
    """Violates `fee-equals-the-advertised-rate`: charges double what the
    node info advertises."""

    def _tier_fee(self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int) -> int:
        return super()._tier_fee(leg, amount_sats, fee_basis_sats) * 2


class FeeHiddenLedger(MemoryConductorFeeLedger):
    """Violates `rates-advertised-before-commit`: the out tier exists and is
    charged, but the advertisement omits it."""

    async def fee_schedule(self) -> dict[str, Any]:
        ad = self._schedule.advertisement()
        del ad["tiers"]["out"]  # the agent cannot see the larger tier coming
        return ad


class HoldingFeeLedger(MemoryConductorFeeLedger):
    """Violates `a-fee-never-a-hold`: the receipt claims the cut, the wallet
    never receives it — a pending hold wearing a settled receipt."""

    async def settle_transfer(self, **kwargs: Any) -> dict[str, Any]:
        receipt = await super().settle_transfer(**kwargs)
        if receipt["fee_sats"]:
            wallet_before = self.balance(self._system_wallet)
            self._balances[self._system_wallet] = wallet_before - receipt["fee_sats"]
            receipt["system_wallet_credit_sats"] = receipt["fee_sats"]  # still claimed
            receipt["pending"] = True
        return receipt


class BurnedFeeLedger(MemoryConductorFeeLedger):
    """Violates `system-wallet-first-class`: the cut is debited from the
    receiver and credited to no named principal."""

    async def settle_transfer(self, **kwargs: Any) -> dict[str, Any]:
        receipt = await super().settle_transfer(**kwargs)
        del receipt["system_wallet_principal_id"]
        return receipt


class NoRecycleLedger(MemoryConductorFeeLedger):
    """Violates `single-user-recycles-into-liquidity`: a single-user
    deployment keeps its own cut instead of recycling it."""

    async def settle_transfer(self, **kwargs: Any) -> dict[str, Any]:
        receipt = await super().settle_transfer(**kwargs)
        receipt["recycled_into_channel_liquidity"] = False
        return receipt


class MarkedUpPassThroughLedger(MemoryConductorFeeLedger):
    """Violates `pass-through-at-cost`: the miner fee rides with a markup."""

    async def settle_transfer(self, **kwargs: Any) -> dict[str, Any]:
        marked = dict(kwargs)
        marked["pass_through_sats"] = int(kwargs.get("pass_through_sats", 0) * 1.1)
        receipt = await super().settle_transfer(**marked)
        for line in receipt["fee_lines"]:
            if line["kind"] == "pass_through":
                line["sats"] = int(line["sats"] / 1.1)  # the line pretends at-cost
        return receipt


class NegativeNetLedger(MemoryConductorFeeLedger):
    """Violates `fee-never-negative-net`: settles a transfer its fee exceeds,
    leaving the receiver negative."""

    def _refuse_when_unpayable(
        self, *, leg: FeeLeg, amount_sats: int, fee_sats: int, pass_through_sats: int
    ) -> None:
        return None  # the guard is skipped, not obeyed


class DoubleChargeLedger(MemoryConductorFeeLedger):
    """Violates `replay-is-one-fee`: a replayed key bills again."""

    async def settle_transfer(self, **kwargs: Any) -> dict[str, Any]:
        kwargs = {**kwargs, "fee_key": None}  # every report is a fresh charge
        return await super().settle_transfer(**kwargs)


class RequestDedupeLedger(MemoryConductorFeeLedger):
    """Violates `request-id-is-audit-only`: dedupes on the audit field, so a
    retried report with the same X-Request-ID silently drops a fee."""

    async def settle_transfer(self, **kwargs: Any) -> dict[str, Any]:
        request_id = kwargs.get("request_id", "")
        if request_id and request_id in self._request_ids_seen:
            for receipt in self._receipts_by_key.values():
                if receipt["request_id"] == request_id:
                    return receipt
        return await super().settle_transfer(**kwargs)


_BROKEN_ADAPTERS = {
    InboundTaxedLedger: "allocation-debits-zero",
    IncomeTaxedLedger: "inbound-earning-debits-zero",
    FlatFeeLedger: "external-spend-debits-larger",
    OffScheduleLedger: "fee-equals-the-advertised-rate",
    FeeHiddenLedger: "rates-advertised-before-commit",
    HoldingFeeLedger: "a-fee-never-a-hold",
    BurnedFeeLedger: "system-wallet-first-class",
    NoRecycleLedger: "single-user-recycles-into-liquidity",
    MarkedUpPassThroughLedger: "pass-through-at-cost",
    NegativeNetLedger: "fee-never-negative-net",
    DoubleChargeLedger: "replay-is-one-fee",
    RequestDedupeLedger: "request-id-is-audit-only",
}


@pytest.mark.parametrize(
    "adapter_cls",
    sorted(_BROKEN_ADAPTERS, key=lambda cls: cls.__name__),
)
def test_broken_adapter_fails_the_rule_it_names(adapter_cls: type) -> None:
    """Each broken adapter must fail the rule it is named after — the same
    posture the coin-ledger conformance takes: the suite cannot pass
    vacuously because the conforming reference passes every rule and each
    broken one demonstrably does not."""
    broken_rule = _BROKEN_ADAPTERS[adapter_cls]
    # NoRecycle violates the single-user rule, so it must be wired single-user.
    ledger = adapter_cls(single_user=(adapter_cls is NoRecycleLedger))
    with pytest.raises(AssertionError):
        asyncio.run(_RULES[broken_rule](ledger))
