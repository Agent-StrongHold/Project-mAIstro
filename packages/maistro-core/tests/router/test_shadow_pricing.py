"""Behavioral and Hypothesis property tests for Slice 2E Turing shadow pricing."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from maistro.router.scarcity import (
    INELIGIBLE_COST,
    SHADOW_PRESSURE_CAP,
    SHADOW_PRESSURE_FLOOR,
    DiscoveredModelCandidate,
    compute_shadow_price,
    rank_discovered_models_by_shadow_price,
)


class TestComputeShadowPrice:
    def test_exact_formula_and_clamping_bounds(self) -> None:
        assert SHADOW_PRESSURE_FLOOR == 0.25
        assert SHADOW_PRESSURE_CAP == 8.0

        # Neutral pace (window_left == quota_left) -> 1.0x anchor
        assert compute_shadow_price(2.0, 0.5, 0.5) == pytest.approx(2.0)

        # Abundant quota near end of window -> clamped to 0.25x anchor
        assert compute_shadow_price(4.0, 0.05, 0.9) == pytest.approx(1.0)
        assert compute_shadow_price(4.0, 0.0, 0.5) == pytest.approx(1.0)
        assert compute_shadow_price(4.0, -0.2, 0.5) == pytest.approx(1.0)

        # Scarce quota with lots of window remaining -> clamped to 8.0x anchor
        assert compute_shadow_price(2.0, 0.95, 0.01) == pytest.approx(16.0)

        # Intermediate ratio -> exact anchor * (window_left / quota_left)
        assert compute_shadow_price(3.0, 0.6, 0.3) == pytest.approx(6.0)

    def test_exhausted_or_invalid_inputs_fail_closed_to_ineligible(self) -> None:
        for bad in (
            (1.0, 0.5, 0.0),
            (1.0, 0.5, -0.1),
            (-1.0, 0.5, 0.5),
            (math.nan, 0.5, 0.5),
            (math.inf, 0.5, 0.5),
            (1.0, math.nan, 0.5),
            (1.0, 0.5, math.inf),
            (True, 0.5, 0.5),  # type: ignore[arg-type]
        ):
            assert compute_shadow_price(*bad) == INELIGIBLE_COST


class TestHypothesisShadowPricing:
    @settings(max_examples=80, deadline=None)
    @given(
        anchor=st.floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False),
        window_left=st.floats(min_value=-1.0, max_value=2.0, allow_nan=False, allow_infinity=False),
        quota_left=st.floats(min_value=1e-6, max_value=2.0, allow_nan=False, allow_infinity=False),
    )
    def test_shadow_price_always_within_clamped_anchor_bounds(
        self, anchor: float, window_left: float, quota_left: float
    ) -> None:
        price = compute_shadow_price(anchor, window_left, quota_left)
        assert (
            anchor * SHADOW_PRESSURE_FLOOR - 1e-12 <= price <= anchor * SHADOW_PRESSURE_CAP + 1e-12
        )

    @settings(max_examples=80, deadline=None)
    @given(
        anchor=st.floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
        window_left=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        q_low=st.floats(min_value=1e-4, max_value=0.5, allow_nan=False, allow_infinity=False),
        q_delta=st.floats(min_value=0.0, max_value=0.5, allow_nan=False, allow_infinity=False),
    )
    def test_shadow_price_monotonically_non_increasing_in_quota_left(
        self, anchor: float, window_left: float, q_low: float, q_delta: float
    ) -> None:
        p_scarce = compute_shadow_price(anchor, window_left, q_low)
        p_abundant = compute_shadow_price(anchor, window_left, q_low + q_delta)
        assert p_scarce >= p_abundant - 1e-12

    @settings(max_examples=80, deadline=None)
    @given(
        anchor=st.floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
        w_low=st.floats(min_value=0.0, max_value=0.5, allow_nan=False, allow_infinity=False),
        w_delta=st.floats(min_value=0.0, max_value=0.5, allow_nan=False, allow_infinity=False),
        quota_left=st.floats(min_value=1e-4, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    def test_shadow_price_monotonically_non_decreasing_in_window_left(
        self, anchor: float, w_low: float, w_delta: float, quota_left: float
    ) -> None:
        p_late = compute_shadow_price(anchor, w_low, quota_left)
        p_early = compute_shadow_price(anchor, w_low + w_delta, quota_left)
        assert p_early >= p_late - 1e-12


class TestRankDiscoveredModels:
    def test_ranks_dynamically_discovered_models_with_ineligible_tail(self) -> None:
        candidates = [
            DiscoveredModelCandidate(
                model_id="gateway/scarce-model",
                provider="prov-a",
                paygo_anchor=2.0,
                window_left_fraction=0.8,
                quota_left_fraction=0.1,  # pressure 8.0 -> 16.0
                quality=0.95,
            ),
            DiscoveredModelCandidate(
                model_id="gateway/expiring-surplus",
                provider="prov-b",
                paygo_anchor=4.0,
                window_left_fraction=0.0,  # pressure 0.25 -> 1.0
                quota_left_fraction=0.9,
                quality=0.85,
            ),
            {
                "model_id": "gateway/unknown-telemetry",
                "provider": "prov-c",
                "paygo_anchor": 1.0,
                "window_left_fraction": None,
                "quota_left_fraction": None,
                "quality": 0.99,
            },
            {
                "model_id": "gateway/exhausted",
                "provider": "prov-d",
                "paygo_anchor": 1.0,
                "window_left_fraction": 0.5,
                "quota_left_fraction": 0.0,
                "quality": 0.9,
            },
        ]
        ranked = rank_discovered_models_by_shadow_price(candidates)
        assert [m.model_id for m in ranked] == [
            "gateway/expiring-surplus",
            "gateway/scarce-model",
            "gateway/unknown-telemetry",
            "gateway/exhausted",
        ]
        assert ranked[0].eligible is True
        assert ranked[0].shadow_price == pytest.approx(1.0)
        assert ranked[0].pressure_multiplier == pytest.approx(0.25)
        assert ranked[1].eligible is True
        assert ranked[1].shadow_price == pytest.approx(16.0)
        assert ranked[1].pressure_multiplier == pytest.approx(8.0)
        assert ranked[2].eligible is False
        assert ranked[2].shadow_price == INELIGIBLE_COST
        assert ranked[2].pressure_multiplier is None
        assert ranked[3].eligible is False
        assert ranked[3].shadow_price == INELIGIBLE_COST
        assert ranked[3].pressure_multiplier is None
