"""Contract tests for maistro.types.intent."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, is_dataclass

import pytest

from maistro.types.intent import TIER_ORDER, Intent


def test_tier_order_exact_mapping() -> None:
    assert TIER_ORDER == {
        "small": 0,
        "medium": 1,
        "large": 2,
        "frontier": 3,
    }


def test_intent_defaults_and_immutability() -> None:
    assert is_dataclass(Intent)
    intent = Intent()
    assert intent.task_type == "chat"
    assert intent.complexity == "simple"
    assert intent.tier == "P2"
    assert intent.min_tier == "small"
    assert intent.max_tier is None
    assert intent.preferred_strengths == ("chat",)
    assert intent.classified_by == "keywords"
    assert intent.keyword_score == 0.0
    assert intent.user_text == ""
    assert intent.multi_intents == ()
    with pytest.raises(FrozenInstanceError):
        intent.task_type = "code"  # type: ignore[misc]
