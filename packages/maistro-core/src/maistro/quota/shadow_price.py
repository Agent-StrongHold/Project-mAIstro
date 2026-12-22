"""The quota board's shadow price: burn ratio → sats per 1k tokens (#2891).

The quota board already computes per-window pace evidence — quota left per
hour and an over/under burn ratio (`burn = (used/cap) / elapsed_fraction`, the
same shape fleet-ops' `quota_pacing.pace()` publishes). Until now that ratio
never reached pricing: the routing layer ranked paid overage by the provider
config's *static* overage rate, a presented price that says nothing about how
fast the quota behind it is actually burning. This module publishes the real
one: a quote that scales the provider's base cost by the board's computed
ratio, so an underburned provider costs fewer sats than the same call at an
overburned one — the self-expansion loop's price signal (#2891).

**What is engine-side and what is not.** Cost containment is engine-side
(ADR-085; the commercial-ownership record, ADR-120826-2711, keeps quota usage
reads in the engine deliberately). The *money* is not: converting a quote into
an actual balance movement belongs to the exchange seam
(`maistro.protocols.exchange`), whose implementations live with the commercial
product. This module computes evidence — a price — and never moves any.

**The formula, once.** With the board's reading (cap, used, period window):

- `burn_ratio = (used / cap) / elapsed_fraction` — over 1.0 means the window
  is burning faster than scheduled (dearer), under 1.0 slower (cheaper). A
  window that has not started, has expired, or has no positive elapsed
  fraction yields no ratio: the quote falls back to the base price and says
  so (`estimated=True`) rather than inventing scarcity.
- `multiplier = burn_ratio * (1 + fee_rate)` — the conductor's outbound fee
  tier rides on top (owner: free in / mild up / larger out, #2893); the fee is
  quoted separately in the sats price so the agent sees both legs pre-commit.
- `sats_per_1k_tokens = round(sats_base_per_1k * multiplier)` — the price the
  exchange quotes, in sats, for one thousand tokens of that model at that
  provider. The ratio factor is exactly the board's computed ratio, so "the
  price equals the board's computed ratio" holds by construction.

**Publishing.** Quotes are installed into a process-wide board (`#2891`
publishes to the routing layer). The router consults the default board at
selection time: a quote's `routing_multiplier` replaces the static overage
rate for paid-overquota ranking, and an absent quote leaves the static rate —
unconfigured means the old behavior, the same stance invocation quota takes
(`maistro.quota.invocation_quota`).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

__all__ = [
    "BurnRatioReading",
    "InMemoryShadowPriceBoard",
    "ShadowPriceBoard",
    "ShadowPriceQuote",
    "board_burn_ratio",
    "get_default_shadow_price_board",
    "set_default_shadow_price_board",
    "shadow_price_quote",
]


@dataclass(frozen=True)
class BurnRatioReading:
    """One window's pace evidence, exactly what the quota board computes.

    `cap` and `used` are in the window's own unit (tokens for a token quota);
    the period bounds and `observed_at` are Unix seconds. A reading carries no
    price — the ratio, not the raw numbers, is what pricing consumes.
    """

    cap: float
    used: float
    period_start_ts: float
    period_end_ts: float
    observed_at_ts: float

    def __post_init__(self) -> None:
        if self.cap <= 0:
            raise ValueError("reading cap must be positive")
        if self.used < 0:
            raise ValueError("reading used must be nonnegative")
        if self.period_start_ts >= self.period_end_ts:
            raise ValueError("reading period window must have positive length")
        if self.observed_at_ts < 0:
            raise ValueError("reading observed_at_ts must be nonnegative")


def board_burn_ratio(reading: BurnRatioReading) -> float | None:
    """The board's computed burn ratio, or `None` when the window cannot say.

    Mirrors the quota board's own arithmetic (`pace()` in fleet-ops'
    `quota_pacing.py`): `(used / cap) / elapsed_fraction`, where the elapsed
    fraction is how far `observed_at_ts` sits inside the period window. The
    degenerate windows the board itself marks non-scorable are `None` here
    too — before the period starts, at or past its end, and a non-positive
    elapsed fraction. The ratio is unbounded: overburn past 1.0 is the point.
    """
    now = reading.observed_at_ts
    if now < reading.period_start_ts:
        return None  # not started
    if now >= reading.period_end_ts:
        return None  # expired
    elapsed_fraction = (now - reading.period_start_ts) / (
        reading.period_end_ts - reading.period_start_ts
    )
    if elapsed_fraction <= 0:
        return None  # zero elapsed
    return (reading.used / reading.cap) / elapsed_fraction


@dataclass(frozen=True)
class ShadowPriceQuote:
    """The published price for one model at one provider, with its provenance.

    `multiplier` is what the routing layer consumes (the board's ratio times
    the fee factor) — `None` when no board evidence spoke, meaning the router
    keeps the provider's static rate rather than a fabricated one.
    `sats_per_1k_tokens` is the pre-commit price the exchange quotes; it is
    `None` only when the caller supplied no sats base (the sats denomination
    belongs to the exchange's configuration, not to quota evidence).
    `estimated=True` marks the no-evidence fallback: a real price (base cost
    plus fee) honestly labeled, never a presented fake.
    """

    model: str
    provider: str
    burn_ratio: float | None
    fee_rate: float
    routing_multiplier: float | None
    sats_per_1k_tokens: int | None
    estimated: bool
    price_version: str
    quoted_at_ts: float

    def __post_init__(self) -> None:
        if not self.model or not self.provider:
            raise ValueError("quote needs a model and a provider")
        if self.fee_rate < 0:
            raise ValueError("fee_rate must be nonnegative")
        if self.routing_multiplier is not None and self.routing_multiplier <= 0:
            raise ValueError("routing_multiplier must be positive")
        if self.sats_per_1k_tokens is not None and self.sats_per_1k_tokens < 0:
            raise ValueError("sats_per_1k_tokens must be nonnegative")
        if not self.price_version:
            raise ValueError("quote needs a price_version")


def shadow_price_quote(
    *,
    model: str,
    provider: str,
    reading: BurnRatioReading | None,
    fee_rate: float,
    sats_base_per_1k: float,
    price_version: str,
    now_ts: float | None = None,
) -> ShadowPriceQuote:
    """Price one model call from the board's reading.

    A `None` reading (no board evidence for this window) prices at base cost
    plus fee, `estimated=True`, `routing_multiplier=None` — the router keeps
    its static rate and nothing pretends scarcity exists. A real reading
    scales by exactly the board's computed ratio, in both the routing
    multiplier and the sats price, so the two legs cannot disagree.
    """
    quoted_at = time.time() if now_ts is None else now_ts
    if reading is None:
        multiplier = None
        ratio = None
        sats = round(sats_base_per_1k * (1 + fee_rate))
        return ShadowPriceQuote(
            model=model,
            provider=provider,
            burn_ratio=ratio,
            fee_rate=fee_rate,
            routing_multiplier=multiplier,
            sats_per_1k_tokens=sats,
            estimated=True,
            price_version=price_version,
            quoted_at_ts=quoted_at,
        )
    ratio = board_burn_ratio(reading)
    # A zero ratio (valid window, `used == 0`) carries no scarcity evidence —
    # a 0.0 multiplier would both be rejected by the quote's positivity guard
    # and wrongly advertise a free route — so fall back to the estimated price.
    if ratio is None or ratio == 0.0:
        multiplier = None
        sats = round(sats_base_per_1k * (1 + fee_rate))
        return ShadowPriceQuote(
            model=model,
            provider=provider,
            burn_ratio=None,
            fee_rate=fee_rate,
            routing_multiplier=None,
            sats_per_1k_tokens=sats,
            estimated=True,
            price_version=price_version,
            quoted_at_ts=quoted_at,
        )
    multiplier = ratio * (1 + fee_rate)
    sats = round(sats_base_per_1k * multiplier)
    return ShadowPriceQuote(
        model=model,
        provider=provider,
        burn_ratio=ratio,
        fee_rate=fee_rate,
        routing_multiplier=multiplier,
        sats_per_1k_tokens=sats,
        estimated=False,
        price_version=price_version,
        quoted_at_ts=quoted_at,
    )


@runtime_checkable
class ShadowPriceBoard(Protocol):
    """Publishes quotes to the routing layer; one current quote per pair."""

    def install(self, quote: ShadowPriceQuote) -> None:
        """Publish (or replace) the current quote for (model, provider)."""
        ...

    def current(self, model: str, provider: str) -> ShadowPriceQuote | None:
        """The current quote, or `None` when the board has not spoken."""
        ...


class InMemoryShadowPriceBoard:
    """The reference board: latest quote wins, nothing persists.

    The engine's default board. A composition root that computes quotes from
    the quota board's evidence installs them here (or swaps in its own board
    via `set_default_shadow_price_board`); the router reads through the
    registry, so which implementation holds the quotes is invisible to it.
    """

    def __init__(self) -> None:
        self._quotes: dict[tuple[str, str], ShadowPriceQuote] = {}

    def install(self, quote: ShadowPriceQuote) -> None:
        self._quotes[(quote.model, quote.provider)] = quote

    def current(self, model: str, provider: str) -> ShadowPriceQuote | None:
        return self._quotes.get((model, provider))


_default_board: ShadowPriceBoard | None = None


def get_default_shadow_price_board() -> ShadowPriceBoard:
    """The process-wide board the router consults (lazily created).

    Same idiom as `maistro.quota.usage_log.get_default_usage_log`: one
    process-wide singleton so the router and every publisher agree on where
    the current price lives.
    """
    global _default_board
    if _default_board is None:
        _default_board = InMemoryShadowPriceBoard()
    return _default_board


def set_default_shadow_price_board(board: ShadowPriceBoard | None) -> None:
    """Replace (or, with `None`, reset to lazy re-creation of) the board."""
    global _default_board
    _default_board = board
