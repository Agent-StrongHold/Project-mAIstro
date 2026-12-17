"""Linear Thompson sampling and router multiplier bounds."""

from __future__ import annotations

import math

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
