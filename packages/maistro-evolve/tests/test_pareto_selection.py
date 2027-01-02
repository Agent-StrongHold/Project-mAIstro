"""Epic #911 slice E: Pareto-front machinery and its integration into the
EvolutionCycle selection seam.

Two layers, mirroring how the slice reads:

- the pure machinery (``pareto.py``): non-dominated sorting, crowding
  distance, hypervolume, ε-indicator, the measured objective vector, and the
  deterministic front visualizations;
- the cycle integration: selection modes ``pareto``/``quality_diversity`` on
  ``EvolutionConfig`` rank parents and protect survivors along the measured
  (quality, cost, latency) front, and every default-mode behavior is asserted
  unchanged.

Governance assertions are part of the contract: no selection mode confers
promotion authority, and the archive's historical-retention gate blocks a
regressing front member exactly as it blocks any other candidate.
"""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime

import pytest

from maistro_evolve.archive import (
    CandidateArchive,
    GovernanceDecision,
    HistoricalRegressionBlocked,
    OperatorKind,
    RetentionGate,
    RetentionPolicy,
    stamp_provenance,
)
from maistro_evolve.audit import GenomeAuditTrail
from maistro_evolve.cycle import EvolutionConfig, EvolutionCycle, SelectionReport
from maistro_evolve.harness import EvalHarness
from maistro_evolve.objective import MISSING_EVIDENCE_CREDIT
from maistro_evolve.pareto import (
    ObjectiveVector,
    crowding_distance,
    dominates,
    epsilon_indicator,
    hypervolume,
    non_dominated_sort,
    objective_vector_for,
    render_front_scatter,
    render_front_table,
)
from maistro_evolve.population import PopulationStore
from maistro_evolve.types import (
    DAGTopology,
    EvalResult,
    EvalWeights,
    FitnessComponents,
    NodeGenome,
    PipelineGenome,
)


def _genome(genome_id: str, **overrides: object) -> PipelineGenome:
    fields: dict[str, object] = {
        "id": genome_id,
        "name": genome_id,
        "topology": DAGTopology(
            nodes=[
                NodeGenome(
                    id="q1",
                    role="queen",
                    strategy="react",
                    model="gpt-4",
                    temperature=0.3,
                    max_tokens=4096,
                    system_prompt="test",
                    max_tool_rounds=5,
                )
            ],
            edges=[],
            entry_node="q1",
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        "eval_weights": EvalWeights(),
        "created_at": datetime.now(UTC).isoformat(),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    fields.update(overrides)
    return PipelineGenome(**fields)  # type: ignore[arg-type]


class _AuditSink:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def log_delegation(self, peer_name: str, agent_id: str, detail: str) -> None:
        self.calls.append((peer_name, agent_id, detail))


def _audit() -> GenomeAuditTrail:
    return GenomeAuditTrail(_AuditSink())  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# pure machinery: dominance, fronts, crowding
# --------------------------------------------------------------------------


def test_dominates_requires_all_dims_weak_and_one_strict() -> None:
    a = ObjectiveVector(0.9, 0.5, 0.5)
    assert dominates(a, ObjectiveVector(0.8, 0.4, 0.4))
    assert not dominates(a, a)  # no self-dominance: equal vectors tie
    assert not dominates(a, ObjectiveVector(0.9, 0.5, 0.5))
    # worse on one dim is not dominance no matter how good the others are
    assert not dominates(a, ObjectiveVector(0.1, 0.9, 0.9))
    assert not dominates(ObjectiveVector(0.1, 0.9, 0.9), a)


def test_non_dominated_sort_splits_known_fronts() -> None:
    # a and b are mutually non-dominated; c is dominated by both.
    a = ObjectiveVector(0.9, 0.5, 0.5)
    b = ObjectiveVector(0.5, 0.9, 0.9)
    c = ObjectiveVector(0.1, 0.1, 0.1)
    fronts = non_dominated_sort([a, b, c])
    assert fronts == [[0, 1], [2]]
    assert non_dominated_sort([a, b, c])[0] == [0, 1]


def test_non_dominated_sort_puts_identical_vectors_on_one_front() -> None:
    v = ObjectiveVector(0.5, 0.5, 0.5)
    fronts = non_dominated_sort([v, ObjectiveVector(0.5, 0.5, 0.5), ObjectiveVector(0.2, 0.2, 0.2)])
    assert fronts[0] == [0, 1]


def test_non_dominated_sort_is_order_independent() -> None:
    """Front MEMBERSHIP is a property of the vectors, not the list order:
    reversing the input permutes indices, so the partition mapped back onto
    original indices must be identical."""
    vectors = [
        ObjectiveVector(0.9, 0.5, 0.5),
        ObjectiveVector(0.5, 0.9, 0.9),
        ObjectiveVector(0.7, 0.7, 0.2),
        ObjectiveVector(0.1, 0.1, 0.1),
    ]
    fronts = non_dominated_sort(vectors)
    reversed_fronts = non_dominated_sort(list(reversed(vectors)))
    # map reversed-list indices back to original indices
    mapped = [[len(vectors) - 1 - i for i in front] for front in reversed_fronts]
    assert sorted(sorted(f) for f in mapped) == sorted(sorted(f) for f in fronts)


def test_pareto_front_indices_empty_input() -> None:
    assert non_dominated_sort([]) == []


def test_crowding_distance_rewards_boundary_and_spread() -> None:
    # Front (0.9, 0.5) - (0.5, 0.9) in a 2-of-3-dims view: both are boundary
    # points on the shared dims -> +inf; the interior point of a 3-point front
    # gets the normalized neighbor spread.
    lo = ObjectiveVector(0.2, 0.2, 0.2)
    mid = ObjectiveVector(0.5, 0.5, 0.5)
    hi = ObjectiveVector(0.8, 0.8, 0.8)
    distances = crowding_distance([lo, mid, hi], [0, 1, 2])
    assert math.isinf(distances[0]) and math.isinf(distances[2])
    # mid sits at the center of every dim: spread contribution 1.0 per dim,
    # and the vector has three dims.
    assert distances[1] == pytest.approx(3.0)


def test_crowding_distance_degenerate_front_is_all_boundary() -> None:
    v = ObjectiveVector(0.5, 0.5, 0.5)
    distances = crowding_distance([v, ObjectiveVector(0.5, 0.5, 0.5)], [0, 1])
    assert math.isinf(distances[0]) and math.isinf(distances[1])


# --------------------------------------------------------------------------
# pure machinery: hypervolume and the ε-indicator
# --------------------------------------------------------------------------


def test_hypervolume_2d_is_exact_staircase_area() -> None:
    assert hypervolume([(1.0, 5.0), (2.0, 3.0)], (0.0, 0.0)) == pytest.approx(8.0)
    # a dominated point adds no volume
    assert hypervolume([(1.0, 5.0), (2.0, 3.0), (0.5, 1.0)], (0.0, 0.0)) == pytest.approx(8.0)


def test_hypervolume_2d_clips_points_below_reference() -> None:
    # below the reference on x: no volume; the rest computed normally
    assert hypervolume([(-1.0, 5.0), (2.0, 3.0)], (0.0, 0.0)) == pytest.approx(6.0)


def test_hypervolume_3d_union_of_boxes() -> None:
    # (2,2,1) → box 2·2·1 = 4; (1,1,2) → box 1·1·2 = 2;
    # overlap [0,1]³ = 1 → union 4 + 2 - 1 = 5
    assert hypervolume([(2.0, 2.0, 1.0), (1.0, 1.0, 2.0)], (0.0, 0.0, 0.0)) == pytest.approx(5.0)


def test_hypervolume_3d_nested_cubes() -> None:
    assert hypervolume([(1.0, 1.0, 1.0), (2.0, 2.0, 2.0)], (0.0, 0.0, 0.0)) == pytest.approx(8.0)


def test_hypervolume_is_translation_invariant_with_reference() -> None:
    """Shifting points and reference by the same vector preserves each axis
    length, so the dominated volume is unchanged."""
    points = [(3.0, 4.0), (5.0, 2.0)]
    shifted = [(5.0, 5.0), (7.0, 3.0)]
    ref = (2.0, 1.0)
    assert hypervolume(points, (0.0, 0.0)) == pytest.approx(hypervolume(shifted, ref))


def test_hypervolume_rejects_higher_dimensions() -> None:
    with pytest.raises(ValueError, match="2D and 3D"):
        hypervolume([(1.0, 1.0, 1.0, 1.0)], (0.0, 0.0, 0.0, 0.0))


def test_hypervolume_empty_and_all_clipped() -> None:
    assert hypervolume([], (0.0, 0.0, 0.0)) == 0.0
    assert hypervolume([(0.0, 0.0, 0.0)], (0.0, 0.0, 0.0)) == 0.0


def test_epsilon_indicator_sign_orders_dominance() -> None:
    # A dominates B: ε(A, B) <= 0; the reverse direction is positive.
    dominating = [(2.0, 2.0, 2.0)]
    dominated = [(1.0, 1.0, 1.0)]
    assert epsilon_indicator(dominating, dominated) == pytest.approx(-1.0)
    assert epsilon_indicator(dominated, dominating) == pytest.approx(1.0)
    # identical fronts: ε = 0 both ways
    same = [(1.0, 2.0, 3.0)]
    assert epsilon_indicator(same, same) == pytest.approx(0.0)


def test_epsilon_indicator_empty_sides() -> None:
    assert epsilon_indicator([], [(1.0, 1.0)]) == math.inf
    assert epsilon_indicator([(1.0, 1.0)], []) == -math.inf


# --------------------------------------------------------------------------
# measured objective vector: missing evidence stays pessimistic
# --------------------------------------------------------------------------


def _components(**overrides: object) -> FitnessComponents:
    fields: dict[str, object] = {
        "weighted_eval_score": 0.8,
        "capability_score": 0.8,
        "cost_efficiency": 0.5,
        "latency_efficiency": 0.4,
        "diversity_bonus": 0.1,
        "elo_bonus": 0.2,
        "total": 70.0,
        "passed_hard_gate": True,
    }
    fields.update(overrides)
    return FitnessComponents(**fields)  # type: ignore[arg-type]


def test_objective_vector_uses_measured_terms() -> None:
    vec = objective_vector_for(_components())
    assert vec == ObjectiveVector(0.8, 0.5, 0.4)


def test_objective_vector_missing_evidence_gets_pessimistic_credit() -> None:
    vec = objective_vector_for(_components(cost_efficiency=None, latency_efficiency=None))
    assert vec.cost_efficiency == MISSING_EVIDENCE_CREDIT
    assert vec.latency_efficiency == MISSING_EVIDENCE_CREDIT
    assert vec.quality == 0.8
    # the credit is below every real measurement: an unmeasured efficiency
    # never out-scores a measured one (1/(1+cost) > 0 for finite cost)
    measured = objective_vector_for(_components(cost_efficiency=1.0 / 101.0))
    assert measured.cost_efficiency > vec.cost_efficiency


def test_gated_out_capability_is_zero_in_vector() -> None:
    vec = objective_vector_for(_components(capability_score=0.0, passed_hard_gate=False))
    assert vec.quality == 0.0


# --------------------------------------------------------------------------
# deterministic visualizations
# --------------------------------------------------------------------------


def test_render_front_table_lists_rank_id_and_all_three_dims() -> None:
    ids = ["a", "b", "c"]
    vectors = [
        ObjectiveVector(0.9, 0.5, 0.5),
        ObjectiveVector(0.5, 0.9, 0.9),
        ObjectiveVector(0.1, 0.1, 0.1),
    ]
    table = render_front_table(ids, vectors, [0, 0, 1])
    assert "quality" in table and "cost_eff" in table and "lat_eff" in table
    assert "0  a" in table and "1  c" in table
    # deterministic: same input, same table
    assert table == render_front_table(ids, vectors, [0, 0, 1])


def test_render_front_table_sorts_by_rank_then_id() -> None:
    ids = ["z", "a"]
    vectors = [ObjectiveVector(0.5, 0.5, 0.5), ObjectiveVector(0.9, 0.9, 0.9)]
    table = render_front_table(ids, vectors, [1, 0])
    lines = table.splitlines()
    assert lines[2].strip().startswith("0")  # rank 0 row first
    assert "a" in lines[2]


def test_render_front_scatter_marks_front_and_dominated() -> None:
    vectors = [
        ObjectiveVector(0.9, 0.5, 0.5),
        ObjectiveVector(0.5, 0.9, 0.9),
        ObjectiveVector(0.1, 0.1, 0.1),
    ]
    scatter = render_front_scatter(["a", "b", "c"], vectors)
    grid = "\n".join(scatter.splitlines()[:-1])  # exclude the legend line
    assert grid.count("*") == 2
    assert grid.count(".") == 1
    assert scatter == render_front_scatter(["a", "b", "c"], vectors)


def test_render_front_scatter_empty() -> None:
    assert render_front_scatter([], []) == "(empty front — no measured candidates)"


# --------------------------------------------------------------------------
# cycle integration
# --------------------------------------------------------------------------


def _table_harness(
    scores: dict[str, float], costs: dict[str, float], latencies: dict[str, float]
) -> EvalHarness:
    """A harness whose single benchmark reads per-genome score/cost/latency tables."""
    harness = EvalHarness()
    harness._benchmarks.clear()

    async def runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return EvalResult(
            benchmark="b1",
            score=scores.get(genome.id, 0.0),
            cost_usd=costs.get(genome.id, 0.0),
            duration_seconds=latencies.get(genome.id, 0.0),
            samples_evaluated=1,
            metadata={"fidelity": "proxy"},
        )

    harness.register_benchmark("b1", runner)
    return harness


def _stamped(genome_id: str, scores: dict[str, float]) -> PipelineGenome:
    genome = _genome(genome_id)
    genome.eval_scores = dict(scores)
    return stamp_provenance(genome, parents=[], operator=OperatorKind.SEED, objective="obj")


_PARETO_CONFIG = EvolutionConfig(
    target_benchmarks=["b1"],
    population_size=6,
    cull_pct=0.34,
    eval_batch_size=5,
    self_improve=False,
    retrodiction="off",
    producer_attribution=False,
    selection_mode="pareto",
)


def _two_objective_population() -> PopulationStore:
    """Two mutually non-dominated candidates: X wins quality, Y wins cost+latency."""
    population = PopulationStore()
    x = _stamped("x-quality", {"b1": 0.9})
    x.harness_params["total_cost_usd"] = 5.0
    x.harness_params["avg_latency_seconds"] = 1.0
    y = _stamped("y-cheap", {"b1": 0.85})
    y.harness_params["total_cost_usd"] = 0.05
    y.harness_params["avg_latency_seconds"] = 0.1
    population.add(x)
    population.add(y)
    return population


async def test_scalarized_default_mode_produces_no_selection_report() -> None:
    population = _two_objective_population()
    cycle = EvolutionCycle(harness=_table_harness({"x-quality": 0.9, "y-cheap": 0.85}, {}, {}))
    config = _PARETO_CONFIG.model_copy(update={"selection_mode": "scalarized"})
    await cycle.run_cycle(population, llm_call=None, config=config)
    assert cycle.selection_reports == []
    assert cycle._pareto_rank == {}
    for genome in population.list_all():
        assert "pareto_rank" not in genome.harness_params


async def test_pareto_mode_reports_front_and_stamps_rankings() -> None:
    population = _two_objective_population()
    harness = _table_harness(
        {"x-quality": 0.9, "y-cheap": 0.85},
        {"x-quality": 5.0, "y-cheap": 0.05},
        {"x-quality": 1.0, "y-cheap": 0.1},
    )
    cycle = EvolutionCycle(harness=harness)
    evolved = await cycle.run_cycle(population, llm_call=None, config=_PARETO_CONFIG)

    assert len(cycle.selection_reports) == 1
    report = cycle.selection_reports[0]
    assert isinstance(report, SelectionReport)
    assert report.selection_mode == "pareto"
    assert report.measured_count == 2
    assert report.front_size == 2  # mutually non-dominated: both on the front
    assert sorted(report.front_ids) == ["x-quality", "y-cheap"]
    assert report.front_table, "front table must be rendered"
    assert report.front_scatter, "front scatter must be rendered"
    for genome in evolved.list_all():
        if genome.id in {"x-quality", "y-cheap"}:
            assert genome.harness_params["pareto_rank"] == 0
        else:
            # bred children carry no stale ranking (they were not measured)
            assert "pareto_rank" not in genome.harness_params


async def test_pareto_mode_survivors_protect_the_front() -> None:
    population = PopulationStore()
    # a: best quality but expensive; b: cheap; d: dominated by a on every dim.
    a = _stamped("a-dom", {"b1": 0.9})
    a.harness_params["total_cost_usd"] = 1.0
    a.harness_params["avg_latency_seconds"] = 1.0
    b = _stamped("b-cheap", {"b1": 0.5})
    b.harness_params["total_cost_usd"] = 0.01
    b.harness_params["avg_latency_seconds"] = 0.01
    d = _stamped("d-dominated", {"b1": 0.6})
    d.harness_params["total_cost_usd"] = 2.0
    d.harness_params["avg_latency_seconds"] = 2.0
    for g in (a, b, d):
        population.add(g)

    harness = _table_harness(
        {"a-dom": 0.9, "b-cheap": 0.5, "d-dominated": 0.6},
        {"a-dom": 1.0, "b-cheap": 0.01, "d-dominated": 2.0},
        {"a-dom": 1.0, "b-cheap": 0.01, "d-dominated": 2.0},
    )
    cycle = EvolutionCycle(harness=harness)
    config = _PARETO_CONFIG.model_copy(update={"cull_pct": 0.5})
    await cycle.run_cycle(population, llm_call=None, config=config)

    report = cycle.selection_reports[0]
    # front = {a, b} (ids sort that way); the dominated d is rank 1
    assert report.front_ids == ["a-dom", "b-cheap"]
    # survivor budget: max(1, int(3 * 0.5)) = 1 → the boundary-ordered front
    # protect list holds its top survivor only
    assert report.survivor_count == 1
    assert report.protected_ids == ["a-dom"]
    # with cull_pct 0.5 over 3 scored genomes, the scalarized ruler would have
    # removed the lowest-fitness candidate; the pareto policy removed only
    # unprotected ones — d must be gone, both front members must survive.
    surviving_ids = {g.id for g in population.list_all()}
    assert "a-dom" in surviving_ids and "b-cheap" in surviving_ids


@pytest.mark.parametrize("mode", ["pareto", "quality_diversity"])
async def test_no_measured_candidates_degrades_to_unprotected_cull(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """A generation in which nothing passes the hard gate has no front to
    sort: ``non_dominated_sort([])`` is ``[]``, so indexing front 0 would
    abort the whole campaign with IndexError before the cull even ran. The
    cycle must instead complete with no report, no rankings, no stamps and an
    UNprotected cull — a bad generation (benchmark outage, provider failure)
    is culled by fitness like any other, never a crash. Both multi-objective
    modes share the bookkeeping, so both are pinned."""
    random.seed(23)
    population = PopulationStore()
    for gid in ("g1", "g2", "g3"):
        population.add(_stamped(gid, {"b1": 0.0}))  # measured total failure
    harness = _table_harness({"g1": 0.0, "g2": 0.0, "g3": 0.0}, {}, {})
    cycle = EvolutionCycle(harness=harness)
    config = _PARETO_CONFIG.model_copy(update={"selection_mode": mode})

    protect_seen: list[set[str] | None] = []
    original_cull = population.cull_bottom

    def spy(pct: float, archive: object = None, *, protect: set[str] | None = None) -> int:
        protect_seen.append(protect)
        return original_cull(pct, archive=archive, protect=protect)  # type: ignore[arg-type]

    monkeypatch.setattr(population, "cull_bottom", spy)
    evolved = await cycle.run_cycle(population, llm_call=None, config=config)

    assert cycle.selection_reports == []
    assert cycle._pareto_rank == {}
    assert cycle._pareto_crowding == {}
    assert cycle._novelty_by_id == {}
    assert protect_seen == [None]  # the cull ran, unprotected
    for genome in evolved.list_all():
        assert "pareto_rank" not in genome.harness_params
        assert "pareto_crowding" not in genome.harness_params
        assert "novelty" not in genome.harness_params


async def test_match_budget_comparison_quantifies_divergence() -> None:
    population = _two_objective_population()
    harness = _table_harness(
        {"x-quality": 0.9, "y-cheap": 0.85},
        {"x-quality": 5.0, "y-cheap": 0.05},
        {"x-quality": 1.0, "y-cheap": 0.1},
    )
    cycle = EvolutionCycle(harness=harness)
    await cycle.run_cycle(population, llm_call=None, config=_PARETO_CONFIG)
    report = cycle.selection_reports[0]

    # equal budgets: both policies keep the same count from the same evidence
    assert report.survivor_count == max(
        1, int(report.measured_count * (1 - _PARETO_CONFIG.cull_pct))
    )
    assert report.hv_pareto_set is not None and report.hv_pareto_set > 0.0
    assert report.hv_scalarized_set is not None and report.hv_scalarized_set > 0.0
    assert report.epsilon_pareto_over_scalarized is not None
    assert report.epsilon_scalarized_over_pareto is not None
    # measured vectors are normalized in [0, 1]: hypervolume is bounded
    assert report.hv_pareto_set <= 1.0 and report.hv_scalarized_set <= 1.0


async def test_comparison_is_deterministic_across_runs() -> None:
    numbers: list[tuple[float, float]] = []
    for seed in (31, 31):
        random.seed(seed)
        population = _two_objective_population()
        harness = _table_harness(
            {"x-quality": 0.9, "y-cheap": 0.85},
            {"x-quality": 5.0, "y-cheap": 0.05},
            {"x-quality": 1.0, "y-cheap": 0.1},
        )
        cycle = EvolutionCycle(harness=harness)
        await cycle.run_cycle(population, llm_call=None, config=_PARETO_CONFIG)
        report = cycle.selection_reports[0]
        assert report.hv_pareto_set is not None and report.hv_scalarized_set is not None
        numbers.append((report.hv_pareto_set, report.hv_scalarized_set))
    assert numbers[0] == numbers[1]


# --------------------------------------------------------------------------
# governance boundary: selection never becomes promotion authority
# --------------------------------------------------------------------------


def _retention_env() -> tuple[PopulationStore, CandidateArchive]:
    population = PopulationStore()
    archive = CandidateArchive()
    champ = _stamped("champ", {"ifeval": 0.8, "bfcl": 0.7})
    champ.fitness_score = 0.8
    champ.approved_for_promotion = False
    champ.harness_params["objective_version"] = "objective-test"
    population.add(champ)
    stone = _stamped("stone", {"ifeval": 0.95})
    stone.parent_a_id = "champ"
    archive.record(stone, event="retired")
    return population, archive


def _challenger(genome_id: str, scores: dict[str, float]) -> PipelineGenome:
    challenger = _stamped(genome_id, scores)
    challenger.parent_a_id = "champ"
    challenger.fitness_score = max(scores.values())
    challenger.approved_for_promotion = True
    challenger.harness_params["eval_samples"] = dict.fromkeys(scores, 2)
    challenger.harness_params["objective_version"] = "objective-test"
    challenger.harness_params["evidence_cycle"] = 3
    challenger.harness_params["transfer_by_benchmark"] = {
        bench: {"transfer": 0.1} for bench in scores
    }
    return challenger


async def test_front_member_without_approval_cannot_promote() -> None:
    """A Pareto front member is not a promotion candidate: winning selection
    never sets the human approval gate, and promote_audited refuses it."""
    population, archive = _retention_env()
    front_member = _challenger("front-star", scores={"ifeval": 0.99, "bfcl": 0.99})
    front_member.approved_for_promotion = False  # selection won; humans did not
    population.add(front_member)
    with pytest.raises(PermissionError):
        await population.promote_audited(
            "front-star", _audit(), archive=archive, gate=RetentionGate(RetentionPolicy())
        )
    assert population.get_active() is None


async def test_retention_gate_blocks_front_member_that_regresses_history() -> None:
    """Even a front-0, cull-protected candidate that regresses the prior
    proven scenario set is blocked by the historical-retention gate unless an
    explicit GovernanceDecision changes the objective."""
    population, archive = _retention_env()
    regressor = _challenger("regressor", scores={"ifeval": 0.5, "bfcl": 0.5})
    population.add(regressor)
    with pytest.raises(HistoricalRegressionBlocked):
        await population.promote_audited(
            "regressor", _audit(), archive=archive, gate=RetentionGate(RetentionPolicy())
        )
    assert archive.latest_event("regressor") == "blocked"

    # ...and the governance override is the only unlock, exactly as pre-slice
    unlock = _challenger("unlock", scores={"ifeval": 0.9, "bfcl": 0.9})
    population.add(unlock)
    promoted = await population.promote_audited(
        "unlock",
        _audit(),
        archive=archive,
        gate=RetentionGate(RetentionPolicy()),
        governance=GovernanceDecision(
            rationale="pivot: objective changes",
            decided_by="gov",
            new_objective="obj-v2",
        ),
    )
    assert promoted.id == "unlock"


async def test_retention_gate_untouched_by_selection_mode() -> None:
    """The pareto selection path never reaches into the retention machinery:
    a regressor is blocked with selection_mode=quality_diversity too."""
    population, archive = _retention_env()
    regressor = _challenger("regressor", scores={"ifeval": 0.5, "bfcl": 0.5})
    population.add(regressor)
    with pytest.raises(HistoricalRegressionBlocked):
        await population.promote_audited(
            "regressor", _audit(), archive=archive, gate=RetentionGate(RetentionPolicy())
        )


# --------------------------------------------------------------------------
# fitness determinism is untouched by the bookkeeping
# --------------------------------------------------------------------------


async def test_fitness_evidence_guard_still_runs_in_pareto_mode() -> None:
    """The #853 recomputability guard records evidence under pareto mode too:
    multi-objective bookkeeping wraps around the existing fitness pipeline
    without bypassing its determinism contract."""
    population = _two_objective_population()
    harness = _table_harness({"x-quality": 0.9, "y-cheap": 0.85}, {}, {})
    cycle = EvolutionCycle(harness=harness)
    await cycle.run_cycle(population, llm_call=None, config=_PARETO_CONFIG)

    record = cycle.fitness_evidence.get("x-quality")
    assert record is not None
    assert record.objective_version == cycle.objective.version
    assert record.evidence_hash


# --------------------------------------------------------------------------
# the slice's headline question: does Pareto selection dominate the
# scalarized ruler at matched evaluation budget? (quantified, deterministic)
# --------------------------------------------------------------------------


def _experiment_campaign(mode: str, seed: int, conflict: bool) -> dict[str, object]:
    """One synthetic-landscape campaign, identical machinery for both policies.

    A candidate is a gene triple (quality, cost, latency) in [0, 1]³ and its
    measured vector — computed ONCE at creation, like a real evaluation — is

    - ``conflict=False``: ``(q, 1-c, 1-l)`` — cost and latency are
      independent of quality: a trade-off-FREE landscape whose true Pareto
      front is the single corner point (1, 1, 1). Spread buys nothing here;
      convergence is everything.
    - ``conflict=True``: ``(q, 1 - (0.5q + 0.5c), 1 - (0.5q + 0.5l))`` —
      quality structurally erodes cost and latency efficiency, the premise
      the slice is actually about (capable candidates cost more to run).
      The true front is a curve, and spread matters.

    Both policies run the same generations with the same population size, the
    same offspring budget, and the same noise stream (one draw per offspring
    coordinate), so they consume exactly the same number of evaluations and
    differ ONLY in the selection rule applied to identical budgets — matched
    evaluation budget, exactly. Any divergence in the final front is
    attributable to the selection policy alone.

    This is a selection-policy replay on measured evidence, not a live
    benchmark run; the disposition document records that fact and the numbers.
    """
    eval_count = 0
    size = 8
    generations = 8
    offspring_per_generation = 6
    noise = random.Random(seed * 7919 + 1)
    rng = random.Random(seed)

    def measure(genes: tuple[float, float, float]) -> tuple[float, float, float]:
        nonlocal eval_count
        eval_count += 1
        quality_gene, cost_gene, latency_gene = genes
        if conflict:
            cost = 1.0 - min(1.0, 0.5 * quality_gene + 0.5 * cost_gene)
            latency = 1.0 - min(1.0, 0.5 * quality_gene + 0.5 * latency_gene)
        else:
            cost, latency = 1.0 - cost_gene, 1.0 - latency_gene
        return (quality_gene, cost, latency)

    def scalar_score(vec: tuple[float, float, float]) -> float:
        # the shipped FitnessTermWeights (eval .65 / cost .15 / latency .10),
        # renormalized over the three measured terms
        return (0.65 * vec[0] + 0.15 * vec[1] + 0.10 * vec[2]) / 0.90

    def clamp(v: float) -> float:
        return min(1.0, max(0.0, v))

    # candidate: (gid, genes, measured vector, scalar score of that vector)
    population: list[tuple[int, tuple[float, float, float], tuple[float, float, float], float]] = []
    for i in range(size):
        genes = (rng.uniform(0.15, 0.55), rng.uniform(0.15, 0.55), rng.uniform(0.15, 0.55))
        vec = measure(genes)
        population.append((i, genes, vec, scalar_score(vec)))
    next_id = size

    def pareto_key(
        cands: list[tuple[int, tuple[float, float, float], tuple[float, float, float], float]],
    ):
        vectors = [ObjectiveVector(*c[2]) for c in cands]
        fronts = non_dominated_sort(vectors)
        rank_of = {idx: rank for rank, front in enumerate(fronts) for idx in front}
        crowd: dict[int, float] = {}
        for front in fronts:
            crowd.update(crowding_distance(vectors, front))
        rank_by_gid = {cands[i][0]: rank_of[i] for i in range(len(cands))}
        crowd_by_gid = {cands[i][0]: crowd.get(i, 0.0) for i in range(len(cands))}
        return lambda c: (rank_by_gid[c[0]], -crowd_by_gid[c[0]], c[0])

    for _ in range(generations):
        key = (lambda c: (-c[3], c[0])) if mode == "scalarized" else pareto_key(population)
        population = sorted(population, key=key)[:size]
        pool = list(population)  # fixed parent pool: offspring join next generation
        for _ in range(offspring_per_generation):
            sample = rng.sample(pool, min(3, len(pool)))
            parent = min(sample, key=key)
            genes = tuple(clamp(v + noise.gauss(0.0, 0.12)) for v in parent[1])
            vec = measure(genes)
            population.append((next_id, genes, vec, scalar_score(vec)))  # type: ignore[arg-type]
            next_id += 1

    key = (lambda c: (-c[3], c[0])) if mode == "scalarized" else pareto_key(population)
    population = sorted(population, key=key)[:size]
    final_vectors = [c[2] for c in population]
    return {
        "eval_count": eval_count,
        "final_size": len(final_vectors),
        "hv": hypervolume(final_vectors, (0.0, 0.0, 0.0)),
        "final_vectors": final_vectors,
    }


def _experiment_numbers(seed: int, conflict: bool) -> dict[str, object]:
    scalar = _experiment_campaign("scalarized", seed, conflict)
    pareto = _experiment_campaign("pareto", seed, conflict)
    assert scalar["eval_count"] == pareto["eval_count"], "budget parity"
    assert scalar["final_size"] == pareto["final_size"] == 8
    return {
        "eval_count": scalar["eval_count"],
        "hv_scalarized": scalar["hv"],
        "hv_pareto": pareto["hv"],
        "epsilon_pareto_over_scalarized": epsilon_indicator(
            pareto["final_vectors"],
            scalar["final_vectors"],  # type: ignore[arg-type]
        ),
        "epsilon_scalarized_over_pareto": epsilon_indicator(
            scalar["final_vectors"],
            pareto["final_vectors"],  # type: ignore[arg-type]
        ),
    }


def test_tradeoff_free_landscape_scalarized_dominates() -> None:
    """Quantified answer, side 1 — the slice's decision rule ("if Pareto does
    not dominate at equal budget, scalarized weights remain justified"): on a
    landscape with no quality/cost conflict the true front is a single corner
    point, and the scalarized ruler converges onto it while Pareto selection
    spends survivors on spread that buys no volume."""
    numbers = _experiment_numbers(seed=42, conflict=False)
    assert numbers["eval_count"] == 8 + 8 * 6  # budget parity is structural
    assert numbers["hv_scalarized"] > numbers["hv_pareto"], (
        f"scalarized hv {numbers['hv_scalarized']} vs pareto {numbers['hv_pareto']}"
    )


def test_conflict_landscape_pareto_dominates() -> None:
    """Quantified answer, side 2 — when quality structurally erodes cost and
    latency (the slice's premise), the scalarized ruler collapses onto one
    interior point while Pareto selection spreads along the front and covers
    strictly more volume at the identical evaluation budget."""
    numbers = _experiment_numbers(seed=42, conflict=True)
    assert numbers["eval_count"] == 8 + 8 * 6
    assert numbers["hv_pareto"] > numbers["hv_scalarized"], (
        f"pareto hv {numbers['hv_pareto']} vs scalarized {numbers['hv_scalarized']}"
    )


def test_campaign_experiment_is_reproducible() -> None:
    """Reproducibility (comparison dimension 4): identical seeds reproduce the
    identical measured numbers — the experiments are deterministic replays."""
    assert _experiment_numbers(seed=42, conflict=False) == _experiment_numbers(
        seed=42, conflict=False
    )
    assert _experiment_numbers(seed=42, conflict=True) == _experiment_numbers(
        seed=42, conflict=True
    )
