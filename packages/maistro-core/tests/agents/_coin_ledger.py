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
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from maistro.types.wallet import (
    PrincipalBalance,
    is_derived_cap_ref,
    require_allocation_shape,
    require_transfer_shape,
    MICROCHIP_MAX,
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
    that needs other principals passes them as `extra_wallet_rows`.
    """

    def __init__(self, extra_wallet_rows: dict[str, PrincipalBalance] | None = None) -> None:
        self.rows: list[dict[str, Any]] = []
        self.by_key: dict[str, dict[str, Any]] = {}
        self.transfer_rows: list[dict[str, Any]] = []
        self.allocation_rows: list[dict[str, Any]] = []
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

    async def transfer(
        self,
        *,
        from_principal_id: str,
        to_principal_id: str,
        amount_microchips: int,
        charge_key: str | None,
    ) -> dict[str, Any]:
        require_transfer_shape(from_principal_id, to_principal_id, amount_microchips)
        if charge_key is not None:
            prior = self.by_key.get(charge_key)
            if prior is not None:
                # A replayed movement returns the original receipt and moves
                # nothing more — one ledger-wide key namespace for charges and
                # transfers alike.
                return dict(prior)
        sender = await self.get_balance(from_principal_id)
        recipient = await self.get_balance(to_principal_id)
        if sender.balance_microchips < amount_microchips:
            raise ValueError(
                f"insufficient balance: {from_principal_id!r} holds "
                f"{sender.balance_microchips}, transfer needs {amount_microchips}"
            )
        recipient_after = recipient.balance_microchips + amount_microchips
        if recipient_after > MICROCHIP_MAX:
            raise ValueError(
                f"recipient balance overflow: {to_principal_id!r} holds "
                f"{recipient.balance_microchips}, receiving {amount_microchips} "
                f"would exceed {MICROCHIP_MAX}"
            )
        receipt: dict[str, Any] = {
            "transferred_microchips": amount_microchips,
            "from_balance_after_microchips": sender.balance_microchips - amount_microchips,
            "to_balance_after_microchips": recipient_after,
        }
        # Atomic write: no await between the first row and the last.
        self.balances[from_principal_id] = replace(
            sender,
            balance_microchips=sender.balance_microchips - amount_microchips,
            version=sender.version + 1,
        )
        self.balances[to_principal_id] = replace(
            recipient,
            balance_microchips=recipient.balance_microchips + amount_microchips,
            version=recipient.version + 1,
        )
        self.transfer_rows.append(
            {
                "charge_key": charge_key,
                "from_principal_id": from_principal_id,
                "to_principal_id": to_principal_id,
                "amount_microchips": amount_microchips,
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
