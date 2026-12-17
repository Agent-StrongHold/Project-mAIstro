"""Tests for coerce_priority, automation_min_tier, and planner_model_tier."""

from __future__ import annotations

import pytest

from maistro.classifier.complexity import (
    automation_min_tier,
    coerce_priority,
    estimate_complexity,
    planner_model_tier,
)


class TestEstimateComplexityTaskTypeFallback:
    def test_code_task_type_with_no_signals_is_moderate(self) -> None:
        text = "please write me a simple function that adds two numbers together right now for me"
        assert len(text.split()) >= 15
        assert estimate_complexity(text, "code") == "moderate"

    def test_reasoning_task_type_with_no_signals_is_moderate(self) -> None:
        text = "please explain why the sky appears blue during a clear sunny day right now for me"
        assert estimate_complexity(text, "reasoning") == "moderate"

    def test_chat_task_type_with_no_signals_is_simple(self) -> None:
        text = "please explain why the sky appears blue during a clear sunny day right now for me"
        assert estimate_complexity(text, "chat") == "simple"


class TestCoercePriority:
    def test_valid_priority_returned(self) -> None:
        assert coerce_priority("P0") == "P0"
        assert coerce_priority("P5") == "P5"

    def test_invalid_priority_returns_none(self) -> None:
        assert coerce_priority("P9") is None

    def test_none_returns_none(self) -> None:
        assert coerce_priority(None) is None

    def test_empty_string_returns_none(self) -> None:
        assert coerce_priority("") is None


class TestAutomationMinTier:
    def test_short_command_uses_base_min_tier(self) -> None:
        assert automation_min_tier("turn off the lights", "small") == "small"

    def test_short_command_all_filler_words(self) -> None:
        assert automation_min_tier("could you please", "small") == "small"

    def test_long_command_bumps_small_to_medium(self) -> None:
        result = automation_min_tier("turn off the living room lamp and kitchen light", "small")
        assert result == "medium"

    def test_long_command_keeps_tier_at_or_above_medium(self) -> None:
        result = automation_min_tier("turn off the living room lamp and kitchen light", "large")
        assert result == "large"

    def test_long_command_keeps_frontier(self) -> None:
        result = automation_min_tier("turn off the living room lamp and kitchen light", "frontier")
        assert result == "frontier"

    def test_long_command_medium_base_stays_medium(self) -> None:
        result = automation_min_tier("turn off the living room lamp and kitchen light", "medium")
        assert result == "medium"

    def test_unknown_base_tier_treated_as_zero_and_bumped(self) -> None:
        result = automation_min_tier(
            "turn off the living room lamp and kitchen light", "unknown-tier"
        )
        assert result == "medium"


class TestPlannerModelTier:
    def test_override_takes_priority(self) -> None:
        assert planner_model_tier("simple", override="frontier") == "frontier"

    def test_simple_maps_to_medium(self) -> None:
        assert planner_model_tier("simple") == "medium"

    def test_moderate_maps_to_large(self) -> None:
        assert planner_model_tier("moderate") == "large"

    def test_complex_maps_to_frontier(self) -> None:
        assert planner_model_tier("complex") == "frontier"

    def test_unknown_complexity_defaults_to_large(self) -> None:
        assert planner_model_tier("unknown") == "large"

    def test_override_is_keyword_only(self) -> None:
        with pytest.raises(TypeError):
            planner_model_tier("simple", "frontier")  # type: ignore[misc]


class TestComplexityExactBoundaries:
    def test_estimate_complexity_word_count_and_signal_boundaries(self) -> None:
        # There is no 15-word cutoff any more (SPEC-121626-c4b4/AC-4): the task type
        # moderates a short prompt exactly as it does a longer one.
        for words in (14, 15):
            assert estimate_complexity(" ".join(["word"] * words), "code") == "moderate"
            assert estimate_complexity(" ".join(["word"] * words), "chat") == "simple"

        # 80 words (no signals, chat) -> simple; 81 words -> moderate
        assert estimate_complexity(" ".join(["word"] * 80), "chat") == "simple"
        assert estimate_complexity(" ".join(["word"] * 81), "chat") == "moderate"

        # 200 words (no signals, chat) -> moderate; 201 words -> complex
        assert estimate_complexity(" ".join(["word"] * 200), "chat") == "moderate"
        assert estimate_complexity(" ".join(["word"] * 201), "chat") == "complex"

        # Exactly 1 complex signal with word_count <= 80 -> moderate (not simple, not complex)
        one_signal = " ".join(["word"] * 19 + ["detailed"])
        assert estimate_complexity(one_signal, "chat") == "moderate"

    def test_automation_min_tier_four_meaningful_words_boundary(self) -> None:
        assert automation_min_tier("turn on living", "small") == "small"
        assert automation_min_tier("turn on living room", "small") == "medium"


@pytest.mark.contract("behavioral")
@pytest.mark.ac("SPEC-121626-c4b4/AC-4")
class TestShortPromptsAreNotForcedSimple:
    """Word count is one input among several; under 15 words is not a verdict."""

    @pytest.mark.parametrize(
        ("text", "task_type", "expected"),
        [
            # Two complexity signals in six words.
            ("refactor and compare the trade-offs thoroughly", "chat", "complex"),
            # One signal in three words.
            ("migrate the database", "chat", "moderate"),
            # No signal, but the task type alone moderates.
            ("fix it", "code", "moderate"),
            ("why", "reasoning", "moderate"),
        ],
    )
    def test_short_prompt_is_scored_on_its_content(
        self, text: str, task_type: str, expected: str
    ) -> None:
        assert len(text.split()) < 15
        assert estimate_complexity(text, task_type) == expected

    def test_short_plain_chat_is_still_simple(self) -> None:
        # Not forced, and not inflated either: nothing here asks for more.
        assert estimate_complexity("hello there", "chat") == "simple"
        assert estimate_complexity(" ".join(["word"] * 14), "chat") == "simple"
