"""Tests for tiers.py: AC-2.1 through AC-2.5."""

from __future__ import annotations

import pytest

from maistro_turing.tiers import INHERITANCE_PRIORITY, WEIGHT_BOUNDS, clamp_weight
from maistro_turing.types import MemoryTier


def test_ac_2_1_accomplishment_in_enum() -> None:
    assert MemoryTier.ACCOMPLISHMENT in MemoryTier
    assert MemoryTier("accomplishment") is MemoryTier.ACCOMPLISHMENT


def test_ac_2_2_accomplishment_bounds() -> None:
    assert WEIGHT_BOUNDS[MemoryTier.ACCOMPLISHMENT] == (0.6, 1.0)


def test_ac_2_2_regret_and_accomplishment_share_bounds() -> None:
    assert WEIGHT_BOUNDS[MemoryTier.REGRET] == WEIGHT_BOUNDS[MemoryTier.ACCOMPLISHMENT]


def test_ac_2_3_clamp_weight_respects_bounds() -> None:
    lo, hi = WEIGHT_BOUNDS[MemoryTier.ACCOMPLISHMENT]
    assert clamp_weight(MemoryTier.ACCOMPLISHMENT, -5.0) == lo
    assert clamp_weight(MemoryTier.ACCOMPLISHMENT, 0.0) == lo
    assert clamp_weight(MemoryTier.ACCOMPLISHMENT, 0.7) == 0.7
    assert clamp_weight(MemoryTier.ACCOMPLISHMENT, 5.0) == hi


def test_clamp_weight_refuses_non_finite_proposals() -> None:
    """A NaN would make max/min return an arbitrary endpoint; refuse instead
    of laundering a malformed weight into a plausible-looking one (#859)."""
    import math

    with pytest.raises(ValueError, match="finite"):
        clamp_weight(MemoryTier.OBSERVATION, float("nan"))
    with pytest.raises(ValueError, match="finite"):
        clamp_weight(MemoryTier.WISDOM, float("inf"))
    with pytest.raises(ValueError, match="finite"):
        clamp_weight(MemoryTier.WISDOM, float("-inf"))
    assert math.isfinite(clamp_weight(MemoryTier.OBSERVATION, 0.3))


def test_ac_2_4_inheritance_priority_accomplishment_eq_5() -> None:
    assert INHERITANCE_PRIORITY == {
        MemoryTier.OBSERVATION: 1,
        MemoryTier.HYPOTHESIS: 2,
        MemoryTier.OPINION: 3,
        MemoryTier.LESSON: 4,
        MemoryTier.REGRET: 5,
        MemoryTier.AFFIRMATION: 5,
        MemoryTier.ACCOMPLISHMENT: 5,
        MemoryTier.WISDOM: 6,
    }


def test_ac_2_5_existing_tier_bounds_unchanged() -> None:
    expected = {
        MemoryTier.OBSERVATION: (0.1, 0.5),
        MemoryTier.HYPOTHESIS: (0.2, 0.6),
        MemoryTier.OPINION: (0.3, 0.8),
        MemoryTier.LESSON: (0.5, 0.9),
        MemoryTier.REGRET: (0.6, 1.0),
        MemoryTier.AFFIRMATION: (0.6, 1.0),
        MemoryTier.WISDOM: (0.9, 1.0),
    }
    for tier, bounds in expected.items():
        assert WEIGHT_BOUNDS[tier] == bounds
