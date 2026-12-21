"""The shadow-price board: sats per 1k tokens, priced from quota burn ratio
(#2889 slice `credit-exchange-loop`, #3086).

The self-expansion loop closes when the quota board's burn ratio becomes the
price signal (owner decision on #2889, 2026-12-14): an underburned quota is
surplus, so the price drops below the anchor; an overburned quota is scarce,
so the price rises above it. :class:`ShadowPriceBoard` exposes exactly that —
``get_shadow_price(model, tier)`` in sats per 1k tokens — as the quote the
conductor counterparty executes sats-to-provider-credit exchanges at
(:meth:`maistro.protocols.coins.CoinLedger.exchange_sats_for_credits`).

**One burn-ratio authority.** The board does not re-implement pacing. It
consumes canonical :class:`~maistro.quota.pacing.QuotaPaceSnapshot` telemetry
— the same snapshots the Workshop quota board streams — and derives the
pressure multiplier from the snapshot's own ``burn_ratio``, reusing the
window-aware clamp bounds from ``maistro.router.scarcity`` (one constant, not
two modules that happen to agree).

**The honesty invariant carries over unchanged.** A stale, missing, or
out-of-window snapshot is ``UNKNOWN``/``EXHAUSTED``/``EXPIRED``/
``NOT_STARTED`` — no burn ratio, no price. The board returns ``None`` and the
exchange refuses: ``UNKNOWN != 0%`` (SPEC-121626-52fd @AC-14) means an
unmeasured quota is never priced, never priced *free*. An ``UNLIMITED`` quota
prices at the floor (the pacing snapshot's own surplus pressure), because
surplus is the honest reading of an unlimited window.

**Anchors are configured, never hardcoded.** The board holds whatever
``(model, tier) -> sats per 1k tokens`` anchors its operator configured. No
model list ships here — a model the operator did not anchor is unpriced
(``None``), the same dynamic-discovery rule the router's shadow pricing
follows. The anchor is the tier's list price in sats; the board only applies
the burn-ratio pressure on top of what the operator already priced.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from maistro.quota.pacing import QuotaPaceSnapshot
from maistro.router.scarcity import SHADOW_PRESSURE_CAP, SHADOW_PRESSURE_FLOOR


def _is_finite_positive(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) > 0.0
    )


def _require_key(model: str, tier: str) -> tuple[str, str]:
    if not isinstance(model, str) or not model.strip():
        raise ValueError("model must be a non-empty model id")
    if not isinstance(tier, str) or not tier.strip():
        raise ValueError("tier must be a non-empty tier id")
    return (model, tier)


@dataclass(frozen=True)
class ShadowPrice:
    """One quoted price: sats per 1k tokens for a model tier, with provenance.

    ``burn_ratio`` and ``pressure_multiplier`` carry the telemetry the quote
    was computed from, so a receipt can show *why* a tier cost what it cost.
    ``pressure_multiplier`` is the same clamp the pacing board streams —
    underburned below 1.0, overburned above it, bounded to
    ``[SHADOW_PRESSURE_FLOOR, SHADOW_PRESSURE_CAP]``. ``burn_ratio`` is the
    measured ratio when one exists and ``None`` when the quote priced an
    explicitly surplus (UNLIMITED) window — a missing measurement is never
    rewritten as a number.
    """

    model: str
    tier: str
    sats_per_1k_tokens: float
    anchor_sats_per_1k_tokens: float
    burn_ratio: float | None
    pressure_multiplier: float


class ShadowPriceBoard:
    """Prices model tiers in sats per 1k tokens from quota burn ratio.

    The conductor-side counterparty reads its quotes here and executes
    exchanges through the coin ledger; nothing else prices an exchange. The
    board holds no money and grants no authority — it is the price signal the
    loop's pay step consumes.
    """

    def __init__(self, anchors: Mapping[tuple[str, str], float]) -> None:
        """Configure the anchor prices (list price, sats per 1k tokens).

        Every anchor must be a positive finite number; a zero or negative
        anchor would let an overburned quota price at or below zero, and a
        non-finite one would poison every quote downstream.
        """
        priced: dict[tuple[str, str], float] = {}
        for (model, tier), anchor in anchors.items():
            _require_key(model, tier)
            if not _is_finite_positive(anchor):
                raise ValueError(
                    f"anchor for ({model!r}, {tier!r}) must be a positive finite "
                    "sats-per-1k-tokens price"
                )
            priced[(model, tier)] = float(anchor)
        self._anchors = priced
        self._paces: dict[tuple[str, str], QuotaPaceSnapshot] = {}

    def record_pace(self, *, model: str, tier: str, snapshot: QuotaPaceSnapshot) -> None:
        """Record the latest quota pacing telemetry for one model tier.

        The snapshot is stored as given — its own status already encodes the
        honesty verdict (``UNKNOWN`` for stale telemetry, ``EXHAUSTED`` for a
        quota with nothing left to sell), so pricing reads the same facts the
        Workshop board streams.
        """
        key = _require_key(model, tier)
        if not isinstance(snapshot, QuotaPaceSnapshot):
            raise TypeError("snapshot must be a QuotaPaceSnapshot")
        self._paces[key] = snapshot

    def get_shadow_price(self, model: str, tier: str) -> ShadowPrice | None:
        """Quote sats per 1k tokens for one model tier, or ``None`` when
        unpriced.

        ``None`` is fail-closed, and it is *not* free: no configured anchor or
        telemetry without a usable burn signal (``UNKNOWN``, ``EXHAUSTED``,
        ``EXPIRED``, ``NOT_STARTED``) yields no quote, and a ``None`` quote
        must refuse the exchange rather than price it at the anchor.
        """
        key = _require_key(model, tier)
        anchor = self._anchors.get(key)
        if anchor is None:
            return None
        snapshot = self._paces.get(key)
        if snapshot is None:
            return None
        burn_ratio: float | None
        pressure_opt: float | None
        if snapshot.burn_ratio is not None:
            burn_ratio = float(snapshot.burn_ratio)
            pressure_opt = min(SHADOW_PRESSURE_CAP, max(SHADOW_PRESSURE_FLOOR, snapshot.burn_ratio))
        else:
            # No burn ratio: only an explicitly surplus window (UNLIMITED)
            # carries an honest pressure — the pacing board's own floor
            # multiplier. Every other no-ratio status (UNKNOWN, EXHAUSTED,
            # EXPIRED, NOT_STARTED) has ``pressure_multiplier=None`` and stays
            # unpriced.
            pressure_opt = snapshot.pressure_multiplier
            burn_ratio = None
            if pressure_opt is None:
                return None
        return ShadowPrice(
            model=model,
            tier=tier,
            sats_per_1k_tokens=anchor * pressure_opt,
            anchor_sats_per_1k_tokens=anchor,
            burn_ratio=burn_ratio,
            pressure_multiplier=pressure_opt,
        )
