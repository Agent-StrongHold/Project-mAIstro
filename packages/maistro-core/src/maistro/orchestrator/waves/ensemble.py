"""Wave planning and result comparison (SPEC-070226-b624 / ADR-071).

A wave is a planned parallel branch: isolated context, no shared mutable
state. Expansion and comparison stay here so graph nodes can plan a fan-out
and pick a winner. Execution belongs to canonical Graph, Run, NodeRun and
Attempt records. The separate wave executor and its checkpoint lifecycle
are retired (#3384).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class WaveEnsembleError(Exception):
    """Raised when a wave names no agent, or a comparison has no result to keep."""


@dataclass
class WaveTask:
    """The task a wave plan partitions."""

    id: str
    description: str
    context: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Wave:
    """A planned parallel branch with one or more sub-agents.

    ``context`` is isolated: expanders deep-copy the task context per wave
    so no mutable state is shared between waves.
    """

    id: str
    agent_ids: list[str]
    context: dict[str, Any] = field(default_factory=dict)
    timeout_ms: int = 30_000
    priority: int = 0

    def __post_init__(self) -> None:
        if not self.agent_ids:
            raise WaveEnsembleError(f"wave {self.id} names no agent")


@dataclass
class WaveResult:
    """Result of one planned wave, compared after canonical execution."""

    wave_id: str
    task_id: str
    output: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and not self.timed_out

    @property
    def quality_score(self) -> float:
        return float(self.metadata.get("quality_score", 0.0))


@runtime_checkable
class WaveExpander(Protocol):
    """Expand a task into waves (parallel branches)."""

    async def expand(self, task: WaveTask, max_waves: int) -> list[Wave]: ...


class MultiStrategyExpander:
    """Create waves that use distinct reasoning strategies.

    Each wave gets a deep copy of the task context plus its own
    ``reasoning_strategy`` key — contexts are fully isolated.
    """

    strategies: tuple[str, ...] = (
        "chain_of_thought",
        "tree_of_thought",
        "self_critique",
    )

    def __init__(
        self,
        strategies: tuple[str, ...] | None = None,
        *,
        timeout_ms: int = 30_000,
    ) -> None:
        if strategies is not None:
            self.strategies = strategies
        self._timeout_ms = timeout_ms

    async def expand(self, task: WaveTask, max_waves: int) -> list[Wave]:
        waves: list[Wave] = []
        for i, strategy in enumerate(self.strategies[:max_waves]):
            context = copy.deepcopy(task.context)
            context["reasoning_strategy"] = strategy
            waves.append(
                Wave(
                    id=f"wave_{i}",
                    agent_ids=[f"agent_{strategy}"],
                    context=context,
                    timeout_ms=self._timeout_ms,
                )
            )
        return waves


@runtime_checkable
class ResultComparator(Protocol):
    """Compare wave results and pick the best."""

    def compare(self, results: list[WaveResult]) -> WaveResult: ...


class QualityComparator:
    """Pick the result with the highest ``metadata["quality_score"]``.

    Deterministic: ties resolve to the earliest wave in input order.
    """

    def compare(self, results: list[WaveResult]) -> WaveResult:
        if not results:
            raise WaveEnsembleError("no successful wave results to compare")
        return max(results, key=lambda r: r.quality_score)


@runtime_checkable
class AsyncResultComparator(Protocol):
    """Async comparator variant (e.g. an LLM judge)."""

    async def compare(self, results: list[WaveResult]) -> WaveResult: ...


class LLMJudgeComparator:
    """Protocol stub: use an LLM to judge which result is better.

    Phase 2 (SPEC-070226-b624 non-goal for phase 1) — intentionally not
    implemented; wire an LLM client and implement pairwise judging here.
    """

    async def compare(self, results: list[WaveResult]) -> WaveResult:
        raise NotImplementedError("LLMJudgeComparator is a Phase 2 stub (SPEC-070226-b624)")


@dataclass
class SuperPlannerConfig:
    """Planning defaults for a wave fan-out. Execution is not configured here."""

    max_waves: int = 3
    timeout_ms: int = 60_000
