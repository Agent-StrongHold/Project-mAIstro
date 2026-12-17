"""Bounded preference utility applied in router scoring."""

from __future__ import annotations

import math

_LN2 = math.log(2.0)
MULTIPLIER_MIN = 0.5
MULTIPLIER_MAX = 2.0


def clamp_preference_utility(beta: float, utility: float) -> float:
    """Clip β·u to [-ln 2, +ln 2] for stable exponentiation."""
    scaled = beta * utility
    return max(-_LN2, min(_LN2, scaled))


def preference_multiplier(beta: float, utility: float) -> float:
    """exp(clip(β·u)) ∈ [0.5, 2.0]."""
    return math.exp(clamp_preference_utility(beta, utility))
