"""Bayesian Linear Thompson Sampling residual head."""

from __future__ import annotations

import math
import random
from dataclasses import replace

from maistro.decisions.types import PreferenceHeadState
from maistro.decisions.utility import clamp_preference_utility, preference_multiplier

#: How many coordinates a preference head has, and so how wide each routing
#: option's code is (`maistro.decisions.routing.candidate_features`). Two model
#: ids whose codes coincide can never be told apart by a head, so the width sets
#: how likely a catalog is to hold such a pair: at 8 coordinates there are only
#: 256 codes and a 20-model catalog holds a shared one about half the time; at
#: 64 the chance is about 1e-17 for that catalog and 3e-14 for a thousand models.
#: The stores, the routing coordinator and the nightly refit all default to it,
#: because a head must be read with codes as wide as the ones it was taught on.
PREFERENCE_FEATURE_DIM = 64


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

    def exploration_moments(
        self,
        state: PreferenceHeadState,
        features: list[float],
        *,
        priority: str,
        explore: bool = True,
    ) -> tuple[float, float]:
        """Mean and standard deviation of the β·u that `sample_multiplier` clips and exponentiates.

        With exploration on, each coordinate of θ is drawn on its own from
        N(θᵢ, 1/precisionᵢ), so β·θ̃ᵀφ is normal with mean β·Σθᵢφᵢ and variance
        β²·Σφᵢ²/precisionᵢ, over the same coordinates and the same precision floor
        the draw uses. With exploration off, or at P0, nothing is drawn: the
        standard deviation is 0 and the mean is the β·u `multiplier` uses.
        """
        if priority == "P0" or not explore:
            return self._beta * self.utility(state, features), 0.0
        mean = 0.0
        variance = 0.0
        for theta, prec, feature in zip(state.theta, state.precision, features, strict=False):
            mean += theta * feature
            variance += feature * feature / max(prec, 1e-6)
        return self._beta * mean, abs(self._beta) * math.sqrt(variance)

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
