"""M4-A8 producer attribution (#115): candidate lineage records the
generator/mutation/prompt/search operator that produced it (identity +
version), evaluation results credit those producers in an append-only ledger
without rewriting candidate history, productive operators can be favored with
a diversity-preserving exploration floor, negative credit is retained for
repeated regressions/failures, and attribution is auditable and scoped to
comparable evaluation contexts."""

from __future__ import annotations

import inspect
import random
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from maistro_evolve.attribution import (
    ATTRIBUTION_SCHEMA_VERSION,
    PRODUCER_VERSIONS,
    CandidateOrigin,
    CreditEvent,
    EvalContext,
    ProducerIdentity,
    ProducerKind,
    ProducerLedger,
    ProducerStats,
    producer_identity,
    stamp_origin,
)
from maistro_evolve.crossover import crossover, crossover_and_mutate
from maistro_evolve.cycle import EvolutionConfig, EvolutionCycle
from maistro_evolve.harness import EvalHarness
from maistro_evolve.hyper_mutator import spawn_fixer_challenger
from maistro_evolve.mutate import (
    MUTATION_OPERATOR_NAMES,
    mutate_all,
    mutate_node,
    mutate_prompt,
    mutate_selected,
    mutate_topology,
)
from maistro_evolve.population import PopulationStore
from maistro_evolve.reflect import spawn_challenger
from maistro_evolve.types import (
    DAGTopology,
    EvalResult,
    EvalWeights,
    NodeGenome,
    PipelineGenome,
)

_REAL_CONTEXT = EvalContext(fidelity="real", benchmarks=("ifeval",), scope="run-1")


def _genome(name: str = "base", *, fixer: bool = False) -> PipelineGenome:
    node = NodeGenome(
        id="q1",
        role="queen",
        strategy="react",
        model="gpt-4",
        temperature=0.3,
        max_tokens=4096,
        system_prompt="test prompt.",
        max_tool_rounds=5,
    )
    if fixer:
        from maistro_evolve.fixer_genome import FixerGenome

        node.fixer = FixerGenome()
    return PipelineGenome(
        id=f"g-{name}",
        name=name,
        topology=DAGTopology(
            nodes=[node],
            edges=[],
            entry_node="q1",
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        eval_scores={"proxy_ifeval": 0.5},
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


# --------------------------------------------------------------------------
# AC1: candidate lineage records generator/operator identity and version
# --------------------------------------------------------------------------


class TestOriginStamping:
    @pytest.mark.parametrize(
        ("operator", "producer_name"),
        [
            (mutate_topology, "mutate_topology"),
            (mutate_node, "mutate_node"),
            (mutate_prompt, "mutate_prompt"),
        ],
    )
    def test_mutation_children_record_operator_identity_and_version(
        self, operator, producer_name
    ) -> None:
        genome = _genome()
        child = operator(genome, 1.0)
        assert child.origin is not None
        assert child.origin.producer.kind is ProducerKind.MUTATION_OPERATOR
        assert child.origin.producer.name == producer_name
        assert child.origin.producer.version == PRODUCER_VERSIONS[producer_name]
        assert child.origin.parents == (genome.id,)
        assert child.origin.chain == (child.origin.producer.key(),)
        # Credit baseline: the parent's stored scores at production time.
        assert child.origin.baseline_scores == {"proxy_ifeval": 0.5}

    def test_unregistered_producer_fails_closed(self) -> None:
        with pytest.raises(KeyError, match="not registered"):
            producer_identity("operator_nobody_registered", ProducerKind.MUTATION_OPERATOR)

    def test_origin_context_is_recorded(self) -> None:
        child = mutate_prompt(_genome(), 1.0, origin_context=_REAL_CONTEXT)
        assert child.origin is not None
        assert child.origin.context == _REAL_CONTEXT

    def test_mutate_all_stamps_composite_origin(self) -> None:
        child = mutate_all(_genome(), 0.3)
        assert child.name.endswith("-all-mut")
        assert child.origin is not None
        assert child.origin.producer.name == "mutate_all"
        for component in MUTATION_OPERATOR_NAMES:
            assert component in (child.origin.note or "")

    def test_crossover_child_records_generator_origin(self) -> None:
        a, b = _genome("a"), _genome("b")
        a.eval_scores = {"proxy_ifeval": 0.4}
        b.eval_scores = {"proxy_ifeval": 0.7}
        child = crossover(a, b)
        assert child.origin is not None
        assert child.origin.producer.kind is ProducerKind.GENERATOR
        assert child.origin.producer.name == "crossover"
        assert child.origin.parents == (a.id, b.id)
        # Baseline is the better parent's stored score: beating it is what
        # earns crossover positive credit.
        assert child.origin.baseline_scores == {"proxy_ifeval": 0.7}

    def test_crossover_and_mutate_records_chain_and_upstream(self) -> None:
        a, b = _genome("a"), _genome("b")
        child = crossover_and_mutate(a, b, 0.3)
        assert child.origin is not None
        assert child.origin.producer.name == "mutate_all"
        assert child.origin.upstream == (a.id, b.id)
        assert child.origin.chain == (
            producer_identity("crossover", ProducerKind.GENERATOR).key(),
            child.origin.producer.key(),
        )

    def test_mutate_selected_records_applied_subset(self) -> None:
        child = mutate_selected(_genome(), 0.5, operators=("mutate_prompt", "mutate_node"))
        assert child.name.endswith("-sel-prompt-node-mut")
        assert child.origin is not None
        assert child.origin.producer.name == "mutate_selected"
        assert child.origin.note == "components: mutate_prompt, mutate_node"

    def test_mutate_selected_rejects_unknown_operator(self) -> None:
        with pytest.raises(ValueError, match="unknown mutation operator"):
            mutate_selected(_genome(), 0.5, operators=("mutate_prompt", "mutate_soul"))

    def test_mutate_selected_rejects_empty_subset(self) -> None:
        with pytest.raises(ValueError, match="at least one operator"):
            mutate_selected(_genome(), 0.5, operators=[])

    def test_reflect_challenger_records_prompt_operator(self) -> None:
        child = spawn_challenger(_genome(), "q1", "new and improved prompt.")
        assert child.origin is not None
        assert child.origin.producer.kind is ProducerKind.PROMPT_OPERATOR
        assert child.origin.producer.name == "reflective_improve"
        assert child.origin.parents == (_genome.__name__ and "g-base",)

    def test_hyper_challenger_records_search_operator(self) -> None:
        child = spawn_fixer_challenger(
            _genome(fixer=True), _genome(fixer=True).topology.nodes[0].fixer
        )
        assert child.origin is not None
        assert child.origin.producer.kind is ProducerKind.SEARCH_OPERATOR
        assert child.origin.producer.name == "hyper_mutator"

    def test_stamp_origin_is_once_only(self) -> None:
        genome = _genome()
        origin = CandidateOrigin(producer=producer_identity("seed", ProducerKind.GENERATOR))
        stamped = stamp_origin(genome, origin)
        assert stamped.origin == origin
        # Idempotent restamp with the equal origin is a no-op.
        assert stamp_origin(stamped, origin) is stamped
        # Rewriting with a different origin is refused.
        with pytest.raises(ValueError, match="never rewritten"):
            stamp_origin(stamped, CandidateOrigin(producer=origin.producer, note="different"))

    def test_schema_version_declared(self) -> None:
        assert ATTRIBUTION_SCHEMA_VERSION == "1"

    def test_origin_survives_persistence_roundtrip(self, tmp_path) -> None:
        store = PopulationStore(tmp_path / "pop.db")
        child = mutate_prompt(_genome(), 1.0, origin_context=_REAL_CONTEXT)
        store.add(child)
        loaded = store.get(child.id)
        assert loaded is not None
        assert loaded.origin == child.origin


# --------------------------------------------------------------------------
# AC1 seam (M4-A6 x M4-A8 reconciliation): every produced candidate carries
# BOTH lineage records — the archive's CandidateProvenance (the promotion
# gate's complete_provenance contract) AND the attribution system's frozen
# CandidateOrigin (the credit ledger's identity) — and neither stamp may
# displace the other.
# --------------------------------------------------------------------------


class TestDualStampSeam:
    @staticmethod
    def _stamped(name: str) -> PipelineGenome:
        # Population members carry an M4-A6 seed record (the admission gate
        # requires it); children inherit the objective from the primary parent.
        from maistro_evolve.archive import OperatorKind, stamp_provenance

        return stamp_provenance(
            _genome(name), parents=[], operator=OperatorKind.SEED, objective="obj"
        )

    def test_composite_child_carries_complete_provenance_and_origin(self) -> None:
        from maistro_evolve.archive import complete_provenance

        a, b = self._stamped("a"), self._stamped("b")
        child = crossover_and_mutate(a, b, 0.3)
        # M4-A6 record is complete for the promotion gate and names the two
        # STORED parents (traversable lineage, not the transient intermediates).
        prov = complete_provenance(child)
        assert prov.operator == "crossover"
        assert prov.parents == [a.id, b.id]
        assert prov.objective == "obj"
        assert child.parent_a_id == a.id and child.parent_b_id == b.id
        # M4-A8 record is present alongside it, unchanged by the provenance
        # stamping: the composite mutation producer with the crossover chain.
        assert child.origin is not None
        assert child.origin.producer.name == "mutate_all"
        assert child.origin.upstream == (a.id, b.id)

    def test_mutate_selected_child_is_promotion_gate_complete(self) -> None:
        from maistro_evolve.archive import complete_provenance

        parent = self._stamped("p")
        child = mutate_selected(parent, 0.5, operators=("mutate_prompt", "mutate_node"))
        prov = complete_provenance(child)
        assert prov.operator == "all_mutation"
        assert prov.parents == [parent.id]
        assert "mutate_prompt" in prov.detail and "mutate_node" in prov.detail
        assert child.origin is not None
        assert child.origin.producer.name == "mutate_selected"

    def test_plain_crossover_carries_both_records(self) -> None:
        from maistro_evolve.archive import complete_provenance

        a, b = self._stamped("a"), self._stamped("b")
        child = crossover(a, b)
        prov = complete_provenance(child)
        assert prov.operator == "crossover"
        assert prov.parents == [a.id, b.id]
        assert child.origin is not None
        assert child.origin.producer.name == "crossover"
        assert child.origin.parents == (a.id, b.id)


# --------------------------------------------------------------------------
# AC2: evaluation results update producer statistics without rewriting
# candidate history
# --------------------------------------------------------------------------


class TestCredit:
    def _ledger_with_child(self) -> tuple[ProducerLedger, PipelineGenome]:
        ledger = ProducerLedger()
        child = mutate_prompt(_genome(), 1.0)
        ledger.register_candidate(child)
        return ledger, child

    def test_credit_classification_and_stats(self) -> None:
        ledger, child = self._ledger_with_child()
        context = EvalContext.from_harness(EvalHarness(), ["proxy_ifeval"])
        # Baseline is 0.5 → 0.7 improves, 0.3 regresses, 0.5 is neutral.
        assert ledger.credit(child, "proxy_ifeval", 0.7, context=context).outcome == "improvement"
        assert ledger.credit(child, "proxy_ifeval", 0.3, context=context).outcome == "regression"
        assert ledger.credit(child, "proxy_ifeval", 0.5, context=context).outcome == "neutral"
        stats = ledger.stats(
            producer_identity("mutate_prompt", ProducerKind.MUTATION_OPERATOR), context.key()
        )
        assert stats is not None
        assert (stats.attempts, stats.improvements, stats.regressions, stats.neutral) == (
            3,
            1,
            1,
            1,
        )
        assert stats.total_delta == pytest.approx(0.0)
        assert stats.last_delta == 0.0

    def test_credit_without_baseline_is_neutral_without_delta(self) -> None:
        ledger = ProducerLedger()
        child = mutate_prompt(_genome(), 1.0)
        child.origin = child.origin.model_copy(update={"baseline_scores": {}})
        ledger.register_candidate(child)
        event = ledger.credit(child, "proxy_bfcl", 0.9, context=EvalContext())
        assert event is not None
        assert event.outcome == "neutral"
        assert event.delta is None and event.baseline is None

    def test_credit_does_not_rewrite_candidate_history(self) -> None:
        ledger, child = self._ledger_with_child()
        context = EvalContext()
        origin_before = child.origin
        parents_before = (child.parent_a_id, child.parent_b_id)
        id_before = child.id
        for score in (0.9, 0.1, 0.5, 0.8):
            ledger.credit(child, "proxy_ifeval", score, context=context)
        # The candidate's own history is untouched by crediting.
        assert child.origin == origin_before
        assert (child.parent_a_id, child.parent_b_id) == parents_before
        assert child.id == id_before
        # The ledger side is append-only with strict sequence numbers.
        sequences = [e.sequence for e in ledger.events]
        assert sequences == [1, 2, 3, 4]
        assert all(isinstance(e, CreditEvent) for e in ledger.events)

    def test_credit_unknown_candidate_is_ignored(self) -> None:
        ledger = ProducerLedger()
        seed = _genome("seed")
        seed.origin = None
        assert ledger.credit(seed, "proxy_ifeval", 0.9, context=EvalContext()) is None
        assert ledger.events == ()

    def test_rewrite_registration_refused(self) -> None:
        ledger, child = self._ledger_with_child()
        assert ledger.register_candidate(child) is not None  # idempotent
        impostor = child.model_copy(update={"id": child.id})
        assert impostor.origin is not None
        rewritten = impostor.model_copy(
            update={"origin": impostor.origin.model_copy(update={"note": "forged"})}
        )
        with pytest.raises(ValueError, match="cannot be rewritten"):
            ledger.register_candidate(rewritten)

    def test_cycle_evaluation_credits_producer(self) -> None:
        harness = EvalHarness()
        harness._benchmarks.clear()

        async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
            return EvalResult(benchmark="proxy_ifeval", score=0.9, samples_evaluated=1)

        harness.register_benchmark("proxy_ifeval", fake_runner)
        cycle = EvolutionCycle(harness=harness)
        store = PopulationStore()
        parent = _genome("parent")
        store.add(parent)
        child = mutate_prompt(parent, 1.0)  # baseline 0.5 → 0.9 is an improvement
        store.add(child)
        config = EvolutionConfig(
            target_benchmarks=["proxy_ifeval"],
            eval_batch_size=5,
            cull_pct=0.0,
            reconfirm_per_cycle=0,  # one verified sample per genome: pure first-eval credit
        )
        import asyncio

        asyncio.run(cycle.run_cycle(store, llm_call=None, config=config))
        producer = producer_identity("mutate_prompt", ProducerKind.MUTATION_OPERATOR)
        stats = cycle.ledger.stats(producer, cycle._eval_context(config).key())
        assert stats is not None
        assert stats.improvements == 1
        # The unattributable seed parent produced no credit events.
        assert len(cycle.ledger.events) == 1
        assert cycle.ledger.events[0].candidate_id == child.id

    def test_cycle_reconfirmation_also_credits_producer(self) -> None:
        """#854 reconfirmation shares the M4-A8 crediting path: every fresh
        verified sample of a candidate is additional evidence about the
        producer that built it, APPENDED to the ledger — attempts accumulate,
        candidate history is never rewritten."""
        harness = EvalHarness()
        harness._benchmarks.clear()

        async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
            return EvalResult(benchmark="proxy_ifeval", score=0.9, samples_evaluated=1)

        harness.register_benchmark("proxy_ifeval", fake_runner)
        cycle = EvolutionCycle(harness=harness)
        store = PopulationStore()
        parent = _genome("parent")
        store.add(parent)
        child = mutate_prompt(parent, 1.0)  # baseline 0.5 → 0.9 is an improvement
        store.add(child)
        config = EvolutionConfig(
            target_benchmarks=["proxy_ifeval"],
            eval_batch_size=5,
            cull_pct=0.0,
            reconfirm_per_cycle=2,  # default policy: re-sample weakest/oldest evidence
        )
        import asyncio

        asyncio.run(cycle.run_cycle(store, llm_call=None, config=config))
        producer = producer_identity("mutate_prompt", ProducerKind.MUTATION_OPERATOR)
        stats = cycle.ledger.stats(producer, cycle._eval_context(config).key())
        assert stats is not None
        # First eval + one #854 reconfirmation of the child: two appended
        # credit events for the same producer and candidate. (The reconfirmed
        # seed parent stays unattributable and emits nothing.)
        assert stats.attempts == 2
        assert stats.improvements == 2
        assert [e.candidate_id for e in cycle.ledger.events] == [child.id, child.id]

    def test_cycle_attribution_disabled_records_nothing(self) -> None:
        harness = EvalHarness()
        harness._benchmarks.clear()

        async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
            return EvalResult(benchmark="proxy_ifeval", score=0.9, samples_evaluated=1)

        harness.register_benchmark("proxy_ifeval", fake_runner)
        cycle = EvolutionCycle(harness=harness)
        store = PopulationStore()
        store.add(mutate_prompt(_genome("parent"), 1.0))
        config = EvolutionConfig(
            target_benchmarks=["proxy_ifeval"],
            eval_batch_size=5,
            cull_pct=0.0,
            producer_attribution=False,
        )
        import asyncio

        asyncio.run(cycle.run_cycle(store, llm_call=None, config=config))
        assert cycle.ledger.events == ()


# --------------------------------------------------------------------------
# AC3: productive operators favored while preserving diversity
# --------------------------------------------------------------------------


class TestOperatorFavoring:
    def _context(self) -> EvalContext:
        return EvalContext.from_harness(EvalHarness(), ["proxy_ifeval"])

    def test_productive_operator_outranks_unproductive(self) -> None:
        ledger = ProducerLedger()
        context_key = self._context().key()
        bad = producer_identity("mutate_topology", ProducerKind.MUTATION_OPERATOR)
        for _ in range(5):
            ledger.credit_rejected_proposal(
                bad, self._context(), "proxy_ifeval", baseline=0.9, score=0.1
            )
        child = mutate_prompt(_genome(), 1.0)
        ledger.register_candidate(child)
        for _ in range(5):
            ledger.credit(child, "proxy_ifeval", 0.9, context=self._context())
        weights = ledger.operator_weights(
            MUTATION_OPERATOR_NAMES, context_key, kind=ProducerKind.MUTATION_OPERATOR
        )
        assert weights["mutate_prompt"] > weights["mutate_topology"]
        # Untried operators get the neutral prior, not a zero weight.
        assert weights["mutate_node"] > 0.0

    def test_exploration_floor_preserves_diversity(self) -> None:
        ledger = ProducerLedger(exploration_floor=0.4)
        context_key = self._context().key()
        child = mutate_prompt(_genome(), 1.0)
        ledger.register_candidate(child)
        for _ in range(50):
            ledger.credit(child, "proxy_ifeval", 1.0, context=self._context())
        weights = ledger.operator_weights(
            MUTATION_OPERATOR_NAMES, context_key, kind=ProducerKind.MUTATION_OPERATOR
        )
        per_name_floor = 0.4 / len(MUTATION_OPERATOR_NAMES)
        for name in MUTATION_OPERATOR_NAMES:
            assert weights[name] >= per_name_floor - 1e-9
        # Even the dominant operator cannot take more than the floored share.
        assert weights["mutate_prompt"] <= 1.0 - 0.4 + per_name_floor + 1e-9

    def test_select_operator_randomizes_within_weights(self) -> None:
        ledger = ProducerLedger(exploration_floor=0.4)
        context_key = self._context().key()
        child = mutate_prompt(_genome(), 1.0)
        ledger.register_candidate(child)
        for _ in range(20):
            ledger.credit(child, "proxy_ifeval", 1.0, context=self._context())
        rng = random.Random(7)
        picks = {
            ledger.select_operator(
                MUTATION_OPERATOR_NAMES,
                context_key,
                kind=ProducerKind.MUTATION_OPERATOR,
                rng=rng,
            )
            for _ in range(200)
        }
        # Diversity preserved: the floored mass keeps every operator reachable.
        assert picks == set(MUTATION_OPERATOR_NAMES)

    def test_repeated_regressor_demoted_but_never_zero(self) -> None:
        ledger = ProducerLedger(repeated_regression_limit=3)
        context = self._context()
        bad = producer_identity("mutate_topology", ProducerKind.MUTATION_OPERATOR)
        for _ in range(3):
            ledger.credit_rejected_proposal(bad, context, "proxy_ifeval", 0.9, 0.1)
        assert ledger.is_repeated_regressor(bad, context.key())
        weights = ledger.operator_weights(
            ("mutate_prompt", "mutate_topology"), context.key(), kind=ProducerKind.MUTATION_OPERATOR
        )
        assert 0.0 < weights["mutate_topology"] < weights["mutate_prompt"]

    def test_breeding_uses_favored_subset(self) -> None:
        store = PopulationStore()
        store.add(_genome("a"))
        store.add(_genome("b"))
        store.add(_genome("c"))
        for g in store.list_all():
            g.fitness_score = 1.0
            store.add(g)
        cycle = EvolutionCycle()
        island_pop = _single_island(store)
        config = EvolutionConfig(
            favor_productive_operators=True,
            mutation_operators_per_child=2,
            population_size=6,
        )
        random.seed(11)
        cycle._breed_island(island_pop, 0, store, config, cap=5)
        children = [
            g
            for g in store.list_all()
            if g.origin is not None and g.origin.producer.name == "mutate_selected"
        ]
        assert children, "favored breeding must produce mutate_selected children"
        for child in children:
            # crossover_and_mutate's note shape: "crossover then mutate_selected (op, op)"
            applied = child.origin.note.split("(", 1)[1].rstrip(")").split(", ")
            assert 1 <= len(applied) <= 2
            assert set(applied) <= set(MUTATION_OPERATOR_NAMES)

    def test_breeding_default_applies_all_operators(self) -> None:
        store = PopulationStore()
        store.add(_genome("a"))
        store.add(_genome("b"))
        for g in store.list_all():
            g.fitness_score = 1.0
            store.add(g)
        cycle = EvolutionCycle()
        island_pop = _single_island(store)
        config = EvolutionConfig(population_size=4)
        cycle._breed_island(island_pop, 0, store, config, cap=3)
        children = [g for g in store.list_all() if g.name.endswith("-all-mut")]
        assert children
        assert all(
            g.origin is not None and g.origin.producer.name == "mutate_all" for g in children
        )

    def _credit_verified_outcome(self, outcome, accepted: bool) -> None:
        cycle = EvolutionCycle()
        config = EvolutionConfig(target_benchmarks=["proxy_ifeval"])
        cycle._credit_verified_outcome(
            outcome, config, producer_name="reflective_improve", kind=ProducerKind.PROMPT_OPERATOR
        )


def _single_island(store: PopulationStore):
    from maistro_evolve.population import IslandPopulation

    ip = IslandPopulation(1)
    for g in store.list_all():
        ip.assign(g)
    return ip


# --------------------------------------------------------------------------
# AC4: negative credit retained for repeated regressions/failures
# --------------------------------------------------------------------------


class TestNegativeCredit:
    def _context(self) -> EvalContext:
        return EvalContext.from_harness(EvalHarness(), ["proxy_ifeval"])

    def test_regression_counters_never_decay(self) -> None:
        ledger = ProducerLedger(repeated_regression_limit=2)
        context = self._context()
        producer = producer_identity("mutate_node", ProducerKind.MUTATION_OPERATOR)
        child = mutate_node(_genome(), 1.0)
        ledger.register_candidate(child)
        ledger.credit(child, "proxy_ifeval", 0.2, context=context)  # regression
        ledger.credit(child, "proxy_ifeval", 0.3, context=context)  # regression
        assert ledger.is_repeated_regressor(producer, context.key())
        # Later neutral/improvement events never erase the retained negatives.
        ledger.credit(child, "proxy_ifeval", 0.5, context=context)  # neutral
        ledger.credit(child, "proxy_ifeval", 0.9, context=context)  # improvement
        ledger.credit(child, "proxy_ifeval", 0.95, context=context)  # improvement
        stats = ledger.stats(producer, context.key())
        assert stats is not None
        assert stats.regressions == 2
        assert stats.improvements == 2
        assert stats.total_delta == pytest.approx(-0.3 - 0.2 + 0.0 + 0.4 + 0.45)
        # Flag is rate-honest (no longer regression-majority) but the negative
        # credit history is fully retained in stats and the event log.
        assert not ledger.is_repeated_regressor(producer, context.key())
        outcomes = [e.outcome for e in ledger.events]
        assert outcomes.count("regression") == 2

    def test_rejected_proposals_retain_negative_credit(self) -> None:
        ledger = ProducerLedger(repeated_regression_limit=2)
        context = self._context()
        producer = producer_identity("hyper_mutator", ProducerKind.SEARCH_OPERATOR)
        for _ in range(3):
            ledger.credit_rejected_proposal(producer, context, "proxy_ifeval", 0.8, 0.2)
        stats = ledger.stats(producer, context.key())
        assert stats is not None
        assert stats.regressions == 3 and stats.improvements == 0
        assert ledger.is_repeated_regressor(producer, context.key())
        assert all(e.candidate_id == "" for e in ledger.events)
        # The audit report surfaces the retained flag beside the counters.
        row = ledger.attribution_report(context.key())["producers"][0]
        assert row["repeated_regressor"] is True
        assert row["regressions"] == 3 and row["neutral"] == 0

    def test_stub_failures_counted_without_diluting_success_rate(self) -> None:
        ledger = ProducerLedger()
        context = self._context()
        producer = producer_identity("mutate_prompt", ProducerKind.MUTATION_OPERATOR)
        child = mutate_prompt(_genome(), 1.0)
        ledger.register_candidate(child)
        ledger.credit(child, "proxy_ifeval", 0.9, context=context)
        ledger.credit(child, "proxy_ifeval", 0.0, context=context, stub=True)
        ledger.credit(child, "proxy_ifeval", 0.0, context=context, stub=True)
        stats = ledger.stats(producer, context.key())
        assert stats is not None
        assert stats.failures == 2
        # Stubs are noise (SPEC-202): recorded, but not counted as attempts.
        assert stats.attempts == 1
        assert stats.success_rate == 1.0

    def test_config_rejects_invalid_ledger_knobs(self) -> None:
        with pytest.raises(ValueError):
            ProducerLedger(repeated_regression_limit=0)
        with pytest.raises(ValueError):
            ProducerLedger(exploration_floor=1.5)


# --------------------------------------------------------------------------
# AC5: attribution is auditable and scoped to comparable evaluation contexts
# --------------------------------------------------------------------------


class TestAuditAndScoping:
    def test_credit_scoped_by_evaluation_context(self) -> None:
        ledger = ProducerLedger()
        producer = producer_identity("mutate_prompt", ProducerKind.MUTATION_OPERATOR)
        proxy = EvalContext.from_harness(EvalHarness(), ["proxy_ifeval"])
        real = EvalContext(fidelity="real", benchmarks=("ifeval",))
        child = mutate_prompt(_genome(), 1.0)
        ledger.register_candidate(child)
        ledger.credit(child, "proxy_ifeval", 0.9, context=proxy)
        # Same benchmark, different harness fidelity: a distinct comparable scope.
        ledger.credit(child, "proxy_ifeval", 0.1, context=real)
        proxy_stats = ledger.stats(producer, proxy.key())
        real_stats = ledger.stats(producer, real.key())
        assert proxy_stats is not None and real_stats is not None
        assert proxy_stats.improvements == 1 and real_stats.regressions == 1
        # Distinct buckets — a proxy fluke never floats the real-context stats.
        assert proxy_stats != real_stats
        assert len(ledger.all_stats()) == 2

    def test_attribution_report_is_audit_log(self) -> None:
        ledger = ProducerLedger()
        child = mutate_prompt(_genome(), 1.0)
        ledger.register_candidate(child)
        proxy = EvalContext.from_harness(EvalHarness(), ["proxy_ifeval"])
        real = EvalContext(fidelity="real", benchmarks=("proxy_ifeval",))
        ledger.credit(child, "proxy_ifeval", 0.9, context=proxy)
        ledger.credit(child, "proxy_ifeval", 0.1, context=real)
        report = ledger.attribution_report()
        assert report["schema"] == ATTRIBUTION_SCHEMA_VERSION
        assert len(report["events"]) == 2
        assert [e["sequence"] for e in report["events"]] == [1, 2]
        assert report["events"][0]["producer"]["name"] == "mutate_prompt"
        assert report["events"][0]["producer"]["version"] == PRODUCER_VERSIONS["mutate_prompt"]
        assert report["events"][0]["context_key"] == proxy.key()
        # Folded per-producer view beside the raw log, carrying the retained-
        # negative-credit flag (AC4) so one dump answers both audit questions.
        assert len(report["producers"]) == 2
        by_context = {row["context"]: row for row in report["producers"]}
        assert by_context[proxy.key()]["improvements"] == 1
        assert by_context[real.key()]["regressions"] == 1
        assert all(row["repeated_regressor"] is False for row in report["producers"])
        # Scoped report: only the requested comparable context, in both views.
        scoped = ledger.attribution_report(context_key=real.key())
        assert len(scoped["events"]) == 1
        assert scoped["events"][0]["outcome"] == "regression"
        assert [row["context"] for row in scoped["producers"]] == [real.key()]

    def test_eval_context_key_is_scope_sensitive(self) -> None:
        a = EvalContext(fidelity="proxy", benchmarks=("b", "a"), scope="")
        b = EvalContext(fidelity="proxy", benchmarks=("a", "b"), scope="")
        c = EvalContext(fidelity="proxy", benchmarks=("a", "b"), scope="run-2")
        # Benchmark order normalized; scope partitions otherwise-comparable runs.
        assert a.key() == b.key()
        assert a.key() != c.key()

    def test_from_harness_reads_fidelity(self) -> None:
        context = EvalContext.from_harness(EvalHarness(benchmark_fidelity="real"), ["bfcl"])
        assert context.fidelity == "real"
        assert context.benchmarks == ("bfcl",)

    def test_credit_verified_outcome_helper_paths(self) -> None:
        from types import SimpleNamespace

        cycle = EvolutionCycle()
        config = EvolutionConfig(target_benchmarks=["proxy_ifeval"])
        accepted = SimpleNamespace(
            accepted=True,
            challenger=spawn_challenger(_genome(), "q1", "improved prompt."),
            best_candidate_score=0.9,
            challenger_id="whatever",
            baseline_score=0.5,
            benchmark="proxy_ifeval",
        )
        cycle._credit_verified_outcome(
            accepted,
            config,
            producer_name="reflective_improve",
            kind=ProducerKind.PROMPT_OPERATOR,
        )
        assert len(cycle.ledger.events) == 1
        assert cycle.ledger.events[0].accepted is True
        rejected = SimpleNamespace(
            accepted=False,
            challenger=None,
            best_candidate_score=0.3,
            challenger_id=None,
            baseline_score=0.5,
            benchmark="proxy_ifeval",
        )
        cycle._credit_verified_outcome(
            rejected,
            config,
            producer_name="reflective_improve",
            kind=ProducerKind.PROMPT_OPERATOR,
        )
        assert len(cycle.ledger.events) == 2
        assert cycle.ledger.events[1].outcome == "regression"
        producer = producer_identity("reflective_improve", ProducerKind.PROMPT_OPERATOR)
        stats = cycle.ledger.stats(producer, cycle._eval_context(config).key())
        assert stats is not None
        assert (stats.improvements, stats.regressions) == (1, 1)

    def test_identity_is_frozen(self) -> None:
        identity = ProducerIdentity(kind=ProducerKind.GENERATOR, name="seed")
        with pytest.raises(ValidationError):
            identity.name = "other"  # type: ignore[misc]


class TestAttributionExactContracts:
    def test_models_frozen_defaults_and_stats_zero_and_fractional_rates(self) -> None:
        ctx = EvalContext(fidelity="proxy", benchmarks=("b",))
        with pytest.raises(ValidationError):
            ctx.scope = "changed"  # type: ignore[misc]

        ident = ProducerIdentity(kind=ProducerKind.MUTATION_OPERATOR, name="op1")
        origin = CandidateOrigin(producer=ident, context=ctx)
        with pytest.raises(ValidationError):
            origin.parent_ids = ("x",)  # type: ignore[misc]

        evt = CreditEvent(
            sequence=1,
            candidate_id="c1",
            producer=ident,
            context_key=ctx.key(),
            benchmark="b",
            score=0.5,
            outcome="neutral",
        )
        assert evt.accepted is False
        assert evt.stub is False

        empty = ProducerStats(producer_key=ident.key(), context_key=ctx.key())
        assert empty.success_rate == 0.0
        assert empty.regression_rate == 0.0
        assert empty.avg_delta == 0.0

        one = ProducerStats(
            producer_key=ident.key(),
            context_key=ctx.key(),
            attempts=1,
            improvements=1,
            regressions=1,
            total_delta=0.5,
        )
        assert one.success_rate == 1.0
        assert one.regression_rate == 1.0
        assert one.avg_delta == 0.5

        four = ProducerStats(
            producer_key=ident.key(),
            context_key=ctx.key(),
            attempts=4,
            improvements=1,
            regressions=3,
            total_delta=1.5,
        )
        assert four.success_rate == pytest.approx(0.25)
        assert four.regression_rate == pytest.approx(0.75)
        assert four.avg_delta == pytest.approx(0.375)

    def test_ledger_init_boundaries_properties_kwonly_and_origin_equality(self) -> None:
        for fn, param in (
            (ProducerLedger.__init__, "repeated_regression_limit"),
            (ProducerLedger.credit, "context"),
            (ProducerLedger.operator_weights, "kind"),
            (ProducerLedger.select_operator, "kind"),
        ):
            assert inspect.signature(fn).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY

        default_ledger = ProducerLedger()
        assert default_ledger.repeated_regression_limit == 3
        assert default_ledger.exploration_floor == pytest.approx(0.2)

        assert ProducerLedger(repeated_regression_limit=1).repeated_regression_limit == 1
        assert ProducerLedger(exploration_floor=0.0).exploration_floor == 0.0
        assert ProducerLedger(exploration_floor=1.0).exploration_floor == 1.0

        with pytest.raises(ValueError, match="repeated_regression_limit"):
            ProducerLedger(repeated_regression_limit=0)
        for bad_floor in (-0.5, -1.5, 1.1):
            with pytest.raises(ValueError, match="exploration_floor"):
                ProducerLedger(exploration_floor=bad_floor)

        # Distinct CandidateOrigin objects with identical values must be treated as equal (not `is not`).
        ctx = EvalContext(fidelity="proxy", benchmarks=("b",))
        ident = producer_identity("mutate_node", ProducerKind.MUTATION_OPERATOR)
        ts = "2026-01-01T00:00:00+00:00"
        origin1 = CandidateOrigin(producer=ident, context=ctx, created_at=ts)
        origin2 = CandidateOrigin(producer=ident, context=ctx, created_at=ts)
        assert origin1 == origin2 and origin1 is not origin2

        g1 = stamp_origin(_genome(), origin1)
        assert stamp_origin(g1, origin2) is g1
        g2 = g1.model_copy(update={"origin": origin2})
        default_ledger.register_candidate(g1)
        assert default_ledger.register_candidate(g2) == origin1

    def test_credit_rounding_rejected_proposal_sequences_and_scoped_report(self) -> None:
        ledger = ProducerLedger()
        ctx_a = EvalContext(fidelity="proxy", benchmarks=("b",), scope="a_scope")
        ctx_z = EvalContext(fidelity="proxy", benchmarks=("b",), scope="z_scope")
        ident = producer_identity("reflective_improve", ProducerKind.PROMPT_OPERATOR)
        origin = CandidateOrigin(producer=ident, context=ctx_a, baseline_scores={"b": 0.5})
        g = stamp_origin(_genome(), origin)

        # Exact 4-decimal delta rounding + default accepted=False + neutral delta==0 branch.
        ev_imp = ledger.credit(g, "b", 0.62346, context=ctx_a)
        assert ev_imp is not None
        assert ev_imp.delta == 0.1235
        assert ev_imp.outcome == "improvement"
        assert ev_imp.accepted is False

        ev_neu = ledger.credit(g, "b", 0.5, context=ctx_a)
        assert ev_neu is not None
        assert ev_neu.delta == 0.0
        assert ev_neu.outcome == "neutral"

        # credit_rejected_proposal: 4-decimal rounding, improvement (0 < delta < 1), neutral (delta == 0),
        # regression (delta < 0), strict sequence progression, accepted=False, stub=False.
        r1 = ledger.credit_rejected_proposal(ident, ctx_z, "b", 0.5, 0.62346)
        r2 = ledger.credit_rejected_proposal(ident, ctx_z, "b", 0.5, 0.5)
        r3 = ledger.credit_rejected_proposal(ident, ctx_z, "b", 0.5, 0.2)
        assert (r1.delta, r1.outcome, r1.sequence, r1.accepted, r1.stub) == (
            0.1235,
            "improvement",
            3,
            False,
            False,
        )
        assert (r2.delta, r2.outcome, r2.sequence) == (0.0, "neutral", 4)
        assert (r3.delta, r3.outcome, r3.sequence) == (-0.3, "regression", 5)

        # Non-interned outcome strings & 6-decimal total_delta rounding via _record directly.
        ledger._record(
            CreditEvent(
                sequence=6,
                candidate_id="x",
                producer=ident,
                context_key=ctx_a.key(),
                benchmark="b",
                score=0.5,
                delta=0.1234564,
                outcome="".join(["fail", "ure"]),  # type: ignore[arg-type]
            )
        )
        stats_a = ledger.stats(ident, ctx_a.key())
        assert stats_a is not None
        assert stats_a.failures == 1
        assert stats_a.total_delta == round(0.1235 + 0.1234564, 6)

        ledger._record(
            CreditEvent(
                sequence=7,
                candidate_id="x",
                producer=ident,
                context_key=ctx_a.key(),
                benchmark="b",
                score=0.5,
                delta=0.0,
                outcome="".join(["improve", "ment"]),  # type: ignore[arg-type]
            )
        )
        ledger._record(
            CreditEvent(
                sequence=8,
                candidate_id="x",
                producer=ident,
                context_key=ctx_a.key(),
                benchmark="b",
                score=0.5,
                delta=0.0,
                outcome="".join(["regres", "sion"]),  # type: ignore[arg-type]
            )
        )
        assert stats_a.improvements == 2 and stats_a.regressions == 1

        # Scoped report: test BOTH lower key (`a_scope`) and higher key (`z_scope`), plus 4-dec success_rate.
        rep_a = ledger.attribution_report(context_key=ctx_a.key())
        assert all(e["context_key"] == ctx_a.key() for e in rep_a["events"])
        assert [p["context"] for p in rep_a["producers"]] == [ctx_a.key()]

        rep_z = ledger.attribution_report(context_key=ctx_z.key())
        assert all(e["context_key"] == ctx_z.key() for e in rep_z["events"])
        assert [p["context"] for p in rep_z["producers"]] == [ctx_z.key()]
        # 1 improvement / 3 attempts = 0.333333... -> rounded to exact 4 decimals (0.3333).
        assert rep_z["producers"][0]["success_rate"] == 0.3333

    def test_operator_weights_exact_math_regressor_threshold_floor_and_select_operator(
        self,
    ) -> None:
        ledger = ProducerLedger(repeated_regression_limit=3, exploration_floor=0.2)
        ctx_key = "proxy:b"
        kind = ProducerKind.MUTATION_OPERATOR

        def _seed(
            name: str,
            *,
            attempts: int,
            improvements: int = 0,
            regressions: int = 0,
            failures: int = 0,
            total_delta: float = 0.0,
        ) -> None:
            ident = producer_identity(name, kind)
            ledger._producer_identities[ident.key()] = ident
            ledger._stats[(ident.key(), ctx_key)] = ProducerStats(
                producer_key=ident.key(),
                context_key=ctx_key,
                attempts=attempts,
                improvements=improvements,
                regressions=regressions,
                failures=failures,
                total_delta=total_delta,
            )

        # "seed" untried; "crossover" has 0 attempts + 2 failures; "mutate_topology" has 1 attempt (kills ==1).
        _seed("crossover", attempts=0, failures=2)
        _seed("mutate_topology", attempts=1, improvements=1, total_delta=0.4)
        _seed("mutate_node", attempts=3, improvements=2, total_delta=1.2)  # avg_delta = 0.4
        _seed("mutate_prompt", attempts=1, improvements=1, total_delta=1.8)  # clamped at 1.0
        _seed(
            "mutate_fixer_genome", attempts=2, improvements=0, regressions=1, total_delta=-1.0
        )  # clamped at 0.0
        # Exact 0.5 regression_rate at limit=3 -> repeated regressor (kills >= 0.5 -> > 0.5).
        _seed("mutate_all", attempts=6, improvements=3, regressions=3, total_delta=0.0)
        # Tiny base < 1e-6 -> hits max(base, 1e-6) floor (kills 1e-6 -> -0.999999).
        _seed(
            "mutate_selected",
            attempts=1_000_000,
            improvements=0,
            regressions=1_000_000,
            total_delta=0.0,
        )

        names = [
            "seed",
            "crossover",
            "mutate_topology",
            "mutate_node",
            "mutate_prompt",
            "mutate_fixer_genome",
            "mutate_all",
            "mutate_selected",
        ]
        assert ledger.is_repeated_regressor(producer_identity("mutate_all", kind), ctx_key) is True
        assert (
            ledger.is_repeated_regressor(producer_identity("mutate_node", kind), ctx_key) is False
        )

        weights = ledger.operator_weights(names, ctx_key, kind=kind)
        expected_raw = {
            "seed": 1.0,
            "crossover": 1.0,
            "mutate_topology": (1 + 1.0) / (1 + 2.0) + 0.4 * 0.5,
            "mutate_node": (2 + 1.0) / (3 + 2.0) + 0.4 * 0.5,
            "mutate_prompt": (1 + 1.0) / (1 + 2.0) + 1.0 * 0.5,
            "mutate_fixer_genome": (0 + 1.0) / (2 + 2.0) + 0.0,
            "mutate_all": ((3 + 1.0) / (6 + 2.0)) * 0.25,
            "mutate_selected": 1e-6,
        }
        total = sum(expected_raw.values())
        per_floor = 0.2 / len(names)
        for name, raw_val in expected_raw.items():
            expected_w = per_floor + (1.0 - 0.2) * (raw_val / total)
            assert weights[name] == pytest.approx(expected_w, abs=1e-12), name

        # select_operator with rng=None works (kills `rng and random.Random()`).
        picked = ledger.select_operator(names, ctx_key, kind=kind, rng=None)
        assert picked in names

        # select_operator returns index [0] from rng.choices (kills [0] -> [-1]).
        class _TwoChoiceRng:
            def choices(self, population: list[str], *, weights: list[float]) -> list[str]:
                return [population[0], population[-1]]

        assert ledger.select_operator(names, ctx_key, kind=kind, rng=_TwoChoiceRng()) == "seed"

        # L412/L416/L418: non-interned outcome strings (e.g. JSON-deserialized) must match via `==`, not `is`.
        fresh = ProducerLedger()
        fresh_p = producer_identity("mutate_prompt", kind)
        for idx, (raw_outcome, delta) in enumerate(
            (
                ("".join(list("failure")), None),
                ("".join(list("improvement")), 0.2),
                ("".join(list("regression")), -0.1),
            ),
            start=1,
        ):
            fresh._record(
                CreditEvent(
                    sequence=idx,
                    candidate_id="cand-1",
                    benchmark="b",
                    score=0.5,
                    producer=fresh_p,
                    context_key=ctx_key,
                    outcome=raw_outcome,  # type: ignore[arg-type]
                    delta=delta,
                )
            )
        fstats = fresh.stats(fresh_p, ctx_key)
        assert fstats is not None
        assert fstats.failures == 1
        assert fstats.improvements == 1
        assert fstats.regressions == 1
        assert fstats.neutral == 0
