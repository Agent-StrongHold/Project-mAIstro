"""Shadow-mode evaluation of Explore selection quality and cost (#3105).

The harness under test is deliberately offline: it must prove selection
quality and cost on a bounded synthetic workload without ever touching the
execution spine. The tests here pin three things the issue calls out by name:

- the shadow boundary (no Runs/NodeRuns/Attempts are created — enforced by a
  static tripwire with a negative control, not by convention);
- the denominators (inconclusive episodes never leave the denominator, and
  the reported cost is fully loaded: attempts, verdicts, coordination);
- the holdout hygiene (a holdout that steered a revision is burned for its
  claim family, re-stamped duplicates never manufacture independence, and no
  shadow report authorizes broader use).

Policy comparisons run on fixed seeds, so every relation asserted below is
deterministic — a calibration change shows up as a test failure, not as a
silently different proof.
"""

from __future__ import annotations

import ast
import hashlib
import math
import random
from pathlib import Path

import pytest

from maistro.runs.shadow_evaluation import (
    ALL_CONCURRENCY_MODES,
    ALL_SELECTION_POLICIES,
    CLAIM_FAMILY,
    DEFAULT_COST_MODEL,
    DEFAULT_LIMITS,
    INCUMBENT_POLICY,
    PRE_REGISTERED_BOUNDS,
    PRE_REGISTERED_BOUNDS_DIGEST,
    SHADOW_PROVENANCE_NOTE,
    BroaderUseRequirements,
    BurnedHoldoutReuseError,
    ConcurrencyMode,
    EpisodeOutcome,
    EvaluationLimits,
    HoldoutBatch,
    HoldoutLedger,
    HoldoutObservation,
    PreRegisteredBounds,
    SelectionContext,
    SelectionPolicy,
    ShadowComparisonReport,
    ShadowEnvironment,
    StrategyMetrics,
    VerdictKind,
    WorkloadSpec,
    aggregate_strategy_metrics,
    bounded_synthetic_workload,
    bounds_digest,
    evaluate_verdict,
    holdout_batch,
    pick_task,
    run_concurrency_experiment,
    run_shadow_comparison,
    run_shadow_episode,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[2] / "src" / "maistro" / "runs" / "shadow_evaluation.py"
)

#: Seeds that make every relation below deterministic.
_EXPLORATION_SEED = "shadow-test-explore"
_HOLDOUT_SEED = "shadow-test-holdout"
_EPISODES = 40


def _comparison(
    *,
    episodes: int = _EPISODES,
    exploration_seed: str = _EXPLORATION_SEED,
    holdout_seed: str = _HOLDOUT_SEED,
    revision_steered_on: HoldoutBatch | None = None,
) -> ShadowComparisonReport:
    """A default-size comparison; override seeds, episode count or steering."""
    return run_shadow_comparison(
        bounded_synthetic_workload(20261218),
        DEFAULT_COST_MODEL,
        DEFAULT_LIMITS,
        exploration_seed=exploration_seed,
        holdout_seed=holdout_seed,
        episodes=episodes,
        revision_steered_on=revision_steered_on,
    )


# --- the workload contract -----------------------------------------------------


def test_bounded_workload_carries_the_three_issue_cases() -> None:
    """Multiple plausible answers, a no-valid-direction case, a shared discovery."""
    workload = bounded_synthetic_workload(20261218)
    assert workload.no_direction_tasks, "the no-valid-direction case is missing"
    shared = workload.shared_prerequisite
    assert shared is not None
    downstream = workload.downstream_of(shared.task_id)
    assert len(downstream) >= 2, "the known cross-run discovery needs two resumable tasks"
    assert all(task.plausible_answers >= 2 for task in workload.tasks)
    assert shared.apparent_value < min(task.apparent_value for task in downstream), (
        "the prerequisite must not advertise its own value"
    )


def test_workload_hidden_truth_is_seed_drawn_and_pinned_by_digest() -> None:
    """Same seed, same workload; a different seed is a different batch."""
    first = bounded_synthetic_workload(20261218)
    second = bounded_synthetic_workload(20261218)
    fresh = bounded_synthetic_workload(20261219)
    assert first.digest == second.digest
    assert first.digest != fresh.digest
    assert first.seed == second.seed == 20261218


# --- the shadow boundary ---------------------------------------------------------


_FORBIDDEN_SPINE_NAMES = frozenset(
    {"Run", "NodeRun", "Attempt", "RunStore", "SqliteRunStore", "InMemoryRunStore"}
)


def _imported_and_named(module_text: str) -> set[str]:
    """Every import root and bare name the module touches."""
    tree = ast.parse(module_text)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.update([node.module.split(".")[0], *node.module.split(".")])
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


def test_shadow_logging_creates_no_runs_tripwire() -> None:
    """The harness must never touch the execution spine it evaluates.

    Static, deliberately shallow: it holds while the module keeps importing
    nothing from the spine and never naming Run, NodeRun, Attempt or a store.
    """
    names = _imported_and_named(_MODULE_PATH.read_text(encoding="utf-8"))
    spine_hits = names & _FORBIDDEN_SPINE_NAMES
    assert not spine_hits, f"shadow harness references execution-spine names: {spine_hits}"
    assert "asyncio" not in names, "shadow evaluation is a synchronous offline computation"


def test_tripwire_scan_is_not_vacuous(tmp_path: Path) -> None:
    """A module that does construct a Run is flagged by the same scan."""
    guilty = tmp_path / "guilty.py"
    guilty.write_text(
        "from maistro.runs.store import InMemoryRunStore\nstore = InMemoryRunStore()\n",
        encoding="utf-8",
    )
    names = _imported_and_named(guilty.read_text(encoding="utf-8"))
    assert names & _FORBIDDEN_SPINE_NAMES


def test_reports_carry_the_shadow_provenance_note() -> None:
    """Every report states what shadow evidence is and is not."""
    report = _comparison()
    assert report.provenance_note == SHADOW_PROVENANCE_NOTE
    assert "no Runs" in report.provenance_note
    assert "counterfactual" in report.provenance_note
    assert str(report).startswith("workload=")


# --- equal limits and reproducibility ---------------------------------------------


def test_comparison_is_reproducible_under_fixed_seeds() -> None:
    """Same seeds and limits rebuild the same proof, byte for byte."""
    assert _comparison() == _comparison(episodes=_EPISODES)


def test_every_policy_runs_the_same_batch_shape() -> None:
    """Equal limits: identical episode counts for every policy and batch."""
    report = _comparison(episodes=24)
    for batch in (report.exploration_metrics, report.holdout_metrics):
        assert set(batch) == set(ALL_SELECTION_POLICIES)
        for metrics in batch.values():
            assert metrics.episodes == 24
            assert metrics.mode is ConcurrencyMode.ONE_LANE
            assert metrics.lanes == 1


def test_episodes_are_independent_draws() -> None:
    """Episode indices must reach the RNG, or every episode replays one draw.

    Regression guard: a seed that omits the episode index collapses all
    episodes of a batch into the same trace.
    """
    workload = bounded_synthetic_workload(20261218)
    episodes = [
        run_shadow_episode(
            workload,
            DEFAULT_COST_MODEL,
            DEFAULT_LIMITS,
            ConcurrencyMode.ONE_LANE,
            SelectionPolicy.UNIFORM_ELIGIBLE_RANDOM,
            _EXPLORATION_SEED,
            index,
        )
        for index in range(12)
    ]
    traces = {(e.attempts, e.verified, e.false_conclusions) for e in episodes}
    assert len(traces) > 1, "episodes replayed one identical trace"


# --- denominators and fully loaded cost -------------------------------------------


def test_inconclusive_episodes_stay_in_the_denominator() -> None:
    """Rates divide by every attempted Run, inconclusive ones included."""
    report = _comparison()
    for metrics in report.holdout_metrics.values():
        assert metrics.verified_decisions + metrics.inconclusive_episodes == metrics.episodes
        assert math.isclose(
            metrics.verified_decision_rate,
            metrics.verified_decisions / metrics.episodes,
        )
        assert metrics.decisive_findings == (metrics.verified_decisions + metrics.false_conclusions)


def test_cost_and_time_are_fully_loaded_one_lane() -> None:
    """One-lane cost/time reconcile exactly against attempt, verdict, coordination."""
    workload = bounded_synthetic_workload(20261218)
    episodes = [
        run_shadow_episode(
            workload,
            DEFAULT_COST_MODEL,
            DEFAULT_LIMITS,
            ConcurrencyMode.ONE_LANE,
            policy,
            _EXPLORATION_SEED,
            index,
        )
        for policy in ALL_SELECTION_POLICIES
        for index in range(10)
    ]
    metrics = aggregate_strategy_metrics(
        SelectionPolicy.CONTEXTUAL_THOMPSON,
        ConcurrencyMode.ONE_LANE,
        1,
        [e for e in episodes if e.policy is SelectionPolicy.CONTEXTUAL_THOMPSON],
    )
    model = DEFAULT_COST_MODEL
    assert math.isclose(
        metrics.total_cost_usd,
        metrics.attempts * model.attempt_cost_usd
        + metrics.submissions * model.verifier_cost_usd
        + metrics.coordination_events * model.coordination_cost_usd,
    )
    assert math.isclose(
        metrics.total_time_s,
        metrics.attempts * model.attempt_latency_s
        + metrics.submissions * model.verifier_latency_s
        + metrics.coordination_events * model.coordination_latency_s,
    )


def test_verifier_capacity_binds_and_coverage_reflects_it() -> None:
    """Coverage is submissions over named decisions; capacity can leave gaps."""
    report = _comparison()
    incumbent = report.holdout_metrics[INCUMBENT_POLICY]
    assert incumbent.decisions_named > incumbent.submissions, (
        "calibration drift: the verifier capacity no longer binds, so "
        "verifier coverage stopped being an informative metric"
    )
    assert math.isclose(
        incumbent.verifier_coverage,
        incumbent.submissions / incumbent.decisions_named,
    )
    assert incumbent.verifier_coverage < 1.0


# --- what the comparison shows -----------------------------------------------------


def test_incumbent_chases_the_trap_and_pays_for_it() -> None:
    """Best-branch-first buys the no-valid-direction case and fails validation."""
    report = _comparison()
    incumbent = report.holdout_metrics[INCUMBENT_POLICY]
    lookahead = report.holdout_metrics[SelectionPolicy.PREREQUISITE_LOOKAHEAD]
    assert incumbent.false_conclusions > 0
    assert incumbent.false_conclusion_rate > lookahead.false_conclusion_rate
    assert incumbent.verified_decision_rate < lookahead.verified_decision_rate
    assert incumbent.median_time_to_surviving_decision_s is not None
    assert lookahead.median_time_to_surviving_decision_s is not None
    assert (
        incumbent.median_time_to_surviving_decision_s
        > lookahead.median_time_to_surviving_decision_s
    )


def test_lookahead_realizes_the_cross_run_discovery() -> None:
    """Unlocking the shared prerequisite beats leaving it locked."""
    report = _comparison()
    holdout = report.holdout_metrics
    lookahead = holdout[SelectionPolicy.PREREQUISITE_LOOKAHEAD]
    assert lookahead.verified_per_dollar > holdout[INCUMBENT_POLICY].verified_per_dollar
    assert (
        lookahead.verified_decision_rate
        > holdout[SelectionPolicy.UNIFORM_ELIGIBLE_RANDOM].verified_decision_rate
    )


def test_verdicts_are_computed_on_the_holdout_against_the_incumbent() -> None:
    """Verdicts recompute exactly from holdout metrics; the incumbent has none."""
    report = _comparison()
    assert INCUMBENT_POLICY not in report.verdicts
    for policy, verdict in report.verdicts.items():
        assert verdict is evaluate_verdict(
            report.holdout_metrics[policy], report.holdout_metrics[INCUMBENT_POLICY]
        )
    assert report.verdicts[SelectionPolicy.PREREQUISITE_LOOKAHEAD] is VerdictKind.BENEFIT_CONFIRMED


def test_thompson_never_clears_the_benefit_bar_at_test_limits() -> None:
    """Cold-prior within-episode learning does not beat the incumbent here.

    The contextual Thompson policy starts every simulated Run from cold
    priors, so it spends its early attempts (and verifier slots) on the
    no-direction trap. At this batch size the holdout draw even lands it in
    REGRESSION — its surviving decisions per dollar dip below the incumbent's
    floor. At larger batch sizes the same configuration lands INCONCLUSIVE;
    under no tested batch size does it clear the pre-registered +0.10 benefit
    bar, and both verdicts keep the strategy shadow-only (#3105).
    """
    report = _comparison()
    thompson = report.verdicts[SelectionPolicy.CONTEXTUAL_THOMPSON]
    assert thompson is VerdictKind.REGRESSION
    assert thompson is not VerdictKind.BENEFIT_CONFIRMED


# --- pre-registered bounds and verdicts ---------------------------------------------


def test_bounds_digest_pins_the_pre_registration() -> None:
    """The frozen bounds and their digest agree; any change moves the digest."""
    assert bounds_digest(PRE_REGISTERED_BOUNDS) == PRE_REGISTERED_BOUNDS_DIGEST
    drifted = PreRegisteredBounds(minimum_verified_rate_gain=0.05)
    assert bounds_digest(drifted) != PRE_REGISTERED_BOUNDS_DIGEST


def test_report_records_the_digest_it_was_judged_under() -> None:
    """A report's bounds digest must match the module's pre-registration."""
    report = _comparison()
    assert report.bounds_digest == PRE_REGISTERED_BOUNDS_DIGEST
    assert report.requirements.pre_registered_bounds_intact


def _metrics(
    *,
    episodes: int = 100,
    verified: int,
    false: int,
    cost: float = 100.0,
    duplicates: int = 0,
    submissions: int | None = None,
) -> StrategyMetrics:
    """A synthetic StrategyMetrics with the denominators made consistent."""
    decided = verified + false
    return StrategyMetrics(
        policy=SelectionPolicy.CONTEXTUAL_THOMPSON,
        mode=ConcurrencyMode.ONE_LANE,
        lanes=1,
        episodes=episodes,
        attempts=decided * 2,
        decisions_named=decided,
        submissions=submissions if submissions is not None else decided,
        verified_decisions=verified,
        false_conclusions=false,
        inconclusive_episodes=episodes - verified,
        total_cost_usd=cost,
        total_time_s=1000.0,
        mean_time_to_surviving_decision_s=None,
        median_time_to_surviving_decision_s=None,
        duplicate_attempts=duplicates,
        coordination_events=0,
    )


def test_verdict_branches_follow_the_pre_registered_bounds() -> None:
    """Benefit, each regression, and both inconclusive shapes are reachable."""
    incumbent = _metrics(verified=40, false=20)
    assert (
        evaluate_verdict(_metrics(verified=60, false=5), incumbent) is VerdictKind.BENEFIT_CONFIRMED
    )
    assert evaluate_verdict(_metrics(verified=60, false=40), incumbent) is VerdictKind.REGRESSION
    assert (
        evaluate_verdict(_metrics(verified=60, false=20, cost=900.0), incumbent)
        is VerdictKind.REGRESSION
    )
    assert (
        evaluate_verdict(_metrics(verified=60, false=20, duplicates=200), incumbent)
        is VerdictKind.REGRESSION
    )
    assert evaluate_verdict(_metrics(verified=45, false=20), incumbent) is VerdictKind.INCONCLUSIVE
    assert evaluate_verdict(_metrics(verified=0, false=30), incumbent) is VerdictKind.INCONCLUSIVE
    zero_incumbent = _metrics(verified=0, false=10)
    assert (
        evaluate_verdict(_metrics(verified=80, false=5), zero_incumbent) is VerdictKind.INCONCLUSIVE
    )


def test_report_never_authorizes_broader_use() -> None:
    """Shadow evidence cannot flip the real-traffic gates it cannot run."""
    report = _comparison()
    assert report.requirements.broader_use_authorized is False
    assert report.requirements.real_traffic_holdout_proven is False
    assert report.requirements.postgres_replay_scope_budget_proven is False
    assert report.requirements.separate_approval_decision_made is False
    internal_only = BroaderUseRequirements(
        fresh_final_holdout_used=True,
        pre_registered_bounds_intact=True,
        holdout_not_used_for_steering=True,
    )
    assert internal_only.broader_use_authorized is False


# --- holdout hygiene -----------------------------------------------------------------


def _observations(content: str, artifacts: int) -> tuple[HoldoutObservation, ...]:
    return tuple(
        HoldoutObservation(
            claim_family=CLAIM_FAMILY,
            content_digest=f"content-{content}",
            artifact_digest=f"artifact-{content}-{stamp}",
        )
        for stamp in range(artifacts)
    )


def test_duplicated_observations_do_not_count_as_independent() -> None:
    """Re-stamping a duplicate with a new artifact digest fakes no independence."""
    duplicated = holdout_batch(CLAIM_FAMILY, _observations("same", 3))
    distinct = holdout_batch(
        CLAIM_FAMILY,
        (
            _observations("a", 1)[0],
            _observations("b", 1)[0],
        ),
    )
    ledger = HoldoutLedger()
    assert ledger.independent_observation_count(duplicated) == 1
    assert ledger.independent_observation_count(distinct) == 2
    # A re-stamped batch even *looks* fresh by digest — the independent count
    # is what exposes the duplication.
    restamped = holdout_batch(CLAIM_FAMILY, _observations("same", 4))
    assert restamped.batch_digest != duplicated.batch_digest
    assert ledger.independent_observation_count(restamped) == 1


def test_holdout_used_to_steer_is_burned_for_its_claim_family() -> None:
    """The burn binds per claim family and refuses reuse as a final batch."""
    ledger = HoldoutLedger()
    batch = holdout_batch(CLAIM_FAMILY, _observations("final", 1))
    other_family = holdout_batch("some-other-family", _observations("final", 1))
    ledger.record_steering_use(CLAIM_FAMILY, batch)
    assert ledger.is_burned(CLAIM_FAMILY, batch.batch_digest)
    assert ledger.burned_batch_count == 1
    ledger.assert_fresh_final_batch(other_family)
    with pytest.raises(BurnedHoldoutReuseError, match="fresh"):
        ledger.assert_fresh_final_batch(batch)


def test_content_overlap_is_burned_even_under_a_new_batch_digest() -> None:
    """Different envelope, same evidence: content-level burn still rejects it."""
    ledger = HoldoutLedger()
    ledger.record_steering_use(CLAIM_FAMILY, holdout_batch(CLAIM_FAMILY, _observations("same", 8)))
    # Same content, more episodes -> different batch digest, same evidence.
    superset = holdout_batch(CLAIM_FAMILY, _observations("same", 9))
    with pytest.raises(BurnedHoldoutReuseError, match="already burned"):
        ledger.assert_fresh_final_batch(superset)
    # Re-stamped artifacts over burned content are rejected too.
    restamped = holdout_batch(CLAIM_FAMILY, _observations("same", 2))
    with pytest.raises(BurnedHoldoutReuseError, match="already burned"):
        ledger.assert_fresh_final_batch(restamped)
    # Genuinely fresh content passes.
    ledger.assert_fresh_final_batch(holdout_batch(CLAIM_FAMILY, _observations("final", 1)))


def _holdout_batch(holdout_seed: str, episodes: int, workload: WorkloadSpec) -> HoldoutBatch:
    """The batch the comparison will finalize on, from its contract."""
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
    return holdout_batch(CLAIM_FAMILY, observations)


def test_run_refuses_to_finalize_on_a_steered_holdout() -> None:
    """Steering on the final holdout burns it; the flow refuses to launder it."""
    workload = bounded_synthetic_workload(20261218)
    holdout = _holdout_batch(_HOLDOUT_SEED, 8, workload)
    with pytest.raises(BurnedHoldoutReuseError, match="fresh"):
        _comparison(episodes=8, revision_steered_on=holdout)


def test_run_refuses_a_final_batch_extending_a_steered_one() -> None:
    """More episodes over the same burned evidence do not launder the holdout."""
    workload = bounded_synthetic_workload(20261218)
    steered = _holdout_batch(_HOLDOUT_SEED, 8, workload)
    bigger = _holdout_batch(_HOLDOUT_SEED, 9, workload)
    assert bigger.batch_digest != steered.batch_digest
    with pytest.raises(BurnedHoldoutReuseError, match="already burned"):
        _comparison(episodes=9, revision_steered_on=steered)


def test_steering_a_different_batch_leaves_this_holdout_fresh() -> None:
    """A revision steered elsewhere does not contaminate this final batch."""
    workload = bounded_synthetic_workload(20261218)
    other = _holdout_batch("some-other-holdout-seed", 8, workload)
    report = _comparison(episodes=8, revision_steered_on=other)
    assert report.steered_batches == 1
    assert report.requirements.holdout_not_used_for_steering
    assert report.holdout_independent_observations == len(ALL_SELECTION_POLICIES) * 8


def test_identical_exploration_and_holdout_seeds_are_rejected() -> None:
    """Equal seeds replay the same episodes, defeating independent evaluation."""
    with pytest.raises(ValueError, match="must differ"):
        _comparison(exploration_seed=_HOLDOUT_SEED)


# --- the separate concurrency experiment ---------------------------------------------


def test_concurrency_modes_differ_only_in_lane_arrangement() -> None:
    """One lane never coordinates; complementary lanes sync; competing collides."""
    report = run_concurrency_experiment(
        bounded_synthetic_workload(20261218),
        DEFAULT_COST_MODEL,
        DEFAULT_LIMITS,
        seed="shadow-test-lanes",
        episodes=20,
        lanes=2,
    )
    assert set(report.metrics) == {
        (policy, mode) for policy in ALL_SELECTION_POLICIES for mode in ALL_CONCURRENCY_MODES
    }
    incumbent = {mode: report.metrics[(INCUMBENT_POLICY, mode)] for mode in ALL_CONCURRENCY_MODES}
    assert incumbent[ConcurrencyMode.ONE_LANE].duplicate_attempts == 0
    assert incumbent[ConcurrencyMode.ONE_LANE].coordination_events == 0
    assert incumbent[ConcurrencyMode.COMPETING].duplicate_attempts > 0
    assert incumbent[ConcurrencyMode.COMPLEMENTARY].duplicate_attempts == 0
    assert incumbent[ConcurrencyMode.COMPLEMENTARY].coordination_events > 0
    for mode in ALL_CONCURRENCY_MODES:
        assert report.metrics[(INCUMBENT_POLICY, mode)].episodes == 20


def test_competing_lanes_cost_more_than_one_lane() -> None:
    """Duplicate work and arbitration make uncoordinated lanes the expensive shape."""
    report = run_concurrency_experiment(
        bounded_synthetic_workload(20261218),
        DEFAULT_COST_MODEL,
        DEFAULT_LIMITS,
        seed="shadow-test-lanes",
        episodes=20,
        lanes=2,
    )
    one_lane = report.metrics[(INCUMBENT_POLICY, ConcurrencyMode.ONE_LANE)]
    competing = report.metrics[(INCUMBENT_POLICY, ConcurrencyMode.COMPETING)]
    assert competing.duplicate_attempts > one_lane.duplicate_attempts
    assert competing.attempts > one_lane.attempts
    assert competing.total_cost_usd > one_lane.total_cost_usd


def test_lane_count_is_granted_through_limits_not_ignored() -> None:
    """Regression guard: the experiment's lanes must reach the episodes."""
    report = run_concurrency_experiment(
        bounded_synthetic_workload(20261218),
        DEFAULT_COST_MODEL,
        DEFAULT_LIMITS,
        seed="shadow-test-lanes",
        episodes=6,
        lanes=3,
    )
    competing = report.metrics[(INCUMBENT_POLICY, ConcurrencyMode.COMPETING)]
    assert competing.lanes == 3
    assert competing.duplicate_attempts > 0


def test_competing_coordination_charges_only_lanes_that_attempt() -> None:
    """Regression guard: arbitration is counted over lanes that actually attempt.

    When the attempt budget runs out mid-round, the lanes beyond the remaining
    budget never attempt, so their collisions are not arbitration events.
    Before the fix the incumbent at 5 lanes charged 12 coordination events
    over 9 actual duplicate attempts — an inflated fully loaded cost for work
    that never happened.
    """
    workload = bounded_synthetic_workload(20261218)
    limits = EvaluationLimits(max_attempts_per_episode=12, verifier_capacity_per_episode=5, lanes=5)
    incumbent = run_shadow_episode(
        workload,
        DEFAULT_COST_MODEL,
        limits,
        ConcurrencyMode.COMPETING,
        INCUMBENT_POLICY,
        "shadow-test-lanes",
        0,
    )
    assert incumbent.attempts == 12, "the budget must run out mid-round to exercise truncation"
    assert incumbent.duplicate_attempts == 9
    assert incumbent.coordination_events == incumbent.duplicate_attempts
    model = DEFAULT_COST_MODEL
    assert math.isclose(
        incumbent.cost_usd,
        incumbent.attempts * model.attempt_cost_usd
        + incumbent.submissions * model.verifier_cost_usd
        + incumbent.coordination_events * model.coordination_cost_usd,
    )
    # The invariant holds for every policy and episode: a charged arbitration
    # always maps to a duplicate attempt that was actually made.
    for policy in ALL_SELECTION_POLICIES:
        for index in range(20):
            episode = run_shadow_episode(
                workload,
                DEFAULT_COST_MODEL,
                limits,
                ConcurrencyMode.COMPETING,
                policy,
                "shadow-test-lanes",
                index,
            )
            assert episode.coordination_events == episode.duplicate_attempts, (
                f"{policy.value} episode {index} charged {episode.coordination_events} "
                f"arbitrations over {episode.duplicate_attempts} duplicate attempts"
            )


def test_lane_experiment_summary_covers_every_policy_and_mode() -> None:
    """The rendered lane experiment names every policy/mode pair once."""
    report = run_concurrency_experiment(
        bounded_synthetic_workload(20261218),
        DEFAULT_COST_MODEL,
        DEFAULT_LIMITS,
        seed="shadow-test-lanes",
        episodes=6,
        lanes=2,
    )
    rendered = str(report)
    for policy in ALL_SELECTION_POLICIES:
        for mode in ALL_CONCURRENCY_MODES:
            assert f"{policy.value}/{mode.value}:" in rendered
    assert SHADOW_PROVENANCE_NOTE in rendered


# --- the selection context and the hidden environment ---------------------------------


def test_every_policy_picks_within_the_eligible_set() -> None:
    """Locked and exhausted tasks are never picked, under any policy or seed."""
    workload = bounded_synthetic_workload(20261218)
    eligible = workload.eligible_without(set())
    for policy in ALL_SELECTION_POLICIES:
        for seed in range(30):
            context = SelectionContext(
                eligible=eligible,
                unlocked=frozenset(),
                downstream={},
                rng=random.Random(seed),
            )
            task = pick_task(policy, context)
            assert task is not None
            assert task in eligible, f"{policy.value} picked outside the eligible set"


def test_environment_answers_identically_for_every_policy() -> None:
    """The same attempt of the same episode draws the same outcome."""
    workload = bounded_synthetic_workload(20261218)
    task = workload.task("convergent-a")
    first = ShadowEnvironment(workload, _EXPLORATION_SEED, 3)
    second = ShadowEnvironment(workload, _EXPLORATION_SEED, 3)
    fresh_batch = ShadowEnvironment(workload, _HOLDOUT_SEED, 3)
    for attempt_no in range(4):
        assert first.attempt(task, attempt_no, frozenset()) == second.attempt(
            task, attempt_no, frozenset()
        )
    first_trace = [first.attempt(task, n, frozenset()) for n in range(6)]
    fresh_trace = [fresh_batch.attempt(task, n, frozenset()) for n in range(6)]
    assert first_trace != fresh_trace, "a new batch seed replayed the old batch's draws"


def test_hidden_validation_survives_only_the_canonical_direction() -> None:
    """No valid direction means nothing survives; otherwise only the canonical."""
    workload = bounded_synthetic_workload(20261218)
    env = ShadowEnvironment(workload, _EXPLORATION_SEED, 0)
    specious = workload.no_direction_tasks[0]
    for answer in range(specious.plausible_answers):
        assert env.hidden_verdict(specious, answer) is False
    honest = workload.task("convergent-a")
    assert env.hidden_verdict(honest, honest.canonical_answer) is True
    assert (
        env.hidden_verdict(honest, (honest.canonical_answer + 1) % honest.plausible_answers)
        is False
    )


def test_aggregation_rejects_mixed_batches() -> None:
    """Metrics never silently mix policies, modes, lane counts or episodes."""
    workload = bounded_synthetic_workload(20261218)
    one = run_shadow_episode(
        workload,
        DEFAULT_COST_MODEL,
        DEFAULT_LIMITS,
        ConcurrencyMode.ONE_LANE,
        SelectionPolicy.BEST_BRANCH_FIRST,
        _EXPLORATION_SEED,
        0,
    )
    other = run_shadow_episode(
        workload,
        DEFAULT_COST_MODEL,
        DEFAULT_LIMITS,
        ConcurrencyMode.ONE_LANE,
        SelectionPolicy.UNIFORM_ELIGIBLE_RANDOM,
        _EXPLORATION_SEED,
        1,
    )
    with pytest.raises(ValueError, match="mix"):
        aggregate_strategy_metrics(
            SelectionPolicy.BEST_BRANCH_FIRST, ConcurrencyMode.ONE_LANE, 1, [one, other]
        )
    with pytest.raises(ValueError, match="empty"):
        aggregate_strategy_metrics(
            SelectionPolicy.BEST_BRANCH_FIRST, ConcurrencyMode.ONE_LANE, 1, []
        )
    with pytest.raises(ValueError, match="repeat"):
        aggregate_strategy_metrics(
            SelectionPolicy.BEST_BRANCH_FIRST, ConcurrencyMode.ONE_LANE, 1, [one, one]
        )


def test_unverifiable_batch_reports_vacuous_coverage() -> None:
    """A batch with no named decisions reports vacuous coverage of 1.0."""
    metrics = StrategyMetrics(
        policy=SelectionPolicy.BEST_BRANCH_FIRST,
        mode=ConcurrencyMode.ONE_LANE,
        lanes=1,
        episodes=5,
        attempts=10,
        decisions_named=0,
        submissions=0,
        verified_decisions=0,
        false_conclusions=0,
        inconclusive_episodes=5,
        total_cost_usd=0.2,
        total_time_s=300.0,
        mean_time_to_surviving_decision_s=None,
        median_time_to_surviving_decision_s=None,
        duplicate_attempts=0,
        coordination_events=0,
    )
    assert metrics.verifier_coverage == 1.0
    assert metrics.decisive_per_dollar == 0.0
    assert metrics.false_conclusion_rate == 0.0


def test_episode_report_self_consistency() -> None:
    """Counters inside one episode cannot contradict each other."""
    workload = bounded_synthetic_workload(20261218)
    limits = DEFAULT_LIMITS
    for policy in ALL_SELECTION_POLICIES:
        report = run_shadow_episode(
            workload,
            DEFAULT_COST_MODEL,
            limits,
            ConcurrencyMode.ONE_LANE,
            policy,
            _EXPLORATION_SEED,
            7,
        )
        assert report.attempts <= limits.max_attempts_per_episode
        assert report.submissions <= report.decisions_named
        assert report.submissions <= limits.verifier_capacity_per_episode
        assert report.verified in (0, 1)
        assert report.decisions_named >= report.false_conclusions + report.verified
        if report.outcome is EpisodeOutcome.VERIFIED:
            assert report.verified == 1
            assert report.time_to_surviving_decision_s is not None
            assert report.time_to_surviving_decision_s <= report.time_s
        else:
            assert report.time_to_surviving_decision_s is None
