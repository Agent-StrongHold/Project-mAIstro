"""Scarcity-based effective cost computation.

Cost = 1 / ln(remaining_daily_tokens)

Providers with larger budgets are naturally cheaper.
Cost rises smoothly as tokens get consumed — no cliffs.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from maistro.types.model import normalized_daily_budget

from maistro.types.model import normalized_daily_budget

if TYPE_CHECKING:
    from maistro.types.model import ProviderConfig

# Max in-budget scarcity cost is 1/ln(2.0) (remaining floored at 2.0). Over-quota
# paid usage must sit strictly above this ceiling so free in-budget quota always
# wins on the router's cost-in-denominator score. Public: the scorer's
# normalizer anchors its paygo band on this same value — one constant, not two
# modules that happen to agree today.
OVER_QUOTA_FLOOR: float = 1.0 / math.log(2.0) + 1.0
_OVER_QUOTA_FLOOR = OVER_QUOTA_FLOOR  # backwards-compat alias

# Returned for over-quota-without-paygo providers; the scorer FILTERS on this
# (returns None) rather than scoring it. Shared constant, not a magic number
# duplicated across two modules — changing one side used to silently disable
# the filter.
INELIGIBLE_COST: float = 999.0

# Window-aware shadow pricing clamp bounds (SPEC-121626-52fd @AC-14).
SHADOW_PRESSURE_FLOOR: float = 0.25
SHADOW_PRESSURE_CAP: float = 8.0


def _daily_budget(provider: ProviderConfig) -> float:
    """Normalize free_tokens to a daily budget regardless of billing cycle.

    Delegates to the single canonical formula (`maistro.types.model.
    normalized_daily_budget`, #1205) — scarcity is its production authority,
    not a second implementation. An unknown `provider.billing_cycle` raises
    `UnknownBillingCycleError` here instead of silently pricing the provider
    as a monthly plan.
    """
    return normalized_daily_budget(provider.free_tokens, provider.billing_cycle)


def compute_effective_cost(usage_pct: float, provider: ProviderConfig) -> float:
    """Compute effective cost based on token scarcity.

    cost = 1 / ln(remaining_daily_tokens)

    - Providers with large budgets are naturally cheap
    - Cost rises smoothly as tokens deplete
    - Over quota without paygo: INELIGIBLE_COST (the scorer filters, never scores)
    - Over quota with paygo: above the in-budget ceiling, scaled by overage rate
    - Zero free tokens: 1.0
    """
    has_paygo = provider.overage_cost_per_1k_input > 0 or provider.overage_cost_per_1k_output > 0

    if usage_pct >= 1.0:
        if has_paygo:
            # In-budget scarcity cost lives on the 1/ln(remaining) scale and
            # tops out at 1/ln(2) (remaining floored at 2.0). Paid overage must
            # always cost MORE than any in-budget free provider, otherwise the
            # router (which divides by cost) would prefer paying over using
            # free in-budget quota. Anchor the floor just above that ceiling,
            # then add a term proportional to the average overage rate so that
            # pricier providers rank below cheaper ones.
            avg_rate = (
                provider.overage_cost_per_1k_input + provider.overage_cost_per_1k_output
            ) / 2.0
            return _OVER_QUOTA_FLOOR + avg_rate
        return INELIGIBLE_COST

    daily = _daily_budget(provider)
    if daily <= 0:
        return 1.0

    remaining = daily * max(0.01, 1.0 - usage_pct)
    return 1.0 / math.log(max(remaining, 2.0))


def _is_finite_number(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def compute_shadow_price(
    paygo_anchor: float,
    window_left_fraction: float,
    quota_left_fraction: float,
) -> float:
    """Compute window-aware Turing shadow price over a paygo anchor.

    - Returns :data:`INELIGIBLE_COST` fail-closed when ``quota_left_fraction <= 0``
      or when any input is non-finite, boolean, or ``paygo_anchor < 0``.
    - When ``window_left_fraction <= 0``, clamps pressure to
      :data:`SHADOW_PRESSURE_FLOOR` (``0.25``).
    - Otherwise returns ``paygo_anchor * clamp(window_left / quota_left, 0.25, 8.0)``.
    """
    if (
        not _is_finite_number(paygo_anchor)
        or not _is_finite_number(window_left_fraction)
        or not _is_finite_number(quota_left_fraction)
    ):
        return INELIGIBLE_COST

    anchor = float(paygo_anchor)
    window_left = float(window_left_fraction)
    quota_left = float(quota_left_fraction)

    if anchor < 0.0 or quota_left <= 0.0:
        return INELIGIBLE_COST

    if window_left <= 0.0:
        pressure = SHADOW_PRESSURE_FLOOR
    else:
        ratio = window_left / quota_left
        pressure = min(SHADOW_PRESSURE_CAP, max(SHADOW_PRESSURE_FLOOR, ratio))
    return anchor * pressure


@dataclass(frozen=True)
class DiscoveredModelCandidate:
    """Gateway-discovered model telemetry candidate for shadow-price ranking."""

    model_id: str
    provider: str
    paygo_anchor: float
    window_left_fraction: float | None
    quota_left_fraction: float | None
    quality: float = 1.0


@dataclass(frozen=True)
class ShadowPricedModel:
    """Ranked shadow-price evaluation for one dynamically discovered model."""

    model_id: str
    provider: str
    paygo_anchor: float
    shadow_price: float
    pressure_multiplier: float | None
    eligible: bool
    quality: float


def _coerce_discovered_candidate(
    raw: DiscoveredModelCandidate | Mapping[str, Any],
) -> DiscoveredModelCandidate:
    if isinstance(raw, DiscoveredModelCandidate):
        return raw
    return DiscoveredModelCandidate(
        model_id=str(raw.get("model_id", "")),
        provider=str(raw.get("provider", "")),
        paygo_anchor=raw.get("paygo_anchor", -1.0),
        window_left_fraction=raw.get("window_left_fraction"),
        quota_left_fraction=raw.get("quota_left_fraction"),
        quality=float(raw.get("quality", 1.0))
        if _is_finite_number(raw.get("quality", 1.0))
        else 0.0,
    )


def rank_discovered_models_by_shadow_price(
    candidates: Sequence[DiscoveredModelCandidate | Mapping[str, Any]],
) -> tuple[ShadowPricedModel, ...]:
    """Rank dynamically discovered gateway models by window-aware shadow price.

    Operates strictly over caller-supplied gateway-discovered candidates with
    zero hardcoded model lists. Candidates with missing, stale, or invalid
    quota/window telemetry fail closed to ``eligible=False`` and
    :data:`INELIGIBLE_COST` and sort after all eligible models.
    """
    evaluated: list[ShadowPricedModel] = []
    for raw in candidates:
        cand = _coerce_discovered_candidate(raw)
        if cand.window_left_fraction is None or cand.quota_left_fraction is None:
            evaluated.append(
                ShadowPricedModel(
                    model_id=cand.model_id,
                    provider=cand.provider,
                    paygo_anchor=float(cand.paygo_anchor)
                    if _is_finite_number(cand.paygo_anchor)
                    else 0.0,
                    shadow_price=INELIGIBLE_COST,
                    pressure_multiplier=None,
                    eligible=False,
                    quality=cand.quality,
                )
            )
            continue

        price = compute_shadow_price(
            cand.paygo_anchor,
            cand.window_left_fraction,
            cand.quota_left_fraction,
        )
        eligible = price != INELIGIBLE_COST
        pressure: float | None = None
        if eligible:
            if cand.window_left_fraction <= 0.0:
                pressure = SHADOW_PRESSURE_FLOOR
            else:
                pressure = min(
                    SHADOW_PRESSURE_CAP,
                    max(
                        SHADOW_PRESSURE_FLOOR,
                        cand.window_left_fraction / cand.quota_left_fraction,
                    ),
                )
        evaluated.append(
            ShadowPricedModel(
                model_id=cand.model_id,
                provider=cand.provider,
                paygo_anchor=float(cand.paygo_anchor)
                if _is_finite_number(cand.paygo_anchor)
                else 0.0,
                shadow_price=price,
                pressure_multiplier=pressure,
                eligible=eligible,
                quality=cand.quality,
            )
        )

    evaluated.sort(
        key=lambda item: (
            0 if item.eligible else 1,
            item.shadow_price,
            -item.quality,
            item.model_id,
            item.provider,
        )
    )
    return tuple(evaluated)
