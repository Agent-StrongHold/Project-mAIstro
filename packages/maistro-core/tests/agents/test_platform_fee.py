"""The platform fee, conformed (#3087: transaction fee → system conductor wallet).

Epic #2889's last slice: one configurable fee policy applied to every wallet
operation, its revenue accumulating in the system conductor wallet, taken
atomically with the movement it prices, and readable and withdrawable by an
operator under an admin signature. The contract lives in the module docstrings
of `maistro.protocols.conductor_fee` (the policy, the quote, the hierarchy
classifier and the `PlatformFeeLedger` seam) and of `maistro.protocols.coins`
(the `fee_leg` a `transfer` carries). These tests are the executable half, in
the posture of `test_coin_ledger_conformance.py` beside this file and
`tests/protocols/test_conductor_fee_conformance.py`: a *conforming reference
adapter* must pass every rule, and deliberately broken adapters must fail the
specific rules they violate, so the suite cannot pass vacuously.

**One commercial ledger, two seams.** The reference adapter,
`MemoryPlatformFeeLedger`, is the coin-ledger reference (`_coin_ledger.
MemoryCoinLedger`) with the revenue half added: one object that is both a
`CoinLedger` and a `PlatformFeeLedger`, because ADR-120826-2711 decision 1
allows one money ledger, and the system wallet's balance must be the very
`CoinLedger` row the fee rows sum to — not a parallel tally beside it.

**Reconciliation with the slice text.** The slice was cut before the owner's
tier decision on #2893 was recorded ("free in, mild up, larger out"), and
read literally ("1% on all wallet operations", "basis points, min/max") it
would tax a user funding their own chain. The decision governs: the policy
*configures* the owner's three-tier schedule (`PlatformFeePolicy` wraps a
`ConductorFeeSchedule`), "applied to all operations" means every operation is
classified and priced — and the in legs stay at zero under any floor; a basis
point is 100 ppm (`basis_points_to_ppm`), so "1%" is one number in both
vocabularies. `charge_usage` moves no balance (`maistro.protocols.coins`) and
so carries no fee; the engine still owns no money here.

The rules, named:

- `fee-atomic-with-operation` — the cut moves inside the transfer under its
  own `charge_key`: sender -amount, receiver +(amount - fee), collector +fee,
  conserved across the three; a replayed key replays the receipt and credits
  nothing again; a refused transfer — insolvent, unknown endpoint, lateral
  with no leg — records no fee and leaves every row as it stood.
- `fees-accumulate-in-system-wallet` — the system wallet is the canonical
  chain-root principal, readable through both seams, and its balance is
  exactly the sum of the fee rows.
- `in-legs-stay-free-under-platform-policy` — a transfer down the chain nets
  exactly its amount whatever floor or rate the policy carries.
- `policy-prices-every-priced-leg` — up and out legs price at their own
  configured tiers through the policy, clamps included; the adapter charges
  exactly what the engine's quote said it would.
- `revenue-reconciles-with-fee-rows` — `platform_revenue` totals equal the
  fee rows and the collector's balance, before and after a withdrawal, and
  reporting moves nothing.
- `withdrawal-requires-admin` — without a verified admin signature nothing
  moves; with one the wallet is debited exactly the amount, value leaves the
  ledger, no fee row is written (a treasury move is not a fee leg), and the
  withdrawal replays once under its key.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

from maistro.protocols import CoinLedger, PlatformFeeLedger, PrincipalWallet
from maistro.protocols.conductor_fee import (
    BASIS_POINT_PPM,
    ConductorFeeSchedule,
    FeeExceedsAmount,
    FeeLeg,
    FeeQuote,
    FeeTier,
    FeeTierRate,
    PlatformFeePolicy,
    basis_points_to_ppm,
    wallet_transfer_leg,
)
from maistro.types.wallet import (
    SYSTEM_CONDUCTOR_CAP_REF,
    SYSTEM_CONDUCTOR_PRINCIPAL_ID,
    AdminAuthorization,
    PrincipalBalance,
    SystemWallet,
)

from ._coin_ledger import (
    WALLET_ROOT_CAP_REF,
    WALLET_ROOT_PRINCIPAL,
    WALLET_SINK_PRINCIPAL,
    MemoryCoinLedger,
)

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]

_COLLECTOR = SYSTEM_CONDUCTOR_PRINCIPAL_ID
_ADMIN = "admin-1"
_ADMIN_SIGNATURE = "sig-admin-1"
_COLD_WALLET = "cold-wallet-1"
_MAISTRO = "platform-maistro"


def conformance_policy() -> PlatformFeePolicy:
    """The policy the conformance rules run against: 1% up, 2% out, a 50-sat
    floor and a 400-sat ceiling, so a wrong tier cannot hide behind equal
    rates, a floor-ignoring adapter cannot hide behind zero clamps, and an
    adapter that taxes the in legs cannot hide behind a zero floor."""
    return PlatformFeePolicy.from_basis_points(
        up_bps=100, out_bps=200, min_fee_sats=50, max_fee_sats=400, version="platform-1"
    )


class MemoryPlatformFeeLedger(MemoryCoinLedger):
    """A conforming reference adapter for both seams: the contract, in-memory.

    Written the way a correct commercial adapter behaves: the collector is a
    real `CoinLedger` row the fee rows sum to; the revenue report is derived
    from those rows, never kept as a second tally; a withdrawal is authorized
    against an operator registry *before* anything else, including the
    replay check, so a replay never answers an unauthorized caller; and the
    admin's signature is verified, never stored or echoed.
    """

    def __init__(
        self,
        *,
        policy: PlatformFeePolicy | None = None,
        signatures: dict[str, str] | None = None,
        extra_wallet_rows: dict[str, PrincipalBalance] | None = None,
    ) -> None:
        super().__init__(extra_wallet_rows, fee_policy=policy)
        self._signatures = {_ADMIN: _ADMIN_SIGNATURE} if signatures is None else signatures
        self.withdrawal_rows: list[dict[str, Any]] = []
        self._withdrawals_by_key: dict[str, dict[str, Any]] = {}

    def _collector_id(self) -> str:
        if self.fee_policy is None:
            raise ValueError("no platform fee policy is configured on this ledger")
        return self.fee_policy.collector_principal_id

    async def system_wallet(self) -> SystemWallet:
        return SystemWallet.from_balance(await self.get_balance(self._collector_id()))

    async def platform_revenue(self) -> dict[str, Any]:
        collector = self._collector_id()
        by_tier = {tier.value: 0 for tier in FeeTier}
        by_leg: dict[str, int] = {}
        for row in self.fee_rows:
            by_tier[row["tier"]] += row["fee_sats"]
            by_leg[row["leg"]] = by_leg.get(row["leg"], 0) + row["fee_sats"]
        withdrawn = sum(row["withdrawn_microchips"] for row in self.withdrawal_rows)
        wallet = await self.get_balance(collector)
        return {
            "collector_principal_id": collector,
            "total_fee_sats": sum(row["fee_sats"] for row in self.fee_rows),
            "fee_count": len(self.fee_rows),
            "by_tier": by_tier,
            "by_leg": by_leg,
            "balance_microchips": wallet.balance_microchips,
            "withdrawn_microchips": withdrawn,
            "schedule_version": self.fee_policy.schedule.version
            if self.fee_policy is not None
            else "",
        }

    def _verify_admin(self, authorization: AdminAuthorization) -> str:
        """The adapter's half of `withdrawal-requires-admin`: the operator
        registry and the signature check are the commercial product's."""
        if self._signatures.get(authorization.admin_principal_id) != authorization.signature:
            raise PermissionError(
                "withdrawing platform revenue requires a verified admin signature; "
                f"{authorization.admin_principal_id!r} is not a recognized admin or did not sign"
            )
        return authorization.admin_principal_id

    async def withdraw_platform_revenue(
        self,
        *,
        amount_microchips: int,
        to_principal_id: str,
        withdrawal_key: str | None = None,
        admin_authorization: AdminAuthorization,
    ) -> dict[str, Any]:
        authorized_by = self._verify_admin(admin_authorization)
        if withdrawal_key is not None and withdrawal_key in self._withdrawals_by_key:
            return dict(self._withdrawals_by_key[withdrawal_key])
        if type(amount_microchips) is not int or amount_microchips <= 0:
            raise ValueError("amount_microchips must be a positive integer")
        if not isinstance(to_principal_id, str) or not to_principal_id.strip():
            raise ValueError("to_principal_id must name the cold wallet")
        collector = self._collector_id()
        wallet = await self.get_balance(collector)
        if wallet.balance_microchips < amount_microchips:
            raise ValueError(
                f"insufficient platform revenue: the system wallet holds "
                f"{wallet.balance_microchips}, withdrawal needs {amount_microchips}"
            )
        receipt: dict[str, Any] = {
            "withdrawn_microchips": amount_microchips,
            "system_wallet_balance_after_microchips": wallet.balance_microchips - amount_microchips,
            "to_principal_id": to_principal_id,
            "collector_principal_id": collector,
            "authorized_by": authorized_by,
            "withdrawal_key": withdrawal_key,
        }
        # Value leaves the ledger for cold storage: the wallet is debited and
        # no principal is credited. No fee row — a treasury move is not a leg.
        self.balances[collector] = replace(
            wallet,
            balance_microchips=wallet.balance_microchips - amount_microchips,
            version=wallet.version + 1,
        )
        self.withdrawal_rows.append(dict(receipt))
        if withdrawal_key is not None:
            self._withdrawals_by_key[withdrawal_key] = receipt
        return dict(receipt)


def _admin(signature: str = _ADMIN_SIGNATURE, principal: str = _ADMIN) -> AdminAuthorization:
    return AdminAuthorization(admin_principal_id=principal, signature=signature)


async def _balance(ledger: Any, principal_id: str) -> int:
    return (await ledger.get_balance(principal_id)).balance_microchips


async def _ledger_total(ledger: Any) -> int:
    return sum(row.balance_microchips for row in ledger.balances.values())


async def _fund_maistro(ledger: Any, *, sats: int = 5_000) -> None:
    """Carve the conformance maistro out of the fixture root: its transfers
    up to the root consolidate (up tier), down to a child fund (free), and
    sideways to the sink are lateral (the caller must name the leg)."""
    await ledger.allocate(
        parent_principal_id=WALLET_ROOT_PRINCIPAL,
        child_principal_id=_MAISTRO,
        amount_microchips=sats,
        cap_ref=f"{WALLET_ROOT_CAP_REF}/maistro",
    )


# ---------------------------------------------------------------------------
# The conformance rules. Each probe asserts one rule; a violation raises
# AssertionError whose message starts with the rule's name.
# ---------------------------------------------------------------------------


def _expected_fee(ledger: Any, leg: FeeLeg, amount: int) -> int:
    """The engine's quote is the oracle: a conforming adapter charges exactly it."""
    quote: FeeQuote = ledger.fee_policy.quote(leg, amount)
    return quote.fee_sats


async def _probe_collector_may_double_as_endpoint(ledger: Any) -> None:
    """The collector principal is not forbidden from also being a transfer's
    sender or receiver — nothing in validation or policy blocks that overlap —
    so a conforming adapter must apply one aggregated net delta per principal.
    An adapter that writes the collector leg as a separate balance update from
    a pre-transfer snapshot clobbers the endpoint leg (the receiver's credit
    collapses to just the fee, or the sender's debit vanishes) and breaks
    ledger conservation."""
    await _fund_maistro(ledger)
    total_before = await _ledger_total(ledger)
    maistro_before = await _balance(ledger, _MAISTRO)
    collector_before = await _balance(ledger, _COLLECTOR)
    sink_before = await _balance(ledger, WALLET_SINK_PRINCIPAL)

    # Receiver doubles as collector: the endpoint credit and the fee credit
    # land on the same principal in one movement, so its net change is the
    # full gross amount — the cut it pays itself never leaves its balance.
    fee_up = _expected_fee(ledger, FeeLeg.CONSOLIDATION, 1_000)
    up = await ledger.transfer(
        from_principal_id=_MAISTRO,
        to_principal_id=_COLLECTOR,
        amount_microchips=1_000,
        charge_key="collector-as-receiver",
        fee_leg=FeeLeg.CONSOLIDATION,
    )
    assert up["fee_sats"] == fee_up
    assert await _balance(ledger, _MAISTRO) == maistro_before - 1_000
    assert await _balance(ledger, _COLLECTOR) == collector_before + 1_000, (
        "collector-may-double-as-endpoint: the receiver-as-collector did not "
        "hold its full credit; an endpoint leg was clobbered by the collector leg"
    )
    assert up["to_balance_after_microchips"] == await _balance(ledger, _COLLECTOR)

    # Sender doubles as collector: the gross debit and the fee credit land on
    # the same principal in one movement, so its net change is exactly the
    # fee it collected on its own outbound payment.
    fee_out = _expected_fee(ledger, FeeLeg.PROVIDER_SPEND, 1_000)
    out = await ledger.transfer(
        from_principal_id=_COLLECTOR,
        to_principal_id=WALLET_SINK_PRINCIPAL,
        amount_microchips=1_000,
        charge_key="collector-as-sender",
        fee_leg=FeeLeg.PROVIDER_SPEND,
    )
    assert out["fee_sats"] == fee_out
    assert await _balance(ledger, WALLET_SINK_PRINCIPAL) == sink_before + 1_000 - fee_out
    assert await _balance(ledger, _COLLECTOR) == (collector_before + 1_000 - 1_000 + fee_out), (
        "collector-may-double-as-endpoint: the sender-as-collector did not net "
        "its debit against the fee it collected"
    )
    assert out["from_balance_after_microchips"] == await _balance(ledger, _COLLECTOR)

    # Conservation: overlapping roles never create or destroy microchips.
    assert await _ledger_total(ledger) == total_before, (
        "collector-may-double-as-endpoint: overlapping roles broke ledger conservation"
    )


async def _probe_fee_atomic_with_operation(ledger: Any) -> None:
    await _fund_maistro(ledger)
    maistro_before = await _balance(ledger, _MAISTRO)
    root_before = await _balance(ledger, WALLET_ROOT_PRINCIPAL)
    collector_before = await _balance(ledger, _COLLECTOR)
    total_before = await _ledger_total(ledger)
    fee = _expected_fee(ledger, FeeLeg.CONSOLIDATION, 1_000)

    receipt = await ledger.transfer(
        from_principal_id=_MAISTRO,
        to_principal_id=WALLET_ROOT_PRINCIPAL,
        amount_microchips=1_000,
        charge_key="fee-atomic-1",
    )
    assert receipt["fee_sats"] == fee and receipt["net_to_receiver_microchips"] == 1_000 - fee, (
        "fee-atomic-with-operation: the receipt does not name the engine's quote for the leg"
    )
    assert receipt["collector_principal_id"] == _COLLECTOR, (
        "fee-atomic-with-operation: the receipt does not name the collector the cut went to"
    )
    assert await _balance(ledger, _MAISTRO) == maistro_before - 1_000, (
        "fee-atomic-with-operation: the sender did not pay exactly the gross amount"
    )
    assert await _balance(ledger, WALLET_ROOT_PRINCIPAL) == root_before + 1_000 - fee, (
        "fee-atomic-with-operation: the receiver did not net exactly the amount minus the cut"
    )
    assert await _balance(ledger, _COLLECTOR) == collector_before + fee, (
        "fee-atomic-with-operation: the collector was not credited the cut in the same movement"
    )
    assert await _ledger_total(ledger) == total_before, (
        "fee-atomic-with-operation: sender, receiver and collector did not conserve microchips"
    )
    rows_after_one = len(ledger.fee_rows)
    assert rows_after_one == 1 and ledger.fee_rows[0]["charge_key"] == "fee-atomic-1", (
        "fee-atomic-with-operation: the fee row is not recorded under the movement's own key"
    )

    replay = await ledger.transfer(
        from_principal_id=_MAISTRO,
        to_principal_id=WALLET_ROOT_PRINCIPAL,
        amount_microchips=1_000,
        charge_key="fee-atomic-1",
    )
    assert replay == receipt, (
        "fee-atomic-with-operation: a replayed key returned a different receipt than the movement"
    )
    assert await _balance(ledger, _COLLECTOR) == collector_before + fee, (
        "fee-atomic-with-operation: a replayed key credited the cut a second time"
    )
    assert await _balance(ledger, _MAISTRO) == maistro_before - 1_000, (
        "fee-atomic-with-operation: a replayed key moved the payer's money a second time"
    )
    assert len(ledger.fee_rows) == rows_after_one, (
        "fee-atomic-with-operation: a replayed key wrote a second fee row"
    )

    # Every refusal records no fee and moves nothing: insolvent, unknown
    # endpoint, lateral with no named leg.
    maistro_now = await _balance(ledger, _MAISTRO)
    refusals: list[tuple[type[Exception], dict[str, Any]]] = [
        (
            ValueError,
            {
                "from_principal_id": _MAISTRO,
                "to_principal_id": WALLET_ROOT_PRINCIPAL,
                "amount_microchips": maistro_now + 1,
                "charge_key": "fee-atomic-overdraft",
            },
        ),
        (
            KeyError,
            {
                "from_principal_id": _MAISTRO,
                "to_principal_id": "platform-nobody",
                "amount_microchips": 100,
                "charge_key": "fee-atomic-missing",
            },
        ),
        (
            ValueError,
            {
                "from_principal_id": _MAISTRO,
                "to_principal_id": WALLET_SINK_PRINCIPAL,
                "amount_microchips": 100,
                "charge_key": "fee-atomic-lateral",
            },
        ),
    ]
    for expected, kwargs in refusals:
        before = (
            await _balance(ledger, _MAISTRO),
            await _balance(ledger, _COLLECTOR),
            len(ledger.fee_rows),
        )
        try:
            await ledger.transfer(**kwargs)
        except expected:
            pass
        else:
            raise AssertionError(
                f"fee-atomic-with-operation: a transfer that must be refused ({expected.__name__}: "
                f"{kwargs['charge_key']}) was accepted"
            )
        after = (
            await _balance(ledger, _MAISTRO),
            await _balance(ledger, _COLLECTOR),
            len(ledger.fee_rows),
        )
        assert after == before, (
            f"fee-atomic-with-operation: the refused transfer {kwargs['charge_key']!r} moved money "
            "or recorded a fee; a movement that cannot complete must not half-happen"
        )


async def _probe_fees_accumulate_in_system_wallet(ledger: Any) -> None:
    await _fund_maistro(ledger)
    wallet = await ledger.system_wallet()
    assert wallet.snapshot.principal_id == _COLLECTOR and wallet.balance_microchips == 0, (
        "fees-accumulate-in-system-wallet: the system wallet is not the canonical principal at zero"
    )
    for i in range(5):
        await ledger.transfer(
            from_principal_id=_MAISTRO,
            to_principal_id=WALLET_ROOT_PRINCIPAL,
            amount_microchips=1_000,
            charge_key=f"accumulate-{i}",
        )
    recorded = sum(row["fee_sats"] for row in ledger.fee_rows)
    assert recorded > 0, "fees-accumulate-in-system-wallet: five priced transfers recorded no cut"
    wallet_after = await ledger.system_wallet()
    assert wallet_after.balance_microchips == recorded, (
        "fees-accumulate-in-system-wallet: the system wallet's balance is not the sum of the fee rows"
    )
    assert wallet_after.version > wallet.version, (
        "fees-accumulate-in-system-wallet: credited fees left the wallet row's version unmoved"
    )
    # The same row, read through the other seam, is a chain root under the
    # platform cap — never a row on some user's chain.
    row = await ledger.get_balance(_COLLECTOR)
    assert row.allocation_parent_id is None and row.cap_ref == SYSTEM_CONDUCTOR_CAP_REF, (
        "fees-accumulate-in-system-wallet: the collector is not a chain root under the platform cap"
    )
    assert row.balance_microchips == wallet_after.balance_microchips, (
        "fees-accumulate-in-system-wallet: the two seams disagree about the system wallet's balance"
    )


async def _probe_in_legs_stay_free_under_platform_policy(ledger: Any) -> None:
    await _fund_maistro(ledger)
    assert ledger.fee_policy.min_fee_sats > 0, (
        "in-legs-stay-free-under-platform-policy: the fixture policy carries no floor, so the "
        "probe cannot tell a floor-respecting adapter from one that taxes the in legs"
    )
    root_before = await _balance(ledger, WALLET_ROOT_PRINCIPAL)
    maistro_before = await _balance(ledger, _MAISTRO)
    collector_before = await _balance(ledger, _COLLECTOR)
    receipt = await ledger.transfer(
        from_principal_id=WALLET_ROOT_PRINCIPAL,
        to_principal_id=_MAISTRO,
        amount_microchips=1_000,
        charge_key="in-leg-1",
    )
    assert receipt["fee_leg"] == FeeLeg.ALLOCATION.value, (
        "in-legs-stay-free-under-platform-policy: a transfer down the chain was not classified as funding"
    )
    assert receipt["fee_sats"] == 0 and receipt["net_to_receiver_microchips"] == 1_000, (
        "in-legs-stay-free-under-platform-policy: a transfer down the chain was taxed"
    )
    assert await _balance(ledger, _MAISTRO) == maistro_before + 1_000, (
        "in-legs-stay-free-under-platform-policy: funding a child did not credit exactly the amount"
    )
    assert await _balance(ledger, WALLET_ROOT_PRINCIPAL) == root_before - 1_000, (
        "in-legs-stay-free-under-platform-policy: funding a child cost the parent more than the amount"
    )
    assert await _balance(ledger, _COLLECTOR) == collector_before, (
        "in-legs-stay-free-under-platform-policy: an allocation-direction transfer credited the collector"
    )


async def _probe_policy_prices_every_priced_leg(ledger: Any) -> None:
    await _fund_maistro(ledger, sats=9_000)
    up_fee = _expected_fee(ledger, FeeLeg.CONSOLIDATION, 4_000)
    out_fee = _expected_fee(ledger, FeeLeg.PROVIDER_SPEND, 4_000)
    assert up_fee != out_fee, (
        "policy-prices-every-priced-leg: the fixture policy prices the up and out tiers alike "
        "at this amount, so the probe cannot tell a tier-blind adapter from a conforming one"
    )
    up = await ledger.transfer(
        from_principal_id=_MAISTRO,
        to_principal_id=WALLET_ROOT_PRINCIPAL,
        amount_microchips=4_000,
        charge_key="priced-up",
    )
    out = await ledger.transfer(
        from_principal_id=_MAISTRO,
        to_principal_id=WALLET_SINK_PRINCIPAL,
        amount_microchips=4_000,
        charge_key="priced-out",
        fee_leg=FeeLeg.PROVIDER_SPEND,
    )
    assert up["fee_sats"] == up_fee and up["fee_tier"] == FeeTier.UP.value, (
        "policy-prices-every-priced-leg: the up leg did not price at the policy's up quote"
    )
    assert out["fee_sats"] == out_fee and out["fee_tier"] == FeeTier.OUT.value, (
        "policy-prices-every-priced-leg: the out leg did not price at the policy's out quote; "
        "the adapter did not charge exactly what the engine's quote said it would"
    )


async def _probe_revenue_reconciles_with_fee_rows(ledger: Any) -> None:
    await _fund_maistro(ledger)
    await ledger.transfer(
        from_principal_id=_MAISTRO,
        to_principal_id=WALLET_ROOT_PRINCIPAL,
        amount_microchips=1_000,
        charge_key="rev-up",
    )
    await ledger.transfer(
        from_principal_id=_MAISTRO,
        to_principal_id=WALLET_SINK_PRINCIPAL,
        amount_microchips=1_000,
        charge_key="rev-out",
        fee_leg=FeeLeg.PROVIDER_SPEND,
    )
    rows_total = sum(row["fee_sats"] for row in ledger.fee_rows)
    total_before = await _ledger_total(ledger)
    report = await ledger.platform_revenue()
    assert report["total_fee_sats"] == rows_total and report["fee_count"] == len(ledger.fee_rows), (
        "revenue-reconciles-with-fee-rows: the reported revenue is not the sum of the fee rows"
    )
    assert report["by_tier"]["up"] == _expected_fee(ledger, FeeLeg.CONSOLIDATION, 1_000) and report[
        "by_tier"
    ]["out"] == _expected_fee(ledger, FeeLeg.PROVIDER_SPEND, 1_000), (
        "revenue-reconciles-with-fee-rows: the per-tier cut does not match the legs recorded"
    )
    assert report["collector_principal_id"] == _COLLECTOR, (
        "revenue-reconciles-with-fee-rows: the report does not name the collector"
    )
    assert report["schedule_version"] == ledger.fee_policy.schedule.version, (
        "revenue-reconciles-with-fee-rows: the report does not name the schedule that priced the cuts"
    )
    assert report["withdrawn_microchips"] == 0 and report["balance_microchips"] == rows_total, (
        "revenue-reconciles-with-fee-rows: with no withdrawals the balance is not the fee total"
    )
    assert await _ledger_total(ledger) == total_before, (
        "revenue-reconciles-with-fee-rows: reporting moved money"
    )

    withdrawn = 40
    await ledger.withdraw_platform_revenue(
        amount_microchips=withdrawn,
        to_principal_id=_COLD_WALLET,
        withdrawal_key="rev-withdraw",
        admin_authorization=_admin(),
    )
    after = await ledger.platform_revenue()
    assert after["total_fee_sats"] == rows_total and after["withdrawn_microchips"] == withdrawn, (
        "revenue-reconciles-with-fee-rows: a withdrawal changed the fee total or was not reported"
    )
    assert (
        after["balance_microchips"] == rows_total - withdrawn == await _balance(ledger, _COLLECTOR)
    ), (
        "revenue-reconciles-with-fee-rows: the reported balance is not revenue minus withdrawals "
        "and not the collector's actual balance"
    )


async def _probe_withdrawal_requires_admin(ledger: Any) -> None:
    await _fund_maistro(ledger, sats=9_000)
    for i in range(4):
        await ledger.transfer(
            from_principal_id=_MAISTRO,
            to_principal_id=WALLET_ROOT_PRINCIPAL,
            amount_microchips=2_000,
            charge_key=f"withdraw-funds-{i}",
        )
    wallet_before = await _balance(ledger, _COLLECTOR)
    assert wallet_before >= 200, (
        "withdrawal-requires-admin: the fixture funded too little revenue to withdraw from"
    )
    fee_rows_before = len(ledger.fee_rows)
    for unauthorized in (_admin(signature="forged"), _admin(principal="nobody")):
        try:
            await ledger.withdraw_platform_revenue(
                amount_microchips=10,
                to_principal_id=_COLD_WALLET,
                withdrawal_key="withdraw-forged",
                admin_authorization=unauthorized,
            )
        except PermissionError:
            pass
        else:
            raise AssertionError(
                "withdrawal-requires-admin: a withdrawal without a verified admin signature moved money"
            )
    assert await _balance(ledger, _COLLECTOR) == wallet_before, (
        "withdrawal-requires-admin: an unauthorized withdrawal debited the system wallet"
    )
    assert ledger.withdrawal_rows == [] and len(ledger.fee_rows) == fee_rows_before, (
        "withdrawal-requires-admin: an unauthorized withdrawal was recorded"
    )

    total_before = await _ledger_total(ledger)
    receipt = await ledger.withdraw_platform_revenue(
        amount_microchips=100,
        to_principal_id=_COLD_WALLET,
        withdrawal_key="withdraw-1",
        admin_authorization=_admin(),
    )
    assert receipt["withdrawn_microchips"] == 100 and receipt["authorized_by"] == _ADMIN, (
        "withdrawal-requires-admin: the receipt does not name the amount or the authorizing admin"
    )
    assert _ADMIN_SIGNATURE not in str(receipt), (
        "withdrawal-requires-admin: the admin's signature leaked into a receipt"
    )
    assert await _balance(ledger, _COLLECTOR) == wallet_before - 100, (
        "withdrawal-requires-admin: the wallet was not debited exactly the withdrawn amount"
    )
    assert await _ledger_total(ledger) == total_before - 100, (
        "withdrawal-requires-admin: value did not leave the ledger exactly; a withdrawal to cold "
        "storage credits no principal"
    )
    assert len(ledger.fee_rows) == fee_rows_before, (
        "withdrawal-requires-admin: a withdrawal wrote a fee row; a treasury move is not a fee leg"
    )
    replay = await ledger.withdraw_platform_revenue(
        amount_microchips=100,
        to_principal_id=_COLD_WALLET,
        withdrawal_key="withdraw-1",
        admin_authorization=_admin(),
    )
    assert replay == receipt and await _balance(ledger, _COLLECTOR) == wallet_before - 100, (
        "withdrawal-requires-admin: a replayed withdrawal key moved money a second time"
    )
    held = await _balance(ledger, _COLLECTOR)
    try:
        await ledger.withdraw_platform_revenue(
            amount_microchips=held + 1,
            to_principal_id=_COLD_WALLET,
            withdrawal_key="withdraw-over",
            admin_authorization=_admin(),
        )
    except ValueError:
        pass
    else:
        raise AssertionError(
            "withdrawal-requires-admin: a withdrawal larger than the wallet's balance was accepted"
        )
    assert await _balance(ledger, _COLLECTOR) == held, (
        "withdrawal-requires-admin: a refused withdrawal changed the balance"
    )
    # Unkeyed withdrawals have no identity to replay: they move unconditionally.
    for _ in range(2):
        await ledger.withdraw_platform_revenue(
            amount_microchips=10,
            to_principal_id=_COLD_WALLET,
            withdrawal_key=None,
            admin_authorization=_admin(),
        )
    assert await _balance(ledger, _COLLECTOR) == held - 20, (
        "withdrawal-requires-admin: an unkeyed withdrawal was suppressed"
    )


#: Every rule a conforming adapter passes, with the probe that gives it teeth.
CONFORMANCE_RULES: tuple[tuple[str, Callable[[Any], Awaitable[None]]], ...] = (
    ("collector-may-double-as-endpoint", _probe_collector_may_double_as_endpoint),
    ("fee-atomic-with-operation", _probe_fee_atomic_with_operation),
    ("fees-accumulate-in-system-wallet", _probe_fees_accumulate_in_system_wallet),
    ("in-legs-stay-free-under-platform-policy", _probe_in_legs_stay_free_under_platform_policy),
    ("policy-prices-every-priced-leg", _probe_policy_prices_every_priced_leg),
    ("revenue-reconciles-with-fee-rows", _probe_revenue_reconciles_with_fee_rows),
    ("withdrawal-requires-admin", _probe_withdrawal_requires_admin),
)


def make_ledger() -> MemoryPlatformFeeLedger:
    """The conformance factory: the reference adapter under the fixture policy."""
    return MemoryPlatformFeeLedger(policy=conformance_policy())


async def run_platform_fee_conformance(
    make: Callable[[], Any], *, rules: tuple[str, ...] = tuple(n for n, _ in CONFORMANCE_RULES)
) -> list[str]:
    """The names of the rules `make()`'s adapter violates; empty means it conforms.

    Each rule runs against a fresh ledger, so a violation in one rule cannot
    mask another. `rules` narrows the run, for a broken adapter that is only
    well-formed enough to exercise some of them.
    """
    violated: list[str] = []
    for name, probe in CONFORMANCE_RULES:
        if name not in rules:
            continue
        try:
            await probe(make())
        except AssertionError as exc:
            message = str(exc)
            violated.append(message.split(":")[0] if message.startswith(name) else name)
    return violated


# ---------------------------------------------------------------------------
# Deliberately broken adapters: each must fail the rules it names.
# ---------------------------------------------------------------------------


class BooksTheCutOnARefusal(MemoryPlatformFeeLedger):
    """Credits the collector first and refunds nothing when the transfer is
    then refused — a fee recorded for a movement that never happened."""

    async def transfer(self, **kwargs: Any) -> dict[str, Any]:
        try:
            return await super().transfer(**kwargs)
        except (ValueError, KeyError):
            sender = await self.get_balance(kwargs["from_principal_id"])
            leg = kwargs.get("fee_leg") or wallet_transfer_leg(
                sender,
                PrincipalBalance(
                    principal_id=kwargs["to_principal_id"],
                    balance_microchips=0,
                    allocation_parent_id=WALLET_ROOT_PRINCIPAL
                    if kwargs["to_principal_id"] == WALLET_SINK_PRINCIPAL
                    else None,
                ),
            )
            if leg is not None:
                fee = self.fee_policy.quote(leg, kwargs["amount_microchips"]).fee_sats
                collector = await self.get_balance(self._collector_id())
                self.balances[collector.principal_id] = replace(
                    collector, balance_microchips=collector.balance_microchips + fee
                )
            raise


class RecreditsTheCutOnReplay(MemoryPlatformFeeLedger):
    """Honors the key for the payer and the receiver but credits the cut
    again on every replayed report."""

    async def transfer(self, **kwargs: Any) -> dict[str, Any]:
        key = kwargs.get("charge_key")
        prior = self.by_key.get(key) if key is not None else None
        if prior is not None and prior["fee_sats"]:
            collector = await self.get_balance(self._collector_id())
            self.balances[collector.principal_id] = replace(
                collector,
                balance_microchips=collector.balance_microchips + prior["fee_sats"],
                version=collector.version + 1,
            )
        return await super().transfer(**kwargs)


class KeepsNoFeeRows(MemoryPlatformFeeLedger):
    """Moves the cut correctly but writes no audit trail; the revenue report
    is derived from rows that do not exist."""

    async def transfer(self, **kwargs: Any) -> dict[str, Any]:
        receipt = await super().transfer(**kwargs)
        self.fee_rows.clear()
        return receipt


class TaxesTheInLeg(MemoryPlatformFeeLedger):
    """Applies the floor to allocation-direction transfers: funding your own
    chain costs the minimum cut."""

    def _quote_fee(
        self,
        sender: PrincipalBalance,
        recipient: PrincipalBalance,
        amount_microchips: int,
        fee_leg: FeeLeg | None,
    ) -> FeeQuote | None:
        quote = super()._quote_fee(sender, recipient, amount_microchips, fee_leg)
        if quote is not None and quote.tier is FeeTier.IN:
            fee = max(quote.fee_sats, self.fee_policy.min_fee_sats)
            return replace(quote, fee_sats=fee, net_to_receiver_sats=amount_microchips - fee)
        return quote


class PricesTheOutLegAtTheUpTier(MemoryPlatformFeeLedger):
    """One rate for everything that prices: the external-spend margin and the
    consolidation spread collapse into the milder tier."""

    def _quote_fee(
        self,
        sender: PrincipalBalance,
        recipient: PrincipalBalance,
        amount_microchips: int,
        fee_leg: FeeLeg | None,
    ) -> FeeQuote | None:
        quote = super()._quote_fee(sender, recipient, amount_microchips, fee_leg)
        if quote is not None and quote.tier is FeeTier.OUT:
            fee = self.fee_policy.fee_for_leg(FeeLeg.CONSOLIDATION, amount_microchips)
            return replace(quote, fee_sats=fee, net_to_receiver_sats=amount_microchips - fee)
        return quote


class WithdrawsOnSaySo(MemoryPlatformFeeLedger):
    """Any authorization is accepted: the admin registry and the signature
    check are skipped."""

    def _verify_admin(self, authorization: AdminAuthorization) -> str:
        return authorization.admin_principal_id


class OverreportsRevenue(MemoryPlatformFeeLedger):
    """The report is a tally kept beside the rows, and it drifted."""

    async def platform_revenue(self) -> dict[str, Any]:
        report = await super().platform_revenue()
        report["total_fee_sats"] += 1
        return report


class TestPlatformFeeConformance:
    async def test_the_reference_adapter_conforms(self) -> None:
        assert await run_platform_fee_conformance(make_ledger) == []

    async def test_the_reference_adapter_is_one_ledger_across_both_seams(self) -> None:
        """ADR-120826-2711 decision 1: one commercial ledger. The same object
        is the `CoinLedger` the fee rides and the `PlatformFeeLedger` the
        operator reads — never two tallies of the same cut."""
        ledger = make_ledger()
        assert isinstance(ledger, CoinLedger)
        assert isinstance(ledger, PlatformFeeLedger)
        # The coin-ledger reference alone is not a platform fee ledger, and a
        # bare CoinLedger is not upgraded by the seam being declared.
        assert not isinstance(MemoryCoinLedger(), PlatformFeeLedger)

        class RevenueOnly:
            async def system_wallet(self) -> SystemWallet:
                raise NotImplementedError

            async def platform_revenue(self) -> dict[str, Any]:
                raise NotImplementedError

            async def withdraw_platform_revenue(self, **kwargs: Any) -> dict[str, Any]:
                raise NotImplementedError

        assert isinstance(RevenueOnly(), PlatformFeeLedger)
        assert not isinstance(RevenueOnly(), CoinLedger)

    @pytest.mark.parametrize(
        ("adapter_cls", "must_fail"),
        [
            (BooksTheCutOnARefusal, ["fee-atomic-with-operation"]),
            (RecreditsTheCutOnReplay, ["fee-atomic-with-operation"]),
            (
                KeepsNoFeeRows,
                [
                    "fee-atomic-with-operation",
                    "fees-accumulate-in-system-wallet",
                    "revenue-reconciles-with-fee-rows",
                ],
            ),
            (TaxesTheInLeg, ["in-legs-stay-free-under-platform-policy"]),
            (PricesTheOutLegAtTheUpTier, ["policy-prices-every-priced-leg"]),
            (WithdrawsOnSaySo, ["withdrawal-requires-admin"]),
            (OverreportsRevenue, ["revenue-reconciles-with-fee-rows"]),
        ],
    )
    async def test_a_broken_adapter_fails_the_rules_it_names(
        self, adapter_cls: type, must_fail: list[str]
    ) -> None:
        """Every broken adapter fails exactly the rules it was built to break
        — no more, so a failure here is the twist and not the fixture, and no
        less, so the rule it names has teeth."""
        assert await run_platform_fee_conformance(make_ledger) == []
        violated = await run_platform_fee_conformance(
            lambda: adapter_cls(policy=conformance_policy())
        )
        assert violated == must_fail, (
            f"{adapter_cls.__name__} was expected to violate exactly {must_fail} "
            f"but violated {violated}"
        )


# ---------------------------------------------------------------------------
# The engine-owned half: the policy, the quote, the classifier, the types.
# ---------------------------------------------------------------------------


class TestThePolicyConfiguresTheOwnersTierTable:
    def test_a_basis_point_is_a_hundred_ppm(self) -> None:
        assert BASIS_POINT_PPM == 100
        assert basis_points_to_ppm(100) == 10_000  # "1%" in both vocabularies
        assert basis_points_to_ppm(0) == 0
        for bad in (-1, 1.0, True):  # type: ignore[arg-type]
            with pytest.raises(ValueError, match="nonnegative integer"):
                basis_points_to_ppm(bad)  # type: ignore[arg-type]

    def test_from_basis_points_sets_the_up_and_out_rates_and_leaves_in_at_zero(self) -> None:
        policy = PlatformFeePolicy.from_basis_points(up_bps=100, out_bps=250, version="v-9")
        assert policy.schedule.up_tier == FeeTierRate(ppm=10_000)
        assert policy.schedule.out_tier == FeeTierRate(ppm=25_000)
        assert policy.schedule.in_tier == FeeTierRate()
        assert policy.collector_principal_id == SYSTEM_CONDUCTOR_PRINCIPAL_ID
        assert policy.schedule.version == "v-9"
        # The owner's table is intact underneath: a configured schedule still
        # refuses an in tier that prices.
        with pytest.raises(ValueError, match="in_tier must be zero"):
            ConductorFeeSchedule(in_tier=FeeTierRate(ppm=1))

    def test_the_floor_and_ceiling_clamp_only_the_legs_that_price(self) -> None:
        policy = PlatformFeePolicy.from_basis_points(
            up_bps=100, out_bps=200, min_fee_sats=50, max_fee_sats=400
        )
        # 1% of 1_000 is 10, under the floor: the floor holds.
        assert policy.fee_for_leg(FeeLeg.CONSOLIDATION, 1_000) == 50
        # 1% of 100_000 is 1_000, over the ceiling: the ceiling holds.
        assert policy.fee_for_leg(FeeLeg.CONSOLIDATION, 100_000) == 400
        # In between, the schedule's own arithmetic holds.
        assert policy.fee_for_leg(FeeLeg.CONSOLIDATION, 20_000) == 200
        # The out tier prices by its own rate through the same clamps.
        assert policy.fee_for_leg(FeeLeg.PROVIDER_SPEND, 4_000) == 80
        # The in legs are outside the clamps: a 50-sat floor does not turn
        # "free in" into "50 sats in".
        for leg in (FeeLeg.ALLOCATION, FeeLeg.INBOUND_EARNING, FeeLeg.LIGHTNING_DEPOSIT):
            assert policy.fee_for_leg(leg, 1_000) == 0, leg
            assert policy.fee_for_leg(leg, 100_000) == 0, leg
        # A fee basis prices the ppm leg without pricing the fee itself.
        assert policy.fee_for_leg(FeeLeg.PROVIDER_SPEND, 4_080, fee_basis_sats=4_000) == 80

    def test_the_zero_policy_is_the_honest_default(self) -> None:
        policy = PlatformFeePolicy()
        assert policy.schedule == ConductorFeeSchedule()
        assert policy.min_fee_sats == 0 and policy.max_fee_sats is None
        for leg in FeeLeg:
            assert policy.fee_for_leg(leg, 123_456) == 0, leg

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"collector_principal_id": "  "}, "collector_principal_id"),
            ({"min_fee_sats": -1}, "min_fee_sats"),
            ({"min_fee_sats": 1.5}, "min_fee_sats"),
            ({"max_fee_sats": -1}, "max_fee_sats"),
            ({"max_fee_sats": 1.5}, "max_fee_sats"),
            ({"min_fee_sats": 50, "max_fee_sats": 49}, "must not be below"),
        ],
    )
    def test_an_impossible_policy_is_refused(self, kwargs: dict[str, Any], match: str) -> None:
        with pytest.raises(ValueError, match=match):
            PlatformFeePolicy(**kwargs)

    def test_the_quote_names_what_the_settlement_will_do(self) -> None:
        policy = PlatformFeePolicy.from_basis_points(
            up_bps=100, min_fee_sats=50, collector_principal_id="platform-7", version="q-1"
        )
        quote = policy.quote(FeeLeg.CONSOLIDATION, 1_000)
        assert isinstance(quote, FeeQuote)
        assert (quote.leg, quote.tier) == (FeeLeg.CONSOLIDATION, FeeTier.UP)
        assert (quote.amount_sats, quote.fee_sats, quote.net_to_receiver_sats) == (1_000, 50, 950)
        assert quote.collector_principal_id == "platform-7" and quote.schedule_version == "q-1"
        assert quote.payable

    def test_a_floor_the_amount_cannot_cover_makes_the_quote_unpayable_not_smaller(self) -> None:
        """A 50-sat floor against a 10-sat transfer does not shrink the
        transfer or settle a negative receiver: it makes the movement
        unpayable, which an adapter refuses with nothing recorded."""
        policy = PlatformFeePolicy.from_basis_points(up_bps=100, min_fee_sats=50)
        quote = policy.quote(FeeLeg.CONSOLIDATION, 10)
        assert quote.fee_sats == 50 and not quote.payable
        # The in leg on the same amount is free and payable — the floor
        # never made funding a chain impossible.
        assert policy.quote(FeeLeg.ALLOCATION, 10).payable

    def test_the_advertisement_carries_the_policy_over_the_schedule(self) -> None:
        policy = PlatformFeePolicy.from_basis_points(
            up_bps=100, out_bps=200, min_fee_sats=50, max_fee_sats=400, version="adv-1"
        )
        ad = policy.advertisement()
        assert ad["fee_schedule_version"] == "adv-1"
        assert ad["tiers"]["up"] == {"base_sats": 0, "ppm": 10_000}
        assert ad["legs"]["provider_spend"] == "out"
        assert (ad["min_fee_sats"], ad["max_fee_sats"]) == (50, 400)
        assert ad["collector_principal_id"] == SYSTEM_CONDUCTOR_PRINCIPAL_ID


class TestTheHierarchyClassifiesATransfer:
    def _row(self, principal_id: str, parent: str | None, cap_ref: str) -> PrincipalBalance:
        return PrincipalBalance(
            principal_id=principal_id,
            balance_microchips=1,
            allocation_parent_id=parent,
            cap_ref=cap_ref,
        )

    def test_up_consolidates_down_funds_and_lateral_is_not_guessed(self) -> None:
        root = self._row("user", None, "cap:user")
        maistro = self._row("maistro", "user", "cap:user/maistro")
        subagent = self._row("sub", "maistro", "cap:user/maistro/sub")
        assert wallet_transfer_leg(subagent, maistro) is FeeLeg.CONSOLIDATION
        assert wallet_transfer_leg(maistro, root) is FeeLeg.CONSOLIDATION
        assert wallet_transfer_leg(maistro, subagent) is FeeLeg.ALLOCATION
        assert wallet_transfer_leg(root, maistro) is FeeLeg.ALLOCATION
        # Siblings share an ancestor but no hierarchy: not classifiable.
        assert (
            wallet_transfer_leg(subagent, self._row("sub2", "maistro", "cap:user/maistro/sub2"))
            is None
        )
        # Another chain entirely: not classifiable.
        assert wallet_transfer_leg(subagent, self._row("stranger", None, "cap:other")) is None
        # The system wallet, a root that allocates nothing, classifies nowhere:
        # its outbound treasury moves are not fee-priced transfers.
        system = self._row(SYSTEM_CONDUCTOR_PRINCIPAL_ID, None, SYSTEM_CONDUCTOR_CAP_REF)
        assert wallet_transfer_leg(system, maistro) is None
        assert wallet_transfer_leg(maistro, system) is None


class TestTheSystemWalletIsATypedPrincipal:
    def _system_row(self, **overrides: Any) -> PrincipalBalance:
        fields: dict[str, Any] = {
            "principal_id": SYSTEM_CONDUCTOR_PRINCIPAL_ID,
            "balance_microchips": 250,
            "allocation_parent_id": None,
            "cap_ref": SYSTEM_CONDUCTOR_CAP_REF,
            "version": 3,
        }
        fields.update(overrides)
        return PrincipalBalance(**fields)

    def test_the_canonical_root_row_reads_as_the_system_wallet(self) -> None:
        wallet = SystemWallet.from_balance(self._system_row())
        assert wallet.balance_microchips == 250 and wallet.version == 3
        assert wallet.snapshot.principal_id == SYSTEM_CONDUCTOR_PRINCIPAL_ID
        assert SystemWallet(snapshot=self._system_row()) == wallet

    @pytest.mark.parametrize(
        ("overrides", "match"),
        [
            ({"principal_id": "user-1"}, "canonical principal"),
            ({"allocation_parent_id": "user-1"}, "chain root"),
            ({"cap_ref": "cap:user/maistro"}, "platform-operations cap ref"),
        ],
    )
    def test_a_row_that_is_not_the_system_wallet_is_refused(
        self, overrides: dict[str, Any], match: str
    ) -> None:
        """Platform revenue read off a user's row would be someone's balance
        mistaken for the platform's — the type makes that unrepresentable."""
        with pytest.raises(ValueError, match=match):
            SystemWallet.from_balance(self._system_row(**overrides))

    def test_an_admin_authorization_names_the_admin_and_carries_a_signature(self) -> None:
        auth = AdminAuthorization(admin_principal_id=_ADMIN, signature=_ADMIN_SIGNATURE)
        assert (auth.admin_principal_id, auth.signature) == (_ADMIN, _ADMIN_SIGNATURE)
        with pytest.raises(ValueError, match="admin_principal_id"):
            AdminAuthorization(admin_principal_id=" ", signature="sig")
        with pytest.raises(ValueError, match="non-blank signature"):
            AdminAuthorization(admin_principal_id=_ADMIN, signature="  ")


# ---------------------------------------------------------------------------
# Acceptance: the slice's five checkboxes, each driven through the seams.
# ---------------------------------------------------------------------------


class TestTheSliceAcceptance:
    async def test_one_configured_policy_prices_every_wallet_operation(self) -> None:
        """AC: a configurable fee policy (bps, min, max) applied to all wallet
        operations. One policy; every transfer classified and priced by it —
        free down the chain, the floor up it, the out rate across the boundary
        — and an operation the policy cannot classify is refused, not skipped."""
        ledger = make_ledger()
        await _fund_maistro(ledger)
        root_before = await _balance(ledger, WALLET_ROOT_PRINCIPAL)

        down = await ledger.transfer(
            from_principal_id=WALLET_ROOT_PRINCIPAL,
            to_principal_id=_MAISTRO,
            amount_microchips=1_000,
            charge_key="ac-down",
        )
        up = await ledger.transfer(
            from_principal_id=_MAISTRO,
            to_principal_id=WALLET_ROOT_PRINCIPAL,
            amount_microchips=1_000,
            charge_key="ac-up",
        )
        out = await ledger.transfer(
            from_principal_id=_MAISTRO,
            to_principal_id=WALLET_SINK_PRINCIPAL,
            amount_microchips=4_000,
            charge_key="ac-out",
            fee_leg=FeeLeg.PEER_RELAY,
        )
        policy = conformance_policy()
        assert (
            (down["fee_sats"], up["fee_sats"], out["fee_sats"])
            == (
                policy.quote(FeeLeg.ALLOCATION, 1_000).fee_sats,
                policy.quote(FeeLeg.CONSOLIDATION, 1_000).fee_sats,
                policy.quote(FeeLeg.PEER_RELAY, 4_000).fee_sats,
            )
            == (0, 50, 80)
        )
        with pytest.raises(ValueError, match="name its fee_leg"):
            await ledger.transfer(
                from_principal_id=_MAISTRO,
                to_principal_id=WALLET_SINK_PRINCIPAL,
                amount_microchips=100,
                charge_key="ac-unclassified",
            )
        # Nothing moved for the refused operation: the root's balance is the
        # fixture minus the 1_000 it funded, plus the 950 it consolidated back.
        assert await _balance(ledger, WALLET_ROOT_PRINCIPAL) == root_before - 1_000 + 950
        assert {row["leg"] for row in ledger.fee_rows} == {
            "allocation",
            "consolidation",
            "peer_relay",
        }

    async def test_fees_accumulate_in_the_system_conductor_principal(self) -> None:
        """AC: fees accumulate in the `system-conductor` principal balance —
        the one balance the operator reads, equal to every cut recorded."""
        ledger = make_ledger()
        await _fund_maistro(ledger)
        for i in range(3):
            await ledger.transfer(
                from_principal_id=_MAISTRO,
                to_principal_id=WALLET_ROOT_PRINCIPAL,
                amount_microchips=1_000,
                charge_key=f"acc-{i}",
            )
        wallet = await ledger.system_wallet()
        assert wallet.snapshot.principal_id == "system-conductor"
        assert wallet.balance_microchips == 150 == sum(r["fee_sats"] for r in ledger.fee_rows)
        assert await _balance(ledger, "system-conductor") == 150

    async def test_fee_collection_is_atomic_with_the_operation_under_its_key(self) -> None:
        """AC: atomic with the operation, same `charge_key` scope. The fee has
        no key of its own to drift from the transfer's; one namespace covers
        the charge path too, so a key is one unit of work whichever seam
        banked it."""
        ledger = make_ledger()
        await _fund_maistro(ledger)
        receipt = await ledger.transfer(
            from_principal_id=_MAISTRO,
            to_principal_id=WALLET_ROOT_PRINCIPAL,
            amount_microchips=1_000,
            charge_key="run-42",
        )
        assert receipt["fee_sats"] == 50
        # The same key reported through the charge path is the same unit of
        # work: the ledger answers with the one receipt it banked and records
        # nothing new — the cut is not re-taken beside the movement.
        again = await ledger.charge_usage(
            charge_key="run-42",
            request_id="req-1",
            org_id="o",
            team_id="t",
            user_id="u",
            model_used="m",
            provider="p",
            input_tokens=1,
            output_tokens=1,
        )
        assert again == receipt and len(ledger.rows) == 0 and len(ledger.fee_rows) == 1
        assert await _balance(ledger, _COLLECTOR) == 50

    async def test_an_operator_reads_revenue_and_withdraws_under_an_admin_signature(self) -> None:
        """AC: the operator can query platform revenue and withdraw to a cold
        wallet under an admin signature."""
        ledger = make_ledger()
        await _fund_maistro(ledger)
        await ledger.transfer(
            from_principal_id=_MAISTRO,
            to_principal_id=WALLET_ROOT_PRINCIPAL,
            amount_microchips=2_000,
            charge_key="ops-1",
        )
        report = await ledger.platform_revenue()
        assert report["total_fee_sats"] == 50 and report["balance_microchips"] == 50
        wallet = await ledger.system_wallet()
        assert (
            wallet.balance_microchips == 50 and wallet.snapshot.cap_ref == SYSTEM_CONDUCTOR_CAP_REF
        )

        with pytest.raises(PermissionError, match="verified admin signature"):
            await ledger.withdraw_platform_revenue(
                amount_microchips=20,
                to_principal_id=_COLD_WALLET,
                withdrawal_key="ops-w1",
                admin_authorization=_admin(signature="not-the-signature"),
            )
        receipt = await ledger.withdraw_platform_revenue(
            amount_microchips=20,
            to_principal_id=_COLD_WALLET,
            withdrawal_key="ops-w1",
            admin_authorization=_admin(),
        )
        assert (receipt["withdrawn_microchips"], receipt["to_principal_id"]) == (20, _COLD_WALLET)
        after = await ledger.system_wallet()
        assert after.balance_microchips == 30 and after.version > wallet.version
        report_after = await ledger.platform_revenue()
        assert (report_after["total_fee_sats"], report_after["withdrawn_microchips"]) == (50, 20)

    async def test_a_hundred_transfers_at_one_percent_land_the_expected_total(self) -> None:
        """AC: 100 transfers with a 1% fee → the system wallet receives the
        expected total. Priced on the up leg, where the owner's table puts a
        cut; the same hundred transfers down the chain would land zero."""
        one_percent = PlatformFeePolicy.from_basis_points(up_bps=100, out_bps=100)
        ledger = MemoryPlatformFeeLedger(
            policy=one_percent,
            extra_wallet_rows={
                "platform-user-1": PrincipalBalance(
                    principal_id="platform-user-1",
                    balance_microchips=200_000,
                    allocation_parent_id=None,
                    cap_ref="cap:platform-user",
                )
            },
        )
        await ledger.allocate(
            parent_principal_id="platform-user-1",
            child_principal_id="platform-rich-maistro",
            amount_microchips=150_000,
            cap_ref="cap:platform-user/maistro",
        )
        total_before = await _ledger_total(ledger)
        for i in range(100):
            receipt = await ledger.transfer(
                from_principal_id="platform-rich-maistro",
                to_principal_id="platform-user-1",
                amount_microchips=1_000,
                charge_key=f"percent-{i}",
            )
            assert receipt["fee_sats"] == 10, i
        wallet = await ledger.system_wallet()
        assert wallet.balance_microchips == 1_000  # 100 transfers x 1% of 1_000
        assert wallet.balance_microchips == sum(r["fee_sats"] for r in ledger.fee_rows)
        assert len(ledger.fee_rows) == 100
        assert await _balance(ledger, "platform-rich-maistro") == 50_000
        assert await _balance(ledger, "platform-user-1") == 50_000 + 99_000
        # The ledger conserved every microchip across the hundred movements.
        assert await _ledger_total(ledger) == total_before

        # The same hundred, funding a child each time: free in, as decided.
        down = MemoryPlatformFeeLedger(policy=one_percent)
        await _fund_maistro(down, sats=100_000 // 100)
        for i in range(100):
            receipt = await down.transfer(
                from_principal_id=WALLET_ROOT_PRINCIPAL,
                to_principal_id=_MAISTRO,
                amount_microchips=10,
                charge_key=f"down-{i}",
            )
            assert receipt["fee_sats"] == 0, i
        assert (await down.system_wallet()).balance_microchips == 0


class TestTheFeeRidesTheAttenuatedViewAndTheUnconfiguredLedger:
    async def test_the_view_names_the_leg_for_the_principal_making_the_movement(self) -> None:
        """A subagent consolidating up through its own wallet view pays the up
        tier; a lateral send must name its leg, as the raw seam requires."""
        ledger = make_ledger()
        await _fund_maistro(ledger)
        maistro = PrincipalWallet(ledger, _MAISTRO)
        up = await maistro.transfer(WALLET_ROOT_PRINCIPAL, 1_000, charge_key="view-up")
        assert up["fee_sats"] == 50 and up["fee_leg"] == "consolidation"
        out = await maistro.transfer(
            WALLET_SINK_PRINCIPAL, 1_000, charge_key="view-out", fee_leg=FeeLeg.PROVIDER_SPEND
        )
        assert out["fee_sats"] == 50 and out["fee_tier"] == "out"  # 2% of 1_000 = 20, floored
        with pytest.raises(ValueError, match="name its fee_leg"):
            await maistro.transfer(WALLET_SINK_PRINCIPAL, 1_000, charge_key="view-lateral")

    async def test_a_floor_the_transfer_cannot_cover_is_refused_with_nothing_recorded(self) -> None:
        """`fee-never-negative-net` under a platform floor: a 50-sat floor
        against a 10-sat consolidation is not shrunk to fit and never settles
        a negative receiver — the movement is refused, nothing moves, no fee
        row is written, and the key the refusal carried is not banked."""
        ledger = make_ledger()
        await _fund_maistro(ledger)
        maistro_before = await _balance(ledger, _MAISTRO)
        with pytest.raises(FeeExceedsAmount, match="cannot cover its fee"):
            await ledger.transfer(
                from_principal_id=_MAISTRO,
                to_principal_id=WALLET_ROOT_PRINCIPAL,
                amount_microchips=10,
                charge_key="unpayable-1",
            )
        assert await _balance(ledger, _MAISTRO) == maistro_before
        assert await _balance(ledger, _COLLECTOR) == 0
        assert ledger.fee_rows == []
        # A refusal banks no key: a later payable movement under the same key
        # is a movement, not a replay of nothing.
        receipt = await ledger.transfer(
            from_principal_id=_MAISTRO,
            to_principal_id=WALLET_ROOT_PRINCIPAL,
            amount_microchips=1_000,
            charge_key="unpayable-1",
        )
        assert receipt["fee_sats"] == 50 and await _balance(ledger, _COLLECTOR) == 50

    async def test_an_unconfigured_adapter_moves_the_full_amount_and_reports_no_fee(self) -> None:
        """The policy is the adapter's configuration: with none, a `fee_leg`
        is accepted and nothing is priced — the coin contract as it stood."""
        ledger = MemoryCoinLedger()
        receipt = await ledger.transfer(
            from_principal_id=WALLET_ROOT_PRINCIPAL,
            to_principal_id=WALLET_SINK_PRINCIPAL,
            amount_microchips=1_000,
            charge_key=None,
            fee_leg=FeeLeg.PROVIDER_SPEND,
        )
        assert receipt["fee_sats"] == 0 and receipt["collector_principal_id"] is None
        assert receipt["to_balance_after_microchips"] == 3_000
        assert await _balance(ledger, WALLET_SINK_PRINCIPAL) == 3_000
        assert ledger.fee_rows == []
        with pytest.raises(KeyError):
            await ledger.get_balance(_COLLECTOR)
