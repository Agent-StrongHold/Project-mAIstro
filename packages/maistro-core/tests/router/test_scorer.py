"""Tests for router scorer — normalization boundaries, over-quota filter, ordering."""

from __future__ import annotations

import math
from typing import ClassVar

import pytest

import maistro.router.scorer as scorer_mod
from maistro.decisions.utility import MULTIPLIER_MAX, MULTIPLIER_MIN
from maistro.router.scarcity import INELIGIBLE_COST, OVER_QUOTA_FLOOR
from maistro.router.scorer import (
    _NORM_CAP_IN_BUDGET,
    _RAW_CEIL,
    _RAW_FLOOR,
    _normalize_cost,
    score_candidate,
)
from maistro.router.speed import compute_speed_bonus
from maistro.types.model import ModelCandidate

# ─── _normalize_cost boundaries ──────────────────────────────────────────────
#
# The domain is the REALISTIC band of raw scarcity costs, not the theoretical
# 1/ln(2) ceiling. Measured (2026-07): the old ceiling capped the cost term's
# influence at ~10% of the score at cost_weight=1.0, across a 1000x budget span.


class TestNormalizeCost:
    def test_zero_returns_zero(self):
        assert _normalize_cost(0.0) == 0.0

    def test_negative_returns_zero(self):
        assert _normalize_cost(-1.0) == 0.0

    def test_realistic_band_spans_zero_to_one(self):
        """The endpoints that actually occur map to the endpoints of [0, 1]."""
        assert _normalize_cost(_RAW_FLOOR) == pytest.approx(0.0, abs=0.01)
        assert _normalize_cost(_RAW_CEIL) == pytest.approx(1.0, abs=0.01)

    def test_mid_band_is_proportional(self):
        mid = (_RAW_FLOOR + _RAW_CEIL) / 2
        assert _normalize_cost(mid) == pytest.approx(0.5, abs=0.01)

    def test_paygo_is_above_every_in_budget_value(self):
        """Paid overage must never look cheaper than any free in-budget quota."""
        deep_exhaustion = 1.0 / math.log(2.0)  # theoretical in-budget max
        cheapest_paygo = _normalize_cost(OVER_QUOTA_FLOOR + 0.001)
        assert cheapest_paygo > _normalize_cost(deep_exhaustion)
        assert cheapest_paygo > 3.0

    def test_paygo_rate_ordering_preserved(self):
        assert _normalize_cost(OVER_QUOTA_FLOOR + 0.5) > _normalize_cost(OVER_QUOTA_FLOOR + 0.1)

    def test_large_budget_still_differentiates(self):
        """100M and 1B budgets produce DIFFERENT normalized costs (no floor clamp)."""
        raw_100m = 1.0 / math.log(100_000_000 * 0.9)
        raw_1b = 1.0 / math.log(1_000_000_000 * 0.9)
        norm_100m = _normalize_cost(raw_100m)
        norm_1b = _normalize_cost(raw_1b)
        assert norm_100m > norm_1b
        assert norm_100m > 0

    def test_small_budget_high_usage_near_one(self):
        """1K budget at 99% → near the top of the realistic band."""
        remaining = 1000 * 0.01
        raw = 1.0 / math.log(max(remaining, 2.0))
        result = _normalize_cost(raw)
        assert 0.8 < result <= 3.0

    def test_monotonic_across_the_full_domain(self):
        probes = [0.001, _RAW_FLOOR, 0.1, _RAW_CEIL, 0.5, 1.0, OVER_QUOTA_FLOOR + 0.01]
        normalized = [_normalize_cost(p) for p in probes]
        assert normalized == sorted(normalized)


class TestCostWeightActuallyWeighs:
    """Item-15 acceptance: the score delta between a cheap-and-good and an
    expensive-and-good model, tabulated at cost_weight 0.0 / 0.5 / 1.0.

    Under the old normalizer the maximum spread at cost_weight=1.0 was ~10%,
    while the docstring said "cost and quality weighted equally". These pin the
    new contract: ~2x at 1.0, ~sqrt(2) at 0.5, exactly 1x at 0.0.
    """

    @staticmethod
    def _score(cost_weight: float, usage_pct: float, free_tokens: int) -> float:
        class Routing:
            quality_weight = 1.0
            priority_multipliers: ClassVar[dict[str, float]] = {"standard": 1.0}

        Routing.cost_weight = cost_weight
        candidate = score_candidate(
            "m1",
            FakeModelCfg(quality=0.9),
            FakeProviderCfg(free_tokens=free_tokens),
            FakeIntent(),
            Routing(),
            usage_pct=usage_pct,
        )
        assert candidate is not None
        return candidate.score

    @pytest.mark.parametrize(
        ("cost_weight", "expected_ratio", "tolerance"),
        [
            (0.0, 1.0, 0.001),
            (0.5, 2.0**0.5, 0.15),
            (1.0, 2.0, 0.3),
        ],
    )
    def test_cheap_vs_expensive_score_ratio(self, cost_weight, expected_ratio, tolerance):
        cheap = self._score(cost_weight, usage_pct=0.0, free_tokens=1_000_000_000)
        expensive = self._score(cost_weight, usage_pct=0.99, free_tokens=10_000)
        assert cheap / expensive == pytest.approx(expected_ratio, abs=tolerance)


class TestQualityAdjustments:
    """Items 17-18: metadata absence must not outscore presence, and quality
    must not saturate into universal ties."""

    def test_unmatched_strengths_score_equals_no_strengths(self):
        """Declaring strengths that don't match this intent must cost nothing —
        the old 0.90 penalty made deleting the metadata field optimal."""

        class NoStrengthsCfg(FakeModelCfg):
            def __init__(self):
                super().__init__()
                self.strengths = []

        class UnmatchedCfg(FakeModelCfg):
            def __init__(self):
                super().__init__()
                self.strengths = ["poetry"]  # declared, not preferred by intent

        args = (FakeProviderCfg(free_tokens=10000), FakeIntent(), FakeRoutingCfg())
        none_declared = score_candidate("m1", NoStrengthsCfg(), *args, usage_pct=0.5)
        unmatched = score_candidate("m2", UnmatchedCfg(), *args, usage_pct=0.5)
        assert none_declared is not None and unmatched is not None
        assert unmatched.score == pytest.approx(none_declared.score)

    def test_matched_strengths_still_score_higher(self):
        class UnmatchedCfg(FakeModelCfg):
            def __init__(self):
                super().__init__()
                self.strengths = ["poetry"]

        args = (FakeProviderCfg(free_tokens=10000), FakeIntent(), FakeRoutingCfg())
        matched = score_candidate("m1", FakeModelCfg(), *args, usage_pct=0.5)
        unmatched = score_candidate("m2", UnmatchedCfg(), *args, usage_pct=0.5)
        assert matched is not None and unmatched is not None
        assert matched.score > unmatched.score

    def test_two_strong_models_do_not_saturate_into_a_tie(self):
        """The old double min(1.0, ...) clamp collapsed every strong model to
        quality exactly 1.0, and 1.0**anything == 1.0 — selection then fell
        through to list order. Distinct inputs must produce distinct scores."""
        args = (FakeProviderCfg(free_tokens=10000), FakeIntent(), FakeRoutingCfg())
        very_good = score_candidate("m1", FakeModelCfg(quality=0.95), *args, usage_pct=0.5)
        excellent = score_candidate("m2", FakeModelCfg(quality=1.0), *args, usage_pct=0.5)
        assert very_good is not None and excellent is not None
        assert excellent.score > very_good.score


# ─── score_candidate filter ─────────────────────────────────────────────────


class FakeModelCfg:
    def __init__(self, quality=0.8):
        self.quality = quality
        self.strengths = ["coding"]
        self.speed = 0.7
        self.litellm_id = "test-model"
        self.provider = "azure"
        self.tier = "pro"


class FakeProviderCfg:
    def __init__(self, free_tokens=10000, paygo=False):
        self.free_tokens = free_tokens
        self.billing_cycle = "daily"
        self.overage_cost_per_1k_input = 0.01 if paygo else 0
        self.overage_cost_per_1k_output = 0.02 if paygo else 0


class FakeIntent:
    tier = "standard"
    preferred_strengths: ClassVar[list[str]] = ["coding"]
    task_type = "code"


class FakeRoutingCfg:
    quality_weight = 1.0
    cost_weight = 0.4
    priority_multipliers: ClassVar[dict[str, float]] = {"standard": 1.0}


class TestScoreCandidate:
    def test_over_quota_no_paygo_returns_none(self):
        """Over quota without paygo → filtered (None), not scored."""
        result = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=1000, paygo=False),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=1.5,
        )
        assert result is None

    def test_over_quota_with_paygo_returns_penalized_score(self):
        """Over quota with paygo → scored, but penalized (lower than in-budget)."""
        in_budget = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000, paygo=True),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=0.5,
        )
        over_quota = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000, paygo=True),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=1.5,
        )
        assert in_budget is not None
        assert over_quota is not None
        assert over_quota.score < in_budget.score

    def test_lower_usage_scores_higher(self):
        """Less usage → cheaper → higher score."""
        low = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=0.1,
        )
        high = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=0.9,
        )
        assert low is not None and high is not None
        assert low.score > high.score

    def test_higher_quality_scores_higher(self):
        """Better quality → higher score at same cost."""
        good = score_candidate(
            "m1",
            FakeModelCfg(quality=0.95),
            FakeProviderCfg(free_tokens=10000),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=0.5,
        )
        bad = score_candidate(
            "m1",
            FakeModelCfg(quality=0.5),
            FakeProviderCfg(free_tokens=10000),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=0.5,
        )
        assert good is not None and bad is not None
        assert good.score > bad.score

    def test_cost_weight_zero_ignores_cost(self):
        """cost_weight=0 → same score regardless of usage."""

        class NoCostRouting:
            quality_weight = 1.0
            cost_weight = 0.0
            priority_multipliers: ClassVar[dict[str, float]] = {"standard": 1.0}

        cheap = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000),
            FakeIntent(),
            NoCostRouting(),
            usage_pct=0.1,
        )
        dear = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000),
            FakeIntent(),
            NoCostRouting(),
            usage_pct=0.9,
        )
        assert cheap is not None and dear is not None
        assert cheap.score == pytest.approx(dear.score, abs=0.001)


class TestShadowMultiplier:
    """The quota board's shadow price (#2891) reaches the score through
    `shadow_multiplier`, scaling only the paid-overage rate.

    These are the tests the mutation gate selects for the scorer's changed
    lines (`tests/router/test_scorer.py` is the mirror scope); the quota-side
    tests in `tests/quota/test_shadow_price.py` exercise the same seam through
    `RouterEngine` but cannot select or kill scorer mutants.
    """

    @staticmethod
    def _over_quota_paygo(shadow_multiplier: float | None) -> ModelCandidate | None:
        return score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000, paygo=True),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=1.5,
            shadow_multiplier=shadow_multiplier,
        )

    def test_underburned_ranks_cheaper_and_overburned_dearer_than_static(self) -> None:
        """Same provider, same usage: the board's ratio alone moves the price."""
        static = self._over_quota_paygo(None)
        under = self._over_quota_paygo(0.5)
        over = self._over_quota_paygo(2.0)
        assert static is not None and under is not None and over is not None
        assert under.effective_cost < static.effective_cost < over.effective_cost
        assert under.score > static.score > over.score
        # A cheaper real price never lets paid overage undercut free in-budget
        # supply: the floor holds.
        assert under.effective_cost > OVER_QUOTA_FLOOR

    def test_none_keeps_the_static_rate(self) -> None:
        """No quote → exactly the pre-#2891 behaviour, kwarg or not."""
        implicit = score_candidate(
            "m1",
            FakeModelCfg(),
            FakeProviderCfg(free_tokens=10000, paygo=True),
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=1.5,
        )
        explicit = self._over_quota_paygo(None)
        assert implicit is not None and explicit is not None
        assert implicit.effective_cost == pytest.approx(explicit.effective_cost)
        assert implicit.effective_cost == pytest.approx(OVER_QUOTA_FLOOR + 0.015)

    @pytest.mark.parametrize("dead", [0.0, -0.0, -1.0, -1e-9])
    def test_non_positive_multiplier_is_refused(self, dead: float) -> None:
        """0.0 would flatten every paid route onto the floor; a negative value
        would price over-quota supply below free in-budget supply. Neither is
        a price signal, so the scorer refuses it loudly — the same stance
        `ShadowPriceQuote` takes for a non-positive `routing_multiplier`."""
        with pytest.raises(ValueError, match="shadow_multiplier must be positive"):
            self._over_quota_paygo(dead)

    def test_positive_multiplier_survives_the_guard(self) -> None:
        """The guard is a boundary, not a filter: the smallest positive value
        still reaches `compute_effective_cost` (and prices at the floor)."""
        tiny = self._over_quota_paygo(1e-9)
        assert tiny is not None
        assert tiny.effective_cost == pytest.approx(OVER_QUOTA_FLOOR)

    def test_in_budget_cost_ignores_the_multiplier(self) -> None:
        """The multiplier scales the paygo overage rate only: in-budget
        scarcity cost is the board's evidence-free 1/ln(remaining) as before."""
        costs = []
        for multiplier in (None, 0.5, 2.0):
            candidate = score_candidate(
                "m1",
                FakeModelCfg(),
                FakeProviderCfg(free_tokens=10000, paygo=True),
                FakeIntent(),
                FakeRoutingCfg(),
                usage_pct=0.5,
                shadow_multiplier=multiplier,
            )
            assert candidate is not None
            costs.append(candidate.effective_cost)
        assert len(set(costs)) == 1

    def test_price_never_makes_an_unpaid_over_quota_route_eligible(self) -> None:
        """The multiplier rescales paid overage only: an over-quota provider
        without paygo stays filtered (None) whatever the board says."""
        assert (
            score_candidate(
                "m1",
                FakeModelCfg(),
                FakeProviderCfg(free_tokens=1000, paygo=False),
                FakeIntent(),
                FakeRoutingCfg(),
                usage_pct=1.5,
                shadow_multiplier=0.5,
            )
            is None
        )

    def test_rescale_is_linear_in_the_whole_overage_however_large(self) -> None:
        """The overage term is the entire excess above the floor, not a
        wrapped remainder: an overage larger than the floor itself (far
        outside realistic rates, where `%` and `-` coincide) still scales
        linearly, and a doubled price is exactly twice the excess."""
        pricey = FakeProviderCfg(free_tokens=10000, paygo=True)
        pricey.overage_cost_per_1k_input = 3.0
        pricey.overage_cost_per_1k_output = 3.0
        static = score_candidate(
            "m1", FakeModelCfg(), pricey, FakeIntent(), FakeRoutingCfg(), usage_pct=1.5
        )
        halved = score_candidate(
            "m1",
            FakeModelCfg(),
            pricey,
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=1.5,
            shadow_multiplier=0.5,
        )
        doubled = score_candidate(
            "m1",
            FakeModelCfg(),
            pricey,
            FakeIntent(),
            FakeRoutingCfg(),
            usage_pct=1.5,
            shadow_multiplier=2.0,
        )
        assert static is not None and halved is not None and doubled is not None
        assert static.effective_cost == pytest.approx(OVER_QUOTA_FLOOR + 3.0)
        assert halved.effective_cost == pytest.approx(OVER_QUOTA_FLOOR + 1.5)
        assert doubled.effective_cost == pytest.approx(OVER_QUOTA_FLOOR + 6.0)


class TestScorerMutationHardening:
    def test_module_constants_and_type_checking_guard(self) -> None:
        assert "RoutingConfig" not in vars(scorer_mod)
        assert 1.0 / math.log(1e9) == _RAW_FLOOR
        assert 1.0 / math.log(100.0) == _RAW_CEIL
        assert _NORM_CAP_IN_BUDGET == 3.0

    def test_normalize_cost_exact_boundaries_and_over_quota_formula(self) -> None:
        # Negative fraction between -1 and 0 kills `<= 0` -> `== 0` and `<= -1`.
        assert _normalize_cost(-0.5) == 0.0
        # Positive value below _RAW_FLOOR clamps to 0.0 (kills `max(scaled, -1.0)`).
        assert _normalize_cost(0.01) == 0.0
        # Deep in-budget exhaustion clamps at exact _NORM_CAP_IN_BUDGET (3.0, not 4.0).
        assert _normalize_cost(1.0) == 3.0
        # Over-quota paygo formula: _NORM_CAP_IN_BUDGET + (raw_cost - OVER_QUOTA_FLOOR).
        assert _normalize_cost(OVER_QUOTA_FLOOR + 2.5) == pytest.approx(5.5)

    def test_exact_formula_for_priority_default_exponent_strength_speed_and_rounding(self) -> None:
        class CustomModel(FakeModelCfg):
            def __init__(
                self, *, quality: float, strengths: list[str], speed: int, litellm_id: str
            ):
                super().__init__(quality=quality)
                self.strengths = strengths
                self.speed = speed
                self.litellm_id = litellm_id

        class CustomIntent:
            def __init__(self, tier: str, task_type: str, preferred: list[str]):
                self.tier = tier
                self.task_type = task_type
                self.preferred_strengths = preferred

        class CustomRouting:
            def __init__(self, quality_weight: float, cost_weight: float, mults: dict[str, float]):
                self.quality_weight = quality_weight
                self.cost_weight = cost_weight
                self.priority_multipliers = mults

        # Missing tier falls back to priority_mult=1.0 (kills 2.0 and 0.0).
        c_default = score_candidate(
            "m-default",
            CustomModel(quality=0.8, strengths=[], speed=0, litellm_id=""),
            FakeProviderCfg(free_tokens=10_000),
            CustomIntent("unknown-tier", "code", ["coding"]),
            CustomRouting(quality_weight=1.0, cost_weight=0.0, mults={"standard": 3.0}),
            usage_pct=0.123456,
        )
        assert c_default is not None
        assert c_default.litellm_id == "m-default"
        assert c_default.score == round(0.8**1.0, 4)
        assert c_default.usage_pct == 0.1235

        # Non-empty litellm_id is preserved (kills `or` -> `and`).
        # Non-trivial quality_weight=1.5, priority_mult=2.5 -> exponent=3.75 (kills all binary ops).
        # task_type="automation", speed=1000 -> speed_bonus=0.125 (kills speed_bonus math mutants).
        # Matched strength -> 1.15x (kills 2.15, +, etc.).
        expected_bonus = compute_speed_bonus("automation", 1000)
        assert expected_bonus == pytest.approx(0.125)
        adj_q = 0.713 * 1.15 * (1.0 + expected_bonus)
        c_matched = score_candidate(
            "m-matched",
            CustomModel(quality=0.713, strengths=["coding"], speed=1000, litellm_id="lit-matched"),
            FakeProviderCfg(free_tokens=10_000),
            CustomIntent("high", "automation", ["coding"]),
            CustomRouting(quality_weight=1.5, cost_weight=0.6, mults={"high": 2.5}),
            usage_pct=0.34567,
        )
        assert c_matched is not None
        assert c_matched.litellm_id == "lit-matched"
        assert c_matched.quality == round(adj_q, 3)
        raw_cost = 1.0 / math.log(10_000 * (1.0 - 0.34567))
        norm_cost = _normalize_cost(raw_cost)
        expected_score = (adj_q ** (1.5 * 2.5)) / ((1.0 + norm_cost) ** 0.6)
        assert c_matched.score == round(expected_score, 4)
        assert c_matched.effective_cost == round(raw_cost, 6)
        assert c_matched.usage_pct == 0.3457

        # Unmatched strength uses 1.0 (kills `else 0.0`).
        c_unmatched = score_candidate(
            "m-unmatched",
            CustomModel(quality=0.713, strengths=["poetry"], speed=1000, litellm_id="lit-u"),
            FakeProviderCfg(free_tokens=10_000),
            CustomIntent("high", "automation", ["coding"]),
            CustomRouting(quality_weight=1.0, cost_weight=0.0, mults={"high": 1.0}),
            usage_pct=0.5,
        )
        assert c_unmatched is not None
        assert c_unmatched.quality == round(0.713 * (1.0 + expected_bonus), 3)

        # quality_exponent floor = 0.1 (kills 1.1 and -0.9).
        c_floor = score_candidate(
            "m-floor",
            CustomModel(quality=0.5, strengths=[], speed=0, litellm_id="lit-f"),
            FakeProviderCfg(free_tokens=10_000),
            CustomIntent("standard", "code", []),
            CustomRouting(quality_weight=0.0, cost_weight=0.0, mults={"standard": 1.0}),
            usage_pct=0.5,
        )
        assert c_floor is not None
        assert c_floor.score == round(0.5**0.1, 4)

        # quality_exponent between 0.1 and 1.1 (0.5) kills `max(1.1, ...)`.
        c_mid_exp = score_candidate(
            "m-mid-exp",
            CustomModel(quality=0.5, strengths=[], speed=0, litellm_id="lit-m"),
            FakeProviderCfg(free_tokens=10_000),
            CustomIntent("standard", "code", []),
            CustomRouting(quality_weight=0.5, cost_weight=0.0, mults={"standard": 1.0}),
            usage_pct=0.5,
        )
        assert c_mid_exp is not None
        assert c_mid_exp.score == round(0.5**0.5, 4)

    @pytest.mark.parametrize(
        ("in_cost", "out_cost", "expected"),
        [
            (0.0, 0.0, False),
            (0.5, 0.0, True),
            (0.0, 0.5, True),
            (-0.5, 0.0, False),
            (0.0, -0.5, False),
        ],
    )
    def test_has_paygo_boundary_truth_table(
        self, in_cost: float, out_cost: float, expected: bool
    ) -> None:
        provider = FakeProviderCfg(free_tokens=10_000, paygo=False)
        provider.overage_cost_per_1k_input = in_cost
        provider.overage_cost_per_1k_output = out_cost
        candidate = score_candidate(
            "m1", FakeModelCfg(), provider, FakeIntent(), FakeRoutingCfg(), usage_pct=0.2
        )
        assert candidate is not None
        assert candidate.has_paygo is expected

    def test_ineligible_cost_uses_greater_or_equal_not_identity_or_equality(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Strictly greater than INELIGIBLE_COST kills `>=` -> `==` and `is`.
        monkeypatch.setattr(scorer_mod, "compute_effective_cost", lambda *_: INELIGIBLE_COST + 1.0)
        assert (
            score_candidate(
                "m1", FakeModelCfg(), FakeProviderCfg(), FakeIntent(), FakeRoutingCfg(), 0.5
            )
            is None
        )
        # Distinct float equal to INELIGIBLE_COST kills `>=` -> `is`.
        fresh_equal = float(repr(INELIGIBLE_COST))
        assert fresh_equal == INELIGIBLE_COST
        monkeypatch.setattr(scorer_mod, "compute_effective_cost", lambda *_: fresh_equal)
        assert (
            score_candidate(
                "m1", FakeModelCfg(), FakeProviderCfg(), FakeIntent(), FakeRoutingCfg(), 0.5
            )
            is None
        )


class TestPreferenceMultiplier:
    """The learned preference multiplier scales the score, inside fixed bounds.

    Every case pins an exact score. The fixture removes cost, speed and
    strength from the formula so the unscaled score is exactly the model's
    quality (0.8), and each expected value is that times the bounded
    multiplier. An ordering assertion would let a `*` -> `/` or a widened
    bound through; an exact product does not.
    """

    @pytest.fixture
    def score_with(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(scorer_mod, "compute_effective_cost", lambda *_: 0.0)
        monkeypatch.setattr(scorer_mod, "compute_speed_bonus", lambda *_: 0.0)

        class NoStrengthIntent(FakeIntent):
            preferred_strengths: ClassVar[list[str]] = []

        def score(*args: float) -> float:
            candidate = score_candidate(
                "m1",
                FakeModelCfg(quality=0.8),
                FakeProviderCfg(),
                NoStrengthIntent(),
                FakeRoutingCfg(),
                0.5,
                **({"preference_multiplier": args[0]} if args else {}),
            )
            assert candidate is not None
            return candidate.score

        return score

    def test_the_bounds_are_a_factor_of_two_either_way(self) -> None:
        assert MULTIPLIER_MIN == 0.5
        assert MULTIPLIER_MAX == 2.0

    def test_no_preference_leaves_the_score_unchanged(self, score_with) -> None:
        assert score_with() == 0.8
        assert score_with(1.0) == 0.8

    @pytest.mark.parametrize(
        ("multiplier", "expected"),
        [
            (1.5, 1.2),
            (0.75, 0.6),
            (1.25, 1.0),
        ],
    )
    def test_a_multiplier_inside_the_bounds_scales_the_score_by_exactly_that(
        self, score_with, multiplier: float, expected: float
    ) -> None:
        assert score_with(multiplier) == expected

    @pytest.mark.parametrize("multiplier", [2.0, 2.0000001, 3.0, 99.0, math.inf])
    def test_a_boost_is_capped_at_the_upper_bound(self, score_with, multiplier: float) -> None:
        assert score_with(multiplier) == 1.6

    @pytest.mark.parametrize("multiplier", [0.5, 0.4999999, 0.25, 0.0, -5.0, -math.inf])
    def test_a_penalty_is_floored_at_the_lower_bound(self, score_with, multiplier: float) -> None:
        assert score_with(multiplier) == 0.4

    def test_a_value_just_inside_each_bound_is_not_clamped(self, score_with) -> None:
        assert score_with(1.9) == 1.52
        assert score_with(0.6) == 0.48

    def test_nan_scores_as_no_preference(self, score_with) -> None:
        assert score_with(math.nan) == 0.8

    def test_the_bounded_multiplier_itself(self) -> None:
        bounded = scorer_mod._bounded_preference_multiplier
        assert bounded(1.0) == 1.0
        assert bounded(1.5) == 1.5
        assert bounded(0.5) == MULTIPLIER_MIN
        assert bounded(2.0) == MULTIPLIER_MAX
        assert bounded(0.49) == MULTIPLIER_MIN
        assert bounded(2.01) == MULTIPLIER_MAX
        assert bounded(math.nan) == 1.0
