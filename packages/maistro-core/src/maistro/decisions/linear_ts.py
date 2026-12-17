"""Bayesian Linear Thompson Sampling residual head."""

from __future__ import annotations

import math
import random
from dataclasses import replace

from maistro.decisions.types import PreferenceHeadState
from maistro.decisions.utility import clamp_preference_utility, preference_multiplier


class LinearThompsonSamplingHead:
    """θᵤ residual on calibrated base log-odds with diagonal precision."""

    def __init__(self, *, feature_dim: int, beta: float = 1.0) -> None:
        self._dim = feature_dim
        self._beta = beta

    @property
    def feature_dim(self) -> int:
        return self._dim

    def cold_start(self) -> PreferenceHeadState:
        from datetime import UTC, datetime

        zeros = [0.0] * self._dim
        precision = [1.0] * self._dim
        return PreferenceHeadState(
            theta=list(zeros),
            precision=list(precision),
            version=0,
            global_prior=list(zeros),
            updated_at=datetime.now(UTC),
        )

    def utility(self, state: PreferenceHeadState, features: list[float]) -> float:
        return sum(t * f for t, f in zip(state.theta, features, strict=False))

    def multiplier(self, state: PreferenceHeadState, features: list[float]) -> float:
        return preference_multiplier(self._beta, self.utility(state, features))

    def sample_multiplier(
        self,
        state: PreferenceHeadState,
        features: list[float],
        *,
        priority: str,
        explore: bool = True,
    ) -> float:
        if priority == "P0" or not explore:
            return self.multiplier(state, features)
        sampled_theta = []
        for mean, prec in zip(state.theta, state.precision, strict=False):
            variance = 1.0 / max(prec, 1e-6)
            sampled_theta.append(random.gauss(mean, math.sqrt(variance)))  # nosec B311
        utility = sum(t * f for t, f in zip(sampled_theta, features, strict=False))
        return math.exp(clamp_preference_utility(self._beta, utility))

    def rank1_update(
        self,
        state: PreferenceHeadState,
        features: list[float],
        *,
        reward: float,
        learning_rate: float = 0.1,
    ) -> PreferenceHeadState:
        """Instant residual update toward observed reward."""
        err = reward - self.utility(state, features)
        theta = list(state.theta)
        precision = list(state.precision)
        for i, feature in enumerate(features[: self._dim]):
            theta[i] = theta[i] + learning_rate * err * feature
            precision[i] = precision[i] + feature * feature * 0.01
        return replace(state, theta=theta, precision=precision, version=state.version + 1)
