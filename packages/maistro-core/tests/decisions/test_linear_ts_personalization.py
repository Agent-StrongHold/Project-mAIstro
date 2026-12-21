"""Linear Thompson sampling and router multiplier bounds."""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import replace

import pytest

from maistro.decisions.linear_ts import LinearThompsonSamplingHead
from maistro.decisions.utility import MULTIPLIER_MAX, MULTIPLIER_MIN, preference_multiplier
from maistro.router.scorer import score_candidate
from maistro.types.config import RoutingConfig
from maistro.types.intent import Intent
from maistro.types.model import ModelConfig, ProviderConfig

pytestmark = [pytest.mark.contract("behavioral")]


def test_cold_start_zero_theta_matches_prior_utility() -> None:
    head = LinearThompsonSamplingHead(feature_dim=4)
    state = head.cold_start()
    features = [1.0, 0.0, 0.0, 0.0]
    assert head.utility(state, features) == 0.0
    assert preference_multiplier(1.0, 0.0) == 1.0


def test_rank1_update_moves_toward_reward() -> None:
    head = LinearThompsonSamplingHead(feature_dim=2)
    state = head.cold_start()
    features = [1.0, 0.5]
    updated = head.rank1_update(state, features, reward=1.0, learning_rate=0.5)
    assert updated.theta[0] > state.theta[0]


def test_p0_disables_exploration_sampling() -> None:
    head = LinearThompsonSamplingHead(feature_dim=2, beta=1.0)
    state = head.cold_start()
    features = [1.0, 1.0]
    mult = head.sample_multiplier(state, features, priority="P0", explore=True)
    assert mult == head.multiplier(state, features)


def test_preference_multiplier_clamped_for_extreme_utility() -> None:
    for utility in (-100.0, 100.0):
        mult = preference_multiplier(10.0, utility)
        assert MULTIPLIER_MIN <= mult <= MULTIPLIER_MAX
        assert math.isfinite(mult)


def test_router_score_respects_preference_multiplier_cap() -> None:
    intent = Intent(task_type="chat", tier="P2", min_tier="medium")
    model = ModelConfig(provider="p", tier="medium", quality=1.0)
    provider = ProviderConfig(status="active", free_tokens=1_000_000, billing_cycle="monthly")
    routing = RoutingConfig()
    base = score_candidate("m", model, provider, intent, routing, 0.1, preference_multiplier=1.0)
    boosted = score_candidate(
        "m", model, provider, intent, routing, 0.1, preference_multiplier=99.0
    )
    assert base is not None and boosted is not None
    assert boosted.score <= base.score * MULTIPLIER_MAX + 1e-6


def test_exploration_moments_describe_the_draws_sample_multiplier_takes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The routing coordinator computes an explored choice's propensity from these moments."""
    # β is small enough that no draw reaches the ±ln 2 clip, so ln(multiplier) is β·u itself.
    head = LinearThompsonSamplingHead(feature_dim=4, beta=0.05)
    state = replace(
        head.cold_start(), theta=[0.8, -0.4, 1.5, 0.2], precision=[1.0, 4.0, 25.0, 100.0]
    )
    features = [0.5, -0.5, 0.5, 0.5]
    mean, sd = head.exploration_moments(state, features, priority="P2")
    monkeypatch.setattr(random, "gauss", random.Random(5).gauss)

    draws = [math.log(head.sample_multiplier(state, features, priority="P2")) for _ in range(20000)]

    assert mean == pytest.approx(statistics.fmean(draws), abs=4 * sd / math.sqrt(len(draws)))
    # Each coordinate's own precision narrows it: ignoring precision would give 0.05 here.
    assert sd == pytest.approx(statistics.stdev(draws), rel=0.03)
    assert sd == pytest.approx(0.05 * math.sqrt(0.25 * (1 + 1 / 4 + 1 / 25 + 1 / 100)))
    # Nothing is drawn at P0 or with exploration off: the mean multiplier, spread 0.
    fixed = (0.05 * head.utility(state, features), 0.0)
    assert head.exploration_moments(state, features, priority="P0") == fixed
    assert head.exploration_moments(state, features, priority="P2", explore=False) == fixed
