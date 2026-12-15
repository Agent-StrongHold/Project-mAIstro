"""The conductor transaction fee contract (#2893): every send/receive through
a maistro takes a cut to the system conductor wallet.

The owner's three-tier decision (recorded on #2893, 2026-12-14, final
revision): **free in, mild up, larger out**. Putting value into the system is
never taxed — allocation down the user's chain and any inbound earning debit
zero, so a maistro keeps every sat a customer pays it. Consolidating value up
the hierarchy (and swapping crypto to stables) debits the mild tier, because
the conductor does real work per hop. Crossing the external boundary to spend
— provider compute (#2891) or a peer-conductor relay — debits the larger tier.
The spread between mild and larger is the conductor's margin, the
exchange-spread model: spending costs more than earning pays, so waste is
discouraged by construction.

**Where the implementation lives.** Like the coin-ledger seam
(`maistro.protocols.coins`, ADR-100826-c0e1) and the exchange seam
(#2891), this is a protocol declaration plus engine-owned policy evidence:
every implementation is an adapter owned by the commercial product
(ADR-120826-2711), which owns money state. What the engine owns here is the
tier policy — which leg of a transfer takes which tier — and the tariff
arithmetic, as pure evidence no money movement depends on. The executable
rules live in the conformance suite
(`packages/maistro-core/tests/protocols/test_conductor_fee_conformance.py`),
which a downstream adapter ports into its own suite, the same way the coin
contract is ported.

**The tier policy, once** (`LEG_TIERS` is the executable form):

- **in — free (0).** `ALLOCATION` (user → maistro → subagent funding) and
  `INBOUND_EARNING` (customer / bounty / pay-per-query → maistro). The system
  never taxes income, whoever is putting value in. Native-rail deposits are
  free too: `LIGHTNING_DEPOSIT` credits exactly the sent amount, and
  `ONCHAIN_BTC_DEPOSIT` passes the miner fee through at cost as its own line —
  zero markup, the system never profits on a cost someone else charges.
- **up — mild.** `CONSOLIDATION` (subagent → maistro, maistro → user) and
  `STABLE_SWAP` (user crypto → user stables): the conductor consolidates,
  routes, and swaps — real work per hop — but stays low so settling is never
  discouraged. `FIAT_DEPOSIT` also prices at the mild tier: bank and card
  rails carry fiat conversion risk, and the owner prices that at the published
  mild spread; the card processor's fee rides separately, at cost.
- **out — larger.** `PROVIDER_SPEND` (maistro → provider compute) and
  `PEER_RELAY` (conductor → peer conductor): value leaving the conductor pays
  the exchange margin, either direction across the boundary costs the same.

**The rules the contract fixes (each conformed, named):**

- `rates-advertised-before-commit` — each conductor sets its own three rates
  (base + ppm per tier) and advertises them with its node info
  (`ConductorFeeSchedule.advertisement`, `ConductorFeeLedger.fee_schedule`) so
  agents price net of fees before committing and peers can undercut an
  overcharging conductor. A fee is shown before the transaction, never
  guessed after it.
- `allocation-debits-zero` / `inbound-earning-debits-zero` — the in legs
  debit 0 whatever the schedule says. The conductor's cut is taken only
  where the owner assigned a tier that prices.
- `consolidation-debits-mild` / `stable-swap-debits-mild` — the up legs
  debit the mild tier per hop: the settlement ladder is a product, each hop
  visible on the ledger.
- `external-spend-debits-larger` — provider purchases and peer relays debit
  the larger tier, symmetrically.
- `quota-board-price-net-of-fee` — the quota board's outbound price is the
  provider cost **plus** the larger fee (`price_with_outbound_fee`); an agent
  sees the composed price pre-commit (#2891's quote folds this fee in).
  Settling that composed price nets the external counterparty its exact cost:
  the tier prices the fee basis — the amount in flight, or the caller-named
  provider cost behind a composed price (`fee_basis_sats`) — never the fee
  itself.
- `a-fee-never-a-hold` — the fee moves with the transfer, in the same
  settlement: the receipt's cut is credited, not pending. Nothing in the fee
  path freezes or escrows value.
- `system-wallet-first-class` — the cut credits the system conductor wallet,
  a first-class ledger principal the receipt names explicitly.
- `single-user-recycles-into-liquidity` — a single-user deployment's fees
  auto-recycle into channel liquidity (#2888): the system taking a cut from
  its own user would be a self-tax, so the receipt says where the cut went.
- `pass-through-at-cost` — a third party's cost (on-chain miner fee, card
  processing fee) is its own decomposition line at cost, verbatim, never
  marked up. The conductor's cut and the pass-through are separate lines on
  the settle ledger.
- `replay-is-one-fee` — `fee_key` is the idempotency field, server-controlled
  per ADR-100826-c0e1 and ADR-120826-2711 decision 6: a replayed report of the
  same transfer records nothing new and returns the original receipt. `None`
  is not dedupable — record unconditionally, the safe direction.
- `request-id-is-audit-only` — `request_id` never suppresses, dedupes, or
  duplicates a fee; it is stored for audit, non-uniquely.
- `fee-never-negative-net` — a transfer whose fee plus pass-through would
  exceed the amount is refused (`FeeExceedsAmount`) with nothing recorded;
  the receiver never settles negative.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "LEG_TIERS",
    "ConductorFeeLedger",
    "ConductorFeeSchedule",
    "FeeExceedsAmount",
    "FeeLeg",
    "FeeTier",
    "FeeTierRate",
    "leg_tier",
    "price_with_outbound_fee",
]

#: Parts-per-million denominator: `ppm` is parts of the amount per million,
#: so 10_000 ppm is 1% and 1_000_000 ppm is the whole amount.
PPM_DENOMINATOR = 1_000_000


class FeeTier(StrEnum):
    """The three owner tiers: free in, mild up, larger out (#2893).

    The tier names are the owner's direction words, not adjectives — the
    rates themselves are per-conductor configuration
    (`ConductorFeeSchedule`), never hardcoded here.
    """

    IN = "in"
    UP = "up"
    OUT = "out"


class FeeLeg(StrEnum):
    """One leg of value movement through a maistro, named as the owner names it.

    The leg, not the caller, determines the tier: the same sats moving down
    the user's chain, up it, or across the external boundary price
    differently, and the classification is engine policy so every surface
    and every downstream adapter classifies identically.
    """

    #: user → maistro → subagent: funding the user's own chain. Free.
    ALLOCATION = "allocation"
    #: customer / bounty / pay-per-query → maistro: an inbound earning. Free.
    INBOUND_EARNING = "inbound_earning"
    #: Lightning deposit onto the native rail: inbound liquidity is the
    #: node's operational cost (#2888), not a per-deposit fee. Free.
    LIGHTNING_DEPOSIT = "lightning_deposit"
    #: Bitcoin on-chain deposit: the miner fee passes through at cost, zero
    #: markup, as its own decomposition line. Free of conductor cut.
    ONCHAIN_BTC_DEPOSIT = "onchain_btc_deposit"
    #: USD bank / wire / card deposit: the system carries fiat conversion
    #: risk, priced at the published mild spread; the card processor's fee
    #: passes through at cost as its own line.
    FIAT_DEPOSIT = "fiat_deposit"
    #: subagent → maistro and maistro → user: consolidation up the hierarchy.
    #: Mild per hop — the settlement ladder is a product.
    CONSOLIDATION = "consolidation"
    #: user crypto → user stables: the conductor's crypto→stable conversion,
    #: offered at the mild tier. Mild.
    STABLE_SWAP = "stable_swap"
    #: maistro → provider (compute, #2891): external spend. Larger.
    PROVIDER_SPEND = "provider_spend"
    #: conductor → peer conductor relay: value leaves the conductor. Larger.
    PEER_RELAY = "peer_relay"


#: The tier classification, engine-owned so every adapter classifies
#: identically. Frozen: the owner's tier table is policy, not configuration.
LEG_TIERS: Mapping[FeeLeg, FeeTier] = MappingProxyType(
    {
        FeeLeg.ALLOCATION: FeeTier.IN,
        FeeLeg.INBOUND_EARNING: FeeTier.IN,
        FeeLeg.LIGHTNING_DEPOSIT: FeeTier.IN,
        FeeLeg.ONCHAIN_BTC_DEPOSIT: FeeTier.IN,
        FeeLeg.FIAT_DEPOSIT: FeeTier.UP,
        FeeLeg.CONSOLIDATION: FeeTier.UP,
        FeeLeg.STABLE_SWAP: FeeTier.UP,
        FeeLeg.PROVIDER_SPEND: FeeTier.OUT,
        FeeLeg.PEER_RELAY: FeeTier.OUT,
    }
)


def leg_tier(leg: FeeLeg) -> FeeTier:
    """The tier a leg of value movement prices at (#2893's tier table)."""
    return LEG_TIERS[leg]


@dataclass(frozen=True)
class FeeTierRate:
    """One tier's per-conductor rate: a flat base plus parts-per-million.

    The owner's rate shape is "base + ppm per tier": the base prices small
    transfers flat, the ppm part scales with the amount. `ppm` is capped at
    the whole amount (1_000_000 ppm = 100%) — a cut larger than what moves
    through is not a cut, and the arithmetic below would otherwise settle a
    negative receiver, which `FeeExceedsAmount` exists to refuse.
    """

    base_sats: int = 0
    ppm: int = 0

    def __post_init__(self) -> None:
        if self.base_sats < 0:
            raise ValueError("fee base_sats must be nonnegative")
        if self.ppm < 0 or self.ppm > PPM_DENOMINATOR:
            raise ValueError(f"fee ppm must be within [0, {PPM_DENOMINATOR}]")

    def fee_for(self, amount_sats: int) -> int:
        """The tier's fee on one transfer, in sats, rounded down to the sat.

        Floor rounding favors the payer by at most one sat of dust — the
        conductor quotes and settles the same arithmetic, so a receipt can
        never disagree with its quote by more than nothing.
        """
        if amount_sats < 0:
            raise ValueError("amount_sats must be nonnegative")
        return self.base_sats + (amount_sats * self.ppm) // PPM_DENOMINATOR


@dataclass(frozen=True)
class ConductorFeeSchedule:
    """One conductor's three advertised rates, versioned for pre-commit pricing.

    The zero schedule is the honest default: a conductor that has not set
    rates takes no cut. Every non-default rate is the conductor's own —
    advertised with its node info so agents price net of fees before they
    commit and peers can undercut an overcharging conductor (#2893).
    """

    in_tier: FeeTierRate = FeeTierRate()
    up_tier: FeeTierRate = FeeTierRate()
    out_tier: FeeTierRate = FeeTierRate()
    version: str = "conductor-fee-1"

    def __post_init__(self) -> None:
        if self.in_tier != FeeTierRate():
            raise ValueError(
                "in_tier must be zero: the contract's in legs "
                "(allocation, inbound earning, native deposits) debit zero "
                "whatever the schedule says (#2893)"
            )

    def rate_for(self, tier: FeeTier) -> FeeTierRate:
        """The advertised rate for one tier."""
        if tier is FeeTier.IN:
            return self.in_tier
        if tier is FeeTier.UP:
            return self.up_tier
        return self.out_tier

    def fee_for_leg(  # noqa: V105 - contract tariff API, conformed in tests/protocols
        self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int | None = None
    ) -> int:
        """The fee on one transfer over a named leg, per the tier policy.

        `fee_basis_sats` prices the ppm leg on a caller-named basis (the
        provider cost behind a composed outbound price); it defaults to the
        amount itself — the tier never prices the fee it charges.
        """
        return self.rate_for(leg_tier(leg)).fee_for(
            fee_basis_sats if fee_basis_sats is not None else amount_sats
        )

    def advertisement(self) -> dict[str, Any]:
        """The node-info payload: the three rates, discoverable pre-commit.

        Carries the legs' tier classification alongside the rates so an agent
        (or a peer conductor comparison-shopping) prices any send or receive
        net of fees without hardcoding this repository's policy table. Pure
        evidence — advertising a schedule moves nothing.
        """
        return {
            "fee_schedule_version": self.version,
            "tiers": {
                tier.value: {
                    "base_sats": self.rate_for(tier).base_sats,
                    "ppm": self.rate_for(tier).ppm,
                }
                for tier in FeeTier
            },
            "legs": {leg.value: leg_tier(leg).value for leg in FeeLeg},
        }


def price_with_outbound_fee(provider_cost_sats: int, schedule: ConductorFeeSchedule) -> int:
    """The quota board's outbound price: provider cost **plus** the larger fee.

    The pre-commit price for external spend is composed, not separate: an
    agent committing to a provider purchase sees one number — what the
    provider costs plus the conductor's larger outbound tier on that cost
    (#2891 folds this fee into its quote; #2893 fixes the composition).
    """
    return provider_cost_sats + schedule.rate_for(FeeTier.OUT).fee_for(provider_cost_sats)


class FeeExceedsAmount(RuntimeError):
    """The transfer is refused: the cut plus pass-through would exceed the amount.

    Raised with nothing recorded — no fee, no settle line, no negative
    receiver. This is a refusal, not a hold: the owner's rule is a fee,
    never a hold, and a transfer that cannot cover its own fee simply does
    not settle at that schedule.
    """

    def __init__(
        self, *, leg: FeeLeg, amount_sats: int, fee_sats: int, pass_through_sats: int
    ) -> None:
        self.leg = leg
        self.amount_sats = amount_sats
        self.fee_sats = fee_sats
        self.pass_through_sats = pass_through_sats
        super().__init__(
            f"{leg.value} transfer of {amount_sats} sats cannot cover its fee "
            f"({fee_sats} sats) plus pass-through ({pass_through_sats} sats); "
            f"refused with nothing recorded"
        )


@runtime_checkable
class ConductorFeeLedger(Protocol):
    """The settle-ledger seam that takes the conductor's cut on transfers.

    Every method is async, matching the coin-ledger and exchange seams'
    posture. Receipts are mappings (not typed envelopes) so adapters carry
    their own provenance; the keys named in each docstring are the contract's
    minimum. Implementations are commercial adapters (ADR-120826-2711): they
    own the principals, the balances, and the settle-ledger rows this seam
    only names.
    """

    async def fee_schedule(self) -> dict[str, Any]:  # noqa: V105 - port member: implemented by adapters, conformed in tests/protocols
        """The conductor's advertised three rates, discoverable before any commit.

        This is what the conductor's node info carries (`ConductorFeeSchedule.
        advertisement` is the engine-side payload shape): the three tier
        rates (base + ppm) and the legs' tier classification, under a
        schedule version. An agent prices net of fees from this before it
        commits; a peer conductor reads it to undercut an overcharging one.
        """
        ...

    async def settle_transfer(  # noqa: V105 - port member: implemented by adapters, conformed in tests/protocols
        self,
        *,
        leg: FeeLeg,
        amount_sats: int,
        from_principal_id: str,
        to_principal_id: str,
        fee_key: str | None = None,  # noqa: V107 - contract idempotency field (replay-is-one-fee), server-controlled
        request_id: str = "",
        fee_basis_sats: int | None = None,
        pass_through_sats: int = 0,
        pass_through_reason: str = "",  # noqa: V107 - contract field naming the pass-through line (pass-through-at-cost)
    ) -> dict[str, Any]:
        """Settle one transfer with the conductor's cut taken to the system wallet.

        `leg` — which tier prices the movement (the engine's `LEG_TIERS`
        classification). `amount_sats` — what moves through. The receiver
        nets the amount minus the tier's fee minus any pass-through.

        `fee_basis_sats` — what the tier's ppm prices; defaults to
        `amount_sats`. The quota board names the provider cost here so the
        composed outbound price (`cost + larger fee`) settles to the
        provider's exact invoice — the conductor's cut never prices the cut
        itself.

        `fee_key` — the idempotency field, server-controlled: the transfer's
        identity in the settle ledger. A repeated key is a replayed report of
        one settlement, not a second one — record nothing new and return the
        original receipt. `None` is not dedupable: record unconditionally,
        the safe direction (ADR-100826-c0e1, ADR-120826-2711 decision 6).

        `request_id` — audit correlation only; store non-uniquely, never
        dedupe on it.

        `pass_through_sats` — a third party's cost carried by this transfer
        (on-chain miner fee, card processing fee), passed through **at cost**
        as its own decomposition line, never marked up into the conductor's
        cut. `pass_through_reason` names it on the settle ledger.

        Returns a receipt with at least: `fee_sats` (the conductor's cut),
        `fee_tier` (the tier id that priced it), `fee_lines` (the
        decomposition rows — conductor cut and pass-through separate),
        `net_to_receiver_sats`, `system_wallet_principal_id` (the first-class
        system conductor wallet), `system_wallet_credit_sats` (the cut,
        credited in this same settlement — a fee, never a hold),
        `recycled_into_channel_liquidity` (single-user deployments recycle
        the cut into channel liquidity, #2888), `schedule_version`,
        `fee_key`, and `request_id`. A transfer whose fee plus pass-through
        exceeds `amount_sats` raises `FeeExceedsAmount` with nothing recorded.
        """
        ...
