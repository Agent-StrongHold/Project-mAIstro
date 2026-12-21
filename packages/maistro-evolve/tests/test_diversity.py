from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest

from maistro_evolve import diversity as diversity_mod
from maistro_evolve.diversity import (
    _euclidean,
    _new_id,
    _random_genome,
    emergency_spawn,
    population_diversity,
    trait_vector,
)
from maistro_evolve.types import DAGTopology, EvalWeights, NodeGenome, PipelineGenome


def _genome(name: str = "test", node_count: int = 1) -> PipelineGenome:
    nodes = [
        NodeGenome(
            id=f"n{i}",
            role="queen" if i == 0 else "worker",
            strategy="react",
            model="gpt-4",
            temperature=0.3,
            max_tokens=4096,
            system_prompt="test",
            max_tool_rounds=5,
        )
        for i in range(node_count)
    ]
    return PipelineGenome(
        id=f"g-{name}",
        name=name,
        topology=DAGTopology(
            nodes=nodes,
            edges=[],
            entry_node="n0",
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


def test_trait_vector_returns_zero_vector_for_genome_with_no_nodes() -> None:
    genome = _genome()
    genome.topology.nodes = []
    assert trait_vector(genome) == [0.0] * 8


def test_trait_vector_returns_eleven_dimensions_for_nonempty_genome() -> None:
    genome = _genome(node_count=2)
    vector = trait_vector(genome)
    assert len(vector) == 11


def test_population_diversity_returns_zero_for_empty_population() -> None:
    assert population_diversity([]) == 0.0


def test_population_diversity_returns_zero_for_single_genome_population() -> None:
    assert population_diversity([_genome("solo")]) == 0.0


def test_population_diversity_returns_average_pairwise_distance() -> None:
    a = _genome("a", node_count=1)
    b = _genome("b", node_count=3)
    diversity = population_diversity([a, b])
    assert diversity > 0.0


def test_emergency_spawn_returns_requested_count_of_fresh_genomes() -> None:
    spawned = emergency_spawn([], count=3)
    assert len(spawned) == 3
    assert all(g.fitness_score is None for g in spawned)
    assert all(g.parent_a_id is None for g in spawned)
    assert len({g.id for g in spawned}) == 3


class TestDiversityMutationContracts:
    """Comprehensive mutation contracts for trait_vector, _euclidean, population_diversity, and _random_genome."""

    def test_new_id_trait_vector_euclidean_and_population_diversity_exact_math(self) -> None:
        assert len(_new_id()) == 12

        # 3-node genome with varied temps, tokens, models, strategies (including unknown strategy to kill L45 AddNot!)
        nodes = [
            NodeGenome(
                id="n0",
                role="queen",
                strategy="react",
                model="gpt-4o",
                temperature=0.25,
                max_tokens=1024,
                system_prompt="p",
                max_tool_rounds=4,
            ),
            NodeGenome(
                id="n1",
                role="worker",
                strategy="plan_execute",
                model="claude-sonnet",
                temperature=0.75,
                max_tokens=3072,
                system_prompt="p",
                max_tool_rounds=4,
            ),
            NodeGenome(
                id="n2",
                role="scout",
                strategy="unknown_strat",
                model="gemini-pro",
                temperature=0.5,
                max_tokens=2048,
                system_prompt="p",
                max_tool_rounds=4,
            ),
        ]
        g = PipelineGenome(
            id="g-exact",
            name="exact",
            topology=DAGTopology(
                nodes=nodes,
                edges=[],
                entry_node="n0",
                max_cycles=17,
                beam_width=3,
                use_scout=True,
            ),
            eval_weights=EvalWeights(),
            created_at=datetime.now(UTC).isoformat(),
            updated_at=datetime.now(UTC).isoformat(),
        )

        expected_hashes = [
            int(hashlib.sha256(m.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
            for m in ("gpt-4o", "claude-sonnet", "gemini-pro")
        ]
        expected_vec = [
            3.0,
            (0.25 + 0.75 + 0.5) / 3.0,
            ((1024 + 3072 + 2048) / 3.0) / 16384.0,
            sum(expected_hashes) / 3.0,
            1.0 / 3.0,
            1.0 / 3.0,
            0.0,
            0.0,
            0.0,
            17.0 / 50.0,
            3.0 / 5.0,
        ]
        assert trait_vector(g) == pytest.approx(expected_vec, abs=1e-12)

        # _euclidean exact math + strict=True length mismatch
        assert _euclidean([1.0, 2.0], [4.0, 6.0]) == pytest.approx(5.0)
        with pytest.raises(ValueError):
            _euclidean([1.0], [1.0, 2.0])

        # population_diversity exact pairwise average across 3 genomes (kills L74, L77, L78, L80, L82, L83)
        g1 = _genome("a", node_count=1)
        g2 = _genome("b", node_count=2)
        g3 = _genome("c", node_count=4)
        v1, v2, v3 = trait_vector(g1), trait_vector(g2), trait_vector(g3)
        expected_div = (_euclidean(v1, v2) + _euclidean(v1, v3) + _euclidean(v2, v3)) / 3.0
        assert population_diversity([g1, g2, g3]) == pytest.approx(expected_div, abs=1e-12)

    def test_random_genome_exact_ranges_choices_edges_and_weight_rounding(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        randint_calls: list[tuple[int, int]] = []
        choice_calls: list[list[object]] = []
        uniform_calls: list[tuple[float, float]] = []

        def fake_randint(a: int, b: int) -> int:
            randint_calls.append((a, b))
            if (a, b) == (2, 6):
                return 4  # 4 nodes -> 3 edges (kills -2, &1, %1, >>1, ZeroIterationForLoop!)
            return a

        def fake_choice(seq: list[object]) -> object:
            choice_calls.append(list(seq))
            return seq[0]

        def fake_uniform(a: float, b: float) -> float:
            uniform_calls.append((a, b))
            return 0.12345  # round(..., 2) == 0.12 != 0.123 != 0.1

        random_calls: list[float] = []

        def fake_random() -> float:
            val = 0.11111 * ((len(random_calls) % 7) + 1)
            random_calls.append(val)
            return val

        monkeypatch.setattr(diversity_mod.random, "randint", fake_randint)
        monkeypatch.setattr(diversity_mod.random, "choice", fake_choice)
        monkeypatch.setattr(diversity_mod.random, "uniform", fake_uniform)
        monkeypatch.setattr(diversity_mod.random, "random", fake_random)
        monkeypatch.setattr(diversity_mod, "random_fixer_genome", lambda: None)

        g = _random_genome(models=["m-custom"])
        # Verify exact randint bounds: node_count=(2,6), 4x max_tool_rounds=(1,20), max_cycles=(1,50), beam_width=(1,5)
        assert randint_calls == [(2, 6), (1, 20), (1, 20), (1, 20), (1, 20), (1, 50), (1, 5)]
        # Verify exact max_tokens list and use_scout [True, False]
        assert [256, 512, 1024, 2048, 4096, 8192, 16384] in choice_calls
        assert [True, False] in choice_calls
        # Verify exact uniform bounds and 2-decimal temperature rounding
        assert uniform_calls == [(0.0, 1.0)] * 4
        assert all(n.temperature == 0.12 for n in g.topology.nodes)
        # Verify exact chain of 3 edges n0->n1->n2->n3 and entry_node == nodes[0].id
        nodes = g.topology.nodes
        assert len(nodes) == 4
        assert g.topology.entry_node == nodes[0].id
        assert [(e.from_node, e.to_node) for e in g.topology.edges] == [
            (nodes[0].id, nodes[1].id),
            (nodes[1].id, nodes[2].id),
            (nodes[2].id, nodes[3].id),
        ]
        # Verify exact 4-decimal normalized EvalWeights
        fields = list(EvalWeights.model_fields.keys())
        raw_vals = random_calls[-len(fields) :]
        raw_total = sum(raw_vals)
        for fname, rv in zip(fields, raw_vals, strict=True):
            assert getattr(g.eval_weights, fname) == round(rv / raw_total, 4)

        # Verify spawn-{6-hex} name length and generation=0 (kills L137 [:5]/[:7] and L143 generation=1/-1)
        assert g.name.startswith("spawn-") and len(g.name) == len("spawn-") + 6
        assert g.generation == 0

        # Verify fractional avg_max_tokens (kills L35 / -> //) and fractional population_diversity (kills L83 / -> //)
        g_frac_a = _genome("frac-a", node_count=2)
        g_frac_a.topology.nodes[0].max_tokens = 1001
        g_frac_a.topology.nodes[1].max_tokens = 1000
        # trait_vector[2] = avg_max_tokens / 16384.0: 1000.5 / 16384.0 != 1000 / 16384.0
        assert trait_vector(g_frac_a)[2] == pytest.approx(1000.5 / 16384.0, abs=1e-12)
        # population_diversity of two genomes with fractional distance (0.5 != 0.0)
        g_t1 = _genome("t1", node_count=1)
        g_t1.topology.nodes[0].temperature = 0.0
        g_t2 = _genome("t2", node_count=1)
        g_t2.topology.nodes[0].temperature = 0.5
        assert population_diversity([g_t1, g_t2]) == pytest.approx(0.5, abs=1e-12)
