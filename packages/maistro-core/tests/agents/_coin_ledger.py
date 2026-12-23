"""The in-memory reference `CoinLedger` adapter and the wallet fixture.

The conformance suite (`test_coin_ledger_conformance.py`) drives its rules
against this adapter, and the balance-model unit tests
(`test_wallet_balance.py`) drive its arithmetic and concurrency against the
same class — one reference implementation, so the two files can never drift
apart about what "conforming" means. A downstream adapter (Stronghold's
PostgreSQL ledger) ports the rules, not this class.

Written the way a correct PostgreSQL adapter behaves — one row per charge, a
ledger-wide unique key over `charge_key` covering charges and wallet
movements alike, an audit column for `request_id` that no uniqueness touches,
and unconditional inserts when no key was given (Stronghold's ledger already
inserts unconditionally; a conforming one adds the unique key and nothing
else).

The wallet half keeps one frozen `PrincipalBalance` row per principal and
mutates only through `dataclasses.replace`, so every accepted movement writes
fresh rows with bumped versions; rows are computed whole and written whole,
with no await between the first write and the last — which is exactly what
the `transfer-atomic` rule pins.

The platform fee (#3087) rides `transfer`: an adapter constructed with a
`fee_policy` seeds the policy's collector as a chain root (the system
conductor wallet) and, inside the same atomic movement and under the same
`charge_key`, debits the sender the amount, credits the receiver the amount
minus the cut, and credits the collector the cut — classifying an unlabelled
transfer by allocation hierarchy (`wallet_transfer_leg`) and refusing one it
cannot classify. Every cut is one audit row (`fee_rows`) naming the
`charge_key`, the paying principal, the amount, the leg and the collector.
An adapter with no policy moves the full amount, as before.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from maistro.protocols.conductor_fee import (
    FeeExceedsAmount,
    FeeLeg,
    FeeQuote,
    PlatformFeePolicy,
    leg_tier,
    wallet_transfer_leg,
)
from maistro.types.wallet import (
    MICROCHIP_MAX,
    SYSTEM_CONDUCTOR_CAP_REF,
    PrincipalBalance,
    is_derived_cap_ref,
    require_allocation_shape,
    require_transfer_shape,
)

# The wallet fixture. The wallet conformance rules need a funded chain to
# carve from, and roots come from deposits — a Stronghold product surface the
# engine protocol deliberately does not mirror (ADR-120826-2711). So the suite
# pins the fixture at the factory: `make_ledger()` must return a ledger whose
# wallet already holds exactly these two principals. A factory that seeds
# nothing fails the wallet rules with that message, not with a confusing
# KeyError.
WALLET_ROOT_PRINCIPAL = "ledger-root-1"
WALLET_ROOT_CAP_REF = "cap:ledger-root-1"
WALLET_ROOT_BALANCE = 10_000
WALLET_SINK_PRINCIPAL = "ledger-sink-1"
WALLET_SINK_CAP_REF = "cap:ledger-root-1/sink"
WALLET_SINK_BALANCE = 2_000


class MemoryCoinLedger:
    """A conforming reference adapter: the contract, in-memory.

    The constructor seeds the canonical wallet fixture above; a unit test
    that needs other principals passes them as `extra_wallet_rows`. With a
    `fee_policy`, the adapter takes the platform fee on every transfer it
    accepts (#3087) and seeds the collector as the system wallet — a chain
    root under the platform cap, so `SystemWallet.from_balance` accepts it.
    """

    def __init__(
        self,
        extra_wallet_rows: dict[str, PrincipalBalance] | None = None,
        *,
        fee_policy: PlatformFeePolicy | None = None,
    ) -> None:
        self.rows: list[dict[str, Any]] = []
        self.by_key: dict[str, dict[str, Any]] = {}
        self.transfer_rows: list[dict[str, Any]] = []
        self.allocation_rows: list[dict[str, Any]] = []
        self.fee_rows: list[dict[str, Any]] = []
        self.fee_policy = fee_policy
        # The wallet fixture, plus any rows a unit test seeds by hand. The
        # wallet rules read the canonical root and sink through the protocol,
        # never through this dict.
        self.balances: dict[str, PrincipalBalance] = {
            WALLET_ROOT_PRINCIPAL: PrincipalBalance(
                principal_id=WALLET_ROOT_PRINCIPAL,
                balance_microchips=WALLET_ROOT_BALANCE,
                allocation_parent_id=None,
                cap_ref=WALLET_ROOT_CAP_REF,
                version=0,
            ),
            WALLET_SINK_PRINCIPAL: PrincipalBalance(
                principal_id=WALLET_SINK_PRINCIPAL,
                balance_microchips=WALLET_SINK_BALANCE,
                allocation_parent_id=WALLET_ROOT_PRINCIPAL,
                cap_ref=WALLET_SINK_CAP_REF,
                version=0,
            ),
        }
        if extra_wallet_rows:
            self.balances.update(extra_wallet_rows)
        if fee_policy is not None and fee_policy.collector_principal_id not in self.balances:
            # The system conductor wallet: a chain root under the platform
            # cap, opening at zero — revenue is whatever the fee rows sum to.
            self.balances[fee_policy.collector_principal_id] = PrincipalBalance(
                principal_id=fee_policy.collector_principal_id,
                balance_microchips=0,
                allocation_parent_id=None,
                cap_ref=SYSTEM_CONDUCTOR_CAP_REF,
                version=0,
            )

    def _quote_fee(
        self,
        sender: PrincipalBalance,
        recipient: PrincipalBalance,
        amount_microchips: int,
        fee_leg: FeeLeg | None,
    ) -> FeeQuote | None:
        """The cut this transfer carries, or `None` when no policy applies.

        Raises before anything moves: a lateral transfer the hierarchy cannot
        classify must name its leg (`ValueError`); a cut the amount cannot
        cover is refused (`FeeExceedsAmount`) — a refusal, never a hold.
        """
        if self.fee_policy is None:
            return None
        leg = fee_leg if fee_leg is not None else wallet_transfer_leg(sender, recipient)
        if leg is None:
            raise ValueError(
                f"a transfer from {sender.principal_id!r} to {recipient.principal_id!r} "
                "has no allocation hierarchy to classify; name its fee_leg"
            )
        quote = self.fee_policy.quote(leg, amount_microchips)
        if not quote.payable:
            raise FeeExceedsAmount(
                leg=leg, amount_sats=amount_microchips, fee_sats=quote.fee_sats, pass_through_sats=0
            )
        return quote

    async def charge_usage(
        self,
        *,
        charge_key: str | None,
        request_id: str = "",
        org_id: str = "",
        team_id: str = "",
        user_id: str = "",
        model_used: str = "",
        provider: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> dict[str, Any]:
        receipt: dict[str, Any] = {"charged_microchips": 7, "pricing_version": "v1"}
        if charge_key is not None:
            prior = self.by_key.get(charge_key)
            if prior is not None:
                # A retried report of one charge returns the original receipt
                # and records nothing new.
                return dict(prior)
            self.by_key[charge_key] = receipt
        self.rows.append(
            {
                "charge_key": charge_key,
                "request_id": request_id,
                "org_id": org_id,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            }
        )
        return dict(receipt)

    async def get_balance(self, principal_id: str) -> PrincipalBalance:
        try:
            return self.balances[principal_id]
        except KeyError:
            raise KeyError(f"unknown wallet principal: {principal_id!r}") from None

    async def _refuse_overflow(
        self,
        deltas: dict[str, int],
        *,
        to_principal_id: str,
        collector: PrincipalBalance | None,
        fee: int,
    ) -> None:
        """Refuse the movement (`ValueError`) before any write when one
        principal's aggregated net delta would overflow its row. Reads only —
        nothing has moved yet, so this stays on the refusal side of the
        `transfer-atomic` rule."""
        for pid, change in deltas.items():
            current = await self.get_balance(pid)
            after = current.balance_microchips + change
            if after <= MICROCHIP_MAX:
                continue
            if pid == to_principal_id:
                detail = (
                    f"recipient balance overflow: {pid!r} holds "
                    f"{current.balance_microchips}, receiving would exceed {MICROCHIP_MAX}"
                )
            elif collector is not None and pid == collector.principal_id:
                detail = (
                    f"collector balance overflow: {pid!r} holds "
                    f"{current.balance_microchips}, receiving {fee} would exceed {MICROCHIP_MAX}"
                )
            else:
                detail = (
                    f"balance overflow: {pid!r} holds {current.balance_microchips}, "
                    f"net change {change} would exceed {MICROCHIP_MAX}"
                )
            raise ValueError(detail)

    async def _write_deltas(self, deltas: dict[str, int]) -> None:
        """The movement's writes: one fresh row per distinct principal, its
        aggregated delta applied whole and the version bumped once. Reads
        never suspend, so no row is observed half-moved."""
        for pid, change in deltas.items():
            prior = await self.get_balance(pid)
            self.balances[pid] = replace(
                prior,
                balance_microchips=prior.balance_microchips + change,
                version=prior.version + 1,
            )

    async def _append_transfer_row(self, row: dict[str, Any]) -> None:
        self.transfer_rows.append(row)

    async def transfer(
        self,
        *,
        from_principal_id: str,
        to_principal_id: str,
        amount_microchips: int,
        charge_key: str | None,
        fee_leg: FeeLeg | None = None,
    ) -> dict[str, Any]:
        require_transfer_shape(from_principal_id, to_principal_id, amount_microchips)
        if charge_key is not None:
            prior = self.by_key.get(charge_key)
            if prior is not None:
                # A replayed movement returns the original receipt and moves
                # nothing more — one ledger-wide key namespace for charges and
                # transfers alike, and the fee rides inside it.
                return dict(prior)
        sender = await self.get_balance(from_principal_id)
        recipient = await self.get_balance(to_principal_id)
        # Every refusal — unclassifiable, unpayable, insolvent, overflowing —
        # happens before the first write, so a refused movement records no
        # fee and leaves every principal, collector included, as it stood.
        quote = self._quote_fee(sender, recipient, amount_microchips, fee_leg)
        fee = quote.fee_sats if quote is not None else 0
        collector = (
            await self.get_balance(quote.collector_principal_id) if quote is not None else None
        )
        if sender.balance_microchips < amount_microchips:
            raise ValueError(
                f"insufficient balance: {from_principal_id!r} holds "
                f"{sender.balance_microchips}, transfer needs {amount_microchips}"
            )
        # Aggregate the movement into per-principal net deltas before writing.
        # The collector may be the sender or the receiver itself — nothing in
        # validation or policy forbids that overlap — so three independent
        # balance writes would clobber an endpoint with a stale snapshot.
        # Summing deltas first keeps every overlapping role correct and the
        # ledger total conserved (sender pays gross, receiver nets the cut,
        # collector earns it, wherever those roles land).
        deltas: dict[str, int] = {}

        def _accrue(pid: str, change: int) -> None:
            deltas[pid] = deltas.get(pid, 0) + change

        _accrue(from_principal_id, -amount_microchips)
        _accrue(to_principal_id, amount_microchips - fee)
        if collector is not None and fee:
            _accrue(collector.principal_id, fee)

        await self._refuse_overflow(
            deltas, to_principal_id=to_principal_id, collector=collector, fee=fee
        )
        receipt: dict[str, Any] = {
            "transferred_microchips": amount_microchips,
            "from_balance_after_microchips": sender.balance_microchips
            + deltas.get(from_principal_id, 0),
            "to_balance_after_microchips": recipient.balance_microchips
            + deltas.get(to_principal_id, 0),
            "fee_sats": fee,
            "fee_leg": quote.leg.value if quote is not None else None,
            "fee_tier": quote.tier.value if quote is not None else None,
            "net_to_receiver_microchips": amount_microchips - fee,
            "collector_principal_id": (quote.collector_principal_id if quote is not None else None),
        }
        # Atomic write: no row is observed half-moved. Each distinct principal
        # gets exactly one write applying its aggregated delta, so an endpoint
        # that doubles as the collector keeps the full movement (gross minus
        # nothing, cut included) instead of being clobbered by a stale
        # snapshot.
        await self._write_deltas(deltas)
        await self._append_transfer_row(
            {
                "charge_key": charge_key,
                "from_principal_id": from_principal_id,
                "to_principal_id": to_principal_id,
                "amount_microchips": amount_microchips,
            }
        )
        if quote is not None:
            # The audit trail: every fee recorded under the movement's own
            # key, naming who paid, how much moved, which leg, and where the
            # cut went.
            self.fee_rows.append(
                {
                    "charge_key": charge_key,
                    "principal_id": from_principal_id,
                    "to_principal_id": to_principal_id,
                    "amount_microchips": amount_microchips,
                    "leg": quote.leg.value,
                    "tier": leg_tier(quote.leg).value,
                    "fee_sats": fee,
                    "collector_principal_id": quote.collector_principal_id,
                }
            )
        if charge_key is not None:
            self.by_key[charge_key] = receipt
        return dict(receipt)

    async def allocate(
        self,
        *,
        parent_principal_id: str,
        child_principal_id: str,
        amount_microchips: int,
        cap_ref: str,
    ) -> PrincipalBalance:
        require_allocation_shape(
            parent_principal_id, child_principal_id, amount_microchips, cap_ref
        )
        prior_grant = next(
            (row for row in self.allocation_rows if row["child"] == child_principal_id),
            None,
        )
        if prior_grant is not None:
            if (
                prior_grant["parent"] == parent_principal_id
                and prior_grant["cap_ref"] == cap_ref
                and prior_grant["amount_microchips"] == amount_microchips
            ):
                # The grant replayed: same child, same facts — one grant, not
                # a second debit. The child's balance may have moved since
                # (it may have spent); return its row as it now stands.
                return await self.get_balance(child_principal_id)
            raise ValueError(
                f"principal {child_principal_id!r} is already committed to a "
                "different grant; a child id is one grant's identity"
            )
        if child_principal_id in self.balances:
            raise ValueError(
                f"principal {child_principal_id!r} already exists without a "
                "recorded grant; a child id is one grant's identity"
            )
        parent = await self.get_balance(parent_principal_id)
        if parent.cap_ref is None:
            raise ValueError(f"{parent_principal_id!r} carries no authority chain to grant from")
        if not is_derived_cap_ref(cap_ref, parent.cap_ref):
            raise ValueError(
                f"cap_ref {cap_ref!r} does not derive from the parent's "
                f"{parent.cap_ref!r}; authority can only be granted, never "
                "exceed what the granter holds"
            )
        if parent.balance_microchips < amount_microchips:
            raise ValueError(
                f"insufficient balance: {parent_principal_id!r} holds "
                f"{parent.balance_microchips}, allocation needs {amount_microchips}"
            )
        # Atomic write: no await between the parent's debit and the child's
        # mint.
        self.balances[parent_principal_id] = replace(
            parent,
            balance_microchips=parent.balance_microchips - amount_microchips,
            version=parent.version + 1,
        )
        child = PrincipalBalance(
            principal_id=child_principal_id,
            balance_microchips=amount_microchips,
            allocation_parent_id=parent_principal_id,
            cap_ref=cap_ref,
            version=0,
        )
        self.balances[child_principal_id] = child
        self.allocation_rows.append(
            {
                "parent": parent_principal_id,
                "child": child_principal_id,
                "amount_microchips": amount_microchips,
                "cap_ref": cap_ref,
            }
        )
        return child
