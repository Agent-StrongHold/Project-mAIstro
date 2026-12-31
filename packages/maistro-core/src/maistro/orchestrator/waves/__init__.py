"""Parallel agent wave planning (ADR-052) + Repertoire comparison (ADR-071).

Submodules:
  - ``fan_out`` / ``fan_in`` / ``types``: git-based wave fan-out/fan-in (SPEC-255).
  - ``ensemble``: wave planning and result comparison (SPEC-070226-b624).

Execution of a planned wave is a canonical Graph Run. The separate wave
executor is retired (#3384). ``validate_fan_out_width`` remains the shared
ceiling ``agent.synth_dag`` and exploration waves consult.
"""

from maistro.orchestrator.waves.ensemble import (
    AsyncResultComparator,
    LLMJudgeComparator,
    MultiStrategyExpander,
    QualityComparator,
    ResultComparator,
    SuperPlannerConfig,
    Wave,
    WaveEnsembleError,
    WaveExpander,
    WaveResult,
    WaveTask,
)
from maistro.orchestrator.waves.fan_in import fan_in
from maistro.orchestrator.waves.fan_out import MAX_PARALLEL_CEILING, validate_fan_out_width
from maistro.orchestrator.waves.types import (
    ConflictRecord,
    FanInResult,
    WaveHandle,
    WaveSpec,
)

__all__ = [
    "MAX_PARALLEL_CEILING",
    "AsyncResultComparator",
    "ConflictRecord",
    "FanInResult",
    "LLMJudgeComparator",
    "MultiStrategyExpander",
    "QualityComparator",
    "ResultComparator",
    "SuperPlannerConfig",
    "Wave",
    "WaveEnsembleError",
    "WaveExpander",
    "WaveHandle",
    "WaveResult",
    "WaveSpec",
    "WaveTask",
    "fan_in",
    "validate_fan_out_width",
]
