"""The conductor fee schedule's tier policy and tariff arithmetic (#2893).

The engine owns two pieces of the conductor transaction fee as pure evidence
(ADR-120826-2711 keeps the money itself with the commercial adapter): the
**tier policy** — which leg of value movement prices at which tier, the
owner's final table *free in / mild up / larger out* — and the **tariff
arithmetic** — base + ppm per tier, floor-rounded to the sat. These tests
pin both, plus the node-info advertisement that makes the three rates
discoverable before any agent or peer commits, and the quota board's
composed outbound price.

Each acceptance criterion from the issue's final owner decision is exercised
against a deliberately loaded schedule (nonzero mild and larger tiers), so a
zero default cannot mask a misclassification.
"""

from __future__ import annotations

import json

import pytest

from maistro.protocols.conductor_fee import (
    PPM_DENOMINATOR,
    ConductorFeeSchedule,
    FeeLeg,
    FeeTier,
    FeeTierRate,
    leg_tier,
    price_with_outbound_fee,
)

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]


def _loaded_schedule() -> ConductorFeeSchedule:
    """A schedule with real rates in every priced tier.

    Zero-default schedules make tier tests vacuous (0 == 0 whatever the
    classification); this one charges 1% + 10 sats up and 5% + 50 sats out,
    so a leg priced at the wrong tier is off by a visible amount.
    """
    return ConductorFeeSchedule(
        in_tier=FeeTierRate(base_sats=0, ppm=0),
        up_tier=FeeTierRate(base_sats=10, ppm=10_000),
        out_tier=FeeTierRate(base_sats=50, ppm=50_000),
        version="loaded-1",
    )


# --- the tier policy: the owner's final table, executable -------------------


def test_tier_policy_matches_the_owner_table() -> None:
    """Every leg classifies per the final owner decision (free in / mild up /
    larger out, #2893 comment of 2026-12-14) — the table the acceptance
    criteria are written against."""
    expected = {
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
    for leg, tier in expected.items():
        assert leg_tier(leg) is tier, f"{leg.value} must price at {tier.value}"


def test_allocation_debits_zero() -> None:
    """Acceptance: user → maistro → subagent allocation debits 0.

    Funding the user's own chain is never taxed, even by a conductor whose
    mild and larger tiers are loaded.
    """
    schedule = _loaded_schedule()
    assert schedule.fee_for_leg(FeeLeg.ALLOCATION, 100_000) == 0


def test_inbound_earning_debits_zero() -> None:
    """Acceptance: customer → maistro inbound debits 0.

    The system never taxes income: a maistro keeps every sat a customer pays
    it. The only fee on earned income is the mild tier when it settles *up*.
    """
    schedule = _loaded_schedule()
    assert schedule.fee_for_leg(FeeLeg.INBOUND_EARNING, 100_000) == 0


def test_consolidation_debits_mild() -> None:
    """Acceptance: subagent → maistro and maistro → user each debit mild.

    Each hop of the settlement ladder prices at the up tier — the conductor
    does real work per hop, and the ladder stays cheap enough to settle.
    """
    schedule = _loaded_schedule()
    expected = schedule.rate_for(FeeTier.UP).fee_for(50_000)
    assert expected == 10 + (50_000 * 10_000) // PPM_DENOMINATOR  # sanity: 510
    assert schedule.fee_for_leg(FeeLeg.CONSOLIDATION, 50_000) == expected


def test_stable_swap_debits_mild() -> None:
    """Acceptance: user crypto → stables debits mild on the swap."""
    schedule = _loaded_schedule()
    assert schedule.fee_for_leg(FeeLeg.STABLE_SWAP, 50_000) == schedule.rate_for(
        FeeTier.UP
    ).fee_for(50_000)


def test_external_spend_debits_larger() -> None:
    """Acceptance: maistro → provider and peer relay each debit larger.

    Both out legs price identically — crossing the trust boundary costs the
    same whichever direction the value moves.
    """
    schedule = _loaded_schedule()
    expected = schedule.rate_for(FeeTier.OUT).fee_for(40_000)
    assert expected == 50 + (40_000 * 50_000) // PPM_DENOMINATOR  # sanity: 2050
    assert schedule.fee_for_leg(FeeLeg.PROVIDER_SPEND, 40_000) == expected
    assert schedule.fee_for_leg(FeeLeg.PEER_RELAY, 40_000) == expected


def test_lightning_deposit_credits_exactly_the_sent_amount() -> None:
    """Deposit rail: a Lightning deposit carries no fee line at all.

    Native rail, in tier free: the credited amount is exactly what was sent.
    """
    schedule = _loaded_schedule()
    assert schedule.fee_for_leg(FeeLeg.LIGHTNING_DEPOSIT, 100_000) == 0


def test_onchain_deposit_conductor_cut_is_zero() -> None:
    """Deposit rail: the on-chain miner fee is pass-through, never a cut.

    The conductor's own tier on an on-chain deposit is zero — the miner fee
    the seam carries as `pass_through_sats` is someone else's cost, and the
    system never profits on it.
    """
    schedule = _loaded_schedule()
    assert schedule.fee_for_leg(FeeLeg.ONCHAIN_BTC_DEPOSIT, 100_000) == 0


def test_fiat_deposit_prices_at_the_published_mild_spread() -> None:
    """Deposit rail: a fiat deposit prices at the mild tier.

    The conductor carries conversion risk on bank/card rails, and the owner
    prices that at the published mild spread; the card processor's fee rides
    separately as pass-through (seam-level, conformed beside it).
    """
    schedule = _loaded_schedule()
    assert schedule.fee_for_leg(FeeLeg.FIAT_DEPOSIT, 100_000) == schedule.rate_for(
        FeeTier.UP
    ).fee_for(100_000)


# --- the tariff arithmetic: base + ppm, floor-rounded -----------------------


def test_fee_arithmetic_is_base_plus_ppm() -> None:
    """``fee = base + amount x ppm // 1_000_000``: 1% of 200_000 plus 12 flat."""
    rate = FeeTierRate(base_sats=12, ppm=10_000)
    assert rate.fee_for(200_000) == 12 + 2_000


def test_fee_floor_rounding_favors_the_payer_by_at_most_one_sat() -> None:
    """Dust rounds down: the conductor quotes and settles the same arithmetic,
    so the payer never owes a sat the schedule cannot explain."""
    rate = FeeTierRate(base_sats=0, ppm=1)  # 1 ppm: 1 sat per million
    assert rate.fee_for(1_500_000) == 1  # 1.5 sats rounds to 1
    assert rate.fee_for(999_999) == 0


def test_zero_schedule_is_the_honest_default() -> None:
    """A conductor that has not set rates takes no cut anywhere."""
    schedule = ConductorFeeSchedule()
    for leg in FeeLeg:
        assert schedule.fee_for_leg(leg, 777_777) == 0, leg.value


def test_rate_validation_rejects_impossible_rates() -> None:
    """A negative base, a negative ppm, and ppm over the whole amount are all
    configuration errors, not exotic pricing."""
    with pytest.raises(ValueError):
        FeeTierRate(base_sats=-1)
    with pytest.raises(ValueError):
        FeeTierRate(ppm=-1)
    with pytest.raises(ValueError):
        FeeTierRate(ppm=PPM_DENOMINATOR + 1)
    FeeTierRate(ppm=PPM_DENOMINATOR)  # 100% is the ceiling, legal


def test_negative_amount_is_an_arithmetic_error() -> None:
    with pytest.raises(ValueError):
        FeeTierRate(ppm=1).fee_for(-5)


# --- advertisement: discoverable before any commit --------------------------


def test_advertisement_carries_the_three_rates_and_legs() -> None:
    """Acceptance: the three rates are discoverable from node info pre-commit.

    The advertisement carries the tier rates (base + ppm), the legs' tier
    classification, and the schedule version — everything an agent needs to
    price net of fees, and everything a peer needs to undercut an
    overcharging conductor, without importing this repository.
    """
    schedule = _loaded_schedule()
    ad = schedule.advertisement()
    assert ad["fee_schedule_version"] == "loaded-1"
    assert ad["tiers"]["in"] == {"base_sats": 0, "ppm": 0}
    assert ad["tiers"]["up"] == {"base_sats": 10, "ppm": 10_000}
    assert ad["tiers"]["out"] == {"base_sats": 50, "ppm": 50_000}
    assert ad["legs"]["allocation"] == "in"
    assert ad["legs"]["consolidation"] == "up"
    assert ad["legs"]["peer_relay"] == "out"
    # Node info travels as JSON: the payload must survive the wire.
    assert json.loads(json.dumps(ad)) == ad


def test_advertisement_of_the_zero_schedule_is_explicit_zero() -> None:
    """An unset conductor advertises zeros, not an absence: discoverability
    holds even when there is nothing to charge."""
    ad = ConductorFeeSchedule().advertisement()
    assert ad["tiers"] == {
        "in": {"base_sats": 0, "ppm": 0},
        "up": {"base_sats": 0, "ppm": 0},
        "out": {"base_sats": 0, "ppm": 0},
    }


# --- the quota board's composed outbound price ------------------------------


def test_outbound_price_is_provider_cost_plus_larger_fee() -> None:
    """Acceptance: the quota board's outbound price = provider cost + larger fee.

    The composed price is what the agent sees pre-commit (#2891's quote
    folds this fee in); settling it through the seam nets the external
    counterparty its exact cost — the conductor's cut comes out of the
    composed price, not out of the provider's invoice.
    """
    schedule = _loaded_schedule()
    cost = 40_000
    price = price_with_outbound_fee(cost, schedule)
    assert price == cost + schedule.rate_for(FeeTier.OUT).fee_for(cost)
    # The composition is exactly the out tier's arithmetic on the cost.
    assert price == cost + 50 + (cost * 50_000) // PPM_DENOMINATOR
    # Settling the composed price over the spend leg — pricing the provider
    # cost, never the fee itself — nets the provider its exact invoice.
    assert price - schedule.fee_for_leg(FeeLeg.PROVIDER_SPEND, price, fee_basis_sats=cost) == cost


def test_outbound_price_with_zero_out_tier_is_the_bare_cost() -> None:
    """An unconducted outbound tier leaves the provider's price unmarked."""
    assert price_with_outbound_fee(12_345, ConductorFeeSchedule()) == 12_345
