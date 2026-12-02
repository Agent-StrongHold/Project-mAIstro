"""Scar-4 contract tests: completion is finish_reason-based; cost never ranks.

#2625 scar 4: harness-as-measurement errors — token caps scored reasoning
models as failures. Every test here fails if a truncated run can be scored as
low quality or if cost can leak into the quality signal.
"""

from __future__ import annotations

import pytest

from maistro.factory.completion import (
    COMPLETE_FINISH_REASON,
    EvalOutcome,
    outcome_is_complete,
    quality_rank,
    total_cost,
)

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.scope("unit"),
]


@pytest.mark.parametrize(
    "finish_reason",
    ["stop", "STOP"],
    ids=["canonical", "exact-case"],
)
def test_only_stop_is_complete(finish_reason: str) -> None:
    outcome = EvalOutcome(finish_reason=finish_reason, cost_micros=0, quality=1.0)

    verdict = outcome_is_complete(outcome)

    assert verdict.ok is (finish_reason == COMPLETE_FINISH_REASON)


@pytest.mark.parametrize(
    "finish_reason",
    ["length", "max_tokens", "tool_error", ""],
    ids=["token-cap", "timeout", "tool-failure", "absent"],
)
def test_truncation_is_incompleteness_not_failure(finish_reason: str) -> None:
    """A capped run is an absent measurement; the reason must say so.

    The scar was scoring these as reasoning failures. The verdict reason must
    name incompleteness, never quality.
    """
    outcome = EvalOutcome(finish_reason=finish_reason, cost_micros=10**9, quality=0.99)

    verdict = outcome_is_complete(outcome)

    assert verdict.ok is False
    assert "incomplete, not bad" in verdict.reason


def test_quality_rank_ignores_cost_structurally() -> None:
    """Two runs of equal quality rank identically at any cost ratio.

    Structural, not stylistic: if ``quality_rank`` ever reads the cost column,
    a 1000x cost difference moves the rank and this fails.
    """
    cheap = EvalOutcome(finish_reason="stop", cost_micros=1, quality=0.8)
    expensive = EvalOutcome(finish_reason="stop", cost_micros=1_000_000, quality=0.8)

    assert quality_rank(cheap) == quality_rank(expensive)
    assert quality_rank(cheap) == 0.8


def test_total_cost_reads_only_the_cost_column() -> None:
    """The cost column has its own reader: reporting economics, never ranking."""
    outcomes = [
        EvalOutcome(finish_reason="stop", cost_micros=120, quality=0.9),
        EvalOutcome(finish_reason="length", cost_micros=80, quality=0.2),
        EvalOutcome(finish_reason="stop", cost_micros=0, quality=1.0),
    ]

    assert total_cost(outcomes) == 200
    assert total_cost([]) == 0


def test_cost_reader_does_not_change_quality_rank() -> None:
    """Aggregating cost leaves per-outcome quality untouched."""
    outcomes = [
        EvalOutcome(finish_reason="stop", cost_micros=500, quality=0.4),
        EvalOutcome(finish_reason="stop", cost_micros=10**6, quality=0.4),
    ]

    total_cost(outcomes)

    assert quality_rank(outcomes[0]) == quality_rank(outcomes[1]) == 0.4
