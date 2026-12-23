"""Epic #911 slice E: novelty search and quality-diversity (MAP-Elites).

Covers the novelty/QD half of the slice on the same selection seam as the
Pareto machinery, plus the slice's pessimistic-evidence verification: the
missing-evidence credit (0.0, per #853) must hold under novelty/QD selection —
absent evidence is never rewarded, no matter how novel the behavior.

The cycle tests seed the global RNG because the pre-existing Elo battle
pairing (``_run_tournament_battles``) draws random pairs; seeding pins that
pairing so the assertions measure the QD machinery, not sampling luck.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime

import pytest

from maistro_evolve.cycle import EvolutionConfig, EvolutionCycle
from maistro_evolve.harness import EvalHarness
from maistro_evolve.novelty import (
    DEFAULT_MAP_ELITES_BINS,
    DEFAULT_NOVELTY_K,
    MAPElitesGrid,
    NoveltyArchive,
    behavior_descriptor,
    novelty_score,
)
from maistro_evolve.population import PopulationStore
from maistro_evolve.types import (
    DAGTopology,
    EvalResult,
    EvalWeights,
    NodeGenome,
    PipelineGenome,
)


def _genome(
    genome_id: str,
    *,
    node_count: int = 1,
    temperature: float = 0.3,
    max_cycles: int = 3,
) -> PipelineGenome:
    nodes = [
        NodeGenome(
            id=f"n{i}",
            role="queen" if i == 0 else "worker",
            strategy="react",
            model="gpt-4",
            temperature=temperature,
            max_tokens=4096,
            system_prompt="test",
            max_tool_rounds=5,
        )
        for i in range(node_count)
    ]
    return PipelineGenome(
        id=genome_id,
        name=genome_id,
        topology=DAGTopology(
            nodes=nodes,
            edges=[],
            entry_node="n0",
            max_cycles=max_cycles,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


# --------------------------------------------------------------------------
# novelty metric
# --------------------------------------------------------------------------


def test_novelty_score_empty_record_is_pessimistic_zero() -> None:
    # no recorded behavior: no measured novelty — absence of neighbors is not
    # rewarded as "infinitely novel"
    assert novelty_score((1.0, 2.0, 3.0), []) == 0.0


def test_novelty_score_is_mean_distance_to_k_nearest() -> None:
    recorded = [(0.0, 0.0, 0.0), (3.0, 0.0, 0.0), (10.0, 0.0, 0.0)]
    descriptor = (1.0, 0.0, 0.0)
    # distances 1, 2, 9 → k=2 → mean(1, 2) = 1.5
    assert novelty_score(descriptor, recorded, k=2) == pytest.approx(1.5)
    # k beyond the record size: mean over everything
    assert novelty_score(descriptor, recorded, k=10) == pytest.approx(4.0)


def test_novelty_score_default_k() -> None:
    assert DEFAULT_NOVELTY_K == 5
    recorded = [(float(i), 0.0, 0.0) for i in range(10)]
    assert novelty_score((0.0, 0.0, 0.0), recorded) == pytest.approx(2.0)


def test_behavior_descriptor_rounds_for_stability() -> None:
    genome = _genome("g", node_count=2, temperature=1 / 3)
    descriptor = behavior_descriptor(genome)
    assert len(descriptor) == 11
    assert all(v == round(v, 6) for v in descriptor)
    assert descriptor == behavior_descriptor(_genome("g2", node_count=2, temperature=1 / 3))


# --------------------------------------------------------------------------
# novelty archive
# --------------------------------------------------------------------------


def test_novelty_archive_excludes_self_but_counts_clones() -> None:
    archive = NoveltyArchive()
    archive.record("a", (1.0, 0.0, 0.0))
    archive.record("b", (1.0, 0.0, 0.0))  # a clone of a
    archive.record("c", (5.0, 0.0, 0.0))
    # scoring a: its own entry excluded, but clone b counts as distance 0 —
    # a duplicate is evidence of redundancy, not novelty. Nearest are b (0)
    # and c (4): mean 2.0.
    assert archive.novelty("a", (1.0, 0.0, 0.0)) == pytest.approx(2.0)
    # scoring d (fresh): nearest recorded are the two clones (0, 0) and c (4)
    assert archive.novelty("d", (1.0, 0.0, 0.0)) == pytest.approx(4.0 / 3.0)
    assert len(archive) == 3


def test_novelty_archive_record_is_idempotent_per_id() -> None:
    archive = NoveltyArchive()
    archive.record("a", (1.0, 0.0, 0.0))
    archive.record("a", (1.0, 0.0, 0.0))
    archive.record("a", (2.0, 0.0, 0.0))  # same id: first descriptor wins
    assert len(archive) == 1


def test_novelty_archive_counts_current_population() -> None:
    archive = NoveltyArchive()
    archive.record("a", (0.0, 0.0, 0.0))
    population = {"b": (2.0, 0.0, 0.0), "a": (0.0, 0.0, 0.0), "c": (4.0, 0.0, 0.0)}
    # a's own population entry excluded; neighbors b (2) and c (4) → mean 3
    assert archive.novelty("a", (0.0, 0.0, 0.0), population) == pytest.approx(3.0)


def test_novelty_archive_counts_neighbor_in_archive_and_population_once() -> None:
    """A survivor is in the campaign archive (recorded last cycle) AND in the
    current measured population. It is one neighbor, counted once: the kNN
    mean must not double-weight exactly the behaviors that already dominated
    the previous cycle."""
    archive = NoveltyArchive(k=3)
    archive.record("a", (1.0, 0.0, 0.0))
    archive.record("b", (10.0, 0.0, 0.0))
    population = {"a": (1.0, 0.0, 0.0), "b": (10.0, 0.0, 0.0), "c": (0.0, 0.0, 0.0)}
    # neighbors: a at distance 1, b at distance 10 — k=3 over two neighbors →
    # mean(1, 10) = 5.5. Counting the survivors twice would make the nearest-3
    # [1, 1, 10] → 4.0.
    score = archive.novelty("c", (0.0, 0.0, 0.0), population)
    assert score == pytest.approx(5.5)
    assert score != pytest.approx(4.0)
    # merging is by id, not by descriptor: a DISTINCT clone of a still counts
    # as its own (distance-1) neighbor → nearest-3 [1, 1, 10] → 4.0
    with_clone = {**population, "a-clone": (1.0, 0.0, 0.0)}
    assert archive.novelty("c", (0.0, 0.0, 0.0), with_clone) == pytest.approx(4.0)
    # the scored candidate is excluded from both sources once it is recorded
    archive.record("c", (0.0, 0.0, 0.0))
    assert archive.novelty("c", (0.0, 0.0, 0.0), population) == pytest.approx(5.5)


# --------------------------------------------------------------------------
# MAP-Elites grid
# --------------------------------------------------------------------------


def test_map_elites_strict_admission() -> None:
    grid = MAPElitesGrid((0, 8), bins=4)
    assert grid.record("weak", (0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5), 0.3)
    # equal quality never displaces (pessimism over churn)
    assert not grid.record("tie", (0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5), 0.3)
    # higher quality does
    assert grid.record("better", (0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5), 0.9)
    # missing-evidence quality (0.0) claims only an EMPTY cell — never the
    # measured elite's
    assert grid.record("unevaluated", (0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5), 0.0) is False
    assert grid.elites()[(0, 0)] == ("better", 0.9)


def test_map_elites_empty_cell_holds_missing_evidence_candidate() -> None:
    grid = MAPElitesGrid((0, 8), bins=4)
    # an unevaluated candidate CAN hold a cell nothing measured occupies
    assert grid.record("unevaluated", (0.0, 0.0), 0.0)
    assert grid.elites()[(0, 0)] == ("unevaluated", 0.0)
    # ...and a measured candidate displaces it immediately
    assert grid.record("measured", (0.0, 0.0), 0.5)
    assert grid.elites()[(0, 0)] == ("measured", 0.5)


def test_map_elites_cell_discretization_is_deterministic_and_clamped() -> None:
    grid = MAPElitesGrid((0, 8), bins=4)
    assert grid.cell_of((0.0,) * 11) == (0, 0)
    assert grid.cell_of((100.0,) * 11) == (3, 3)  # clamped to the grid
    assert grid.cell_of((6.0, 0, 0, 0, 0, 0, 0, 0, 6.0)) == (2, 2)
    assert grid.cell_of((6.0, 0, 0, 0, 0, 0, 0, 0, 6.0)) == grid.cell_of(
        (6.0, 0, 0, 0, 0, 0, 0, 0, 6.0)
    )


def test_map_elites_rejects_bad_configuration() -> None:
    with pytest.raises(ValueError, match="exactly 2"):
        MAPElitesGrid((0,))
    with pytest.raises(ValueError, match="at least 2"):
        MAPElitesGrid((0, 8), bins=1)
    assert DEFAULT_MAP_ELITES_BINS == 4


# --------------------------------------------------------------------------
# cycle integration: quality_diversity mode
# --------------------------------------------------------------------------


def _table_harness(scores: dict[str, float]) -> EvalHarness:
    harness = EvalHarness()
    harness._benchmarks.clear()

    async def runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return EvalResult(
            benchmark="b1",
            score=scores.get(genome.id, 0.0),
            cost_usd=0.0,
            duration_seconds=0.0,
            samples_evaluated=1,
            metadata={"fidelity": "proxy"},
        )

    harness.register_benchmark("b1", runner)
    return harness


_QD_CONFIG = EvolutionConfig(
    target_benchmarks=["b1"],
    population_size=4,
    cull_pct=0.25,
    eval_batch_size=5,
    self_improve=False,
    retrodiction="off",
    producer_attribution=False,
    selection_mode="quality_diversity",
)


async def test_qd_mode_stamps_novelty_and_elites() -> None:
    random.seed(11)
    scores = {"a": 0.9, "b": 0.8, "c": 0.7}
    population = PopulationStore()
    genomes = {}
    for gid, score in scores.items():
        g = _genome(gid, node_count=1 + "abc".index(gid))
        g.eval_scores = {"b1": score}
        population.add(g)
        genomes[gid] = g

    cycle = EvolutionCycle(harness=_table_harness(scores))
    await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)

    assert len(cycle.selection_reports) == 1
    report = cycle.selection_reports[0]
    assert report.selection_mode == "quality_diversity"
    assert report.measured_count == 3
    assert report.novelty_pool_size >= 3  # the campaign record keeps behaviors
    assert report.qd_elites, "MAP-Elites grid must have elites"
    # a dominates b dominates c (identical structures): front = {a}
    assert report.front_ids == ["a"]
    for gid in ("a", "b"):
        assert "pareto_rank" in genomes[gid].harness_params


async def test_qd_novelty_counts_survivors_once_across_cycles() -> None:
    """Cycle 2 scores a fresh candidate against the campaign archive (cycle
    1's record) plus the current measured population. Survivors of cycle 1
    sit in BOTH; each must count as one kNN neighbor. Double-counting them
    would bias novelty toward exactly the behaviors that already won the
    previous cycle — the opposite of the escape-from-local-optima the slice
    asks the archive for."""
    random.seed(22)
    scores = {"a": 0.9, "b": 0.8, "c": 0.7}
    population = PopulationStore()
    genomes: dict[str, PipelineGenome] = {}
    for gid, score in scores.items():
        g = _genome(gid, node_count=1 + "abc".index(gid))
        g.eval_scores = {"b1": score}
        population.add(g)
        genomes[gid] = g

    cycle = EvolutionCycle(harness=_table_harness(scores))
    await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)
    assert len(cycle._novelty_archive) == 3  # cycle 1 recorded every measured candidate
    survivors = {g.id for g in population.list_all() if g.id in scores}
    assert 0 < len(survivors) < 3, "fixture: the cull must leave a strict subset alive"

    # cycle 2: a fresh, structurally different candidate joins the survivors
    fresh = _genome("fresh", node_count=6, temperature=0.9, max_cycles=40)
    fresh.eval_scores = {"b1": 0.6}
    population.add(fresh)
    genomes["fresh"] = fresh
    scores["fresh"] = 0.6  # the table harness reads scores at call time
    await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)

    assert "fresh" in cycle._pareto_rank  # measured and gate-passing this cycle
    # descriptors are a pure function of the genome objects (culled or not)
    descriptor = {gid: behavior_descriptor(g) for gid, g in genomes.items()}
    recorded = [descriptor[gid] for gid in sorted(scores) if gid != "fresh"]
    once = novelty_score(descriptor["fresh"], recorded, DEFAULT_NOVELTY_K)
    twice = novelty_score(
        descriptor["fresh"],
        recorded + [descriptor[gid] for gid in sorted(survivors)],
        DEFAULT_NOVELTY_K,
    )
    assert once != twice, "fixture must discriminate once- from twice-counted neighbors"
    assert cycle._novelty_by_id["fresh"] == pytest.approx(once)
    assert fresh.harness_params["novelty"] == round(once, 6)


async def test_qd_novelty_separates_structurally_diverse_candidates() -> None:
    random.seed(12)
    population = PopulationStore()
    clustered = _genome("clustered", node_count=1)
    clustered.eval_scores = {"b1": 0.9}
    far = _genome("far", node_count=6, temperature=0.9, max_cycles=40)
    far.eval_scores = {"b1": 0.6}
    population.add(clustered)
    population.add(far)

    harness = _table_harness({"clustered": 0.9, "far": 0.6})
    cycle = EvolutionCycle(harness=harness)
    await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)

    report = cycle.selection_reports[0]
    assert report.measured_count == 2
    # the MAP-Elites grid put them in different cells (different structures)
    assert len(report.qd_elites) >= 2


async def test_qd_never_rewards_absent_evidence() -> None:
    """A candidate with maximal structural novelty but NO evaluation evidence:
    excluded from the measured set, unranked, unstamped, no elite — novelty
    must not reward absent evidence (#853 carried into the QD seam)."""
    random.seed(13)
    scores = {"a": 0.9, "b": 0.8}
    population = PopulationStore()
    for gid, score in scores.items():
        g = _genome(gid, node_count=1)
        g.eval_scores = {"b1": score}
        population.add(g)
    unevaluated = _genome("novel-but-unevaluated", node_count=6, temperature=0.99, max_cycles=40)
    population.add(unevaluated)

    cycle = EvolutionCycle(harness=_table_harness(scores))
    evolved = await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)

    report = cycle.selection_reports[0]
    assert report.measured_count == 2
    assert "novel-but-unevaluated" not in report.front_ids
    assert "novel-but-unevaluated" not in report.protected_ids
    assert "novel-but-unevaluated" not in set(report.qd_elites.values())
    # whether it survived the cull or not, it carries no ranking stamps
    live = [g for g in evolved.list_all() if g.id == "novel-but-unevaluated"]
    for genome in live:
        assert "pareto_rank" not in genome.harness_params
        assert "novelty" not in genome.harness_params
    # and it was never a parent of anything bred this cycle
    for genome in evolved.list_all():
        assert genome.parent_a_id != "novel-but-unevaluated"
        assert genome.parent_b_id != "novel-but-unevaluated"


async def test_qd_gated_out_candidate_excluded_by_constraint() -> None:
    """The hard gate is a constraint, not a tradeable dimension: a candidate
    that scored (measured!) but fails the gate never reaches the front."""
    random.seed(14)
    population = PopulationStore()
    good = _genome("good", node_count=1)
    good.eval_scores = {"b1": 0.9}
    population.add(good)
    gated = _genome("gated", node_count=2)
    gated.eval_scores = {"b1": 0.0}  # measured zero-quality: total failure
    population.add(gated)

    cycle = EvolutionCycle(harness=_table_harness({"good": 0.9, "gated": 0.0}))
    evolved = await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)

    report = cycle.selection_reports[0]
    assert report.measured_count == 1  # gated is disqualified, not scored 0
    assert report.front_ids == ["good"]
    live = [g for g in evolved.list_all() if g.id == "gated"]
    for genome in live:
        assert "pareto_rank" not in genome.harness_params


async def test_missing_evidence_credit_holds_under_qd_front() -> None:
    """Two measured candidates with identical quality: one recorded its cost,
    one never did. The front must rank the recorded one first on the cost
    dimension — the missing measurement scores the pessimistic 0.0 credit and
    never out-scores the real observation."""
    random.seed(15)
    population = PopulationStore()
    measured = _genome("cost-measured", node_count=1)
    measured.eval_scores = {"b1": 0.8}
    measured.harness_params["total_cost_usd"] = 1.0
    measured.harness_params["avg_latency_seconds"] = 1.0
    unmeasured = _genome("cost-missing", node_count=1, temperature=0.31)
    unmeasured.eval_scores = {"b1": 0.8}
    # no total_cost_usd / avg_latency_seconds at all
    population.add(measured)
    population.add(unmeasured)

    harness = _table_harness({"cost-measured": 0.8, "cost-missing": 0.8})
    cycle = EvolutionCycle(harness=harness)
    await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)

    report = cycle.selection_reports[0]
    # equal quality, strictly worse cost+latency: the missing-evidence
    # candidate is DOMINATED, not co-front — pessimism made visible
    assert report.front_size == 1
    assert report.front_ids == ["cost-measured"]
    # the front table must show the missing evidence at the pessimistic 0.0,
    # not a phantom 1.0 efficiency
    cost_missing_rows = [line for line in report.front_table.splitlines() if "cost-missing" in line]
    cost_measured_rows = [
        line for line in report.front_table.splitlines() if "cost-measured" in line
    ]
    assert len(cost_missing_rows) == 1 and len(cost_measured_rows) == 1
    assert "0.0000" in cost_missing_rows[0]
    assert "0.5000" in cost_measured_rows[0]


async def test_qd_parent_draw_never_selects_unevaluated_genome() -> None:
    """The parent seam is evidence-gated: children bred under QD selection
    descend only from measured, gate-passing candidates."""
    random.seed(16)
    scores = {"a": 0.9, "b": 0.8, "c": 0.7}
    population = PopulationStore()
    for gid, score in scores.items():
        g = _genome(gid, node_count=1)
        g.eval_scores = {"b1": score}
        population.add(g)
    unevaluated = _genome("novel-but-unevaluated", node_count=6, temperature=0.99, max_cycles=40)
    population.add(unevaluated)

    harness = _table_harness(scores)
    cycle = EvolutionCycle(harness=harness)
    evolved = await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)

    child_parents = {
        (g.parent_a_id, g.parent_b_id) for g in evolved.list_all() if g.parent_a_id is not None
    }
    assert child_parents, "breeding must produce children"
    for parents in child_parents:
        for parent_id in parents:
            if parent_id is not None:
                assert parent_id != "novel-but-unevaluated"


async def test_qd_campaign_deterministic_across_seeded_runs() -> None:
    """Reproducibility (comparison dimension 4): identical populations, tables
    and RNG seed produce identical selection reports — the QD machinery is a
    deterministic function of the evidence, not of sampling luck."""
    summaries: list[dict[str, object]] = []
    for seed in (21, 21):
        random.seed(seed)
        scores = {"a": 0.9, "b": 0.8, "c": 0.7}
        population = PopulationStore()
        for gid, score in scores.items():
            g = _genome(gid, node_count=1 + "abc".index(gid))
            g.eval_scores = {"b1": score}
            population.add(g)
        cycle = EvolutionCycle(harness=_table_harness(scores))
        await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)
        report = cycle.selection_reports[0]
        summaries.append(
            {
                "front_ids": report.front_ids,
                "protected_ids": report.protected_ids,
                "qd_elites": report.qd_elites,
                "front_table": report.front_table,
                "front_scatter": report.front_scatter,
                "hv_pareto_set": report.hv_pareto_set,
                "hv_scalarized_set": report.hv_scalarized_set,
            }
        )
    assert summaries[0] == summaries[1]


async def test_map_elites_grid_rebuilt_when_config_changes() -> None:
    random.seed(17)
    scores = {"a": 0.9, "b": 0.8}
    population = PopulationStore()
    for gid, score in scores.items():
        g = _genome(gid, node_count=1)
        g.eval_scores = {"b1": score}
        population.add(g)

    harness = _table_harness(scores)
    cycle = EvolutionCycle(harness=harness)
    await cycle.run_cycle(population, llm_call=None, config=_QD_CONFIG)
    assert cycle._qd_grid_bins == _QD_CONFIG.qd_bins

    config_b = _QD_CONFIG.model_copy(update={"qd_bins": 8})
    await cycle.run_cycle(population, llm_call=None, config=config_b)
    assert cycle._qd_grid_bins == 8


async def test_qd_rejects_out_of_range_behavior_dims() -> None:
    random.seed(18)
    population = PopulationStore()
    g = _genome("a", node_count=1)
    g.eval_scores = {"b1": 0.9}
    population.add(g)

    harness = _table_harness({"a": 0.9})
    cycle = EvolutionCycle(harness=harness)
    bad_config = _QD_CONFIG.model_copy(update={"qd_behavior_dims": (0, 99)})
    with pytest.raises(ValueError, match="trait-vector dims"):
        await cycle.run_cycle(population, llm_call=None, config=bad_config)


async def test_scalarized_mode_stays_novelty_free() -> None:
    random.seed(19)
    scores = {"a": 0.9, "b": 0.8}
    population = PopulationStore()
    for gid, score in scores.items():
        g = _genome(gid, node_count=1)
        g.eval_scores = {"b1": score}
        population.add(g)
    cycle = EvolutionCycle(harness=_table_harness(scores))
    config = _QD_CONFIG.model_copy(update={"selection_mode": "scalarized"})
    await cycle.run_cycle(population, llm_call=None, config=config)
    assert cycle.selection_reports == []
    assert len(cycle._novelty_archive) == 0
    for genome in population.list_all():
        assert "novelty" not in genome.harness_params
        assert "pareto_rank" not in genome.harness_params
