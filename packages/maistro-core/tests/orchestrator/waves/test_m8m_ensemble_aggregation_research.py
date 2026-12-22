"""M8-M S3 research harness — independent sampling then aggregation vs baseline.

Issue #3010 (slice ``m8m-ensemble-aggregation`` of epic #912, initiative #879).
Hypothesis under study: does taking N *independent* samples of one task and
keeping the best (the Repertoire ensemble, ADR-071) beat one capable agent on
task success per unit of cost — and do independent waves fail together?

This module is a RESEARCH ARTIFACT, not product code. Every arm below *executes*
a real canonical ``Graph -> Run -> NodeRun -> Attempt`` through the shipped
durable executor (``run_durable_graph`` on the in-memory durable store), and the
ensemble arm puts the real ``WaveOrchestrator`` — isolated per-wave contexts, the
per-wave timeout, ``QualityComparator``, ADR-056 checkpoints and recovery —
inside one canonical NodeRun. What is scripted is the *model*: one sample is a
deterministic stand-in with a fixed token bill, told per trial whether it
answers correctly, answers wrong, crashes or is slow. The scripted model is a
fixture for making the *structural* behaviour of the canonical machinery
measurable (M8 guardrail 3): the counts, the concurrency, the checkpoint and
recovery paths, the fold, the cost *ratios* and the failure-pattern -> outcome
map are real properties of the canonical executor; the absolute token numbers
and any quality claim about real models are not evidence (M8 guardrail 5).

Canonical seams exercised (pinned by an AST allowlist test):

- ``maistro.orchestrator.waves.ensemble`` — ``WaveOrchestrator`` (expand ->
  checkpoint -> gather -> checkpoint -> compare), ``QualityComparator``,
  ``MultiStrategyExpander``, ``InMemoryCheckpointStore``, ``SuperPlannerConfig``
  defaults, ``WaveRecoveryQuarantined``/``WaveEnsembleError`` (ADR-071 Proposed,
  ADR-056 Accepted).
- ``maistro.graph.durable_runs`` — ``run_durable_graph``/``InMemoryDurableRunStore``:
  the ensemble runs as one NodeRun with one Attempt, whatever its width.
- ``maistro.runs.aggregation`` — ``derive_run_terminal_status`` is imported only
  to *cross-check* every Run the harness produced against the single canonical
  fold; ``RUN_TERMINAL_PRECEDENCE`` is referenced only inside a test that pins
  it unchanged. The harness defines no fold of its own.

What the harness adds that the shipped seam lacks: ``WaveEnsembleStrategy`` is a
legacy ``NodeStrategy`` wrapper, not a durable-executor ``BaseNode``, so a
test-only node adapter is supplied here rather than in product code; and
``task_to_wave_task`` mints a fresh random task id per call, so cross-Run
recovery needs a caller-derived stable id, which the adapter derives.

The experiment record and the leaf's terminal disposition live in
``docs/research/912-multi-agent-organization-delegation-topology.md``.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import copy
import hashlib
import itertools
import json
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction
from math import isclose
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs import InMemoryDurableRunStore, run_durable_graph
from maistro.graph.nodes import BaseNode, register_node
from maistro.orchestrator.waves.ensemble import (
    EVENT_RECOVERY_QUARANTINED,
    EVENT_RECOVERY_REFUSED,
    EVENT_RECOVERY_RESUMED,
    EVENT_WAVE_COMPLETED,
    EVENT_WAVE_FAILED,
    EVENT_WAVE_STARTED,
    EVENT_WAVES_COMPARED,
    EVENT_WAVES_PLANNED,
    STATE_WAVES_COMPLETE,
    STATE_WAVES_PLANNED,
    InMemoryCheckpointStore,
    MultiStrategyExpander,
    QualityComparator,
    SuperPlannerConfig,
    Wave,
    WaveEnsembleStrategy,
    WaveOrchestrator,
    WaveResult,
    WaveTask,
)
from maistro.runs import RunStatus
from maistro.runs.aggregation import RUN_TERMINAL_PRECEDENCE, derive_run_terminal_status
from maistro.tasks.checkpoint import CheckpointKind, TaskCheckpoint
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

#: Explicit evidence-only contract marker, asserted by a test. Nothing outside
#: this module may treat M8-M output as authorization: admission authority stays
#: with the canonical Run store, execution authority with the canonical runtime.
#: The harness changes no cap, no budget, no policy and no precedence.
ADVISORY_ONLY = True

#: The complete allowlist of maistro surfaces this research module may import.
#: Nothing here constructs a scheduler, a Goal store, an event authority or an
#: authorization path.
MAISTRO_IMPORT_ALLOWLIST = frozenset(
    {
        "maistro.graph.definitions",
        "maistro.graph.durable_runs",
        "maistro.graph.nodes",
        "maistro.orchestrator.waves.ensemble",
        "maistro.runs",
        "maistro.runs.aggregation",
        "maistro.tasks.checkpoint",
        "maistro.testing",
    }
)

# Shipped defaults the experiment runs inside, pinned by tests and never
# mutated. ``max_waves`` is the experiment's independent variable (the width),
# passed explicitly per arm; everything else stays at its default except in the
# dedicated per-wave-timeout probe, where the timeout is the variable.
_DEFAULTS = SuperPlannerConfig()
DEFAULT_MAX_WAVES = _DEFAULTS.max_waves
DEFAULT_TIMEOUT_MS = _DEFAULTS.timeout_ms
DEFAULT_MAX_RECOVERY_ATTEMPTS = _DEFAULTS.max_recovery_attempts
DEFAULT_WAVE_TIMEOUT_MS = Wave(id="probe", agent_ids=[]).timeout_ms
DEFAULT_STRATEGIES = len(MultiStrategyExpander().strategies)
PINNED_PRECEDENCE = ("failed", "timed_out", "cancelled", "completed")

# Fixture token bills — one unit is one scripted sample's billed tokens. The
# ratios between arms are the finding; the absolutes are fixtures. A crashed
# sample returns nothing and is billed nothing; a wrong or slow one is billed.
WIDTHS = (1, 3, 5)
SAMPLE_TOKENS = 120
LADDER: tuple[Fraction, ...] = (Fraction(3, 10), Fraction(6, 10), Fraction(9, 10))
SUCCESS_THRESHOLD = Fraction(6, 10)
#: Two dependence models for the correlated-failure derivation (exact weights).
COMMON_MODE_Q = Fraction(1, 5)  # P(all waves fail together)
COMMON_MODE_P = Fraction(1, 4)  # independent per-wave failure rate

WORKLOAD_EXACT = "exact-answer"
WORKLOAD_GRADED = "graded"
WORKLOADS = (WORKLOAD_EXACT, WORKLOAD_GRADED)

_WORKSPACE = "ws-m8m-ensemble"
_PROJECT = "project-m8m-ensemble"
_NODE_ID = "solve"
_REPO_ROOT = Path(__file__).resolve().parents[5]


def _frac_str(value: Fraction) -> str:
    """Exact rationals as ``"numerator/denominator"`` so the report is byte-stable."""
    return f"{value.numerator}/{value.denominator}"


# ---------------------------------------------------------------------------
# Scripted model stand-in (a fixture; see module docstring)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SampleCall:
    """One scripted sample: which wave, under which Run, and how it went."""

    sample: int
    run_id: str
    outcome: str  # ok | wrong | crash | slow
    quality: Fraction
    tokens: int


@dataclass
class Script:
    """The per-trial script: how each sample behaves, and the call/trace log."""

    crash: frozenset[int] = frozenset()
    wrong: frozenset[int] = frozenset()
    slow: frozenset[int] = frozenset()
    qualities: tuple[Fraction, ...] = ()
    slow_seconds: float = 0.5
    calls: list[SampleCall] = field(default_factory=list)
    #: ``start:i`` / ``end:i`` in scheduling order: the concurrency witness.
    trace: list[str] = field(default_factory=list)

    def quality_of(self, sample: int) -> Fraction:
        if self.qualities:
            return self.qualities[sample]
        return Fraction(0) if sample in self.wrong else Fraction(1)


_SCRIPT = Script()


@contextlib.contextmanager
def scripted(**kwargs: Any) -> Iterator[Script]:
    """Install a fresh script for one trial; the log is the trial's cost record."""
    global _SCRIPT
    _SCRIPT = Script(**kwargs)
    try:
        yield _SCRIPT
    finally:
        _SCRIPT = Script()


async def _sample(script: Script, sample: int, run_id: str) -> Fraction:
    """One model sample. Yields once so concurrent waves interleave and
    sequential ones do not — that is the structural latency witness."""
    if sample in script.crash:
        outcome = "crash"
    elif sample in script.slow:
        outcome = "slow"
    elif sample in script.wrong:
        outcome = "wrong"
    else:
        outcome = "ok"
    quality = script.quality_of(sample)
    tokens = 0 if outcome == "crash" else SAMPLE_TOKENS
    script.calls.append(SampleCall(sample, run_id, outcome, quality, tokens))
    script.trace.append(f"start:{sample}")
    await asyncio.sleep(script.slow_seconds if outcome == "slow" else 0)
    script.trace.append(f"end:{sample}")
    if outcome == "crash":
        raise RuntimeError(f"scripted sample crash {sample}")
    return quality


# ---------------------------------------------------------------------------
# The two node kinds: a single-agent baseline and the ensemble adapter
# ---------------------------------------------------------------------------


class _NoIn(BaseModel):
    pass


class BaselineOut(BaseModel):
    text: str
    quality: float
    samples: int


class _BaselineNode(BaseNode[_NoIn, BaselineOut]):
    """The single-agent baseline: one capable agent does the task in one call.

    The same workload, the same scripted model, the same ``Graph -> Run`` path
    as the ensemble arm — minus the orchestrator.
    """

    kind: ClassVar[str] = "test.m8m.baseline"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _NoIn
    output_schema: ClassVar[type[BaseModel]] = BaselineOut

    async def _execute(self, inputs: _NoIn, ctx: Any) -> BaselineOut:
        quality = await _sample(_SCRIPT, 0, ctx.run_id)
        return BaselineOut(text=f"answer@{quality}", quality=float(quality), samples=1)


with contextlib.suppress(ValueError):
    register_node(_BaselineNode)


class EnsembleOut(BaseModel):
    winner: str
    quality: float
    waves: int
    text: str


@dataclass
class EnsembleParams:
    """What one ensemble node run is told: width, durable store, probe knobs."""

    workload: str
    width: int
    checkpoint_store: InMemoryCheckpointStore
    events: list[tuple[str, dict[str, Any]]]
    wave_timeout_ms: int = DEFAULT_WAVE_TIMEOUT_MS
    recovery_strategy: str = "resume"
    recipe_version: str = "0"
    crash_after_execute: bool = False
    cancel_in: frozenset[int] = frozenset()


def task_id(workload: str, width: int) -> str:
    """A stable ADR-056 task id: the key recovery finds the checkpoints under."""
    return f"{_WORKSPACE}/{workload}/{width}"


class _SampleExpander:
    """N independent samples of one task: a deep copy of the context per wave."""

    def __init__(self, width: int, *, timeout_ms: int) -> None:
        self._width = width
        self._timeout_ms = timeout_ms
        self.contexts: list[dict[str, Any]] = []

    async def expand(self, task: WaveTask, max_waves: int) -> list[Wave]:
        waves: list[Wave] = []
        for i in range(min(self._width, max_waves)):
            context = copy.deepcopy(task.context)
            context["sample_index"] = i
            context["strategy"] = f"sample_{i}"
            self.contexts.append(context)
            waves.append(
                Wave(
                    id=f"wave_{i}",
                    agent_ids=[f"sample_{i}"],
                    context=context,
                    timeout_ms=self._timeout_ms,
                )
            )
        return waves


class _EnsembleNode(BaseNode[_NoIn, EnsembleOut]):
    """The real ``WaveOrchestrator`` as one canonical NodeRun.

    The orchestrator's injected collaborators are the shipped ones except the
    runner (the scripted model) and the expander (width N instead of the default
    three strategies). Checkpoints go to the store the probe hands in, so a
    later Run over the same store recovers exactly as ADR-056 says it must.
    """

    kind: ClassVar[str] = "test.m8m.ensemble"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _NoIn
    output_schema: ClassVar[type[BaseModel]] = EnsembleOut

    def __init__(self, params: EnsembleParams) -> None:
        self._p = params
        self._expander: _SampleExpander | None = None

    async def _execute(self, inputs: _NoIn, ctx: Any) -> EnsembleOut:
        p = self._p
        script = _SCRIPT

        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            i = int(wave.context["sample_index"])
            if i in p.cancel_in:
                raise asyncio.CancelledError(f"scripted process loss mid-wave {i}")
            quality = await _sample(script, i, ctx.run_id)
            return WaveResult(
                wave_id=wave.id,
                task_id=task.id,
                output=f"answer@{quality}",
                metadata={"quality_score": float(quality), "sample_index": i},
            )

        def emit(event: str, **fields: Any) -> None:
            p.events.append((event, dict(fields)))

        self._expander = _SampleExpander(p.width, timeout_ms=p.wave_timeout_ms)
        orchestrator = WaveOrchestrator(
            runner,
            expander=self._expander,
            comparator=QualityComparator(),
            checkpoint_store=p.checkpoint_store,
            config=SuperPlannerConfig(
                max_waves=p.width,
                recovery_strategy=p.recovery_strategy,  # type: ignore[arg-type]
                recipe_version=p.recipe_version,
            ),
            emit=emit,
        )
        task = WaveTask(
            id=task_id(p.workload, p.width),
            description=p.workload,
            context={"workload": p.workload, "run_id": ctx.run_id},
        )
        best = await orchestrator.execute(task)
        if p.crash_after_execute:
            # Stands in for process loss *after* the durable waves_complete
            # checkpoint and *before* the Attempt commits its result.
            raise RuntimeError("simulated process loss after the waves_complete checkpoint")
        return EnsembleOut(
            winner=best.wave_id,
            quality=best.quality_score,
            waves=p.width,
            text=str(best.output),
        )


with contextlib.suppress(ValueError):
    register_node(_EnsembleNode)


def _graph(kind: str, name: str) -> Graph:
    return Graph(
        workspace_id=_WORKSPACE,
        project_id=_PROJECT,
        name=name,
        nodes=[Node(node_id=_NODE_ID, node_type=kind, inputs={})],
        edges=[],
        metadata={"entry_node": _NODE_ID},
    )


# ---------------------------------------------------------------------------
# Trials and measurement (from canonical records only)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrialSpec:
    """One trial: which arm, and how each sample is scripted."""

    workload: str
    width: int  # 0 = the single-agent baseline node
    wrong: frozenset[int] = frozenset()
    crash: frozenset[int] = frozenset()
    slow: frozenset[int] = frozenset()
    qualities: tuple[Fraction, ...] = ()
    checkpoint_store: InMemoryCheckpointStore | None = None
    wave_timeout_ms: int = DEFAULT_WAVE_TIMEOUT_MS
    recovery_strategy: str = "resume"
    recipe_version: str = "0"
    crash_after_execute: bool = False
    cancel_in: frozenset[int] = frozenset()

    @property
    def arm(self) -> str:
        return "baseline" if self.width == 0 else f"ensemble-{self.width}"


@dataclass(frozen=True)
class TrialRecord:
    """What one trial cost and delivered, measured from canonical records only."""

    workload: str
    arm: str
    width: int
    pattern: tuple[bool, ...]  # per sample: failed this trial (wrong or crashed)
    qualities: tuple[str, ...]
    run_status: str
    run_error: str | None
    node_runs: int
    attempts: int
    node_run_status: str
    node_run_error: str | None
    winner: str | None
    quality: str | None
    samples_executed: int
    tokens: int
    checkpoints: tuple[str, ...]
    #: ``payload["state"]`` of each checkpoint ("" when it has none): the ADR-056
    #: ``waves_planned`` / ``waves_complete`` markers.
    checkpoint_states: tuple[str, ...]
    events: tuple[str, ...]
    #: True when every wave started before any wave finished (concurrent);
    #: False when they interleaved; None when not applicable (baseline, probes).
    concurrency_witness: bool | None
    fold_agrees: bool

    def task_success(self) -> bool:
        if self.quality is None:
            return False
        floor = Fraction(1) if self.workload == WORKLOAD_EXACT else SUCCESS_THRESHOLD
        return Fraction(self.quality) >= floor


async def _all_records(store: InMemoryDurableRunStore) -> list[Any]:
    seen: dict[str, Any] = {}
    for status in RunStatus:
        for record in await store.list_by_status(status):
            seen[record.run_id] = record
    return list(seen.values())


def _field(output: Any, name: str) -> Any:
    if isinstance(output, BaseModel):
        return getattr(output, name)
    if isinstance(output, dict):
        return output.get(name)
    return None


async def _checkpoints(store: InMemoryCheckpointStore, key: str) -> tuple[TaskCheckpoint, ...]:
    return await store.load(key)


def _witness(script: Script, width: int) -> bool | None:
    """Do all ``width`` waves start before the first one ends?"""
    if width < 2:
        return None
    try:
        first_end = next(i for i, e in enumerate(script.trace) if e.startswith("end:"))
    except StopIteration:
        return None
    starts_before = sum(1 for e in script.trace[:first_end] if e.startswith("start:"))
    return starts_before == width


async def run_trial(spec: TrialSpec) -> TrialRecord:
    """Execute one trial through the canonical runtime and measure it."""
    store = InMemoryDurableRunStore()
    events: list[tuple[str, dict[str, Any]]] = []
    checkpoint_store = spec.checkpoint_store or InMemoryCheckpointStore()
    if spec.width == 0:
        node: BaseNode[Any, Any] = _BaselineNode()
    else:
        node = _EnsembleNode(
            EnsembleParams(
                workload=spec.workload,
                width=spec.width,
                checkpoint_store=checkpoint_store,
                events=events,
                wave_timeout_ms=spec.wave_timeout_ms,
                recovery_strategy=spec.recovery_strategy,
                recipe_version=spec.recipe_version,
                crash_after_execute=spec.crash_after_execute,
                cancel_in=spec.cancel_in,
            )
        )
    pattern = tuple((i in spec.wrong) or (i in spec.crash) for i in range(max(spec.width, 1)))
    with scripted(
        crash=spec.crash,
        wrong=spec.wrong,
        slow=spec.slow,
        qualities=spec.qualities,
    ) as script:
        # A wave may raise CancelledError: the orchestrator re-raises it as a
        # crash, the executor persists a CANCELLED Run and re-raises. The
        # durable record is what the next Run will recover from.
        with contextlib.suppress(asyncio.CancelledError):
            await run_durable_graph(
                _graph(node.kind, f"m8m {spec.workload} {spec.arm}"),
                store=store,
                node_resolver=lambda _node_id, _graph: node,
                actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            )
        (record,) = await _all_records(store)
        (node_run,) = record.node_runs
        result = node_run.result
        durable = await _checkpoints(checkpoint_store, task_id(spec.workload, spec.width))
        checkpoints = tuple(c.kind.value for c in durable)
        checkpoint_states = tuple(str(c.payload.get("state", "")) for c in durable)
        return TrialRecord(
            workload=spec.workload,
            arm=spec.arm,
            width=spec.width,
            pattern=pattern,
            qualities=tuple(
                _frac_str(q)
                for q in (
                    spec.qualities or tuple(script.quality_of(i) for i in range(max(spec.width, 1)))
                )
            ),
            run_status=record.run.status.value,
            run_error=record.run.error,
            node_runs=len(record.node_runs),
            attempts=len(record.attempts),
            node_run_status=node_run.status.value,
            node_run_error=node_run.error,
            winner=_field(result, "winner"),
            quality=(
                _frac_str(Fraction(_field(result, "quality")).limit_denominator(1000))
                if _field(result, "quality") is not None
                else None
            ),
            samples_executed=len(script.calls),
            tokens=sum(call.tokens for call in script.calls),
            checkpoints=checkpoints,
            checkpoint_states=checkpoint_states,
            events=tuple(name for name, _ in events),
            concurrency_witness=None
            if (spec.slow or spec.cancel_in)
            else _witness(script, spec.width),
            fold_agrees=record.run.status
            is derive_run_terminal_status(record.node_runs, work_owed=False),
        )


# ---------------------------------------------------------------------------
# Correlated failure: the measure, exact, over observed per-wave failure vectors
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CorrelationMeasure:
    """Do waves fail together? — derived from a pattern -> outcome map.

    ``mean_phi`` is the mean pairwise phi coefficient of wave failure under the
    dependence model (0 = independent, 1 = perfectly correlated);
    ``joint_over_marginal`` is P(all waves fail) / prod_i P(wave i fails) (1 =
    independent, >1 = common-mode); ``run_failure`` and ``task_failure`` are the
    probabilities that the Run (the canonical fold) resp. the task fails. All
    but phi are exact rationals, recorded as ``"numerator/denominator"``.
    """

    #: None when the width has no wave pair to correlate (width < 2).
    mean_phi: float | None
    joint_over_marginal: str
    run_failure: str
    task_failure: str


Vector = tuple[bool, ...]
Weights = Callable[[Vector], Fraction]


def _weighted(
    n: int,
    weight: Weights,
    run_failed: Callable[[Vector], bool],
    task_failed: Callable[[Vector], bool],
) -> CorrelationMeasure:
    patterns = bit_patterns(n)
    p_fail = [sum(weight(s) for s in patterns if s[i]) for i in range(n)]
    p_joint = [
        [sum(weight(s) for s in patterns if s[i] and s[j]) for j in range(n)] for i in range(n)
    ]
    p_all = weight(tuple(True for _ in range(n)))
    phis: list[float] = []
    for i, j in itertools.combinations(range(n), 2):
        n11 = p_joint[i][j]
        n10 = p_fail[i] - n11
        n01 = p_fail[j] - n11
        n00 = 1 - n11 - n10 - n01
        denom = math.sqrt(float(n11 + n10) * float(n01 + n00) * float(n11 + n01) * float(n10 + n00))
        phis.append(float(n11 * n00 - n10 * n01) / denom if denom else 0.0)
    marginal = math.prod(p_fail)
    return CorrelationMeasure(
        mean_phi=(sum(phis) / len(phis)) if phis else None,
        joint_over_marginal=_frac_str(p_all / marginal) if marginal else "undefined",
        run_failure=_frac_str(sum(weight(s) for s in patterns if run_failed(s))),
        task_failure=_frac_str(sum(weight(s) for s in patterns if task_failed(s))),
    )


def independent_weights(n: int, p: Fraction) -> Weights:
    return lambda s: (p ** sum(s)) * ((1 - p) ** (n - sum(s)))


def common_mode_weights(n: int, q: Fraction, p: Fraction) -> Weights:
    """With probability q every wave fails together; otherwise independent(p)."""
    base = independent_weights(n, p)
    every = tuple(True for _ in range(n))
    return lambda s: q + (1 - q) * base(s) if s == every else (1 - q) * base(s)


def phi_coefficient(vectors: Sequence[Vector]) -> float:
    """Unweighted mean pairwise phi of observed wave-failure vectors."""
    n = len(vectors[0])
    phis: list[float] = []
    for i, j in itertools.combinations(range(n), 2):
        n11 = sum(1 for v in vectors if v[i] and v[j])
        n10 = sum(1 for v in vectors if v[i] and not v[j])
        n01 = sum(1 for v in vectors if not v[i] and v[j])
        n00 = sum(1 for v in vectors if not v[i] and not v[j])
        denom = math.sqrt((n11 + n10) * (n01 + n00) * (n11 + n01) * (n10 + n00))
        phis.append((n11 * n00 - n10 * n01) / denom if denom else 0.0)
    return sum(phis) / len(phis)


def joint_over_marginal(vectors: Sequence[Vector]) -> Fraction:
    n = len(vectors[0])
    p_all = Fraction(sum(1 for v in vectors if all(v)), len(vectors))
    marginal = math.prod(Fraction(sum(1 for v in vectors if v[i]), len(vectors)) for i in range(n))
    return p_all / marginal if marginal else Fraction(0)


def bit_patterns(n: int) -> tuple[Vector, ...]:
    return tuple(tuple(bool(m >> i & 1) for i in range(n)) for m in range(1 << n))


def ladder_vectors(n: int) -> tuple[tuple[Fraction, ...], ...]:
    return tuple(
        tuple(LADDER[(k // (len(LADDER) ** i)) % len(LADDER)] for i in range(n))
        for k in range(len(LADDER) ** n)
    )


# ---------------------------------------------------------------------------
# Enumerations and the frozen report
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FailureEnumeration:
    """Every joint failure pattern of ``width`` waves, each a real Run."""

    kind: str  # "wave" (the sample crashes) or "task" (the sample is wrong)
    width: int
    patterns: int
    run_failed: int
    task_failed: int
    attempts_equal_node_runs: bool
    every_wave_failed: TrialRecord
    independent: CorrelationMeasure
    common_mode: CorrelationMeasure


@dataclass(frozen=True)
class GradedEnumeration:
    width: int
    vectors: int
    runs_completed: int
    expected_quality: str
    success_rate: str


@dataclass(frozen=True)
class ComparisonRow:
    """Ensemble-vs-baseline on one workload, one width: success, cost, latency."""

    workload: str
    arm: str
    width: int
    success_rate: str
    expected_quality: str
    tokens: int
    critical_path_rounds: int
    node_runs: int
    attempts: int
    checkpoints: int
    success_per_token: str


@dataclass(frozen=True)
class IsolationRecord:
    expander_contexts_distinct: bool
    task_context_untouched: bool
    wave_sample_indices: tuple[int, ...]
    default_strategies: tuple[str, ...]
    default_contexts_distinct: bool


@dataclass(frozen=True)
class TimeoutRecord:
    one_slow: TrialRecord
    all_slow: TrialRecord


@dataclass(frozen=True)
class RecoveryRecord:
    after_complete: tuple[TrialRecord, ...]
    interrupted: tuple[TrialRecord, ...]
    every_wave_failed: tuple[TrialRecord, ...]
    version_drift: tuple[TrialRecord, ...]
    quarantine_at_recovery_attempt: int


@dataclass(frozen=True)
class EnsembleReport:
    """The frozen experiment record: deterministic, byte-stable, advisory."""

    advisory_only: bool
    pinned_max_waves: int
    pinned_timeout_ms: int
    pinned_max_recovery_attempts: int
    pinned_wave_timeout_ms: int
    pinned_strategies: int
    pinned_precedence: tuple[str, ...]
    widths: tuple[int, ...]
    sample_tokens: int
    ladder: tuple[str, ...]
    success_threshold: str
    common_mode_q: str
    common_mode_p: str
    structure: tuple[TrialRecord, ...]
    wave_failure: tuple[FailureEnumeration, ...]
    task_failure: tuple[FailureEnumeration, ...]
    graded: tuple[GradedEnumeration, ...]
    comparison: tuple[ComparisonRow, ...]
    isolation: IsolationRecord
    timeout: TimeoutRecord
    recovery: RecoveryRecord

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.to_json().encode()).hexdigest()


async def _enumerate_failure(kind: str, width: int) -> FailureEnumeration:
    """Run every joint pattern of ``kind`` through the canonical runtime."""
    n = max(width, 1)
    trials: list[TrialRecord] = []
    for pattern in bit_patterns(n):
        failed = frozenset(i for i, bit in enumerate(pattern) if bit)
        spec = TrialSpec(
            WORKLOAD_EXACT,
            width,
            **{kind: failed},  # type: ignore[arg-type]
        )
        trials.append(await run_trial(spec))
    by_pattern = {t.pattern: t for t in trials}
    run_failed = lambda s: not by_pattern[s].fold_agrees or by_pattern[s].run_status == "failed"  # noqa: E731
    task_failed = lambda s: not by_pattern[s].task_success()  # noqa: E731
    return FailureEnumeration(
        kind=kind,
        width=width,
        patterns=len(trials),
        run_failed=sum(1 for t in trials if t.run_status == "failed"),
        task_failed=sum(1 for t in trials if not t.task_success()),
        attempts_equal_node_runs=all(t.attempts == t.node_runs for t in trials),
        every_wave_failed=by_pattern[tuple(True for _ in range(n))],
        independent=_weighted(n, independent_weights(n, Fraction(1, 2)), run_failed, task_failed),
        common_mode=_weighted(
            n, common_mode_weights(n, COMMON_MODE_Q, COMMON_MODE_P), run_failed, task_failed
        ),
    )


async def _enumerate_graded(width: int) -> GradedEnumeration:
    n = max(width, 1)
    trials = [
        await run_trial(TrialSpec(WORKLOAD_GRADED, width, qualities=vec))
        for vec in ladder_vectors(n)
    ]
    delivered = [Fraction(t.quality) for t in trials if t.quality is not None]
    expected = sum(delivered, Fraction(0)) / len(trials)
    return GradedEnumeration(
        width=width,
        vectors=len(trials),
        runs_completed=sum(1 for t in trials if t.run_status == "completed"),
        expected_quality=_frac_str(expected),
        success_rate=_frac_str(Fraction(sum(1 for t in trials if t.task_success()), len(trials))),
    )


async def _structure_arm(workload: str, width: int) -> TrialRecord:
    """The all-samples-succeed trial: a correct answer (W1) or the top rung (W2)."""
    qualities = (
        tuple(LADDER[-1] for _ in range(max(width, 1))) if workload == WORKLOAD_GRADED else ()
    )
    return await run_trial(TrialSpec(workload, width, qualities=qualities))


def _comparison_rows(
    structure: Sequence[TrialRecord],
    task_failure: Sequence[FailureEnumeration],
    graded: Sequence[GradedEnumeration],
) -> tuple[ComparisonRow, ...]:
    rows: list[ComparisonRow] = []
    for workload in WORKLOADS:
        for width in (0, *WIDTHS):
            record = next(r for r in structure if r.workload == workload and r.width == width)
            if workload == WORKLOAD_EXACT:
                enum = next(e for e in task_failure if e.width == width)
                success = Fraction(enum.patterns - enum.task_failed, enum.patterns)
                quality = _frac_str(Fraction(1) - Fraction(enum.task_failed, enum.patterns))
            else:
                enum = next(e for e in graded if e.width == width)
                success = Fraction(enum.success_rate)
                quality = enum.expected_quality
            rounds = 1 if record.concurrency_witness in (True, None) else max(width, 1)
            rows.append(
                ComparisonRow(
                    workload=workload,
                    arm=record.arm,
                    width=width,
                    success_rate=_frac_str(success),
                    expected_quality=quality,
                    tokens=record.tokens,
                    critical_path_rounds=rounds,
                    node_runs=record.node_runs,
                    attempts=record.attempts,
                    checkpoints=len(record.checkpoints),
                    success_per_token=_frac_str(success / record.tokens),
                )
            )
    return tuple(rows)


async def _isolation_probe() -> IsolationRecord:
    """Isolation, measured on the objects: per-wave contexts are distinct deep
    copies; writing through one leaves the task context and the others alone."""
    task_context: dict[str, Any] = {"shared": {"n": 1}}
    expander = _SampleExpander(3, timeout_ms=DEFAULT_WAVE_TIMEOUT_MS)
    waves = await expander.expand(WaveTask(id="iso", description="iso", context=task_context), 10)
    waves[0].context["shared"]["n"] = 99
    default_waves = await MultiStrategyExpander().expand(
        WaveTask(id="iso", description="iso", context=copy.deepcopy(task_context)), 10
    )
    default_waves[0].context["shared"]["n"] = 99
    return IsolationRecord(
        expander_contexts_distinct=len({id(w.context) for w in waves}) == len(waves),
        task_context_untouched="sample_index" not in task_context
        and "strategy" not in task_context
        and task_context["shared"]["n"] == 1,
        wave_sample_indices=tuple(w.context["sample_index"] for w in waves),
        default_strategies=tuple(w.context["reasoning_strategy"] for w in default_waves),
        default_contexts_distinct=len({id(w.context) for w in default_waves}) == len(default_waves)
        and default_waves[1].context["shared"]["n"] == 1,
    )


async def _timeout_probe() -> TimeoutRecord:
    one = await run_trial(TrialSpec(WORKLOAD_EXACT, 3, slow=frozenset({1}), wave_timeout_ms=40))
    every = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3, slow=frozenset({0, 1, 2}), wave_timeout_ms=40)
    )
    return TimeoutRecord(one_slow=one, all_slow=every)


async def _recovery_probe() -> RecoveryRecord:
    # (a) process loss after the waves_complete checkpoint, before the commit.
    store = InMemoryCheckpointStore()
    after = [
        await run_trial(
            TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store, crash_after_execute=True)
        ),
        await run_trial(TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store)),
    ]
    # (b) interrupted before the waves finished: one wave dies mid-flight.
    store = InMemoryCheckpointStore()
    interrupted = [
        await run_trial(
            TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store, cancel_in=frozenset({1}))
        ),
        await run_trial(TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store)),
    ]
    # (c) every wave failed: the ensemble records waves_complete *before* it
    # compares, so what recovery finds is a finished ensemble with no winner.
    store = InMemoryCheckpointStore()
    every = [
        await run_trial(
            TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store, crash=frozenset({0, 1, 2}))
        )
    ]
    quarantine_at = 0
    for attempt in range(1, DEFAULT_MAX_RECOVERY_ATTEMPTS + 3):
        record = await run_trial(
            TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store, crash=frozenset({0, 1, 2}))
        )
        every.append(record)
        if EVENT_RECOVERY_QUARANTINED in record.events:
            quarantine_at = attempt
            break
    every.append(
        await run_trial(
            TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store, recovery_strategy="restart")
        )
    )
    # (d) version drift: checkpoints from another recipe version are refused.
    store = InMemoryCheckpointStore()
    drift = [
        await run_trial(
            TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store, crash_after_execute=True)
        ),
        await run_trial(TrialSpec(WORKLOAD_EXACT, 3, checkpoint_store=store, recipe_version="1")),
    ]
    return RecoveryRecord(
        after_complete=tuple(after),
        interrupted=tuple(interrupted),
        every_wave_failed=tuple(every),
        version_drift=tuple(drift),
        quarantine_at_recovery_attempt=quarantine_at,
    )


async def build_report() -> EnsembleReport:
    structure = tuple([await _structure_arm(w, n) for w in WORKLOADS for n in (0, *WIDTHS)])
    wave_failure = tuple([await _enumerate_failure("crash", n) for n in (0, *WIDTHS)])
    task_failure = tuple([await _enumerate_failure("wrong", n) for n in (0, *WIDTHS)])
    graded = tuple([await _enumerate_graded(n) for n in (0, *WIDTHS)])
    report = EnsembleReport(
        advisory_only=ADVISORY_ONLY,
        pinned_max_waves=DEFAULT_MAX_WAVES,
        pinned_timeout_ms=DEFAULT_TIMEOUT_MS,
        pinned_max_recovery_attempts=DEFAULT_MAX_RECOVERY_ATTEMPTS,
        pinned_wave_timeout_ms=DEFAULT_WAVE_TIMEOUT_MS,
        pinned_strategies=DEFAULT_STRATEGIES,
        pinned_precedence=PINNED_PRECEDENCE,
        widths=WIDTHS,
        sample_tokens=SAMPLE_TOKENS,
        ladder=tuple(_frac_str(q) for q in LADDER),
        success_threshold=_frac_str(SUCCESS_THRESHOLD),
        common_mode_q=_frac_str(COMMON_MODE_Q),
        common_mode_p=_frac_str(COMMON_MODE_P),
        structure=structure,
        wave_failure=wave_failure,
        task_failure=task_failure,
        graded=graded,
        comparison=(),
        isolation=await _isolation_probe(),
        timeout=await _timeout_probe(),
        recovery=await _recovery_probe(),
    )
    return replace(
        report,
        comparison=_comparison_rows(report.structure, report.task_failure, report.graded),
    )


# ---------------------------------------------------------------------------
# Evidence contract
# ---------------------------------------------------------------------------


def _maistro_imports() -> set[str]:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return {name for name in imported if name.startswith("maistro")}


class TestEvidenceContract:
    def test_advisory_only_marker(self) -> None:
        assert ADVISORY_ONLY is True

    def test_import_allowlist(self) -> None:
        """The harness reaches only the listed maistro surfaces (AST-pinned)."""
        maistro = _maistro_imports()
        assert maistro == MAISTRO_IMPORT_ALLOWLIST, maistro ^ MAISTRO_IMPORT_ALLOWLIST

    def test_the_fold_is_referenced_only_by_tests_and_never_redefined(self) -> None:
        """``RUN_TERMINAL_PRECEDENCE`` is read only inside ``test_*`` functions to
        pin it; no function here defines a second terminal fold or maps wave
        outcomes to a Run status."""
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("test_"):
                names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                assert "RUN_TERMINAL_PRECEDENCE" not in names, node.name
                assert "transition_run" not in names, node.name
            if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Tuple, ast.List)):
                texts = [
                    e.attr if isinstance(e, ast.Attribute) else getattr(e, "id", "")
                    for e in node.value.elts
                ]
                assert not {"FAILED", "TIMED_OUT", "CANCELLED", "COMPLETED"} & set(texts), (
                    "harness defines a status precedence"
                )

    def test_shipped_defaults_are_what_the_experiment_runs_inside(self) -> None:
        assert DEFAULT_MAX_WAVES == 3
        assert DEFAULT_TIMEOUT_MS == 60_000
        assert DEFAULT_MAX_RECOVERY_ATTEMPTS == 3
        assert DEFAULT_WAVE_TIMEOUT_MS == 30_000
        assert DEFAULT_STRATEGIES == 3
        assert tuple(s.value for s in RUN_TERMINAL_PRECEDENCE) == PINNED_PRECEDENCE

    def test_adr_statuses_are_untouched(self) -> None:
        """Out of scope by the slice: ADR-071 is not promoted, ADR-056 stays Accepted."""
        statuses = {}
        for adr in ("ADR-071-task-planner-orchestration.md", "ADR-056-task-crash-recovery.md"):
            text = (_REPO_ROOT / "docs" / "adr" / adr).read_text(encoding="utf-8")
            statuses[adr] = next(
                line.split(":", 1)[1].strip().strip('"')
                for line in text.splitlines()
                if line.startswith("status:")
            )
        assert statuses["ADR-071-task-planner-orchestration.md"] == "Proposed"
        assert statuses["ADR-056-task-crash-recovery.md"] == "Accepted"

    def test_the_shipped_ensemble_wrapper_is_not_a_durable_node(self) -> None:
        """The recorded gap: ``WaveEnsembleStrategy`` is a legacy NodeStrategy, so
        running an ensemble inside a canonical Run needs an adapter (supplied here,
        test-only) rather than product code."""
        assert not issubclass(WaveEnsembleStrategy, BaseNode)
        assert issubclass(_EnsembleNode, BaseNode)

    async def test_report_is_deterministic_across_invocations(self, report: EnsembleReport) -> None:
        again = await build_report()
        assert again == report
        assert again.digest == report.digest
        assert report.advisory_only is True


# ---------------------------------------------------------------------------
# The experiment
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def report() -> EnsembleReport:
    return asyncio.run(build_report())


def _structure(report: EnsembleReport, workload: str, width: int) -> TrialRecord:
    return next(r for r in report.structure if r.workload == workload and r.width == width)


def _row(report: EnsembleReport, workload: str, width: int) -> ComparisonRow:
    return next(r for r in report.comparison if r.workload == workload and r.width == width)


def _enumeration(records: Sequence[FailureEnumeration], width: int) -> FailureEnumeration:
    return next(e for e in records if e.width == width)


class TestStructureAndCost:
    def test_every_structure_arm_completes_and_folds_cleanly(self, report: EnsembleReport) -> None:
        for record in report.structure:
            assert record.run_status == "completed", record
            assert record.fold_agrees is True, record
            assert record.node_runs == 1 and record.attempts == 1, record
            assert record.node_run_status == "completed"
            assert record.task_success()

    def test_width_costs_n_samples_inside_one_node_run_and_one_attempt(
        self, report: EnsembleReport
    ) -> None:
        """The ensemble is ONE canonical NodeRun whatever its width: N model
        samples, N x the token bill, and one Attempt across the firewall."""
        for workload in WORKLOADS:
            base = _structure(report, workload, 0)
            assert base.samples_executed == 1 and base.tokens == SAMPLE_TOKENS
            for n in WIDTHS:
                record = _structure(report, workload, n)
                assert record.samples_executed == n, (workload, n)
                assert record.tokens == n * SAMPLE_TOKENS
                assert record.quality == base.quality  # same top-of-ladder answer

    def test_the_orchestrators_durable_trace_grows_with_width(self, report: EnsembleReport) -> None:
        """Baseline: no checkpoint, no event. Ensemble: fan-out and completion
        checkpoints (ADR-056) and planned + N started + N completed + compared."""
        for workload in WORKLOADS:
            base = _structure(report, workload, 0)
            assert base.checkpoints == () and base.events == ()
            for n in WIDTHS:
                record = _structure(report, workload, n)
                assert record.checkpoints == (
                    CheckpointKind.WAVE_FAN_OUT.value,
                    CheckpointKind.WAVE_COMPLETED.value,
                )
                assert record.checkpoint_states == (STATE_WAVES_PLANNED, STATE_WAVES_COMPLETE)
                assert record.events.count(EVENT_WAVE_STARTED) == n
                assert record.events.count(EVENT_WAVE_COMPLETED) == n
                assert record.events.count(EVENT_WAVE_FAILED) == 0
                assert record.events[0] == EVENT_WAVES_PLANNED
                assert record.events[-1] == EVENT_WAVES_COMPARED
                assert len(record.events) == 2 * n + 2

    def test_waves_run_concurrently_so_latency_does_not_grow_with_width(
        self, report: EnsembleReport
    ) -> None:
        """Every wave starts before the first one ends: the critical path is one
        sample round at every width, the same as the baseline."""
        for workload in WORKLOADS:
            assert _structure(report, workload, 0).concurrency_witness is None
            assert _structure(report, workload, 1).concurrency_witness is None
            for n in WIDTHS[1:]:
                assert _structure(report, workload, n).concurrency_witness is True, (workload, n)
            for width in (0, *WIDTHS):
                assert _row(report, workload, width).critical_path_rounds == 1

    async def test_the_concurrency_witness_discriminates(self) -> None:
        """Not a tautology: the same three samples taken sequentially leave the
        witness false."""
        with scripted() as script:
            for i in range(3):
                await _sample(script, i, "seq")
        assert script.trace == [
            "start:0",
            "end:0",
            "start:1",
            "end:1",
            "start:2",
            "end:2",
        ]
        assert _witness(script, 3) is False

    def test_ties_resolve_to_the_earliest_wave(self, report: EnsembleReport) -> None:
        """``QualityComparator`` is deterministic: equal scores pick the earliest wave."""
        for workload in WORKLOADS:
            for n in WIDTHS:
                assert _structure(report, workload, n).winner == "wave_0", (workload, n)


class TestExactAnswerWorkload:
    """W1: a verifiable task — a sample is either right (1.0) or wrong (0.0)."""

    @pytest.mark.parametrize("width", (0, *WIDTHS))
    def test_every_wrongness_pattern_is_enumerated_and_only_the_unanimous_one_fails_the_task(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = _enumeration(report.task_failure, width)
        n = max(width, 1)
        assert enum.patterns == 2**n
        assert enum.task_failed == 1
        assert enum.run_failed == 0  # a wrong answer is not a failure to the fold
        assert enum.every_wave_failed.pattern == (True,) * n
        unanimous = enum.every_wave_failed
        assert unanimous.run_status == "completed"
        assert unanimous.quality == "0/1"
        assert unanimous.winner == ("wave_0" if width else None)
        assert unanimous.node_run_status == "completed"
        assert enum.attempts_equal_node_runs is True

    @pytest.mark.parametrize("width", WIDTHS)
    def test_success_rises_toward_one_under_independent_errors(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = _enumeration(report.task_failure, width)
        independent = enum.independent
        assert independent.run_failure == "0/1"  # never seen by the fold
        assert Fraction(independent.task_failure) == Fraction(1, 2**width)
        assert Fraction(enum.independent.joint_over_marginal) == 1
        # One wave has nothing to correlate with; three and more are independent.
        assert enum.independent.mean_phi == (None if width == 1 else 0.0)
        row = _row(report, WORKLOAD_EXACT, width)
        assert Fraction(row.success_rate) == 1 - Fraction(1, 2**width)

    @pytest.mark.parametrize("width", (0, *WIDTHS))
    def test_a_shared_blind_spot_is_not_reduced_by_width(
        self, report: EnsembleReport, width: int
    ) -> None:
        """Under common-mode dependence the residual task failure floors at q,
        whatever the width: independent sampling removes the independent share
        of failure and leaves the correlated share untouched."""
        n = max(width, 1)
        enum = _enumeration(report.task_failure, width)
        common = enum.common_mode
        q, p = COMMON_MODE_Q, COMMON_MODE_P
        assert Fraction(common.task_failure) == q + (1 - q) * p**n
        if width >= 2:
            assert Fraction(common.joint_over_marginal) > 1
            assert isclose(common.mean_phi, 0.375), common.mean_phi  # width-independent
        else:
            assert common.joint_over_marginal == "1/1" and common.mean_phi is None
        base = _enumeration(report.task_failure, 0).common_mode.task_failure
        assert Fraction(common.task_failure) <= Fraction(base)
        assert Fraction(common.task_failure) >= q

    @pytest.mark.parametrize("width", WIDTHS)
    def test_the_comparator_has_no_floor(self, report: EnsembleReport, width: int) -> None:
        """An all-wrong ensemble completes successfully with a wrong answer:
        task success must be judged from the output, never from the Run status."""
        unanimous = _enumeration(report.task_failure, width).every_wave_failed
        assert unanimous.run_status == "completed"
        assert unanimous.node_run_status == "completed"
        assert unanimous.node_run_error is None
        assert unanimous.quality == "0/1"
        assert not unanimous.task_success()


class TestWaveFailureAndCorrelatedFailure:
    """W1 with crashing samples: do independent waves fail together?"""

    @pytest.mark.parametrize("width", (0, *WIDTHS))
    def test_only_the_unanimous_crash_pattern_fails_the_run(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = _enumeration(report.wave_failure, width)
        n = max(width, 1)
        assert enum.patterns == 2**n
        assert enum.run_failed == 1
        assert enum.task_failed == 1
        assert enum.every_wave_failed.pattern == (True,) * n
        failed = enum.every_wave_failed
        assert failed.run_status == "failed"
        assert failed.node_run_status == "failed"
        assert failed.fold_agrees is True
        assert failed.samples_executed == n
        assert failed.tokens == 0  # a crashed sample returns nothing, bills nothing
        if width:
            assert failed.run_error is not None and "all waves failed" in failed.run_error
            assert EVENT_WAVE_FAILED in failed.events
            assert EVENT_WAVES_COMPARED not in failed.events
            assert failed.checkpoints == (
                CheckpointKind.WAVE_FAN_OUT.value,
                CheckpointKind.WAVE_COMPLETED.value,
            )
        else:
            assert failed.run_error is not None and "scripted sample crash 0" in failed.run_error
        assert enum.attempts_equal_node_runs is True

    @pytest.mark.parametrize("width", WIDTHS)
    def test_under_independent_failures_the_fold_fails_with_probability_p_to_the_n(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = _enumeration(report.wave_failure, width)
        independent = enum.independent
        assert independent.mean_phi == (None if width == 1 else 0.0)
        assert Fraction(independent.joint_over_marginal) == 1
        # p = 1/2 is the uniform enumeration weight; the observed failed fraction
        # and the weighted probability are the same number.
        assert Fraction(independent.run_failure) == Fraction(1, 2**width)
        assert Fraction(independent.run_failure) == Fraction(enum.run_failed, enum.patterns)
        assert Fraction(independent.task_failure) == Fraction(1, 2**width)

    @pytest.mark.parametrize("width", WIDTHS)
    def test_under_common_mode_failure_width_buys_almost_nothing(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = _enumeration(report.wave_failure, width)
        common = enum.common_mode
        q, p = COMMON_MODE_Q, COMMON_MODE_P
        assert Fraction(common.run_failure) == q + (1 - q) * p**width
        assert Fraction(common.run_failure) > q
        if width >= 2:
            assert Fraction(common.joint_over_marginal) > 1
            assert isclose(common.mean_phi, 0.375)
        # Diminishing returns: each extra wave removes less than the one before.
        fractions = [
            Fraction(_enumeration(report.wave_failure, w).common_mode.run_failure) for w in WIDTHS
        ]
        gains = [fractions[i] - fractions[i + 1] for i in range(len(fractions) - 1)]
        assert all(g > 0 for g in gains) and gains[0] > gains[1]
        base = Fraction(_enumeration(report.wave_failure, 0).common_mode.run_failure)
        assert fractions[-1] >= q and fractions[-1] < base
        # At width 5 the residual is >99% common-mode.
        assert (fractions[-1] - q) / fractions[-1] < Fraction(1, 100)

    def test_the_measure_functions_match_known_constructions(self) -> None:
        identical = [(True, True, True)] * 3 + [(False, False, False)] * 5
        product_space = bit_patterns(3)
        assert phi_coefficient(identical) == 1.0
        assert joint_over_marginal(identical) == Fraction(3, 8) / (Fraction(3, 8) ** 3)
        assert phi_coefficient(product_space) == 0.0
        assert joint_over_marginal(product_space) == 1
        mixed = [(True, True, True), *list(bit_patterns(3))]
        assert 0 < phi_coefficient(mixed) < 1
        assert joint_over_marginal(mixed) > 1


class TestGradedWorkload:
    """W2: a graded task — quality on a three-rung ladder, success >= 0.6."""

    @pytest.mark.parametrize("width", (0, *WIDTHS))
    def test_every_quality_vector_is_enumerated_and_the_best_is_kept(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = next(e for e in report.graded if e.width == width)
        n = max(width, 1)
        assert enum.vectors == len(LADDER) ** n
        assert enum.runs_completed == enum.vectors
        rungs = len(LADDER)
        expected = sum(
            LADDER[k] * (Fraction((k + 1) ** n, rungs**n) - Fraction(k**n, rungs**n))
            for k in range(rungs)
        )
        assert Fraction(enum.expected_quality) == expected
        assert Fraction(enum.success_rate) == 1 - Fraction(1, rungs) ** n

    async def test_the_comparator_picks_the_maximum_and_ties_the_earliest(self) -> None:
        """Read off individual trials: argmax, earliest on ties."""
        vectors = (
            (LADDER[2], LADDER[0], LADDER[1]),
            (LADDER[0], LADDER[2], LADDER[0]),
            (LADDER[1], LADDER[1], LADDER[0]),
        )
        records = [await run_trial(TrialSpec(WORKLOAD_GRADED, 3, qualities=vec)) for vec in vectors]
        assert [r.winner for r in records] == ["wave_0", "wave_1", "wave_0"]
        assert [Fraction(r.quality) for r in records] == [LADDER[2], LADDER[2], LADDER[1]]

    @pytest.mark.parametrize("workload", WORKLOADS)
    def test_success_per_token_falls_monotonically_with_width(
        self, report: EnsembleReport, workload: str
    ) -> None:
        """The slice's cost finding: width buys success sub-linearly and cost
        linearly, so success per unit cost is maximal at the baseline."""
        per_token = [Fraction(_row(report, workload, w).success_per_token) for w in (0, *WIDTHS)]
        assert per_token[0] == per_token[1]  # a one-wave ensemble = the baseline's odds...
        row0, row1 = _row(report, workload, 0), _row(report, workload, 1)
        assert row1.tokens == row0.tokens and row1.checkpoints == 2  # ...plus the orchestration
        assert per_token[1] > per_token[2] > per_token[3]
        for w in WIDTHS[1:]:
            row = _row(report, workload, w)
            base = _row(report, workload, 0)
            assert Fraction(row.success_rate) > Fraction(base.success_rate)
            assert row.tokens == w * base.tokens
            assert row.critical_path_rounds == base.critical_path_rounds == 1


class TestIsolatedContext:
    def test_each_wave_gets_its_own_deep_copy(self, report: EnsembleReport) -> None:
        iso = report.isolation
        assert iso.expander_contexts_distinct is True
        assert iso.wave_sample_indices == (0, 1, 2)
        assert iso.task_context_untouched is True

    def test_the_default_expander_isolates_too(self, report: EnsembleReport) -> None:
        iso = report.isolation
        assert len(iso.default_strategies) == DEFAULT_STRATEGIES
        assert len(set(iso.default_strategies)) == DEFAULT_STRATEGIES
        assert iso.default_contexts_distinct is True


class TestPerWaveTimeout:
    def test_one_slow_wave_fails_alone_and_the_run_completes(self, report: EnsembleReport) -> None:
        one = report.timeout.one_slow
        assert one.run_status == "completed" and one.fold_agrees
        assert one.events.count(EVENT_WAVE_FAILED) == 1
        assert one.events.count(EVENT_WAVE_COMPLETED) == 2
        assert EVENT_WAVES_COMPARED in one.events
        assert one.winner == "wave_0" and one.quality == "1/1"
        assert one.samples_executed == 3
        assert one.tokens == 3 * SAMPLE_TOKENS  # the timed-out wave is billed, not returned

    def test_a_slow_shared_provider_times_out_every_wave_together(
        self, report: EnsembleReport
    ) -> None:
        """The per-wave timeout isolates one slow wave from the others; it does
        not decorrelate N waves that share one slow provider: a common-mode
        timeout sinks the Run like any common-mode failure."""
        every = report.timeout.all_slow
        assert every.run_status == "failed" and every.fold_agrees
        assert every.events.count(EVENT_WAVE_FAILED) == 3
        assert EVENT_WAVES_COMPARED not in every.events
        assert every.run_error is not None and "all waves failed" in every.run_error
        assert every.run_error.count("timed out") == 3


class TestCheckpointRecoveryThroughCanonicalRuns:
    """ADR-056 checkpoints are exercised across Run boundaries, not bypassed."""

    def test_resume_after_the_waves_complete_checkpoint_reruns_nothing(
        self, report: EnsembleReport
    ) -> None:
        crashed, resumed = report.recovery.after_complete
        assert crashed.run_status == "failed"
        assert crashed.run_error is not None and "simulated process loss" in crashed.run_error
        assert crashed.checkpoints == (
            CheckpointKind.WAVE_FAN_OUT.value,
            CheckpointKind.WAVE_COMPLETED.value,
        )
        assert crashed.samples_executed == 3
        assert resumed.run_status == "completed" and resumed.fold_agrees
        assert resumed.samples_executed == 0  # not one wave was re-run
        assert resumed.tokens == 0
        assert resumed.events.count(EVENT_RECOVERY_RESUMED) == 1
        assert "waves.compared" in resumed.events
        assert resumed.winner == "wave_0" and resumed.quality == "1/1"
        assert resumed.checkpoints == (
            CheckpointKind.WAVE_FAN_OUT.value,
            CheckpointKind.WAVE_COMPLETED.value,
            CheckpointKind.RECOVERY_ATTEMPTED.value,
        )
        assert resumed.checkpoint_states == (STATE_WAVES_PLANNED, STATE_WAVES_COMPLETE, "")

    def test_interrupted_before_the_waves_finished_reruns_every_wave(
        self, report: EnsembleReport
    ) -> None:
        interrupted, resumed = report.recovery.interrupted
        assert interrupted.run_status == "cancelled"
        assert interrupted.checkpoints == (CheckpointKind.WAVE_FAN_OUT.value,)
        assert interrupted.checkpoint_states == (STATE_WAVES_PLANNED,)
        assert EVENT_RECOVERY_RESUMED not in interrupted.events
        assert resumed.run_status == "completed" and resumed.fold_agrees
        assert resumed.samples_executed == 3
        assert resumed.events.count(EVENT_RECOVERY_RESUMED) == 1
        assert EVENT_WAVES_COMPARED in resumed.events
        # Recovery recorded its attempt, found nothing reusable, and the
        # orchestrator re-planned (a second fan-out checkpoint) before re-running.
        assert resumed.checkpoints == (
            CheckpointKind.WAVE_FAN_OUT.value,
            CheckpointKind.RECOVERY_ATTEMPTED.value,
            CheckpointKind.WAVE_FAN_OUT.value,
            CheckpointKind.WAVE_COMPLETED.value,
        )
        assert resumed.checkpoint_states == (
            STATE_WAVES_PLANNED,
            "",
            STATE_WAVES_PLANNED,
            STATE_WAVES_COMPLETE,
        )

    def test_an_ensemble_whose_every_wave_failed_is_replayed_not_retried(
        self, report: EnsembleReport
    ) -> None:
        """``waves_complete`` is written *before* the comparison, so a total
        failure is a finished ensemble with no winner: resume replays the
        failure from saved results, charges a recovery attempt each time, and
        quarantines at the shipped limit; only ``restart`` re-runs the waves."""
        records = report.recovery.every_wave_failed
        first, *resumes = records
        assert first.run_status == "failed" and first.samples_executed == 3
        assert first.checkpoints == (
            CheckpointKind.WAVE_FAN_OUT.value,
            CheckpointKind.WAVE_COMPLETED.value,
        )
        for record in resumes[:-1]:
            assert record.samples_executed == 0
            assert record.run_status == "failed"
        quarantined = resumes[report.recovery.quarantine_at_recovery_attempt - 1]
        assert EVENT_RECOVERY_QUARANTINED in quarantined.events
        assert quarantined.run_error is not None
        assert "without completing" in quarantined.run_error
        # The breaker counts the attempts already on record, so the call after
        # the limit-th recovery is the one refused: `limit` resumes were allowed.
        assert report.recovery.quarantine_at_recovery_attempt == DEFAULT_MAX_RECOVERY_ATTEMPTS + 1
        assert (
            sum(1 for r in resumes if EVENT_RECOVERY_RESUMED in r.events)
            == DEFAULT_MAX_RECOVERY_ATTEMPTS
        )
        restart = records[-1]
        assert restart.samples_executed == 3 and restart.run_status == "completed"
        assert EVENT_RECOVERY_RESUMED not in restart.events
        assert restart.checkpoints.count(CheckpointKind.WAVE_FAN_OUT.value) == 2

    def test_version_drift_is_refused_and_the_waves_rerun(self, report: EnsembleReport) -> None:
        crashed, drifted = report.recovery.version_drift
        assert crashed.run_status == "failed"
        assert drifted.run_status == "completed" and drifted.fold_agrees
        assert EVENT_RECOVERY_REFUSED in drifted.events
        assert EVENT_RECOVERY_RESUMED not in drifted.events
        assert drifted.samples_executed == 3


class TestSingleFoldAuthority:
    def test_every_run_agrees_with_the_canonical_fold(self, report: EnsembleReport) -> None:
        records: list[TrialRecord] = list(report.structure)
        for group in (report.wave_failure, report.task_failure):
            records.extend(e.every_wave_failed for e in group)
        records.extend([report.timeout.one_slow, report.timeout.all_slow])
        records.extend(report.recovery.after_complete)
        records.extend(report.recovery.interrupted)
        records.extend(report.recovery.every_wave_failed)
        records.extend(report.recovery.version_drift)
        assert all(r.fold_agrees for r in records)

    def test_run_status_tracks_wave_failure_not_task_failure(self, report: EnsembleReport) -> None:
        """The Run-level fold is the single aggregation authority over *wave*
        failure; the comparator's quality choice never reaches it."""
        for width in WIDTHS:
            all_wrong = _enumeration(report.task_failure, width).every_wave_failed
            all_crashed = _enumeration(report.wave_failure, width).every_wave_failed
            assert all_wrong.run_status == "completed" and not all_wrong.task_success()
            assert all_crashed.run_status == "failed"
            assert all_wrong.node_runs == all_crashed.node_runs == 1

    def test_the_enumerated_map_is_exactly_survivorship(self, report: EnsembleReport) -> None:
        """Summed over the structure record: the ensemble delivered an answer
        iff at least one wave survived, at every width — nothing else about the
        pattern influenced the outcome."""
        for width in WIDTHS:
            assert _enumeration(report.wave_failure, width).run_failed == 1
            assert _enumeration(report.task_failure, width).task_failed == 1
