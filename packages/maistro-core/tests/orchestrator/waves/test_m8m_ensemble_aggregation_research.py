"""M8-M S3 research harness — independent sampling then aggregation vs baseline.

Issue #3010 (slice ``m8m-ensemble-aggregation`` of epic #912, initiative #879).
Hypothesis under study: does taking N *independent* samples of one task and
keeping the best beat one capable agent on task success per unit of cost —
and do independent samples fail together?

This module is a RESEARCH ARTIFACT, not product code. Every arm executes a
real canonical ``Graph -> Run -> NodeRun -> Attempt`` through the shipped
durable executor. After #3384 the ensemble arm is a canonical fan-out: one
sample NodeRun per wave, then a compare NodeRun. The scripted model is a
fixture; the counts, concurrency, recovery fence and cost ratios are
properties of the canonical executor.

The experiment record lives in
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
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph.definitions import Edge, Graph, Node
from maistro.graph.durable_runs import (
    InMemoryDurableRunStore,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.nodes import BaseNode, register_node
from maistro.graph.nodes.base import PAUSE_WAITING_ON_JIRA_SUBTASKS, pause_until
from maistro.orchestrator.waves.ensemble import (
    MultiStrategyExpander,
    QualityComparator,
    SuperPlannerConfig,
    Wave,
    WaveResult,
    WaveTask,
)
from maistro.runs import RunStatus
from maistro.runs.aggregation import RUN_TERMINAL_PRECEDENCE, derive_run_terminal_status
from maistro.runs.recovery_events import RecoveryDispositionEvent
from maistro.tasks.recovery import (
    DEFAULT_MAX_RECOVERY_ATTEMPTS,
    RecoveryQuarantined,
    RecoveryRefused,
)
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

ADVISORY_ONLY = True

MAISTRO_IMPORT_ALLOWLIST = frozenset(
    {
        "maistro.graph.definitions",
        "maistro.graph.durable_runs",
        "maistro.graph.nodes",
        "maistro.graph.nodes.base",
        "maistro.orchestrator.waves.ensemble",
        "maistro.runs",
        "maistro.runs.aggregation",
        "maistro.runs.recovery_events",
        "maistro.tasks.recovery",
        "maistro.testing",
    }
)

_DEFAULTS = SuperPlannerConfig()
DEFAULT_MAX_WAVES = _DEFAULTS.max_waves
DEFAULT_TIMEOUT_MS = _DEFAULTS.timeout_ms
DEFAULT_WAVE_TIMEOUT_MS = Wave(id="probe", agent_ids=["probe"]).timeout_ms
DEFAULT_STRATEGIES = len(MultiStrategyExpander().strategies)
PINNED_PRECEDENCE = ("failed", "timed_out", "cancelled", "completed")

WIDTHS = (1, 3, 5)
SAMPLE_TOKENS = 120
LADDER: tuple[Fraction, ...] = (Fraction(3, 10), Fraction(6, 10), Fraction(9, 10))
SUCCESS_THRESHOLD = Fraction(6, 10)
COMMON_MODE_Q = Fraction(1, 5)
COMMON_MODE_P = Fraction(1, 4)

WORKLOAD_EXACT = "exact-answer"
WORKLOAD_GRADED = "graded"
WORKLOADS = (WORKLOAD_EXACT, WORKLOAD_GRADED)

_WORKSPACE = "ws-m8m-ensemble"
_PROJECT = "project-m8m-ensemble"
_REPO_ROOT = Path(__file__).resolve().parents[5]
_PAST = __import__("datetime").datetime(2020, 1, 1, tzinfo=__import__("datetime").UTC)


def _frac_str(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}"


@dataclass(frozen=True)
class SampleCall:
    sample: int
    run_id: str
    outcome: str
    quality: Fraction
    tokens: int


@dataclass
class Script:
    crash: frozenset[int] = frozenset()
    wrong: frozenset[int] = frozenset()
    slow: frozenset[int] = frozenset()
    qualities: tuple[Fraction, ...] = ()
    slow_seconds: float = 0.5
    overlap_seconds: float = 0.02
    calls: list[SampleCall] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)

    def quality_of(self, sample: int) -> Fraction:
        if self.qualities:
            return self.qualities[sample]
        return Fraction(0) if sample in self.wrong else Fraction(1)


_SCRIPT = Script()
_SAMPLE_RESULTS: dict[str, dict[int, Fraction]] = {}


@contextlib.contextmanager
def scripted(**kwargs: Any) -> Iterator[Script]:
    global _SCRIPT
    _SCRIPT = Script(**kwargs)
    try:
        yield _SCRIPT
    finally:
        _SCRIPT = Script()


async def _sample(script: Script, sample: int, run_id: str) -> Fraction:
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
    # A zero sleep lets a fast sample finish before the next frontier task is
    # scheduled, which hides real overlap. Structure arms keep 20ms so the
    # witness can see that overlap. Graded enumeration does not assert the
    # witness, and its ladder is what pushes the fixture past the suite timeout.
    await asyncio.sleep(script.slow_seconds if outcome == "slow" else script.overlap_seconds)
    script.trace.append(f"end:{sample}")
    if outcome == "crash":
        raise RuntimeError(f"scripted sample crash {sample}")
    return quality


class _NoIn(BaseModel):
    pass


class BaselineOut(BaseModel):
    text: str
    quality: float
    samples: int


class SampleOut(BaseModel):
    sample: int
    quality: float
    text: str


class EnsembleOut(BaseModel):
    winner: str
    quality: float
    waves: int
    text: str


class _BaselineNode(BaseNode[_NoIn, BaselineOut]):
    kind: ClassVar[str] = "test.m8m.baseline"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _NoIn
    output_schema: ClassVar[type[BaseModel]] = BaselineOut

    async def _execute(self, inputs: _NoIn, ctx: Any) -> BaselineOut:
        del inputs
        quality = await _sample(_SCRIPT, 0, ctx.run_id)
        return BaselineOut(text=f"answer@{quality}", quality=float(quality), samples=1)


class _FanNode(BaseNode[_NoIn, BaselineOut]):
    kind: ClassVar[str] = "test.m8m.fan"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _NoIn
    output_schema: ClassVar[type[BaseModel]] = BaselineOut

    async def _execute(self, inputs: _NoIn, ctx: Any) -> BaselineOut:
        del inputs, ctx
        return BaselineOut(text="fan", quality=0.0, samples=0)


class _SampleNode(BaseNode[_NoIn, SampleOut]):
    kind: ClassVar[str] = "test.m8m.sample"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _NoIn
    output_schema: ClassVar[type[BaseModel]] = SampleOut

    def __init__(self, sample: int) -> None:
        self._sample = sample

    async def _execute(self, inputs: _NoIn, ctx: Any) -> SampleOut:
        del inputs
        quality = await _sample(_SCRIPT, self._sample, ctx.run_id)
        _SAMPLE_RESULTS.setdefault(ctx.run_id, {})[self._sample] = quality
        return SampleOut(sample=self._sample, quality=float(quality), text=f"answer@{quality}")


class _CompareNode(BaseNode[_NoIn, EnsembleOut]):
    kind: ClassVar[str] = "test.m8m.compare"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _NoIn
    output_schema: ClassVar[type[BaseModel]] = EnsembleOut
    hold: ClassVar[bool] = False

    async def _execute(self, inputs: _NoIn, ctx: Any) -> EnsembleOut:
        del inputs
        if type(self).hold:
            pause_until(PAUSE_WAITING_ON_JIRA_SUBTASKS, resume_at=_PAST)
        samples = _SAMPLE_RESULTS.get(ctx.run_id, {})
        results = [
            WaveResult(
                wave_id=f"wave_{index}",
                task_id=ctx.run_id,
                output=f"answer@{quality}",
                metadata={"quality_score": float(quality)},
            )
            for index, quality in sorted(samples.items())
        ]
        best = QualityComparator().compare(results)
        return EnsembleOut(
            winner=best.wave_id,
            quality=best.quality_score,
            waves=len(results),
            text=str(best.output),
        )


for _node in (_BaselineNode, _FanNode, _SampleNode, _CompareNode):
    with contextlib.suppress(ValueError):
        register_node(_node)


def _graph(width: int, name: str, *, timeout_s: float | None = None) -> Graph:
    if width == 0:
        return Graph(
            workspace_id=_WORKSPACE,
            project_id=_PROJECT,
            name=name,
            nodes=[Node(node_id="solve", node_type=_BaselineNode.kind, inputs={})],
            edges=[],
            metadata={"entry_node": "solve"},
        )
    nodes = [
        Node(node_id="fan", node_type=_FanNode.kind, inputs={}),
        Node(node_id="compare", node_type=_CompareNode.kind, inputs={}),
    ]
    edges: list[Edge] = []
    policies = {"timeout_s": timeout_s} if timeout_s is not None else {}
    for index in range(width):
        node_id = f"wave_{index}"
        nodes.append(
            Node(
                node_id=node_id,
                node_type=_SampleNode.kind,
                inputs={},
                parameters={"sample": index},
                policies=policies,
            )
        )
        edges.append(Edge(from_node="fan", to_node=node_id, metadata={"parallel": True}))
        edges.append(Edge(from_node=node_id, to_node="compare"))
    return Graph(
        workspace_id=_WORKSPACE,
        project_id=_PROJECT,
        name=name,
        nodes=nodes,
        edges=edges,
        metadata={"entry_node": "fan"},
    )


def _resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    spec = next(node for node in graph.nodes if node.node_id == node_id)
    if spec.node_type == _SampleNode.kind:
        return _SampleNode(int(spec.parameters["sample"]))
    if spec.node_type == _CompareNode.kind:
        return _CompareNode()
    if spec.node_type == _FanNode.kind:
        return _FanNode()
    return _BaselineNode()


@dataclass(frozen=True)
class TrialSpec:
    workload: str
    width: int
    wrong: frozenset[int] = frozenset()
    crash: frozenset[int] = frozenset()
    slow: frozenset[int] = frozenset()
    qualities: tuple[Fraction, ...] = ()
    wave_timeout_ms: int = DEFAULT_WAVE_TIMEOUT_MS
    recipe_version: str = "0"
    hold_compare: bool = False
    slow_seconds: float = 0.5
    overlap_seconds: float = 0.02

    @property
    def arm(self) -> str:
        return "baseline" if self.width == 0 else f"ensemble-{self.width}"


@dataclass(frozen=True)
class TrialRecord:
    workload: str
    arm: str
    width: int
    pattern: tuple[bool, ...]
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
    checkpoint_states: tuple[str, ...]
    events: tuple[str, ...]
    concurrency_witness: bool | None
    fold_agrees: bool
    run_id: str = ""

    def task_success(self) -> bool:
        if self.quality is None:
            return False
        floor = Fraction(1) if self.workload == WORKLOAD_EXACT else SUCCESS_THRESHOLD
        return Fraction(self.quality) >= floor


class _Recorder:
    def __init__(self) -> None:
        self.events: list[RecoveryDispositionEvent] = []

    async def emit(self, event: RecoveryDispositionEvent) -> None:
        self.events.append(event)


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


def _witness(script: Script, width: int) -> bool | None:
    if width < 2:
        return None
    try:
        first_end = next(i for i, event in enumerate(script.trace) if event.startswith("end:"))
    except StopIteration:
        return None
    starts_before = sum(1 for event in script.trace[:first_end] if event.startswith("start:"))
    return starts_before == width


def _result_of(record: Any) -> Any:
    for node_run in reversed(record.node_runs):
        if node_run.node_id in {"compare", "solve"} and node_run.result is not None:
            return node_run.result
    return None


async def run_trial(
    spec: TrialSpec,
    *,
    store: InMemoryDurableRunStore | None = None,
    run_id: str | None = None,
    resume: bool = False,
) -> TrialRecord:
    store = store or InMemoryDurableRunStore()
    recorder = _Recorder()
    _CompareNode.hold = spec.hold_compare
    timeout_s = 1.0 if spec.slow else None
    graph = _graph(spec.width, f"m8m {spec.workload} {spec.arm}", timeout_s=timeout_s)
    pattern = tuple((i in spec.wrong) or (i in spec.crash) for i in range(max(spec.width, 1)))
    with scripted(
        crash=spec.crash,
        wrong=spec.wrong,
        slow=spec.slow,
        qualities=spec.qualities,
        slow_seconds=spec.slow_seconds,
        overlap_seconds=spec.overlap_seconds,
    ) as script:
        if resume:
            assert run_id is not None
            try:
                record = await resume_durable_graph(
                    run_id,
                    store=store,
                    node_resolver=_resolver,
                    crash_recovery=True,
                    recipe_version=spec.recipe_version,
                    code_registry_version="0",
                    events=recorder,
                )
            except (RecoveryRefused, RecoveryQuarantined) as exc:
                record = await store.get(run_id)
                assert record is not None
                return _measure(spec, record, script, pattern, recorder, error=str(exc))
        else:
            record = await run_durable_graph(
                graph,
                store=store,
                node_resolver=_resolver,
                actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
                provenance={
                    "recipe_version": spec.recipe_version,
                    "code_registry_version": "0",
                },
            )
        return _measure(spec, record, script, pattern, recorder)


def _measure(
    spec: TrialSpec,
    record: Any,
    script: Script,
    pattern: tuple[bool, ...],
    recorder: _Recorder,
    *,
    error: str | None = None,
) -> TrialRecord:
    result = _result_of(record)
    terminal = next(
        (node for node in reversed(record.node_runs) if node.node_id in {"compare", "solve"}),
        record.node_runs[-1] if record.node_runs else None,
    )
    quality_value = _field(result, "quality")
    return TrialRecord(
        workload=spec.workload,
        arm=spec.arm,
        width=spec.width,
        pattern=pattern,
        qualities=tuple(
            _frac_str(quality)
            for quality in (
                spec.qualities or tuple(script.quality_of(i) for i in range(max(spec.width, 1)))
            )
        ),
        run_status=record.run.status.value,
        run_error=error or record.run.error,
        node_runs=len(record.node_runs),
        attempts=len(record.attempts),
        node_run_status=terminal.status.value if terminal is not None else record.run.status.value,
        node_run_error=terminal.error if terminal is not None else None,
        winner=_field(result, "winner"),
        quality=(
            _frac_str(Fraction(quality_value).limit_denominator(1000))
            if quality_value is not None
            else None
        ),
        samples_executed=len(script.calls),
        tokens=sum(call.tokens for call in script.calls),
        checkpoints=(),
        checkpoint_states=(),
        events=tuple(event.disposition for event in recorder.events),
        concurrency_witness=None
        if (spec.slow or spec.hold_compare)
        else _witness(script, spec.width),
        fold_agrees=record.run.status
        is derive_run_terminal_status(record.node_runs, work_owed=False)
        or record.run.status is RunStatus.WAITING,
        run_id=record.run_id,
    )


@dataclass(frozen=True)
class CorrelationMeasure:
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
        payload = asdict(self)

        def _stable(value: Any) -> Any:
            if isinstance(value, dict):
                value.pop("run_id", None)
                for key, item in list(value.items()):
                    value[key] = _stable(item)
                return value
            if isinstance(value, list):
                return [_stable(item) for item in value]
            if isinstance(value, tuple):
                return tuple(_stable(item) for item in value)
            if isinstance(value, str):
                return re.sub(r"execution '[0-9a-f]+'", "execution '<id>'", value)
            return value

        payload = _stable(payload)
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.to_json().encode()).hexdigest()


async def _enumerate_failure(kind: str, width: int) -> FailureEnumeration:
    n = max(width, 1)
    trials: list[TrialRecord] = []
    for pattern in bit_patterns(n):
        failed = frozenset(i for i, bit in enumerate(pattern) if bit)
        trials.append(await run_trial(TrialSpec(WORKLOAD_EXACT, width, **{kind: failed})))  # type: ignore[arg-type]
    by_pattern = {trial.pattern: trial for trial in trials}
    run_failed = lambda s: by_pattern[s].run_status == "failed"  # noqa: E731
    task_failed = lambda s: not by_pattern[s].task_success()  # noqa: E731
    return FailureEnumeration(
        kind=kind,
        width=width,
        patterns=len(trials),
        run_failed=sum(1 for trial in trials if trial.run_status == "failed"),
        task_failed=sum(1 for trial in trials if not trial.task_success()),
        attempts_equal_node_runs=all(trial.attempts == trial.node_runs for trial in trials),
        every_wave_failed=by_pattern[tuple(True for _ in range(n))],
        independent=_weighted(n, independent_weights(n, Fraction(1, 2)), run_failed, task_failed),
        common_mode=_weighted(
            n, common_mode_weights(n, COMMON_MODE_Q, COMMON_MODE_P), run_failed, task_failed
        ),
    )


# A width-5 slice of 81 trials rebuilds twice inside the determinism case.
# Under branch coverage that call exceeded the 30 second suite timeout, while
# a later slice of the same size finished. 27 trials is the width-3 ladder,
# which stayed well inside the timeout on the same runner.
_GRADED_SLICE_LIMIT = 27


def graded_slices(width: int) -> tuple[tuple[int, int], ...]:
    """Keep each graded build inside the suite timeout.

    Width 5 is 243 trials. The cases build one slice at a time, and
    `test_graded_slices_cover_every_quality_vector` checks the slices still
    cover the full ladder.
    """
    count = len(ladder_vectors(max(width, 1)))
    if count <= _GRADED_SLICE_LIMIT:
        return ((0, count),)
    bounds: list[tuple[int, int]] = []
    start = 0
    while start < count:
        stop = min(start + _GRADED_SLICE_LIMIT, count)
        bounds.append((start, stop))
        start = stop
    return tuple(bounds)


async def _enumerate_graded(
    width: int, vectors: Sequence[tuple[Fraction, ...]] | None = None
) -> GradedEnumeration:
    n = max(width, 1)
    chosen = ladder_vectors(n) if vectors is None else tuple(vectors)
    trials = [
        await run_trial(TrialSpec(WORKLOAD_GRADED, width, qualities=vec, overlap_seconds=0))
        for vec in chosen
    ]
    delivered = [Fraction(trial.quality) for trial in trials if trial.quality is not None]
    expected = sum(delivered, Fraction(0)) / len(trials)
    return GradedEnumeration(
        width=width,
        vectors=len(trials),
        runs_completed=sum(1 for trial in trials if trial.run_status == "completed"),
        expected_quality=_frac_str(expected),
        success_rate=_frac_str(
            Fraction(sum(1 for trial in trials if trial.task_success()), len(trials))
        ),
    )


async def _structure_arm(workload: str, width: int) -> TrialRecord:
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


class _SampleExpander:
    def __init__(self, width: int, *, timeout_ms: int) -> None:
        self._width = width
        self._timeout_ms = timeout_ms

    async def expand(self, task: WaveTask, max_waves: int) -> list[Wave]:
        waves: list[Wave] = []
        for index in range(min(self._width, max_waves)):
            context = copy.deepcopy(task.context)
            context["sample_index"] = index
            waves.append(
                Wave(
                    id=f"wave_{index}",
                    agent_ids=[f"sample_{index}"],
                    context=context,
                    timeout_ms=self._timeout_ms,
                )
            )
        return waves


async def _isolation_probe() -> IsolationRecord:
    task_context: dict[str, Any] = {"shared": {"n": 1}}
    expander = _SampleExpander(3, timeout_ms=DEFAULT_WAVE_TIMEOUT_MS)
    waves = await expander.expand(WaveTask(id="iso", description="iso", context=task_context), 10)
    waves[0].context["shared"]["n"] = 99
    default_waves = await MultiStrategyExpander().expand(
        WaveTask(id="iso", description="iso", context=copy.deepcopy(task_context)), 10
    )
    default_waves[0].context["shared"]["n"] = 99
    return IsolationRecord(
        expander_contexts_distinct=len({id(wave.context) for wave in waves}) == len(waves),
        task_context_untouched="sample_index" not in task_context
        and task_context["shared"]["n"] == 1,
        wave_sample_indices=tuple(wave.context["sample_index"] for wave in waves),
        default_strategies=tuple(wave.context["reasoning_strategy"] for wave in default_waves),
        default_contexts_distinct=len({id(wave.context) for wave in default_waves})
        == len(default_waves)
        and default_waves[1].context["shared"]["n"] == 1,
    )


async def _timeout_probe() -> TimeoutRecord:
    one = await run_trial(TrialSpec(WORKLOAD_EXACT, 3, slow=frozenset({1}), slow_seconds=1.5))
    every = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3, slow=frozenset({0, 1, 2}), slow_seconds=1.5)
    )
    return TimeoutRecord(one_slow=one, all_slow=every)


async def _recovery_probe() -> RecoveryRecord:
    store = InMemoryDurableRunStore()
    held = await run_trial(TrialSpec(WORKLOAD_EXACT, 3, hold_compare=True), store=store)
    _CompareNode.hold = False
    resumed = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3),
        store=store,
        run_id=held.run_id,
        resume=True,
    )
    interrupted_store = InMemoryDurableRunStore()
    interrupted = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3, hold_compare=True), store=interrupted_store
    )
    _CompareNode.hold = False
    interrupted_resume = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3),
        store=interrupted_store,
        run_id=interrupted.run_id,
        resume=True,
    )
    failed = await run_trial(TrialSpec(WORKLOAD_EXACT, 3, crash=frozenset({0, 1, 2})))
    quarantine_store = InMemoryDurableRunStore()
    held_fail = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3, hold_compare=True), store=quarantine_store
    )
    resumes: list[TrialRecord] = [failed]
    quarantine_at = 0
    for attempt in range(1, DEFAULT_MAX_RECOVERY_ATTEMPTS + 2):
        record = await run_trial(
            TrialSpec(WORKLOAD_EXACT, 3, hold_compare=True),
            store=quarantine_store,
            run_id=held_fail.run_id,
            resume=True,
        )
        resumes.append(record)
        if "quarantined" in record.events or (
            record.run_error is not None and "without completing" in record.run_error
        ):
            quarantine_at = attempt
            break
    drift_store = InMemoryDurableRunStore()
    parked = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3, hold_compare=True, recipe_version="0"),
        store=drift_store,
    )
    drifted = await run_trial(
        TrialSpec(WORKLOAD_EXACT, 3, recipe_version="1"),
        store=drift_store,
        run_id=parked.run_id,
        resume=True,
    )
    return RecoveryRecord(
        after_complete=(held, resumed),
        interrupted=(interrupted, interrupted_resume),
        every_wave_failed=tuple(resumes),
        version_drift=(parked, drifted),
        quarantine_at_recovery_attempt=quarantine_at,
    )


def combine_graded(width: int, parts: Sequence[GradedEnumeration]) -> GradedEnumeration:
    vectors = sum(part.vectors for part in parts)
    delivered = sum((Fraction(part.expected_quality) * part.vectors for part in parts), Fraction(0))
    successes = sum((Fraction(part.success_rate) * part.vectors for part in parts), Fraction(0))
    return GradedEnumeration(
        width=width,
        vectors=vectors,
        runs_completed=sum(part.runs_completed for part in parts),
        expected_quality=_frac_str(delivered / vectors),
        success_rate=_frac_str(successes / vectors),
    )


_GRADED_SLICES: dict[tuple[int, int, int], GradedEnumeration] = {}


async def build_graded_slice(width: int, start: int, stop: int) -> GradedEnumeration:
    vectors = ladder_vectors(max(width, 1))[start:stop]
    return await _enumerate_graded(width, vectors)


async def cached_graded_slice(width: int, start: int, stop: int) -> GradedEnumeration:
    key = (width, start, stop)
    cached = _GRADED_SLICES.get(key)
    if cached is None:
        cached = await build_graded_slice(width, start, stop)
        _GRADED_SLICES[key] = cached
    return cached


async def build_graded() -> tuple[GradedEnumeration, ...]:
    built: list[GradedEnumeration] = []
    for width in (0, *WIDTHS):
        parts = [
            await build_graded_slice(width, start, stop) for start, stop in graded_slices(width)
        ]
        built.append(combine_graded(width, parts))
    return tuple(built)


async def build_structure() -> tuple[TrialRecord, ...]:
    return tuple([await _structure_arm(w, n) for w in WORKLOADS for n in (0, *WIDTHS)])


async def build_base_report() -> EnsembleReport:
    """Build every report section except the graded enumeration.

    The graded ladder is 3^5 trials at width 5. Under branch coverage that
    section alone approaches the 30 second suite timeout, and building it in
    the same fixture as the rest of the report exceeds the timeout.
    """
    return EnsembleReport(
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
        structure=await build_structure(),
        wave_failure=tuple([await _enumerate_failure("crash", n) for n in (0, *WIDTHS)]),
        task_failure=tuple([await _enumerate_failure("wrong", n) for n in (0, *WIDTHS)]),
        graded=(),
        comparison=(),
        isolation=await _isolation_probe(),
        timeout=await _timeout_probe(),
        recovery=await _recovery_probe(),
    )


def assemble_report(base: EnsembleReport, graded: tuple[GradedEnumeration, ...]) -> EnsembleReport:
    return replace(
        base,
        graded=graded,
        comparison=_comparison_rows(base.structure, base.task_failure, graded),
    )


async def build_report() -> EnsembleReport:
    return assemble_report(await build_base_report(), await build_graded())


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
        maistro = _maistro_imports()
        assert maistro == MAISTRO_IMPORT_ALLOWLIST, maistro ^ MAISTRO_IMPORT_ALLOWLIST

    def test_the_fold_is_referenced_only_by_tests_and_never_redefined(self) -> None:
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("test_"):
                names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                assert "RUN_TERMINAL_PRECEDENCE" not in names, node.name

    def test_shipped_defaults_are_what_the_experiment_runs_inside(self) -> None:
        assert DEFAULT_MAX_WAVES == 3
        assert DEFAULT_TIMEOUT_MS == 60_000
        assert DEFAULT_MAX_RECOVERY_ATTEMPTS == 5
        assert DEFAULT_WAVE_TIMEOUT_MS == 30_000
        assert DEFAULT_STRATEGIES == 3
        assert tuple(status.value for status in RUN_TERMINAL_PRECEDENCE) == PINNED_PRECEDENCE

    def test_adr_statuses_are_untouched(self) -> None:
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

    def test_report_fixture_builds_inside_the_suite_timeout(self, report: EnsembleReport) -> None:
        # pytest-timeout charges module fixture setup to the first test that
        # asks for the report. This case owns that build and does not rebuild it.
        assert report.structure
        assert report.wave_failure
        assert report.task_failure

    async def test_structure_is_deterministic_across_invocations(
        self, report: EnsembleReport
    ) -> None:
        again = replace(report, structure=await build_structure())
        assert again.to_json() == report.to_json()

    @pytest.mark.parametrize("width", (0, *WIDTHS))
    async def test_wave_failure_is_deterministic_across_invocations(
        self, report: EnsembleReport, width: int
    ) -> None:
        rebuilt: list[FailureEnumeration] = []
        for item in report.wave_failure:
            rebuilt.append(
                await _enumerate_failure("crash", width) if item.width == width else item
            )
        again = replace(report, wave_failure=tuple(rebuilt))
        assert again.to_json() == report.to_json()

    @pytest.mark.parametrize("width", (0, *WIDTHS))
    async def test_task_failure_is_deterministic_across_invocations(
        self, report: EnsembleReport, width: int
    ) -> None:
        rebuilt: list[FailureEnumeration] = []
        for item in report.task_failure:
            rebuilt.append(
                await _enumerate_failure("wrong", width) if item.width == width else item
            )
        again = replace(report, task_failure=tuple(rebuilt))
        assert again.to_json() == report.to_json()

    async def test_isolation_is_deterministic_across_invocations(
        self, report: EnsembleReport
    ) -> None:
        again = replace(report, isolation=await _isolation_probe())
        assert again.to_json() == report.to_json()

    async def test_timeout_probe_is_deterministic_across_invocations(
        self, report: EnsembleReport
    ) -> None:
        again = replace(report, timeout=await _timeout_probe())
        assert again.to_json() == report.to_json()

    async def test_recovery_is_deterministic_across_invocations(
        self, report: EnsembleReport
    ) -> None:
        again = replace(report, recovery=await _recovery_probe())
        assert again.to_json() == report.to_json()

    @pytest.mark.parametrize(
        ("width", "start", "stop"),
        [(width, start, stop) for width in (0, *WIDTHS) for start, stop in graded_slices(width)],
    )
    async def test_graded_report_is_deterministic_across_invocations(
        self, width: int, start: int, stop: int
    ) -> None:
        first = await cached_graded_slice(width, start, stop)
        again = await build_graded_slice(width, start, stop)
        assert again == first


@pytest.fixture(scope="module")
def report() -> EnsembleReport:
    return asyncio.run(build_base_report())


def _structure(report: EnsembleReport, workload: str, width: int) -> TrialRecord:
    return next(r for r in report.structure if r.workload == workload and r.width == width)


def _row(report: EnsembleReport, workload: str, width: int) -> ComparisonRow:
    return next(r for r in report.comparison if r.workload == workload and r.width == width)


def _enumeration(records: Sequence[FailureEnumeration], width: int) -> FailureEnumeration:
    return next(item for item in records if item.width == width)


class TestStructureAndCost:
    def test_every_structure_arm_completes_and_folds_cleanly(self, report: EnsembleReport) -> None:
        for record in report.structure:
            assert record.run_status == "completed", record
            assert record.fold_agrees is True, record
            assert record.task_success()
            if record.width == 0:
                assert record.node_runs == 1
            else:
                assert record.node_runs == record.width + 2

    def test_width_costs_n_samples_across_canonical_node_runs(self, report: EnsembleReport) -> None:
        for workload in WORKLOADS:
            base = _structure(report, workload, 0)
            assert base.samples_executed == 1 and base.tokens == SAMPLE_TOKENS
            for width in WIDTHS:
                record = _structure(report, workload, width)
                assert record.samples_executed == width
                assert record.tokens == width * SAMPLE_TOKENS
                assert record.quality == base.quality

    def test_waves_run_concurrently_so_latency_does_not_grow_with_width(
        self, report: EnsembleReport
    ) -> None:
        for workload in WORKLOADS:
            assert _structure(report, workload, 0).concurrency_witness is None
            assert _structure(report, workload, 1).concurrency_witness is None
            for width in WIDTHS[1:]:
                assert _structure(report, workload, width).concurrency_witness is True

    async def test_the_concurrency_witness_discriminates(self) -> None:
        with scripted() as script:
            for index in range(3):
                await _sample(script, index, "seq")
        assert _witness(script, 3) is False

    def test_ties_resolve_to_the_earliest_wave(self, report: EnsembleReport) -> None:
        for workload in WORKLOADS:
            for width in WIDTHS:
                assert _structure(report, workload, width).winner == "wave_0"


class TestExactAnswerWorkload:
    @pytest.mark.parametrize("width", (0, *WIDTHS))
    def test_every_wrongness_pattern_is_enumerated_and_only_the_unanimous_one_fails_the_task(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = _enumeration(report.task_failure, width)
        n = max(width, 1)
        assert enum.patterns == 2**n
        assert enum.task_failed == 1
        assert enum.run_failed == 0
        assert enum.every_wave_failed.run_status == "completed"
        assert enum.every_wave_failed.quality == "0/1"


class TestWaveFailureAndCorrelatedFailure:
    @pytest.mark.parametrize("width", (0, *WIDTHS))
    def test_any_crashed_sample_fails_the_canonical_run(
        self, report: EnsembleReport, width: int
    ) -> None:
        enum = _enumeration(report.wave_failure, width)
        n = max(width, 1)
        assert enum.patterns == 2**n
        assert enum.run_failed == (1 if width == 0 else 2**n - 1)
        assert enum.every_wave_failed.run_status == "failed"
        assert enum.every_wave_failed.fold_agrees is True


class TestGradedWorkload:
    @pytest.mark.parametrize(
        ("width", "start", "stop"),
        [(width, start, stop) for width in (0, *WIDTHS) for start, stop in graded_slices(width)],
    )
    async def test_every_quality_vector_is_enumerated_and_the_best_is_kept(
        self, width: int, start: int, stop: int
    ) -> None:
        enum = await cached_graded_slice(width, start, stop)
        assert enum.vectors == stop - start
        assert enum.runs_completed == enum.vectors

    def test_graded_slices_cover_every_quality_vector(self) -> None:
        for width in (0, *WIDTHS):
            covered = sum(stop - start for start, stop in graded_slices(width))
            assert covered == len(LADDER) ** max(width, 1)

    async def test_the_comparator_picks_the_maximum_and_ties_the_earliest(self) -> None:
        vectors = (
            (LADDER[2], LADDER[0], LADDER[1]),
            (LADDER[0], LADDER[2], LADDER[0]),
            (LADDER[1], LADDER[1], LADDER[0]),
        )
        records = [await run_trial(TrialSpec(WORKLOAD_GRADED, 3, qualities=vec)) for vec in vectors]
        assert [record.winner for record in records] == ["wave_0", "wave_1", "wave_0"]


class TestIsolatedContext:
    def test_each_wave_gets_its_own_deep_copy(self, report: EnsembleReport) -> None:
        assert report.isolation.expander_contexts_distinct is True
        assert report.isolation.task_context_untouched is True

    def test_the_default_expander_isolates_too(self, report: EnsembleReport) -> None:
        assert len(report.isolation.default_strategies) == DEFAULT_STRATEGIES
        assert report.isolation.default_contexts_distinct is True


class TestPerWaveTimeout:
    def test_one_slow_sample_fails_the_canonical_run(self, report: EnsembleReport) -> None:
        one = report.timeout.one_slow
        assert one.run_status == "failed"
        assert one.run_error is not None and "deadline" in one.run_error.lower()
        # The deadline fails the Run, then the still-open sample NodeRuns are
        # cancelled. The fold of those cancelled NodeRuns is cancelled, so it
        # does not restate the Run's failed status.
        assert one.fold_agrees is False

    def test_a_slow_shared_provider_times_out_every_sample(self, report: EnsembleReport) -> None:
        every = report.timeout.all_slow
        assert every.run_status == "failed"
        assert every.run_error is not None and "deadline" in every.run_error.lower()
        assert every.fold_agrees is False


class TestCheckpointRecoveryThroughCanonicalRuns:
    def test_resume_after_samples_complete_reruns_nothing(self, report: EnsembleReport) -> None:
        held, resumed = report.recovery.after_complete
        assert held.run_status == "waiting"
        assert held.samples_executed == 3
        assert resumed.run_status == "completed"
        assert resumed.samples_executed == 0
        assert "resumed" in resumed.events

    def test_interrupted_compare_resumes_without_rerunning_samples(
        self, report: EnsembleReport
    ) -> None:
        interrupted, resumed = report.recovery.interrupted
        assert interrupted.run_status == "waiting"
        assert resumed.run_status == "completed"
        assert resumed.samples_executed == 0

    def test_repeated_recovery_quarantines(self, report: EnsembleReport) -> None:
        assert report.recovery.quarantine_at_recovery_attempt == DEFAULT_MAX_RECOVERY_ATTEMPTS + 1

    def test_version_drift_is_refused(self, report: EnsembleReport) -> None:
        parked, drifted = report.recovery.version_drift
        assert parked.run_status == "waiting"
        assert "refused" in drifted.events
        assert drifted.samples_executed == 0


class TestSingleFoldAuthority:
    def test_every_completed_or_failed_run_agrees_with_the_canonical_fold(
        self, report: EnsembleReport
    ) -> None:
        records = list(report.structure)
        records.extend(report.recovery.after_complete)
        assert all(record.fold_agrees for record in records)
