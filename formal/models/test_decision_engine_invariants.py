"""Formal properties for decision preference multipliers (SPEC-121626-6522)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from maistro.decisions.utility import MULTIPLIER_MAX, MULTIPLIER_MIN, preference_multiplier

pytestmark = [pytest.mark.contract("behavioral")]


@settings(max_examples=200, deadline=None)
@given(
    beta=st.floats(min_value=0.0, max_value=5.0, allow_nan=False, allow_infinity=False),
    utility=st.floats(min_value=-1e3, max_value=1e3, allow_nan=False, allow_infinity=False),
)
def test_preference_multiplier_stays_bounded(beta: float, utility: float) -> None:
    mult = preference_multiplier(beta, utility)
    assert MULTIPLIER_MIN <= mult <= MULTIPLIER_MAX
    assert math.isfinite(mult)
