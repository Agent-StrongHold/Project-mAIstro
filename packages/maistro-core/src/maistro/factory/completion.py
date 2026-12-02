"""Eval completion is finish_reason-based; cost is a column, never a penalty.

Fleet scar #4 (#2625): harness-as-measurement errors — token caps scored
reasoning models as failures. The fix class is that evals run to
``finish_reason=stop`` (completion is decided by the harness outcome, never by
a score inferred from a truncation), and that cost stays a reporting column
that never enters a quality comparison.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from maistro.factory.verdicts import Verdict

#: The only finish reason under which an eval artifact is complete. A run that
#: stopped for any other reason (length cap, tool failure, content filter) is
#: incomplete — an absent measurement, not a low score.
COMPLETE_FINISH_REASON = "stop"


@dataclass(frozen=True, slots=True)
class EvalOutcome:
    """One measured eval run: how it finished, what it cost, how it scored.

    ``cost_micros`` is a column for reporting and routing economics. No
    function in this module reads it into a quality decision.
    """

    finish_reason: str
    cost_micros: int
    quality: float


def outcome_is_complete(outcome: EvalOutcome) -> Verdict:
    """An outcome is complete only when the harness ran it to ``stop``.

    A truncated run (token cap, timeout) is an incomplete measurement — the
    scar class is scoring it as a reasoning failure, which punishes the model
    for the harness's own limit.
    """
    if outcome.finish_reason != COMPLETE_FINISH_REASON:
        return Verdict(
            ok=False,
            reason=(
                f"finish_reason is {outcome.finish_reason!r}, not "
                f"{COMPLETE_FINISH_REASON!r}: the run is incomplete, not bad"
            ),
        )
    return Verdict(ok=True, reason="ran to finish_reason=stop")


def quality_rank(outcome: EvalOutcome) -> float:
    """The quality signal of one outcome: its score and nothing else.

    Deliberately ignores ``cost_micros``. Cost is a column (#2625 scar 4);
    folding it into ranking would make expensive-to-run models lose on
    economics that belong in the routing layer, not in the measurement.
    """
    return outcome.quality


def total_cost(outcomes: Iterable[EvalOutcome]) -> int:
    """Aggregate the cost column across a suite's outcomes.

    The one legitimate reader of ``cost_micros``: reporting and routing
    economics. It exists so the column has a consumer that never touches
    ``quality_rank`` — the scar-4 invariant made structural rather than
    aspirational.
    """
    return sum(outcome.cost_micros for outcome in outcomes)


__all__ = [
    "COMPLETE_FINISH_REASON",
    "EvalOutcome",
    "outcome_is_complete",
    "quality_rank",
    "total_cost",
]
