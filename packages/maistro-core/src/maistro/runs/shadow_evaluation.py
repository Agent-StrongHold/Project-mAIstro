"""Shadow-mode proof of Explore selection quality and cost (#3105).

Before an Explore selection strategy is used more broadly, #3105 requires a
proof, on a bounded synthetic workload, that its quality and cost are real.
This module is that proof harness. It is deliberately *offline*: it simulates
the proposer/verifier economics of explore selection against a fixed synthetic
environment and aggregates what happened — it never touches the execution
spine.

Three rules from #3105 are baked in verbatim:

- **Shadow logging does not create new Runs.** Nothing here constructs or
  persists a ``Run``, ``NodeRun`` or ``Attempt``. An :class:`EpisodeReport` is
  a shadow record of one simulated attempted Run, not an execution identity
  (a tripwire in ``tests/runs/test_shadow_evaluation.py`` enforces that
  boundary statically).
- **No counterfactual claims.** A shadow episode reports what a simulated
  policy *did* under a fixed environment; the harness never claims what a
  policy "would have" done on real traffic. Broader use stays gated on
  :class:`BroaderUseRequirements`, whose real-traffic items are ``False`` in
  every report this module produces.
- **Inconclusive runs stay in the denominator.** Every rate divides by *all*
  attempted Runs (episodes), not only the ones that decided something.

What is compared, at equal limits
---------------------------------
Four selection policies over the same bounded synthetic workload, with the
proposer, verifier and model costs, the latencies, and the concurrency held
fixed (:class:`CostModel`, :class:`EvaluationLimits`):

- ``best-branch-first`` — the incumbent: always the eligible branch with the
  highest apparent value;
- ``uniform-eligible-random`` — uniform over eligible branches;
- ``prerequisite-lookahead`` — deterministic: branches that still unlock
  locked downstream work first, then highest apparent value;
- ``contextual-thompson`` — Thompson sampling over per-family Beta posteriors
  of attempt yield, exploiting apparent value.

The workload carries the three cases #3105 names. Every task has multiple
plausible answers (exactly one survives hidden validation), one family has *no
valid direction* (every conclusion there is a false conclusion), and one
low-apparent-value task is the shared prerequisite of two high-value tasks —
the known cross-run discovery, resumable only from its *verified* artifact.

The metrics are the ones #3105 lists: fully loaded cost and time to a decision
that survives hidden validation, decisive findings per attempted Run and per
dollar, verified-decision rate, false conclusions, coordination, duplicate
work, and verifier coverage.

Pre-registered bounds and holdout hygiene
-----------------------------------------
The minimum-benefit and regression bounds are module constants
(:data:`PRE_REGISTERED_BOUNDS`) fixed before any episode runs; their digest is
recorded on every report so later revisions of the constants cannot silently
re-read old evidence. Verdicts are computed against the incumbent on the
*final holdout batch* only, and :class:`HoldoutLedger` enforces #3105's
hygiene rule: a holdout used to steer any revision is burned for its claim
family, a locked revised claim must run against a fresh final batch, and
independent observations are counted by content digest — re-stamping a
duplicated observation with a new artifact digest never manufactures
independence.

The concurrency experiment (:func:`run_concurrency_experiment`) is separate,
as #3105 requires: one-lane vs competing vs complementary lanes at otherwise
equal limits.
"""

from __future__ import annotations

import hashlib
import json
import random
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import Final

__all__ = [
    "ALL_CONCURRENCY_MODES",
    "ALL_SELECTION_POLICIES",
    "CLAIM_FAMILY",
    "CONCURRENCY_MODES_WITH_LANES",
    "DEFAULT_COST_MODEL",
    "DEFAULT_LIMITS",
    "INCUMBENT_POLICY",
    "PRE_REGISTERED_BOUNDS",
    "PRE_REGISTERED_BOUNDS_DIGEST",
    "SHADOW_PROVENANCE_NOTE",
    "AttemptOutcome",
    "BroaderUseRequirements",
    "BurnedHoldoutReuseError",
    "ConcurrencyMode",
    "ConcurrencyReport",
    "CostModel",
    "EpisodeOutcome",
    "EpisodeReport",
    "EvaluationLimits",
    "HoldoutBatch",
    "HoldoutLedger",
    "HoldoutObservation",
    "PreRegisteredBounds",
    "SelectionContext",
    "SelectionPolicy",
    "ShadowComparisonReport",
    "ShadowDecisionRecord",
    "ShadowEnvironment",
    "StrategyMetrics",
    "VerdictKind",
    "WorkloadSpec",
    "WorkloadTask",
    "aggregate_strategy_metrics",
    "bounded_synthetic_workload",
    "bounds_digest",
    "evaluate_verdict",
    "holdout_batch",
    "pick_task",
    "run_concurrency_experiment",
    "run_shadow_comparison",
    "run_shadow_episode",
]


# --- fixed identity -----------------------------------------------------------

#: Recorded on every shadow report. Shadow logging produces evidence about the
#: simulated selection process; it creates no Runs on the execution spine and
#: supports no counterfactual claim about real traffic.
SHADOW_PROVENANCE_NOTE: Final[str] = (
    "shadow evaluation: no Runs, NodeRuns or Attempts were created, and no "
    "counterfactual claim is made about real traffic"
)

#: The claim family every holdout in this module belongs to. A holdout burned
#: for another claim family never contaminates this one, and vice versa.
CLAIM_FAMILY: Final[str] = "explore-selection-quality-cost"


# --- bounded synthetic workload ------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorkloadTask:
    """One branch the selection policies can attempt.

    ``apparent_value`` is everything a selector sees before attempting. The
    hidden truth lives in ``valid_direction`` and ``canonical_answer``: only
    the canonical answer survives hidden validation, and a task without a
    valid direction rejects *every* conclusion (the no-valid-direction case).
    """

    task_id: str
    family: str
    apparent_value: float
    prerequisite: str | None = None
    plausible_answers: int = 3
    valid_direction: bool = True
    canonical_answer: int = 0


@dataclass(frozen=True, slots=True)
class WorkloadSpec:
    """A bounded synthetic workload: the tasks, and the hidden truth."""

    seed: int
    tasks: tuple[WorkloadTask, ...]

    def task(self, task_id: str) -> WorkloadTask:
        """Return the named task."""
        for candidate in self.tasks:
            if candidate.task_id == task_id:
                return candidate
        raise KeyError(task_id)

    def downstream_of(self, task_id: str) -> tuple[WorkloadTask, ...]:
        """Tasks whose prerequisite is ``task_id`` (the cross-run discovery)."""
        return tuple(t for t in self.tasks if t.prerequisite == task_id)

    def eligible_without(self, unlocked: Iterable[str]) -> tuple[WorkloadTask, ...]:
        """Tasks attemptable right now: no prerequisite, or it is satisfied."""
        open_ids = frozenset(unlocked)
        return tuple(t for t in self.tasks if t.prerequisite is None or t.prerequisite in open_ids)

    @property
    def no_direction_tasks(self) -> tuple[WorkloadTask, ...]:
        """The no-valid-direction case: plausible-looking, never verifiable."""
        return tuple(t for t in self.tasks if not t.valid_direction)

    @property
    def shared_prerequisite(self) -> WorkloadTask | None:
        """A task that unlocks two or more downstream tasks, if one exists."""
        for candidate in self.tasks:
            if len(self.downstream_of(candidate.task_id)) >= 2:
                return candidate
        return None

    @property
    def digest(self) -> str:
        """Content digest pinning the exact workload a report was run against."""
        payload = json.dumps(
            [
                [
                    t.task_id,
                    t.family,
                    t.apparent_value,
                    t.prerequisite,
                    t.plausible_answers,
                    t.valid_direction,
                    t.canonical_answer,
                ]
                for t in self.tasks
            ]
            + [self.seed],
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


def bounded_synthetic_workload(seed: int) -> WorkloadSpec:
    """Build the bounded workload #3105 names, with seed-drawn hidden truth.

    Fixed structure, seeded draws: two *specious* tasks (high apparent value,
    no valid direction — the trap), three *convergent* and two *divergent*
    tasks with honest but multi-answer questions, one low-apparent-value
    *index* task that is the shared prerequisite of two *applied* tasks. Every
    task carries at least two plausible answers, so an attempt can land on a
    plausible-but-rejected answer and only the canonical one survives.
    """
    families: tuple[tuple[str, str, float, int, bool], ...] = (
        # (task_id, family, apparent_value, plausible_answers, valid_direction)
        ("specious-a", "specious", 0.90, 2, False),
        ("specious-b", "specious", 0.86, 2, False),
        ("convergent-a", "convergent", 0.68, 3, True),
        ("convergent-b", "convergent", 0.62, 3, True),
        ("convergent-c", "convergent", 0.55, 4, True),
        ("divergent-a", "divergent", 0.58, 4, True),
        ("divergent-b", "divergent", 0.50, 4, True),
        ("index-shared", "index", 0.30, 3, True),
        ("applied-a", "applied", 0.84, 2, True),
        ("applied-b", "applied", 0.80, 2, True),
    )
    tasks = []
    for task_id, family, apparent, answers, valid in families:
        draw = random.Random(f"canonical|{seed}|{task_id}")
        tasks.append(
            WorkloadTask(
                task_id=task_id,
                family=family,
                apparent_value=apparent,
                prerequisite="index-shared" if task_id.startswith("applied") else None,
                plausible_answers=answers,
                valid_direction=valid,
                canonical_answer=draw.randrange(answers),
            )
        )
    workload = WorkloadSpec(seed=seed, tasks=tuple(tasks))
    _validate_workload_contract(workload)
    return workload


def _validate_workload_contract(workload: WorkloadSpec) -> None:
    """The three workload properties #3105 requires must hold by construction."""
    if not workload.no_direction_tasks:
        raise ValueError("workload lacks the no-valid-direction case")
    shared = workload.shared_prerequisite
    if shared is None or len(workload.downstream_of(shared.task_id)) < 2:
        raise ValueError("workload lacks the known cross-run discovery")
    if any(t.plausible_answers < 2 for t in workload.tasks):
        raise ValueError("every task needs multiple plausible answers")


# --- fixed proposer/verifier/model economics -----------------------------------


@dataclass(frozen=True, slots=True)
class CostModel:
    """Fully loaded proposer/verifier/coordination economics, held fixed.

    Every policy runs under the same instance, so cost and time differences
    come from *what was attempted*, never from different pricing.
    """

    attempt_cost_usd: float = 0.02
    verifier_cost_usd: float = 0.05
    coordination_cost_usd: float = 0.01
    attempt_latency_s: float = 30.0
    verifier_latency_s: float = 20.0
    coordination_latency_s: float = 5.0


DEFAULT_COST_MODEL: Final[CostModel] = CostModel()


@dataclass(frozen=True, slots=True)
class EvaluationLimits:
    """Equal limits for every policy: attempt budget and verifier capacity.

    ``lanes`` is the lane count the concurrency experiment grants the
    competing and complementary modes; the head-to-head comparison always
    runs one lane, so concurrency is fixed there too.
    """

    max_attempts_per_episode: int = 12
    verifier_capacity_per_episode: int = 5
    lanes: int = 1


DEFAULT_LIMITS: Final[EvaluationLimits] = EvaluationLimits()


# --- policies and the per-episode selection context -----------------------------


class SelectionPolicy(StrEnum):
    """The four policies #3105 compares, at equal limits."""

    BEST_BRANCH_FIRST = "best-branch-first"
    UNIFORM_ELIGIBLE_RANDOM = "uniform-eligible-random"
    PREREQUISITE_LOOKAHEAD = "prerequisite-lookahead"
    CONTEXTUAL_THOMPSON = "contextual-thompson"


ALL_SELECTION_POLICIES: Final[tuple[SelectionPolicy, ...]] = (
    SelectionPolicy.BEST_BRANCH_FIRST,
    SelectionPolicy.UNIFORM_ELIGIBLE_RANDOM,
    SelectionPolicy.PREREQUISITE_LOOKAHEAD,
    SelectionPolicy.CONTEXTUAL_THOMPSON,
)


class ConcurrencyMode(StrEnum):
    """Lane arrangement of the separate concurrency experiment (#3105)."""

    ONE_LANE = "one-lane"
    COMPETING = "competing"
    COMPLEMENTARY = "complementary"


ALL_CONCURRENCY_MODES: Final[tuple[ConcurrencyMode, ...]] = (
    ConcurrencyMode.ONE_LANE,
    ConcurrencyMode.COMPETING,
    ConcurrencyMode.COMPLEMENTARY,
)

#: Modes that grant more than one lane; one-lane is the fixed-concurrency base.
CONCURRENCY_MODES_WITH_LANES: Final[tuple[ConcurrencyMode, ...]] = (
    ConcurrencyMode.COMPETING,
    ConcurrencyMode.COMPLEMENTARY,
)


class EpisodeOutcome(StrEnum):
    """How one episode ended; inconclusive episodes stay in every denominator."""

    VERIFIED = "verified"
    INCONCLUSIVE = "inconclusive"


class VerdictKind(StrEnum):
    """The pre-registered verdict a challenger earns against the incumbent."""

    BENEFIT_CONFIRMED = "benefit-confirmed"
    REGRESSION = "regression"
    INCONCLUSIVE = "inconclusive"


#: The policy every challenger is judged against (#3105: "incumbent
#: best-branch-first"). Defined after the enum it names.
INCUMBENT_POLICY: Final[SelectionPolicy] = SelectionPolicy.BEST_BRANCH_FIRST


@dataclass(slots=True)
class SelectionContext:
    """Everything a policy may read when choosing this round's branch.

    ``eligible`` already excludes locked and exhausted tasks; ``unlocked``
    carries the prerequisite-satisfied task ids; ``downstream`` maps a task to
    the ids it would unlock; ``posterior`` is the per-family Beta posterior
    the contextual Thompson policy samples and every policy updates through
    :meth:`observe`.
    """

    eligible: tuple[WorkloadTask, ...]
    unlocked: frozenset[str]
    downstream: Mapping[str, tuple[str, ...]]
    rng: random.Random
    posterior: dict[str, tuple[float, float]] = field(default_factory=dict)

    def observe(self, family: str, reward: float) -> None:
        """Fold one reward into the family's Beta posterior (pseudocounts)."""
        alpha, beta = self.posterior.get(family, (1.0, 1.0))
        self.posterior[family] = (alpha + reward, beta + (1.0 - reward))


def pick_task(policy: SelectionPolicy, context: SelectionContext) -> WorkloadTask | None:
    """Choose this round's branch under ``policy``, or ``None`` to idle.

    All four policies see the same context; only the selection rule differs.
    Ties break on task id, so every policy is deterministic given its seed.
    """
    eligible = context.eligible
    if not eligible:
        return None
    if policy is SelectionPolicy.BEST_BRANCH_FIRST:
        return max(eligible, key=lambda t: (t.apparent_value, t.task_id))
    if policy is SelectionPolicy.UNIFORM_ELIGIBLE_RANDOM:
        return context.rng.choice(sorted(eligible, key=lambda t: t.task_id))
    if policy is SelectionPolicy.PREREQUISITE_LOOKAHEAD:
        unlocking = [t for t in eligible if _unlocks_locked(context, t)]
        if unlocking:
            return max(unlocking, key=lambda t: (t.apparent_value, t.task_id))
        # Nothing left to unlock: realize the unlock investment first. Tasks
        # behind satisfied prerequisites rank by apparent value multiplied by
        # their prerequisite-chain depth — visible structure, no hidden
        # information; a chain the policy paid to unlock outranks a branch it
        # has not invested in.
        return max(
            eligible,
            key=lambda t: (t.apparent_value * (1 + _chain_depth(context, t)), t.task_id),
        )
    # CONTEXTUAL_THOMPSON: sample each family's yield, exploit apparent value.
    sampled: list[tuple[float, str]] = []
    for candidate in eligible:
        alpha, beta = context.posterior.get(candidate.family, (1.0, 1.0))
        draw = context.rng.betavariate(alpha, beta)
        sampled.append((draw * candidate.apparent_value, candidate.task_id))
    return _task_by_id(eligible, max(sampled)[1])


def _unlocks_locked(context: SelectionContext, task: WorkloadTask) -> bool:
    """Whether ``task`` still has downstream work waiting on its prerequisite."""
    return any(
        downstream_id not in context.unlocked
        for downstream_id in context.downstream.get(task.task_id, ())
    )


def _chain_depth(context: SelectionContext, task: WorkloadTask) -> int:
    """How many prerequisites sit above ``task`` (visible graph structure)."""
    depth = 0
    visited: set[str] = {task.task_id}
    current = task.prerequisite
    while current is not None and current not in visited:
        depth += 1
        visited.add(current)
        parents = [tid for tid, children in context.downstream.items() if current in children]
        current = parents[0] if parents else None
    return depth


def _task_by_id(eligible: Sequence[WorkloadTask], task_id: str) -> WorkloadTask:
    """Resolve the id ``pick_task`` selected against the eligible tuple."""
    for candidate in eligible:
        if candidate.task_id == task_id:
            return candidate
    raise KeyError(task_id)


# --- the hidden environment -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class AttemptOutcome:
    """What one attempt produced: a candidate conclusion, or nothing."""

    produced_candidate: bool
    candidate_answer: int | None


class ShadowEnvironment:
    """Deterministic outcome model; identical streams for every policy.

    The outcome of the n-th attempt of a task is keyed by workload seed, batch
    seed, episode index, task id and ``n`` alone — a policy that reaches the
    same attempt of the same episode sees the same draw. What differs between
    policies is *which* attempts they buy, never the environment's response to
    an attempt. Different batch seeds make the exploration and holdout batches
    independent; different episode indices make episodes independent.
    """

    #: Probability that an attempt yields a candidate conclusion. Specious
    #: tasks look *more* productive than honest ones — that is the trap.
    _P_CANDIDATE_WITH_DIRECTION: Final[float] = 0.7
    _P_CANDIDATE_WITHOUT_DIRECTION: Final[float] = 0.9

    def __init__(self, workload: WorkloadSpec, batch_seed: str, episode_index: int) -> None:
        self._workload = workload
        self._batch_seed = batch_seed
        self._episode_index = episode_index

    def attempt(
        self, task: WorkloadTask, attempt_no: int, rejected: frozenset[int]
    ) -> AttemptOutcome:
        """Draw the outcome of one attempt of ``task``."""
        remaining = [a for a in range(task.plausible_answers) if a not in rejected]
        if not remaining:
            return AttemptOutcome(False, None)
        rng = random.Random(
            f"outcome|{self._workload.seed}|{self._batch_seed}|{self._episode_index}"
            f"|{task.task_id}|{attempt_no}"
        )
        p = (
            self._P_CANDIDATE_WITHOUT_DIRECTION
            if not task.valid_direction
            else self._P_CANDIDATE_WITH_DIRECTION
        )
        if rng.random() >= p:
            return AttemptOutcome(False, None)
        return AttemptOutcome(True, rng.choice(remaining))

    def hidden_verdict(self, task: WorkloadTask, answer: int) -> bool:
        """Whether a named decision survives hidden validation."""
        return task.valid_direction and answer == task.canonical_answer

    def task_of(self, task_id: str) -> WorkloadTask:
        """Resolve a recorded decision back to its task for adjudication."""
        return self._workload.task(task_id)


# --- per-episode shadow records --------------------------------------------------


@dataclass(frozen=True, slots=True)
class ShadowDecisionRecord:
    """One candidate conclusion a policy named during an episode.

    ``survived`` is ``None`` while the decision awaits hidden validation and
    stays ``None`` if the episode ended before a verifier slot freed up.
    """

    task_id: str
    candidate_answer: int
    submitted: bool
    survived: bool | None


@dataclass(frozen=True, slots=True)
class EpisodeReport:
    """Shadow record of one simulated attempted Run — not a Run on the spine."""

    episode_index: int
    policy: SelectionPolicy
    mode: ConcurrencyMode
    lanes: int
    outcome: EpisodeOutcome
    attempts: int
    decisions_named: int
    submissions: int
    verified: int
    false_conclusions: int
    cost_usd: float
    time_s: float
    time_to_surviving_decision_s: float | None
    duplicate_attempts: int
    coordination_events: int


# --- episode execution ------------------------------------------------------------


#: Hard rounds cap (defense in depth; the attempt budget terminates first).
_MAX_ROUND_FACTOR: Final[int] = 2


class _EpisodeState:
    """Mutable per-episode counters and queues for :func:`run_shadow_episode`."""

    def __init__(
        self,
        workload: WorkloadSpec,
        cost_model: CostModel,
        limits: EvaluationLimits,
        mode: ConcurrencyMode,
        policy: SelectionPolicy,
        seed: str,
        episode_index: int,
    ) -> None:
        self.workload = workload
        self.cost_model = cost_model
        self.limits = limits
        self.lanes = 1 if mode is ConcurrencyMode.ONE_LANE else limits.lanes
        self.policy = policy
        # Supporting tasks carry no claim of their own: a surviving decision on
        # one unlocks its downstream work and the episode continues. The claim
        # the episode pursues lives on every other task.
        self.supporting_tasks = frozenset(
            t.task_id for t in workload.tasks if workload.downstream_of(t.task_id)
        )
        self.env = ShadowEnvironment(workload, seed, episode_index)
        self.context = SelectionContext(
            eligible=(),
            unlocked=frozenset(),
            downstream={
                t.task_id: tuple(d.task_id for d in workload.downstream_of(t.task_id))
                for t in workload.tasks
            },
            rng=random.Random(f"selector|{policy.value}|{seed}|{episode_index}"),
        )
        self.rounds = 0
        self.attempts_used = 0
        self.verifier_used = 0
        self.cost = 0.0
        self.wall = 0.0
        self.unlocked: set[str] = set()
        self.satisfied: set[str] = set()
        self.rejected: dict[str, set[int]] = {}
        self.attempt_counts: dict[str, int] = {}
        self.decisions: list[ShadowDecisionRecord] = []
        self.false_count = 0
        self.duplicates = 0
        self.coordinations = 0
        self.verified_at: float | None = None

    def budget_remains(self) -> bool:
        """Whether the episode still has attempts to spend."""
        return self.attempts_used < self.limits.max_attempts_per_episode

    def refresh_context(self) -> None:
        """Rebuild the eligible view: unlocked, not exhausted, not satisfied."""
        self.context.eligible = tuple(
            t
            for t in self.workload.eligible_without(self.unlocked)
            if len(self.rejected.get(t.task_id, ())) < t.plausible_answers
            and t.task_id not in self.satisfied
        )
        self.context.unlocked = frozenset(self.unlocked)

    def attempt_one(self, task: WorkloadTask, seen: set[str]) -> int:
        """Spend one attempt on ``task``; returns 1 (an attempt was made)."""
        if task.task_id in seen:
            self.duplicates += 1
        seen.add(task.task_id)
        self.attempts_used += 1
        self.cost += self.cost_model.attempt_cost_usd
        attempt_no = self.attempt_counts.get(task.task_id, 0)
        self.attempt_counts[task.task_id] = attempt_no + 1
        outcome = self.env.attempt(task, attempt_no, frozenset(self.rejected.get(task.task_id, ())))
        self.context.observe(task.family, 1.0 if outcome.produced_candidate else 0.0)
        if outcome.produced_candidate and outcome.candidate_answer is not None:
            self.decisions.append(
                ShadowDecisionRecord(
                    task_id=task.task_id,
                    candidate_answer=outcome.candidate_answer,
                    submitted=False,
                    survived=None,
                )
            )
        return 1

    def charge_round(self, round_attempts: int, coordination_events: int) -> None:
        """Charge this round's fully loaded cost and wall time."""
        self.cost += self.cost_model.coordination_cost_usd * coordination_events
        if self.lanes == 1:
            self.wall += self.cost_model.attempt_latency_s * round_attempts
        elif round_attempts:
            self.wall += self.cost_model.attempt_latency_s
        self.wall += self.cost_model.coordination_latency_s * coordination_events

    def apply_adjudication(self, adjudication: _RoundAdjudication) -> None:
        """Fold one round's verifier results into the episode counters."""
        self.verifier_used += adjudication.submitted
        self.cost += self.cost_model.verifier_cost_usd * adjudication.submitted
        self.false_count += adjudication.false_conclusions
        self.wall = adjudication.time_after_s
        if adjudication.verified_at_s is not None and self.verified_at is None:
            self.verified_at = adjudication.verified_at_s

    def unlock_from_surviving_records(self) -> None:
        """Mark prerequisites satisfied by decisions that survived validation."""
        for record in self.decisions:
            if record.survived:
                self.unlocked.add(record.task_id)
                self.satisfied.add(record.task_id)

    def report(self, episode_index: int, mode: ConcurrencyMode) -> EpisodeReport:
        """Freeze the episode's shadow record."""
        verified = self.verified_at is not None
        return EpisodeReport(
            episode_index=episode_index,
            policy=self.policy,
            mode=mode,
            lanes=self.lanes,
            outcome=EpisodeOutcome.VERIFIED if verified else EpisodeOutcome.INCONCLUSIVE,
            attempts=self.attempts_used,
            decisions_named=len(self.decisions),
            submissions=self.verifier_used,
            verified=1 if verified else 0,
            false_conclusions=self.false_count,
            cost_usd=self.cost,
            time_s=self.wall,
            time_to_surviving_decision_s=self.verified_at,
            duplicate_attempts=self.duplicates,
            coordination_events=self.coordinations,
        )


@dataclass(frozen=True, slots=True)
class _RoundAdjudication:
    """Verifier results for one round's pending decisions."""

    submitted: int
    false_conclusions: int
    verified_at_s: float | None
    time_after_s: float


def _adjudicate_round(
    env: ShadowEnvironment,
    cost_model: CostModel,
    remaining_capacity: int,
    decisions: list[ShadowDecisionRecord],
    rejected: dict[str, set[int]],
    wall_before: float,
    lanes: int,
    supporting_tasks: frozenset[str],
    satisfied: set[str],
) -> _RoundAdjudication:
    """Adjudicate the oldest pending decisions the verifier can still take.

    Submission order is chronological — the same fixed rule for every policy.
    One lane pays verifier latency per verdict; parallel lanes pay it once per
    round, when the parallel batch resolves. A surviving decision on a claim
    task ends the episode at that wall time; a surviving decision on a
    *supporting* task (the shared prerequisite) is the verified artifact the
    downstream work resumes from — it unlocks, and the episode continues. A
    rejected decision burns its answer for the task. Pending decisions of an
    already-satisfied task are withdrawn without spending a verifier slot:
    the artifact exists, so re-verifying a duplicate of it proves nothing.
    """
    submitted = 0
    false_count = 0
    verified_at: float | None = None
    wall = wall_before
    charged_parallel_slot = False
    for index, record in enumerate(decisions):
        if record.submitted:
            continue
        if record.task_id in satisfied:
            decisions[index] = replace(record, submitted=True, survived=None)
            continue
        if submitted >= remaining_capacity:
            break
        verdict = env.hidden_verdict(env.task_of(record.task_id), record.candidate_answer)
        decisions[index] = replace(record, submitted=True, survived=verdict)
        submitted += 1
        if lanes == 1 or not charged_parallel_slot:
            wall += cost_model.verifier_latency_s
            charged_parallel_slot = True
        if verdict:
            if record.task_id in supporting_tasks:
                satisfied.add(record.task_id)
                continue
            verified_at = wall
            break
        false_count += 1
        rejected.setdefault(record.task_id, set()).add(record.candidate_answer)
    return _RoundAdjudication(
        submitted=submitted,
        false_conclusions=false_count,
        verified_at_s=verified_at,
        time_after_s=wall,
    )


def _lane_picks(
    mode: ConcurrencyMode, state: _EpisodeState
) -> tuple[tuple[int, WorkloadTask], ...]:
    """Each lane's branch pick for this round, in lane order."""
    if state.lanes <= 1:
        task = pick_task(state.policy, state.context)
        return ((0, task),) if task is not None else ()
    picks: list[tuple[int, WorkloadTask]] = []
    if mode is ConcurrencyMode.COMPETING:
        # Uncoordinated lanes all draw from the same eligible set.
        for lane in range(state.lanes):
            task = pick_task(state.policy, state.context)
            if task is not None:
                picks.append((lane, task))
    else:
        # Complementary lanes partition the eligible set by index parity.
        ordered = sorted(state.context.eligible, key=lambda t: t.task_id)
        for lane in range(state.lanes):
            slice_tasks = tuple(ordered[i] for i in range(len(ordered)) if i % state.lanes == lane)
            task = pick_task(state.policy, replace(state.context, eligible=slice_tasks))
            if task is not None:
                picks.append((lane, task))
    return tuple(picks)


def _coordination_events(mode: ConcurrencyMode, picks: Sequence[tuple[int, WorkloadTask]]) -> int:
    """Coordination this round charges: claim sync or collision arbitration."""
    if mode is ConcurrencyMode.COMPLEMENTARY:
        return 1 if picks else 0
    if mode is ConcurrencyMode.COMPETING:
        ids = [task.task_id for _, task in picks]
        return len(ids) - len(set(ids))
    return 0


def run_shadow_episode(
    workload: WorkloadSpec,
    cost_model: CostModel,
    limits: EvaluationLimits,
    mode: ConcurrencyMode,
    policy: SelectionPolicy,
    seed: str,
    episode_index: int,
) -> EpisodeReport:
    """Run one simulated episode: attempt branches, name decisions, adjudicate.

    The proposer/model cost and latency of an attempt, the verifier's cost,
    latency and per-episode capacity, and the lane count are fixed inputs —
    the only thing that varies between policies is which branch each round
    picks. An episode ends when a named decision survives hidden validation
    (``verified``), or when the attempt budget runs out (``inconclusive`` —
    which stays in every downstream denominator).
    """
    state = _EpisodeState(workload, cost_model, limits, mode, policy, seed, episode_index)
    while (
        state.budget_remains()
        and state.rounds < _MAX_ROUND_FACTOR * limits.max_attempts_per_episode
    ):
        state.rounds += 1
        state.refresh_context()
        picks = _lane_picks(mode, state)
        if not picks:
            break
        # Only lanes that will actually attempt can be charged coordination:
        # drop picks beyond the remaining attempt budget before counting
        # claim syncs / collision arbitration events.
        remaining = limits.max_attempts_per_episode - state.attempts_used
        picks = picks[:remaining]
        coordination = _coordination_events(mode, picks)
        state.coordinations += coordination
        round_attempts = 0
        seen: set[str] = set()
        for _lane, task in picks:
            if not state.budget_remains():
                break
            round_attempts += state.attempt_one(task, seen)
        state.charge_round(round_attempts, coordination)
        adjudication = _adjudicate_round(
            state.env,
            state.cost_model,
            state.limits.verifier_capacity_per_episode - state.verifier_used,
            state.decisions,
            state.rejected,
            state.wall,
            state.lanes,
            state.supporting_tasks,
            state.satisfied,
        )
        state.apply_adjudication(adjudication)
        if state.verified_at is not None:
            break
        state.unlock_from_surviving_records()
    return state.report(episode_index, mode)


# --- aggregation: the metrics #3105 asks to report --------------------------------


@dataclass(frozen=True, slots=True)
class StrategyMetrics:
    """A policy's aggregate record over one batch of episodes.

    Every rate divides by *all* episodes — inconclusive episodes are never
    hidden from a denominator (#3105).
    """

    policy: SelectionPolicy
    mode: ConcurrencyMode
    lanes: int
    episodes: int
    attempts: int
    decisions_named: int
    submissions: int
    verified_decisions: int
    false_conclusions: int
    inconclusive_episodes: int
    total_cost_usd: float
    total_time_s: float
    mean_time_to_surviving_decision_s: float | None
    median_time_to_surviving_decision_s: float | None
    duplicate_attempts: int
    coordination_events: int

    @property
    def decisive_findings(self) -> int:
        """Adjudicated decisions of either verdict: verified plus false."""
        return self.verified_decisions + self.false_conclusions

    @property
    def decisive_per_episode(self) -> float:
        """Decisive findings per attempted Run (episode)."""
        return self.decisive_findings / self.episodes

    @property
    def decisive_per_dollar(self) -> float:
        """Decisive findings per fully loaded dollar."""
        if self.total_cost_usd <= 0:
            return 0.0
        return self.decisive_findings / self.total_cost_usd

    @property
    def verified_per_dollar(self) -> float:
        """Surviving decisions per fully loaded dollar."""
        if self.total_cost_usd <= 0:
            return 0.0
        return self.verified_decisions / self.total_cost_usd

    @property
    def verified_decision_rate(self) -> float:
        """Share of attempted Runs that reached a decision surviving validation."""
        return self.verified_decisions / self.episodes

    @property
    def false_conclusion_rate(self) -> float:
        """Share of adjudicated decisions that failed hidden validation."""
        if not self.submissions:
            return 0.0
        return self.false_conclusions / self.submissions

    @property
    def verifier_coverage(self) -> float:
        """Share of named decisions that received hidden validation.

        An episode with no named decisions reports 1.0: nothing awaited
        verification, so coverage is vacuously complete.
        """
        if not self.decisions_named:
            return 1.0
        return self.submissions / self.decisions_named


def _consistent_batch(
    policy: SelectionPolicy,
    mode: ConcurrencyMode,
    lanes: int,
    reports: Sequence[EpisodeReport],
) -> None:
    """Raise unless every report belongs to this policy, mode and lane count."""
    if not reports:
        raise ValueError("cannot aggregate an empty episode batch")
    if len({r.episode_index for r in reports}) != len(reports):
        raise ValueError("episode reports repeat an episode index")
    if any(r.policy is not policy or r.mode is not mode or r.lanes != lanes for r in reports):
        raise ValueError("episode reports mix policies, modes or lane counts")


def _episode_times(reports: Sequence[EpisodeReport]) -> list[float]:
    """Times to a decision that survived, for the episodes that got one."""
    return [
        r.time_to_surviving_decision_s
        for r in reports
        if r.time_to_surviving_decision_s is not None
    ]


def aggregate_strategy_metrics(
    policy: SelectionPolicy,
    mode: ConcurrencyMode,
    lanes: int,
    reports: Sequence[EpisodeReport],
) -> StrategyMetrics:
    """Aggregate one batch of same-policy, same-mode episode reports."""
    _consistent_batch(policy, mode, lanes, reports)
    attempts = decisions_named = submissions = 0
    verified = false_count = inconclusive = duplicates = coordinations = 0
    cost = time = 0.0
    for report in reports:
        attempts += report.attempts
        decisions_named += report.decisions_named
        submissions += report.submissions
        verified += report.verified
        false_count += report.false_conclusions
        if report.outcome is EpisodeOutcome.INCONCLUSIVE:
            inconclusive += 1
        cost += report.cost_usd
        time += report.time_s
        duplicates += report.duplicate_attempts
        coordinations += report.coordination_events
    survivors = _episode_times(reports)
    return StrategyMetrics(
        policy=policy,
        mode=mode,
        lanes=lanes,
        episodes=len(reports),
        attempts=attempts,
        decisions_named=decisions_named,
        submissions=submissions,
        verified_decisions=verified,
        false_conclusions=false_count,
        inconclusive_episodes=inconclusive,
        total_cost_usd=cost,
        total_time_s=time,
        mean_time_to_surviving_decision_s=(statistics.fmean(survivors) if survivors else None),
        median_time_to_surviving_decision_s=(statistics.median(survivors) if survivors else None),
        duplicate_attempts=duplicates,
        coordination_events=coordinations,
    )


# --- pre-registered bounds and verdicts -------------------------------------------


@dataclass(frozen=True, slots=True)
class PreRegisteredBounds:
    """Minimum-benefit and regression bounds, fixed before any episode runs.

    Defaults are the pre-registration: a challenger earns ``benefit-confirmed``
    only by beating the incumbent's verified-decision rate by at least
    ``minimum_verified_rate_gain`` *without* tripping any regression bound —
    on false-conclusion rate, decisive findings per dollar, or duplicate work.
    Anything else is a regression or inconclusive, and inconclusive keeps the
    strategy shadow-only (#3105).
    """

    minimum_verified_rate_gain: float = 0.10
    maximum_false_rate_increase: float = 0.05
    minimum_verified_per_dollar_ratio: float = 0.9
    maximum_duplicate_attempt_ratio: float = 1.25


PRE_REGISTERED_BOUNDS: Final[PreRegisteredBounds] = PreRegisteredBounds()


def bounds_digest(bounds: PreRegisteredBounds) -> str:
    """Content digest of the bounds; reports record it for tamper evidence."""
    return hashlib.sha256(json.dumps(asdict(bounds), sort_keys=True).encode()).hexdigest()


PRE_REGISTERED_BOUNDS_DIGEST: Final[str] = bounds_digest(PRE_REGISTERED_BOUNDS)


def evaluate_verdict(
    challenger: StrategyMetrics,
    incumbent: StrategyMetrics,
    bounds: PreRegisteredBounds = PRE_REGISTERED_BOUNDS,
) -> VerdictKind:
    """Judge a challenger against the incumbent under pre-registered bounds.

    Either side having no surviving decision makes the comparison undefined —
    that is inconclusive, not a benefit. Regression bounds are checked before
    the benefit bound, so a challenger cannot buy verified decisions with an
    authorized regression.
    """
    if challenger.verified_decisions == 0 or incumbent.verified_decisions == 0:
        return VerdictKind.INCONCLUSIVE
    regressed = (
        challenger.false_conclusion_rate - incumbent.false_conclusion_rate
        > bounds.maximum_false_rate_increase
        or (
            incumbent.verified_per_dollar > 0.0
            and challenger.verified_per_dollar
            < incumbent.verified_per_dollar * bounds.minimum_verified_per_dollar_ratio
        )
        or challenger.duplicate_attempts
        > incumbent.duplicate_attempts * bounds.maximum_duplicate_attempt_ratio
    )
    if regressed:
        return VerdictKind.REGRESSION
    if (
        challenger.verified_decision_rate - incumbent.verified_decision_rate
        >= bounds.minimum_verified_rate_gain
    ):
        return VerdictKind.BENEFIT_CONFIRMED
    return VerdictKind.INCONCLUSIVE


# --- holdout hygiene (#3105, fourth acceptance criterion) --------------------------


@dataclass(frozen=True, slots=True)
class HoldoutObservation:
    """One observation inside a holdout batch.

    ``content_digest`` is the digest of *what was observed*; ``artifact_digest``
    is the digest of the artifact carrying it. Independence is counted by
    content: duplicating an observation under a new artifact digest does not
    make it a second independent observation.
    """

    claim_family: str
    content_digest: str
    artifact_digest: str


@dataclass(frozen=True, slots=True)
class HoldoutBatch:
    """A holdout batch for one claim family, pinned by its content digest."""

    claim_family: str
    batch_digest: str
    observations: tuple[HoldoutObservation, ...]


def holdout_batch(claim_family: str, observations: Sequence[HoldoutObservation]) -> HoldoutBatch:
    """Pin a holdout batch: the digest covers every observation's digests."""
    payload = json.dumps(
        [[o.claim_family, o.content_digest, o.artifact_digest] for o in observations],
        sort_keys=True,
    )
    return HoldoutBatch(
        claim_family=claim_family,
        batch_digest=hashlib.sha256(payload.encode()).hexdigest(),
        observations=tuple(observations),
    )


class BurnedHoldoutReuseError(RuntimeError):
    """A holdout already used to steer a revision was offered as the final batch."""


class HoldoutLedger:
    """Burns holdouts used to steer revisions, per claim family (#3105).

    A holdout used to steer any revision is no longer the final holdout for
    that claim family. Reuse is refused by :meth:`assert_fresh_final_batch`,
    which tracks the *content* of burned evidence per claim family: any final
    batch overlapping a burned observation is rejected, whether it reuses the
    exact burned batch under a new envelope, extends it with more episodes, or
    re-stamps observations under fresh artifact digests.
    """

    def __init__(self) -> None:
        self._steering_batches: dict[str, set[str]] = {}
        self._burned_content: dict[str, set[str]] = {}

    def record_steering_use(self, claim_family: str, batch: HoldoutBatch) -> None:
        """Burn ``batch``: it or its content may never serve as this family's final holdout."""
        self._steering_batches.setdefault(claim_family, set()).add(batch.batch_digest)
        self._burned_content.setdefault(claim_family, set()).update(
            o.content_digest for o in batch.observations
        )

    def is_burned(self, claim_family: str, batch_digest: str) -> bool:
        """Whether this batch was already used to steer the claim family."""
        return batch_digest in self._steering_batches.get(claim_family, set())

    def overlapping_burned_content(self, batch: HoldoutBatch) -> set[str]:
        """Burned observation content digests that also appear in ``batch``."""
        burned = self._burned_content.get(batch.claim_family, set())
        return {o.content_digest for o in batch.observations} & burned

    def assert_fresh_final_batch(self, batch: HoldoutBatch) -> None:
        """Raise unless ``batch`` is fresh for its claim family.

        Freshness means content-level freshness, not just a different batch
        digest: no observation in ``batch`` may reuse evidence already burned
        by steering, and the batch itself may not be a burned one.
        """
        if self.is_burned(batch.claim_family, batch.batch_digest):
            raise BurnedHoldoutReuseError(
                f"holdout {batch.batch_digest[:12]} was already used to steer "
                f"claim family {batch.claim_family!r}; a final claim needs a "
                "fresh batch"
            )
        overlap = self.overlapping_burned_content(batch)
        if overlap:
            raise BurnedHoldoutReuseError(
                f"holdout {batch.batch_digest[:12]} reuses "
                f"{len(overlap)} observation(s) already burned by steering for "
                f"claim family {batch.claim_family!r} "
                f"(e.g. content {sorted(overlap)[0][:12]}); a final claim needs "
                "a fully fresh batch"
            )

    def independent_observation_count(self, batch: HoldoutBatch) -> int:
        """Observations that are independent by content, artifact digests aside."""
        return len({o.content_digest for o in batch.observations})

    @property
    def burned_batch_count(self) -> int:
        """How many holdout batches this ledger has burned, all families."""
        return sum(len(batches) for batches in self._steering_batches.values())


# --- broader-use requirements (never satisfied by shadow evidence) -----------------


@dataclass(frozen=True, slots=True)
class BroaderUseRequirements:
    """What broader use requires, and what this harness can and cannot prove.

    The first three items are assessed by the harness about its own synthetic
    claims. The last three are the external proof #3105 demands before broader
    use — an independent real-traffic holdout, the PostgreSQL
    replay/scope/budget proof, and a separate approval decision — which a
    shadow harness cannot supply. They default to ``False``, so no report this
    module produces ever authorizes broader use on its own.
    """

    fresh_final_holdout_used: bool
    pre_registered_bounds_intact: bool
    holdout_not_used_for_steering: bool
    real_traffic_holdout_proven: bool = False
    postgres_replay_scope_budget_proven: bool = False
    separate_approval_decision_made: bool = False

    @property
    def broader_use_authorized(self) -> bool:
        """True only when every requirement — external ones included — holds."""
        return (
            self.fresh_final_holdout_used
            and self.pre_registered_bounds_intact
            and self.holdout_not_used_for_steering
            and self.real_traffic_holdout_proven
            and self.postgres_replay_scope_budget_proven
            and self.separate_approval_decision_made
        )


# --- the head-to-head comparison ----------------------------------------------------


def _fmt(value: float | None) -> str:
    """Format a metric that may be undefined (no episode ever decided)."""
    return "n/a" if value is None else f"{value:.1f}"


def _run_batch(
    workload: WorkloadSpec,
    cost_model: CostModel,
    limits: EvaluationLimits,
    seed: str,
    episodes: int,
) -> dict[SelectionPolicy, StrategyMetrics]:
    """Run every policy over the same batch seed at equal limits."""
    return {
        policy: aggregate_strategy_metrics(
            policy,
            ConcurrencyMode.ONE_LANE,
            1,
            [
                run_shadow_episode(
                    workload, cost_model, limits, ConcurrencyMode.ONE_LANE, policy, seed, index
                )
                for index in range(episodes)
            ],
        )
        for policy in ALL_SELECTION_POLICIES
    }


@dataclass(frozen=True, slots=True)
class ShadowComparisonReport:
    """The full shadow proof: both batches, verdicts, and the broader-use gate."""

    workload_digest: str
    cost_model: CostModel
    limits: EvaluationLimits
    exploration_seed: str
    holdout_seed: str
    episodes_per_batch: int
    exploration_metrics: Mapping[SelectionPolicy, StrategyMetrics]
    holdout_metrics: Mapping[SelectionPolicy, StrategyMetrics]
    verdicts: Mapping[SelectionPolicy, VerdictKind]
    bounds_digest: str
    holdout_batch_digest: str
    holdout_independent_observations: int
    steered_batches: int
    requirements: BroaderUseRequirements
    incumbent_policy: SelectionPolicy = INCUMBENT_POLICY
    provenance_note: str = SHADOW_PROVENANCE_NOTE

    def summary_lines(self) -> tuple[str, ...]:
        """Human-readable summary of every reported metric and verdict."""
        lines = [
            f"workload={self.workload_digest[:12]} bounds={self.bounds_digest[:12]}",
            f"incumbent={self.incumbent_policy.value} "
            f"episodes_per_batch={self.episodes_per_batch} "
            f"exploration_seed={self.exploration_seed} holdout_seed={self.holdout_seed}",
            f"holdout_batch={self.holdout_batch_digest[:12]} "
            f"independent_observations={self.holdout_independent_observations} "
            f"steered_batches={self.steered_batches}",
            f"fresh_final_holdout={self.requirements.fresh_final_holdout_used} "
            f"bounds_intact={self.requirements.pre_registered_bounds_intact} "
            f"not_steered={self.requirements.holdout_not_used_for_steering}",
            f"broader_use_authorized={self.requirements.broader_use_authorized}",
            f"provenance: {self.provenance_note}",
        ]
        for label, batch in (
            ("exploration", self.exploration_metrics),
            ("holdout", self.holdout_metrics),
        ):
            for policy in ALL_SELECTION_POLICIES:
                m = batch[policy]
                lines.append(
                    f"{label}/{m.policy.value}: episodes={m.episodes} "
                    f"attempts={m.attempts} decisions={m.decisions_named} "
                    f"submitted={m.submissions} verified={m.verified_decisions} "
                    f"false={m.false_conclusions} inconclusive={m.inconclusive_episodes} "
                    f"cost={m.total_cost_usd:.2f} time={m.total_time_s:.0f} "
                    f"verified_rate={m.verified_decision_rate:.3f} "
                    f"false_rate={m.false_conclusion_rate:.3f} "
                    f"decisive_per_episode={m.decisive_per_episode:.3f} "
                    f"decisive_per_dollar={m.decisive_per_dollar:.3f} "
                    f"verified_per_dollar={m.verified_per_dollar:.3f} "
                    f"coverage={m.verifier_coverage:.3f} "
                    f"duplicates={m.duplicate_attempts} "
                    f"coordination={m.coordination_events} "
                    f"mean_survive_s={_fmt(m.mean_time_to_surviving_decision_s)} "
                    f"median_survive_s={_fmt(m.median_time_to_surviving_decision_s)}"
                )
        verdicts = " ".join(
            f"{policy.value}={verdict.value}"
            for policy, verdict in sorted(self.verdicts.items(), key=lambda kv: kv[0].value)
            if policy is not self.incumbent_policy
        )
        lines.append(f"verdicts vs incumbent: {verdicts}")
        return tuple(lines)

    def __str__(self) -> str:
        """The full report, ready to paste into an evidence record."""
        return "\n".join(self.summary_lines())


def run_shadow_comparison(
    workload: WorkloadSpec,
    cost_model: CostModel,
    limits: EvaluationLimits,
    *,
    exploration_seed: str,
    holdout_seed: str,
    episodes: int,
    revision_steered_on: HoldoutBatch | None = None,
) -> ShadowComparisonReport:
    """Run the head-to-head proof: every policy, two independent batches.

    The exploration batch is where steering and revisions would happen; the
    verdicts are computed on the holdout batch only, after asserting the batch
    is fresh for the claim family (#3105: a holdout used to steer a revision
    is burned, and the locked claim runs against a fresh final batch).

    ``revision_steered_on`` is the holdout batch that steered a revision of
    the claim. If it is the batch this run is about to finalize on — or even
    a different-shaped batch reusing any of its observations —
    :class:`BurnedHoldoutReuseError` is raised: the locked claim must run
    against a fresh final batch, and this flow refuses to launder burned
    evidence under a new batch envelope or re-stamped artifacts.

    """
    if exploration_seed == holdout_seed:
        raise ValueError(
            "exploration_seed and holdout_seed must differ: identical seeds "
            "replay the same episodes in both batches, so the holdout would "
            "not be independent of steering"
        )
    exploration = _run_batch(workload, cost_model, limits, exploration_seed, episodes)
    holdout = _run_batch(workload, cost_model, limits, holdout_seed, episodes)
    observations = tuple(
        HoldoutObservation(
            claim_family=CLAIM_FAMILY,
            content_digest=hashlib.sha256(
                f"{policy.value}|{workload.digest}|{holdout_seed}|{index}".encode()
            ).hexdigest(),
            artifact_digest=hashlib.sha256(
                f"artifact|{policy.value}|{workload.digest}|{holdout_seed}|{index}".encode()
            ).hexdigest(),
        )
        for policy in ALL_SELECTION_POLICIES
        for index in range(episodes)
    )
    batch = holdout_batch(CLAIM_FAMILY, observations)
    ledger = HoldoutLedger()
    if revision_steered_on is not None:
        ledger.record_steering_use(CLAIM_FAMILY, revision_steered_on)
    ledger.assert_fresh_final_batch(batch)
    holdout_not_steered = not ledger.is_burned(CLAIM_FAMILY, batch.batch_digest)
    verdicts = {
        policy: evaluate_verdict(holdout[policy], holdout[INCUMBENT_POLICY])
        for policy in ALL_SELECTION_POLICIES
        if policy is not INCUMBENT_POLICY
    }
    return ShadowComparisonReport(
        workload_digest=workload.digest,
        cost_model=cost_model,
        limits=limits,
        exploration_seed=exploration_seed,
        holdout_seed=holdout_seed,
        episodes_per_batch=episodes,
        exploration_metrics=exploration,
        holdout_metrics=holdout,
        verdicts=verdicts,
        bounds_digest=PRE_REGISTERED_BOUNDS_DIGEST,
        holdout_batch_digest=batch.batch_digest,
        holdout_independent_observations=ledger.independent_observation_count(batch),
        steered_batches=ledger.burned_batch_count,
        requirements=BroaderUseRequirements(
            fresh_final_holdout_used=True,
            pre_registered_bounds_intact=(
                bounds_digest(PRE_REGISTERED_BOUNDS) == PRE_REGISTERED_BOUNDS_DIGEST
            ),
            holdout_not_used_for_steering=holdout_not_steered,
        ),
    )


# --- the separate concurrency experiment --------------------------------------------


@dataclass(frozen=True, slots=True)
class ConcurrencyReport:
    """One-lane vs competing vs complementary lanes, per policy (#3105)."""

    workload_digest: str
    cost_model: CostModel
    limits: EvaluationLimits
    seed: str
    episodes: int
    lanes: int
    metrics: Mapping[tuple[SelectionPolicy, ConcurrencyMode], StrategyMetrics]
    provenance_note: str = SHADOW_PROVENANCE_NOTE

    def summary_lines(self) -> tuple[str, ...]:
        """Human-readable summary of the lane experiment."""
        lines = [
            f"workload={self.workload_digest[:12]} seed={self.seed} "
            f"episodes={self.episodes} lanes={self.lanes}",
            f"provenance: {self.provenance_note}",
        ]
        for policy in ALL_SELECTION_POLICIES:
            for mode in ALL_CONCURRENCY_MODES:
                m = self.metrics[(policy, mode)]
                lines.append(
                    f"{policy.value}/{m.mode.value}: attempts={m.attempts} "
                    f"verified={m.verified_decisions} verified_rate="
                    f"{m.verified_decision_rate:.3f} false={m.false_conclusions} "
                    f"cost={m.total_cost_usd:.2f} time={m.total_time_s:.0f} "
                    f"duplicates={m.duplicate_attempts} "
                    f"coordination={m.coordination_events} "
                    f"decisive_per_dollar={m.decisive_per_dollar:.3f}"
                )
        return tuple(lines)

    def __str__(self) -> str:
        """The lane experiment, ready to paste into an evidence record."""
        return "\n".join(self.summary_lines())


def run_concurrency_experiment(
    workload: WorkloadSpec,
    cost_model: CostModel,
    limits: EvaluationLimits,
    *,
    seed: str,
    episodes: int,
    lanes: int,
) -> ConcurrencyReport:
    """Run one-lane vs competing vs complementary lanes at otherwise equal limits.

    The one-lane mode is the fixed-concurrency baseline; competing lanes draw
    from the same eligible set without coordination (duplicate work and
    collision arbitration show up here); complementary lanes partition the
    eligible set and pay a per-round claim-sync event. Attempt budget,
    verifier capacity, and the cost model stay identical across modes; the
    lane count itself is the experiment's variable, granted through the
    limits the episodes run under.
    """
    experiment_limits = replace(limits, lanes=lanes)
    metrics: dict[tuple[SelectionPolicy, ConcurrencyMode], StrategyMetrics] = {}
    for policy in ALL_SELECTION_POLICIES:
        for mode in ALL_CONCURRENCY_MODES:
            effective_lanes = 1 if mode not in CONCURRENCY_MODES_WITH_LANES else lanes
            reports = [
                run_shadow_episode(
                    workload, cost_model, experiment_limits, mode, policy, seed, index
                )
                for index in range(episodes)
            ]
            metrics[(policy, mode)] = aggregate_strategy_metrics(
                policy, mode, effective_lanes, reports
            )
    return ConcurrencyReport(
        workload_digest=workload.digest,
        cost_model=cost_model,
        limits=limits,
        seed=seed,
        episodes=episodes,
        lanes=lanes,
        metrics=metrics,
    )
