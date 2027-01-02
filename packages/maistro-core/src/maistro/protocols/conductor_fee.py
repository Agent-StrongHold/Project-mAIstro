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

## The platform fee (#3087)

Epic #2889's last slice makes the cut a *platform* concern: one configurable
policy — basis-point rates per tier, a per-transfer floor and ceiling, and the
collector principal — applied to every wallet operation, its revenue
accumulating in the system conductor wallet, an operator able to read that
revenue and withdraw it to cold storage under an admin signature. The owner's
tier table above is kept whole (``PlatformFeePolicy`` configures a
``ConductorFeeSchedule``, it does not replace it): "applied to all wallet
operations" means every operation is *classified* and priced by the policy —
and the in legs still price at zero, so funding a chain is never taxed
whatever floor the policy carries. The unit is reconciled the same way: a
basis point is 100 ppm (``basis_points_to_ppm``), so "1%" is one number in
both vocabularies.

Where the cut moves. The fee rides the money movement itself, not a second
call beside it: a ``CoinLedger.transfer`` names its ``fee_leg``, and the
adapter — which holds the configured policy — debits the sender the amount,
credits the receiver the amount minus the fee, and credits the collector the
fee, in one atomic movement under the transfer's own ``charge_key``. That is
"atomic with the operation, same key scope" made literal: a replayed key
replays the fee (nothing moves again), a refused transfer records no fee, and
the three-way split conserves microchips. ``wallet_transfer_leg`` is the
engine-owned classification of a transfer by allocation hierarchy (up the
chain consolidates, down it funds); a lateral movement has no hierarchy to
read and must name its leg, because the two lateral possibilities — an
inbound earning, free, and an external spend, larger — price oppositely.
``PlatformFeeLedger`` declares the revenue half: the system wallet as a typed
principal, the revenue report, and the withdrawal that only an admin may
sign. A withdrawal is a treasury move, not a fee leg — the platform does not
tax its own funds out to cold storage.

The engine still owns no money here (ADR-120826-2711): the policy and the
quote are pure tariff arithmetic for pre-commit pricing, the protocol is a
seam, and every implementation is a commercial adapter. ``charge_usage`` is
billing evidence that moves no balance (`maistro.protocols.coins`), so it
carries no fee until the charge path names a funded principal (epic slice 3)
— at which point a Run's provider spend is the ``PROVIDER_SPEND`` leg the
owner's table already prices. The executable rules live in
`packages/maistro-core/tests/agents/test_platform_fee.py`, named:

- `fee-atomic-with-operation` — the cut moves with the transfer under its
  `charge_key`: a replay credits nothing again, a refused transfer records
  no fee, and sender / receiver / collector split the amount exactly.
- `fees-accumulate-in-system-wallet` — the collector's `CoinLedger` balance
  is the system wallet (a root under the platform cap) and equals the sum of
  every fee recorded.
- `in-legs-stay-free-under-platform-policy` — floors and ceilings never tax
  an allocation-direction transfer; it nets exactly its amount.
- `policy-prices-every-priced-leg` — up and out legs price at their own
  configured tiers through the policy, not one flat rate.
- `revenue-reconciles-with-fee-rows` — `platform_revenue` totals equal the
  fee rows and the collector's balance.
- `withdrawal-requires-admin` — without a verified admin signature nothing
  moves; with one the wallet is debited exactly the amount, idempotently,
  and no fee row is written (a treasury move is not a fee leg).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from maistro.types.wallet import (
    SYSTEM_CONDUCTOR_PRINCIPAL_ID,
    AdminAuthorization,
    SystemWallet,
    require_principal_id,
)

if TYPE_CHECKING:
    from maistro.types.wallet import PrincipalBalance

__all__ = [
    "LEG_TIERS",
    "ConductorFeeLedger",
    "ConductorFeeSchedule",
    "FeeExceedsAmount",
    "FeeLeg",
    "FeeQuote",
    "FeeTier",
    "FeeTierRate",
    "PlatformFeeLedger",
    "PlatformFeePolicy",
    "basis_points_to_ppm",
    "leg_tier",
    "price_with_outbound_fee",
    "wallet_transfer_leg",
]

#: Parts-per-million denominator: `ppm` is parts of the amount per million,
#: so 10_000 ppm is 1% and 1_000_000 ppm is the whole amount.
PPM_DENOMINATOR = 1_000_000

#: One basis point is one hundredth of a percent: 100 ppm. The operator's
#: tariff vocabulary ("100 bps") and the contract's ("10_000 ppm") name the
#: same cut, and this is the only place the two meet.
BASIS_POINT_PPM = 100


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


def basis_points_to_ppm(basis_points: int) -> int:
    """The contract's ppm for an operator's basis points (1 bp = 100 ppm).

    The one conversion between the two tariff vocabularies, so a policy
    quoted in bps and a schedule advertised in ppm can never disagree about
    what "1%" means. Negative rates are refused here as they are at
    `FeeTierRate`.
    """
    if type(basis_points) is not int or basis_points < 0:
        raise ValueError("basis_points must be a nonnegative integer")
    return basis_points * BASIS_POINT_PPM


@dataclass(frozen=True)
class FeeQuote:
    """What one fee-priced movement will cost, computed before it happens.

    Pre-commit pricing (`rates-advertised-before-commit`): the quote names
    the leg and its tier, the gross amount, the cut, what the receiver nets,
    the collector the cut lands in, and the schedule version that priced it —
    so an agent decides with the same arithmetic the settlement will apply.
    `payable` is the receiver's guarantee in advance: a cut larger than what
    moves is refused, never settled as a negative.
    """

    leg: FeeLeg
    amount_sats: int
    fee_sats: int
    net_to_receiver_sats: int  # noqa: V107 - quote field read by pricing consumers, conformed in tests/agents
    collector_principal_id: str
    schedule_version: str  # noqa: V107 - quote field read by pricing consumers, conformed in tests/agents

    @property
    def tier(self) -> FeeTier:
        """The tier that priced this leg (#2893's tier table)."""
        return leg_tier(self.leg)

    @property  # noqa: V106 - quote predicate read by adapters before they move money, conformed in tests/agents
    def payable(self) -> bool:
        """True when the cut fits inside the amount, so the receiver nets
        `>= 0` and the movement can settle (`fee-never-negative-net`)."""
        return 0 <= self.fee_sats <= self.amount_sats


def wallet_transfer_leg(sender: PrincipalBalance, receiver: PrincipalBalance) -> FeeLeg | None:
    """The leg a wallet transfer prices at, read off the allocation hierarchy.

    The engine-owned classification of a `CoinLedger.transfer`, so every
    surface and every adapter classifies the same movement the same way:
    value moving **up** the chain — to the sender's allocation parent — is
    `CONSOLIDATION` (mild); value moving **down** — to a principal the sender
    allocated — is `ALLOCATION` (free). A lateral movement has no hierarchy
    to read, and its two possibilities price oppositely (an inbound earning
    is free, an external spend is larger), so the ledger must not guess:
    the caller names the leg. The system wallet, a root, has no parent and
    allocates no children, so nothing it sends is classifiable here — which
    is why withdrawing platform revenue is a treasury move of its own, not a
    fee-priced transfer.
    """
    if (
        sender.allocation_parent_id is not None
        and receiver.principal_id == sender.allocation_parent_id
    ):
        return FeeLeg.CONSOLIDATION
    if (
        receiver.allocation_parent_id is not None
        and sender.principal_id == receiver.allocation_parent_id
    ):
        return FeeLeg.ALLOCATION
    return None


@dataclass(frozen=True)
class PlatformFeePolicy:
    """One platform's fee policy: per-tier rates, a floor, a ceiling, a collector (#3087).

    Configures the owner's three-tier schedule rather than replacing it — the
    tier table is policy, the rates are the conductor's. `min_fee_sats` and
    `max_fee_sats` clamp the cut on every leg the schedule prices: a floor
    keeps dust transfers from riding the rails for free, a ceiling keeps a
    large settlement from being priced out of settling. The in legs are
    outside the clamps by construction: funding a chain nets exactly its
    amount whatever the floor says, because "free in" is the owner's rule
    and a minimum fee is not a license to revisit it. A floor that exceeds a
    small transfer does not shrink the transfer — it makes the quote
    unpayable, and an unpayable movement is refused with nothing recorded.

    `from_basis_points` is the operator's way in ("1% up, 2% out, 10 sat
    floor"); the arithmetic is the schedule's, so the quote and the
    settlement can never disagree.
    """

    collector_principal_id: str = SYSTEM_CONDUCTOR_PRINCIPAL_ID
    schedule: ConductorFeeSchedule = ConductorFeeSchedule()
    min_fee_sats: int = 0
    max_fee_sats: int | None = None

    def __post_init__(self) -> None:
        require_principal_id(self.collector_principal_id, "collector_principal_id")
        if type(self.min_fee_sats) is not int or self.min_fee_sats < 0:
            raise ValueError("min_fee_sats must be a nonnegative integer")
        if self.max_fee_sats is not None and (
            type(self.max_fee_sats) is not int or self.max_fee_sats < 0
        ):
            raise ValueError("max_fee_sats must be None or a nonnegative integer")
        if self.max_fee_sats is not None and self.max_fee_sats < self.min_fee_sats:
            raise ValueError(
                f"max_fee_sats ({self.max_fee_sats}) must not be below "
                f"min_fee_sats ({self.min_fee_sats})"
            )

    @classmethod  # noqa: V105 - operator-facing tariff constructor, exercised in tests/agents
    def from_basis_points(
        cls,
        *,
        up_bps: int = 0,
        out_bps: int = 0,
        min_fee_sats: int = 0,
        max_fee_sats: int | None = None,
        collector_principal_id: str = SYSTEM_CONDUCTOR_PRINCIPAL_ID,
        version: str = "conductor-fee-1",
    ) -> PlatformFeePolicy:
        """A policy quoted in basis points: the up and out tiers' rates, the
        floor and ceiling, the collector. A rate left out is zero — the honest
        default — and the in tier is zero by contract.
        """
        return cls(
            collector_principal_id=collector_principal_id,
            schedule=ConductorFeeSchedule(
                up_tier=FeeTierRate(ppm=basis_points_to_ppm(up_bps)),
                out_tier=FeeTierRate(ppm=basis_points_to_ppm(out_bps)),
                version=version,
            ),
            min_fee_sats=min_fee_sats,
            max_fee_sats=max_fee_sats,
        )

    def fee_for_leg(  # noqa: V105 - tariff API, conformed in tests/agents
        self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int | None = None
    ) -> int:
        """The policy's cut on one movement over a named leg, clamped.

        The schedule prices the leg; the floor and ceiling then bound the
        result — except on the in legs, which the owner priced at zero and
        the clamps do not touch.
        """
        fee = self.schedule.fee_for_leg(leg, amount_sats, fee_basis_sats)
        if leg_tier(leg) is FeeTier.IN:
            return fee
        fee = max(fee, self.min_fee_sats)
        if self.max_fee_sats is not None:
            fee = min(fee, self.max_fee_sats)
        return fee

    def quote(  # noqa: V105 - tariff API, conformed in tests/agents
        self, leg: FeeLeg, amount_sats: int, fee_basis_sats: int | None = None
    ) -> FeeQuote:
        """Pre-commit pricing of one movement: the cut, the net, the collector."""
        fee = self.fee_for_leg(leg, amount_sats, fee_basis_sats)
        return FeeQuote(
            leg=leg,
            amount_sats=amount_sats,
            fee_sats=fee,
            net_to_receiver_sats=amount_sats - fee,
            collector_principal_id=self.collector_principal_id,
            schedule_version=self.schedule.version,
        )

    def advertisement(self) -> dict[str, Any]:
        """The node-info payload of the schedule plus the policy around it —
        the floor, the ceiling and the collector an agent will credit."""
        return {
            **self.schedule.advertisement(),
            "min_fee_sats": self.min_fee_sats,
            "max_fee_sats": self.max_fee_sats,
            "collector_principal_id": self.collector_principal_id,
        }


@runtime_checkable
class PlatformFeeLedger(Protocol):
    """The revenue half of the conductor fee contract: the system wallet (#3087).

    The cut itself rides the money movement — a `CoinLedger.transfer` under
    its own `charge_key`, with the adapter applying its configured
    `PlatformFeePolicy`. This seam declares what an operator can do about
    the revenue once it has accumulated: read the system wallet as a typed
    principal, report the revenue, and withdraw it to cold storage under an
    admin signature. One commercial ledger implements both seams
    (ADR-120826-2711 decision 1): the collector named here is a `CoinLedger`
    principal whose balance the fee rows sum to exactly. Receipts are
    mappings, as across the fee contract; the keys named in each docstring
    are the minimum.
    """

    async def system_wallet(self) -> SystemWallet:  # noqa: V105 - port member: implemented by adapters, conformed in tests/agents
        """The system conductor wallet as the ledger currently holds it.

        The typed reading of the collector principal's `CoinLedger` row: a
        chain root under the platform-operations cap ref, so what an operator
        reads as platform revenue can never be a row on some user's chain.
        """
        ...

    async def platform_revenue(self) -> dict[str, Any]:  # noqa: V105 - port member: implemented by adapters, conformed in tests/agents
        """Platform revenue to date, reconciled against the fee rows.

        Returns a mapping with at least `collector_principal_id`,
        `total_fee_sats` (the sum of every recorded cut), `fee_count`,
        `by_tier` (the cut per `FeeTier` value), `balance_microchips` (the
        collector's current `CoinLedger` balance — revenue less withdrawals),
        `withdrawn_microchips` (what withdrawals have moved to cold storage),
        and `schedule_version`. Reporting moves nothing.
        """
        ...

    async def withdraw_platform_revenue(  # noqa: V105 - port member: implemented by adapters, conformed in tests/agents
        self,
        *,
        amount_microchips: int,
        to_principal_id: str,
        withdrawal_key: str | None = None,  # noqa: V107 - contract idempotency field, server-controlled (ADR-120826-2711 decision 6)
        admin_authorization: AdminAuthorization,  # noqa: V107 - contract field: the admin signature the adapter verifies (withdrawal-requires-admin)
    ) -> dict[str, Any]:
        """Move platform revenue out of the system wallet to cold storage.

        An admin act: the adapter verifies `admin_authorization` against its
        operator registry and refuses (`PermissionError`) without a valid
        one, moving nothing. `amount_microchips` is exact and positive, and
        may not exceed the wallet's balance (`ValueError`, nothing moved).
        `to_principal_id` names the cold wallet on the withdrawal row; value
        leaves the ledger, so no principal is credited — the ledger total
        drops by exactly the amount. `withdrawal_key` is the server-generated
        idempotency identity of the withdrawal: a repeated key returns the
        original receipt and moves nothing more; `None` records
        unconditionally, the safe direction. A withdrawal is a treasury move,
        not a fee leg: it writes no fee row and is never taxed by the
        policy it carries revenue from.

        Returns a receipt with at least `withdrawn_microchips`,
        `system_wallet_balance_after_microchips`, `to_principal_id`,
        `collector_principal_id`, `authorized_by` (the admin principal — never
        the signature), and `withdrawal_key`.
        """
        ...
