from __future__ import annotations

import inspect
import random
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

import maistro_evolve.reflect as reflect_mod
from maistro_evolve.benchmarks.ifeval import run_ifeval
from maistro_evolve.cycle import EvolutionConfig, EvolutionCycle
from maistro_evolve.harness import EvalHarness
from maistro_evolve.population import PopulationStore
from maistro_evolve.reflect import (
    _MAX_FEEDBACK_ENTRIES,
    _PROMPT_EXCERPT_LENGTH,
    PROPOSAL_TIPS,
    _attribute_failure_to_node,
    _evaluate_candidates,
    _select_target_node,
    _target_node,
    _triage_candidates,
    build_reflection_prompt,
    hard_gate_threshold,
    propose_candidates,
    reflective_improve,
    spawn_challenger,
    summarize_failures,
)
from maistro_evolve.tournament import EloTournament
from maistro_evolve.types import (
    DAGTopology,
    EvalResult,
    EvalWeights,
    NodeGenome,
    PipelineGenome,
)
from maistro_evolve.types import (
    DAGTopology as TopologyGenome,
)


def _genome(name: str = "test", prompt: str = "test") -> PipelineGenome:
    return PipelineGenome(
        id=f"g-{name}",
        name=name,
        topology=DAGTopology(
            nodes=[
                NodeGenome(
                    id="q1",
                    role="queen",
                    strategy="react",
                    model="gpt-4",
                    temperature=0.3,
                    max_tokens=4096,
                    system_prompt=prompt,
                    max_tool_rounds=5,
                )
            ],
            edges=[],
            entry_node="q1",
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


_FAILURE_METADATA = {
    "fidelity": "proxy",
    "failures": [
        {
            "instruction": "Reply in exactly two sentences.",
            "failed_rules": ["sentence_count=2"],
            "response_excerpt": "One. Two. Three.",
            "score": 0.8,
        }
    ],
}


def _keyed_harness() -> EvalHarness:
    """Harness whose proxy_ifeval score depends on the entry prompt content."""
    harness = EvalHarness()

    async def runner(genome: PipelineGenome, llm_call: Any) -> EvalResult:
        prompt = genome.topology.nodes[0].system_prompt
        score = 0.9 if "improved" in prompt else 0.4
        return EvalResult(benchmark="proxy_ifeval", score=score, metadata=dict(_FAILURE_METADATA))

    harness.register_benchmark("proxy_ifeval", runner)
    return harness


async def _llm_improved(prompt: Any, **kwargs: Any) -> str:
    return "improved prompt"


async def _llm_worse(prompt: Any, **kwargs: Any) -> str:
    return "a different but not better prompt"


class TestReflectHelpers:
    def test_summarize_failures_formats_entries(self):
        text = summarize_failures(_FAILURE_METADATA)
        assert "Reply in exactly two sentences." in text
        assert "sentence_count=2" in text
        assert "One. Two. Three." in text

    def test_summarize_failures_empty(self):
        assert summarize_failures({}) == ""
        assert summarize_failures({"failures": []}) == ""

    def test_build_reflection_prompt_grounding(self):
        g = _genome(prompt="be helpful")
        node = g.topology.nodes[0]
        feedback = summarize_failures(_FAILURE_METADATA)
        prompt = build_reflection_prompt(g, node, "proxy_ifeval", 0.4, feedback, "Be concise.")
        assert "be helpful" in prompt  # current prompt included
        assert "instruction following" in prompt  # benchmark summary grounding
        assert "queen/react" in prompt  # topology grounding
        assert "sentence_count=2" in prompt  # failure feedback
        assert "Be concise." in prompt  # proposal tip

    def test_spawn_challenger_lineage_and_reset(self):
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        g.fitness_score = 50.0
        child = spawn_challenger(g, "q1", "improved prompt")
        assert child.id != g.id
        assert child.parent_a_id == g.id
        assert child.parent_b_id is None
        assert child.generation == g.generation + 1
        assert child.fitness_score is None
        assert child.eval_scores == {}
        assert child.harness_params["origin"] == "reflective_improve"
        assert child.topology.nodes[0].system_prompt == "improved prompt"
        # parent untouched
        assert g.topology.nodes[0].system_prompt == "test"


class TestReflectiveImprove:
    @pytest.mark.asyncio
    async def test_accepts_verified_better_candidate(self):
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4, "proxy_bfcl": 0.8}
        outcome = await reflective_improve(
            g, _keyed_harness(), _llm_improved, benchmarks=["proxy_ifeval", "proxy_bfcl"]
        )
        assert outcome is not None
        assert outcome.benchmark == "proxy_ifeval"  # weakest selected
        assert outcome.accepted is True
        assert outcome.challenger is not None
        assert outcome.challenger.parent_a_id == g.id
        assert outcome.challenger.eval_scores["proxy_ifeval"] == 0.9
        assert outcome.best_candidate_score == 0.9
        # parent prompt never mutated in place
        assert g.topology.nodes[0].system_prompt == "test"

    @pytest.mark.asyncio
    async def test_rejects_candidate_that_does_not_beat_baseline(self):
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        outcome = await reflective_improve(g, _keyed_harness(), _llm_worse)
        assert outcome is not None
        assert outcome.accepted is False
        assert outcome.challenger is None
        assert outcome.reason == "no_candidate_beat_baseline"

    @pytest.mark.asyncio
    async def test_stub_signal_never_accepted(self):
        # No runner produces a "stub" fidelity today (SPEC-202: the tier is
        # removed entirely) — but reflective_improve's guard is keyed on the
        # per-result `metadata["stub"]` flag, not on EvalHarness.fidelity, so a
        # runner can still (legitimately) flag an individual result as noise
        # (e.g. a transient gateway failure). Verify that guard directly.
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        harness = EvalHarness()
        harness._benchmarks.clear()

        async def stub_runner(genome: PipelineGenome, llm_call: Any) -> EvalResult:
            return EvalResult(benchmark="proxy_ifeval", score=0.9, metadata={"stub": True})

        harness.register_benchmark("proxy_ifeval", stub_runner)

        outcome = await reflective_improve(g, harness, _llm_improved)
        assert outcome is not None
        assert outcome.accepted is False
        assert outcome.reason == "stub_signal"
        assert outcome.candidate_count == 0  # no LLM proposals wasted on noise

    @pytest.mark.asyncio
    async def test_no_llm_or_no_scores_returns_none(self):
        g = _genome()
        assert await reflective_improve(g, _keyed_harness(), None) is None
        g2 = _genome("noscores")
        assert await reflective_improve(g2, _keyed_harness(), _llm_improved) is None

    @pytest.mark.asyncio
    async def test_outcome_summary_excludes_challenger(self):
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        outcome = await reflective_improve(g, _keyed_harness(), _llm_improved)
        assert outcome is not None
        summary = outcome.summary()
        assert "challenger" not in summary
        assert summary["accepted"] is True
        assert summary["challenger_id"] == outcome.challenger.id


class TestIfevalFailureTraces:
    @pytest.mark.asyncio
    async def test_records_failure_traces_with_llm(self):
        async def bad_llm(messages: Any, **kwargs: Any) -> str:
            return "x"

        result = await run_ifeval(_genome(), bad_llm)
        failures = result.metadata.get("failures")
        assert failures, "imperfect responses must produce failure traces"
        assert len(failures) <= 5
        for entry in failures:
            assert entry["instruction"]
            assert entry["failed_rules"]

    @pytest.mark.asyncio
    async def test_no_traces_without_llm(self):
        # No stub/heuristic fallback: an llm_call is mandatory (SPEC-202).
        with pytest.raises(ValueError, match="requires an llm_call"):
            await run_ifeval(_genome(), None)


class TestCycleIntegration:
    @pytest.mark.asyncio
    async def test_self_improve_adds_challenger_child(self):
        population = PopulationStore()
        top = _genome("top")
        # all benchmarks above hard gates so the genome can be self-improved;
        # proxy_ifeval is the weakest among target benchmarks
        top.eval_scores = {
            "proxy_ifeval": 0.4,
            "proxy_bfcl": 0.6,
            "proxy_swebench": 0.6,
            "proxy_tau_bench": 0.6,
            "proxy_gaia": 0.6,
            "proxy_ragas": 0.6,
            "proxy_terminalbench": 0.6,
            "proxy_osworld": 0.6,
        }
        top.fitness_score = 60.0
        population.add(top)
        for i in range(3):
            population.add(_genome(f"fill{i}"))

        config = EvolutionConfig(
            population_size=5,
            target_benchmarks=["proxy_ifeval"],
            self_improve=True,
            self_improve_top_n=1,
            self_improve_candidates=1,
        )
        cycle = EvolutionCycle(harness=_keyed_harness(), tournament=EloTournament())
        await cycle.run_cycle(population, llm_call=_llm_improved, config=config)

        genomes = population.list_all()
        challengers = [g for g in genomes if g.harness_params.get("origin") == "reflective_improve"]
        assert challengers, "accepted challenger must join the population"
        assert challengers[0].parent_a_id == top.id
        # champion's prompt is never overwritten in place
        surviving_top = population.get(top.id)
        assert surviving_top is not None
        assert surviving_top.topology.nodes[0].system_prompt == "test"
        reflection = surviving_top.harness_params["last_optimization"]["reflection"]
        assert reflection["accepted"] is True
        assert reflection["benchmark"] == "proxy_ifeval"


class TestOproHistory:
    def test_history_section_present_when_outcomes_exist(self):
        g = _genome(prompt="base prompt")
        node = g.topology.nodes[0]
        history = [("old prompt A", 0.3), ("old prompt B", 0.6)]
        prompt = build_reflection_prompt(g, node, "proxy_ifeval", 0.4, "", "Be concise.", history)
        assert "## Prior attempts" in prompt
        assert "score=0.300" in prompt
        assert "score=0.600" in prompt
        assert "old prompt A" in prompt
        assert "old prompt B" in prompt

    def test_history_absent_on_first_cycle(self):
        g = _genome(prompt="base prompt")
        node = g.topology.nodes[0]
        prompt_no_hist = build_reflection_prompt(g, node, "proxy_ifeval", 0.4, "", "Be concise.")
        prompt_empty = build_reflection_prompt(g, node, "proxy_ifeval", 0.4, "", "Be concise.", [])
        assert "## Prior attempts" not in prompt_no_hist
        assert "## Prior attempts" not in prompt_empty

    def test_history_sorted_ascending_by_score(self):
        g = _genome(prompt="base prompt")
        node = g.topology.nodes[0]
        # Provide history out of order — prompt must sort worst → best.
        history = [("best", 0.9), ("worst", 0.1), ("mid", 0.5)]
        prompt = build_reflection_prompt(g, node, "proxy_ifeval", 0.4, "", "Be concise.", history)
        idx_worst = prompt.index("score=0.100")
        idx_mid = prompt.index("score=0.500")
        idx_best = prompt.index("score=0.900")
        assert idx_worst < idx_mid < idx_best

    @pytest.mark.asyncio
    async def test_excerpt_set_on_accepted_outcome(self):
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        outcome = await reflective_improve(g, _keyed_harness(), _llm_improved)
        assert outcome is not None
        assert outcome.accepted is True
        assert outcome.best_candidate_prompt_excerpt is not None
        assert "improved" in outcome.best_candidate_prompt_excerpt

    @pytest.mark.asyncio
    async def test_excerpt_set_even_when_rejected(self):
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        outcome = await reflective_improve(g, _keyed_harness(), _llm_worse)
        assert outcome is not None
        assert outcome.accepted is False
        # Excerpt still populated so cycle can learn from failed attempts.
        assert outcome.best_candidate_prompt_excerpt is not None

    @pytest.mark.asyncio
    async def test_history_persisted_to_harness_params_after_cycle(self):
        population = PopulationStore()
        top = _genome("top")
        top.eval_scores = {
            "proxy_ifeval": 0.4,
            "proxy_bfcl": 0.6,
            "proxy_swebench": 0.6,
            "proxy_tau_bench": 0.6,
            "proxy_gaia": 0.6,
            "proxy_ragas": 0.6,
            "proxy_terminalbench": 0.6,
            "proxy_osworld": 0.6,
        }
        top.fitness_score = 60.0
        population.add(top)
        # Fill genomes (no eval_scores) fail the hard gate and score 0,
        # keeping top from being the culling target.
        for i in range(3):
            population.add(_genome(f"fill{i}"))

        config = EvolutionConfig(
            population_size=5,
            target_benchmarks=["proxy_ifeval"],
            self_improve=True,
            self_improve_top_n=1,
            self_improve_candidates=1,
            reflect_history_window=5,
        )
        cycle = EvolutionCycle(harness=_keyed_harness(), tournament=EloTournament())
        await cycle.run_cycle(population, llm_call=_llm_improved, config=config)

        surviving = population.get(top.id)
        assert surviving is not None
        history = surviving.harness_params.get("reflection_history", [])
        assert len(history) == 1
        benchmark, excerpt, score = history[0]
        assert isinstance(benchmark, str)
        assert isinstance(excerpt, str) and len(excerpt) <= 120
        assert isinstance(score, float)

    @pytest.mark.asyncio
    async def test_history_capped_at_window_size(self):
        population = PopulationStore()
        top = _genome("top")
        top.eval_scores = {
            "proxy_ifeval": 0.4,
            "proxy_bfcl": 0.6,
            "proxy_swebench": 0.6,
            "proxy_tau_bench": 0.6,
            "proxy_gaia": 0.6,
            "proxy_ragas": 0.6,
            "proxy_terminalbench": 0.6,
            "proxy_osworld": 0.6,
        }
        top.fitness_score = 60.0
        # Pre-seed with 5 entries (at the window limit) in (benchmark, excerpt, score) format.
        top.harness_params["reflection_history"] = [
            ("proxy_ifeval", f"old prompt {i}", 0.3 + i * 0.01) for i in range(5)
        ]
        population.add(top)
        # Fill genomes (no eval_scores) fail the hard gate and score 0,
        # keeping top from being the culling target.
        for i in range(3):
            population.add(_genome(f"fill{i}"))

        config = EvolutionConfig(
            population_size=5,
            target_benchmarks=["proxy_ifeval"],
            self_improve=True,
            self_improve_top_n=1,
            self_improve_candidates=1,
            reflect_history_window=5,
        )
        cycle = EvolutionCycle(harness=_keyed_harness(), tournament=EloTournament())
        await cycle.run_cycle(population, llm_call=_llm_improved, config=config)

        surviving = population.get(top.id)
        assert surviving is not None
        history = surviving.harness_params.get("reflection_history", [])
        assert len(history) <= 5


def _two_node_genome(entry_prompt: str = "entry prompt") -> PipelineGenome:
    """Two-node genome: entry node 'n1' + downstream node 'n2'."""
    return PipelineGenome(
        id="g-multi",
        name="multi",
        topology=DAGTopology(
            nodes=[
                NodeGenome(
                    id="n1",
                    role="planner",
                    strategy="react",
                    model="gpt-4",
                    temperature=0.3,
                    max_tokens=4096,
                    system_prompt=entry_prompt,
                    max_tool_rounds=5,
                ),
                NodeGenome(
                    id="n2",
                    role="executor",
                    strategy="chain",
                    model="gpt-4",
                    temperature=0.3,
                    max_tokens=4096,
                    system_prompt="downstream prompt",
                    max_tool_rounds=5,
                ),
            ],
            edges=[],
            entry_node="n1",
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


class TestTextGradAttribution:
    @pytest.mark.asyncio
    async def test_attribution_targets_downstream_node_from_traces(self):
        """When LLM names the downstream node, the challenger mutates that node."""
        g = _two_node_genome()
        g.eval_scores = {"proxy_ifeval": 0.4}

        # LLM: attribution returns "n2" (downstream), proposal returns improved text.
        call_log: list[str] = []

        async def llm(prompt: Any, **_: Any) -> str:
            call_log.append(str(prompt))
            # First call (attribution) — returns downstream node id.
            if "most responsible" in str(prompt):
                return "n2"
            # Subsequent calls (proposal candidates) — return improved prompt.
            return "improved downstream prompt"

        outcome = await reflective_improve(
            g, _keyed_harness(), llm, benchmarks=["proxy_ifeval"], node_attribution=True
        )
        assert outcome is not None
        assert outcome.target_node_id == "n2"
        # Challenger's downstream node prompt was rewritten; entry node unchanged.
        if outcome.challenger is not None:
            challenger_nodes = {n.id: n for n in outcome.challenger.topology.nodes}
            assert "improved" in challenger_nodes["n2"].system_prompt
            assert challenger_nodes["n1"].system_prompt == "entry prompt"

    @pytest.mark.asyncio
    async def test_attribution_falls_back_on_unrecognised_response(self):
        """Unrecognised node id from attribution → entry node used, no error."""
        g = _two_node_genome()
        g.eval_scores = {"proxy_ifeval": 0.4}

        async def llm(prompt: Any, **_: Any) -> str:
            if "most responsible" in str(prompt):
                return "n-nonexistent"
            return "improved prompt"

        outcome = await reflective_improve(
            g, _keyed_harness(), llm, benchmarks=["proxy_ifeval"], node_attribution=True
        )
        assert outcome is not None
        assert outcome.target_node_id == "n1"  # fallback to entry node

    @pytest.mark.asyncio
    async def test_attribution_skipped_when_disabled(self):
        """node_attribution=False → attribution LLM call never made."""
        g = _two_node_genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        attribution_called = False

        async def llm(prompt: Any, **_: Any) -> str:
            nonlocal attribution_called
            if "most responsible" in str(prompt):
                attribution_called = True
                return "n2"
            return "improved prompt"

        outcome = await reflective_improve(
            g, _keyed_harness(), llm, benchmarks=["proxy_ifeval"], node_attribution=False
        )
        assert outcome is not None
        assert not attribution_called
        assert outcome.target_node_id == "n1"  # always entry node when disabled

    @pytest.mark.asyncio
    async def test_attribution_skipped_for_single_node_genome(self):
        """Single-node pipeline → attribution skipped; entry node used."""
        g = _genome()
        g.eval_scores = {"proxy_ifeval": 0.4}
        attribution_called = False

        async def llm(prompt: Any, **_: Any) -> str:
            nonlocal attribution_called
            if "most responsible" in str(prompt):
                attribution_called = True
                return "q1"
            return "improved prompt"

        outcome = await reflective_improve(
            g, _keyed_harness(), llm, benchmarks=["proxy_ifeval"], node_attribution=True
        )
        assert outcome is not None
        assert not attribution_called
        assert outcome.target_node_id == "q1"

    @pytest.mark.asyncio
    async def test_attribute_failure_to_node_returns_none_on_bad_response(self):
        """_attribute_failure_to_node returns None when LLM returns unknown id."""
        g = _two_node_genome()

        async def llm(prompt: Any, **_: Any) -> str:
            return "bogus-id"

        result = await _attribute_failure_to_node(g, "some failure trace", llm)
        assert result is None

    @pytest.mark.asyncio
    async def test_attribute_failure_to_node_returns_valid_id(self):
        """_attribute_failure_to_node returns the node id when LLM is correct."""
        g = _two_node_genome()

        async def llm(prompt: Any, **_: Any) -> str:
            return "n2"

        result = await _attribute_failure_to_node(g, "some failure trace", llm)
        assert result == "n2"


async def _assert_reflect_eval_and_improve_contracts(
    g3: PipelineGenome,
    seq_llm: Any,
    fake_prefilter_cls: type[Any],
) -> None:
    # L350-L373 _evaluate_candidates: multi-result list kills [1]/[-1], verdict != "allow" (non-interned, <, >),
    # stub=True suppresses observe+ledger, hard_gate_threshold exact >= boundary, and tie keeps first best
    thresh = hard_gate_threshold("proxy_ifeval")

    class _MultiResHarness:
        def __init__(self, by_prompt: dict[str, list[EvalResult]]) -> None:
            self._by_prompt = by_prompt

        async def evaluate_genome(self, genome: Any, _b: Any, _llm: Any) -> list[EvalResult]:
            p = genome.topology.nodes[1].system_prompt
            return self._by_prompt[p]

    pf_eval = fake_prefilter_cls(
        {
            "p_allow": "".join(["all", "ow"]),
            "p_lt_eq": "aaa_warn",
            "p_gt_below": "zzz_warn",
            "p_above": "zzz_hi",
            "p_stub": "zzz_stub",
            "p_tie2": "".join(["all", "ow"]),
        }
    )
    dummy_res2 = EvalResult(
        benchmark="bfcl", score=0.01, cost_usd=9.99, metadata={"fidelity": "real"}
    )
    h_eval = _MultiResHarness(
        {
            "p_allow": [
                EvalResult(benchmark="proxy_ifeval", score=0.5, cost_usd=0.1, metadata={}),
                dummy_res2,
            ],
            "p_lt_eq": [
                EvalResult(benchmark="proxy_ifeval", score=thresh, cost_usd=0.2, metadata={}),
                dummy_res2,
            ],
            "p_gt_below": [
                EvalResult(
                    benchmark="proxy_ifeval",
                    score=max(0.0, thresh - 0.1),
                    cost_usd=0.3,
                    metadata={},
                ),
                dummy_res2,
            ],
            "p_above": [
                EvalResult(
                    benchmark="proxy_ifeval",
                    score=min(1.0, thresh + 0.1),
                    cost_usd=0.4,
                    metadata={},
                ),
                dummy_res2,
            ],
            "p_stub": [
                EvalResult(
                    benchmark="proxy_ifeval", score=0.99, cost_usd=0.5, metadata={"stub": True}
                ),
                dummy_res2,
            ],
            "p_tie2": [
                EvalResult(
                    benchmark="proxy_ifeval",
                    score=min(1.0, thresh + 0.1),
                    cost_usd=0.6,
                    metadata={},
                )
            ],
        }
    )
    best_ch, best_sc, best_pr = await _evaluate_candidates(
        ["p_allow", "p_lt_eq", "p_gt_below", "p_above", "p_tie2", "p_stub"],
        g3,
        g3.topology.nodes[1],
        "proxy_ifeval",
        h_eval,  # type: ignore[arg-type]
        seq_llm,
        prefilter=pf_eval,  # type: ignore[arg-type]
    )
    assert best_ch is not None and best_sc == 0.99 and best_pr == "p_stub"
    assert best_ch.harness_params["total_cost_usd"] == 0.5
    assert best_ch.eval_evidence["proxy_ifeval"] == "unverified"
    assert ("aaa_warn", True) in pf_eval.observed
    assert ("zzz_warn", False) in pf_eval.observed
    assert ("zzz_hi", True) in pf_eval.observed
    assert all(v not in ("allow", "zzz_stub") for v, _ in pf_eval.observed)
    assert "p_stub" not in pf_eval.ledger.recorded and "p_allow" in pf_eval.ledger.recorded

    # Tie-breaker on L373: equal score keeps FIRST candidate; strictly lower does NOT overwrite
    h_tie = _MultiResHarness(
        {
            "first": [EvalResult(benchmark="proxy_ifeval", score=0.6, cost_usd=0.1, metadata={})],
            "tie": [EvalResult(benchmark="proxy_ifeval", score=0.6, cost_usd=0.2, metadata={})],
            "lower": [EvalResult(benchmark="proxy_ifeval", score=0.4, cost_usd=0.3, metadata={})],
        }
    )
    _, sc_t, pr_t = await _evaluate_candidates(
        ["first", "tie", "lower"],
        g3,
        g3.topology.nodes[1],
        "proxy_ifeval",
        h_tie,
        seq_llm,  # type: ignore[arg-type]
    )
    assert sc_t == 0.6 and pr_t == "first"

    # L395/L405/L435/L446 reflective_improve: llm_call=None returns None; baseline_results[0] used;
    # accept_margin=0.1 rejects best_score=0.45 vs baseline=0.5 (kills + -> - and > -> != and accepted or best_challenger)
    assert await reflective_improve(g3, h_tie, None) is None  # type: ignore[arg-type]

    class _BaseAndCandHarness:
        async def evaluate_genome(self, genome: Any, _b: Any, _llm: Any) -> list[EvalResult]:
            if genome.id == g3.id:
                return [
                    EvalResult(benchmark="proxy_ifeval", score=0.5, cost_usd=0.0, metadata={}),
                    EvalResult(benchmark="proxy_ifeval", score=0.0, cost_usd=0.0, metadata={}),
                ]
            return [EvalResult(benchmark="proxy_ifeval", score=0.45, cost_usd=0.0, metadata={})]

    async def _cand_llm(_p: str) -> str:
        return "new-candidate-prompt"

    out_rej = await reflective_improve(
        g3,
        _BaseAndCandHarness(),  # type: ignore[arg-type]
        _cand_llm,
        benchmarks=["proxy_ifeval"],
        num_candidates=1,
        accept_margin=0.1,
    )
    assert out_rej is not None
    assert out_rej.baseline_score == 0.5
    assert out_rej.accepted is False
    assert out_rej.challenger_id is None
    assert out_rej.challenger is None


async def _assert_reflect_sampling_and_node_selection_contracts(g3: PipelineGenome) -> None:
    # L155/L159 propose_candidates exact <= len(PROPOSAL_TIPS) vs < and - vs ^ / %
    n_tips = len(PROPOSAL_TIPS)
    seen_tips_eq: list[str] = []

    async def _cap_tips_eq(prompt: str) -> str:
        seen_tips_eq.append(prompt)
        return f"p-{len(seen_tips_eq)}"

    random.seed(1)
    cands_eq = await propose_candidates(
        g3, g3.topology.nodes[1], "proxy_ifeval", 0.5, "fb", _cap_tips_eq, n_tips
    )
    assert len(cands_eq) == n_tips
    # With seed=1, random.sample shuffles PROPOSAL_TIPS so the order is NOT identity order
    ordered_positions = [
        next(i for i, tip in enumerate(PROPOSAL_TIPS) if tip in prompt) for prompt in seen_tips_eq
    ]
    assert ordered_positions != list(range(n_tips))

    # num_candidates = 2 * n_tips => n - L == L, while n % L == 0 and n ^ L != L
    seen_tips_2x: list[str] = []

    async def _cap_tips_2x(prompt: str) -> str:
        seen_tips_2x.append(prompt)
        return f"p2-{len(seen_tips_2x)}"

    cands_2x = await propose_candidates(
        g3, g3.topology.nodes[1], "proxy_ifeval", 0.5, "fb", _cap_tips_2x, 2 * n_tips
    )
    assert len(cands_2x) == 2 * n_tips

    # L199/L226/L281 reversed node IDs [ccc, bbb, aaa] targeting "aaa" with fresh non-interned id
    g3_rev = g3.model_copy(
        update={
            "topology": g3.topology.model_copy(
                update={
                    "entry_node": "aaa",
                    "nodes": list(reversed(g3.topology.nodes)),
                }
            )
        }
    )
    assert _target_node(g3_rev).id == "aaa"
    fresh_aaa = "".join(["a", "aa"])
    ch_aaa = spawn_challenger(g3_rev, fresh_aaa, "new-aaa")
    assert [n.system_prompt for n in ch_aaa.topology.nodes] == ["mmm", "mmm", "new-aaa"]

    # For L281 is vs ==, entry_node MUST differ from attributed_id so fallback does not mask mismatch
    g3_attr = g3.model_copy(
        update={
            "topology": g3.topology.model_copy(
                update={
                    "entry_node": "ccc",
                    "nodes": list(reversed(g3.topology.nodes)),
                }
            )
        }
    )

    async def _pick_aaa(_p: str) -> str:
        return "".join(["a", "aa"])

    sel_aaa = await _select_target_node(g3_attr, "trace", _pick_aaa, node_attribution=True)
    assert sel_aaa.id == "aaa"

    # L277 len(nodes) == 0 does NOT enter node_attribution branch (kills > 1 -> != 1)
    g0 = g3.model_copy(update={"topology": g3.topology.model_copy(update={"nodes": []})})
    attr_calls = 0
    orig_attr = reflect_mod._attribute_failure_to_node

    async def _spy_attr(*a: Any, **k: Any) -> Any:
        nonlocal attr_calls
        attr_calls += 1
        return await orig_attr(*a, **k)

    reflect_mod._attribute_failure_to_node = _spy_attr  # type: ignore[assignment]
    try:
        with pytest.raises(IndexError):
            await _select_target_node(g0, "trace", _pick_aaa, node_attribution=True)
    finally:
        reflect_mod._attribute_failure_to_node = orig_attr  # type: ignore[assignment]
    assert attr_calls == 0


class _ReflectFakeLedger:
    def __init__(self) -> None:
        self.recorded: list[str] = []

    def record(self, challenger: Any, results: Any) -> None:
        self.recorded.append(challenger.topology.nodes[1].system_prompt)


class _ReflectFakePrefilter:
    def __init__(self, verdicts: dict[str, str]) -> None:
        self._verdicts = verdicts
        self.observed: list[tuple[str, bool]] = []
        self.ledger = _ReflectFakeLedger()

    def decide(self, probe: Any, _b: Any) -> Any:
        p = probe.topology.nodes[1].system_prompt
        v = self._verdicts[p]
        return SimpleNamespace(verdict=v, summary=lambda _v=v: {"verdict": _v})

    def would_filter(self, d: Any) -> bool:
        return d.verdict == "filter"

    def deprioritizes(self, d: Any) -> bool:
        return d.verdict == "dep"

    def observe_outcome(self, d: Any, *, passed: bool, genome_id: str) -> None:
        self.observed.append((d.verdict, passed))


@pytest.mark.asyncio
async def test_reflect_mutation_contracts() -> None:
    # L65/L68/L387/L389/L392 constants, keyword-only signature & exact defaults
    assert _MAX_FEEDBACK_ENTRIES == 5
    assert _PROMPT_EXCERPT_LENGTH == 120
    sig_ri = inspect.signature(reflective_improve)
    assert sig_ri.parameters["benchmarks"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_ri.parameters["num_candidates"].default == 2
    assert sig_ri.parameters["node_attribution"].default is True

    # Helper 3-node genome with generation=1 (1+1=2, 1|1=1, 1^1=0) and long id
    g3 = PipelineGenome(
        id="abcdef1234567890",
        name="g3",
        generation=1,
        eval_scores={"proxy_ifeval": 0.5},
        eval_weights=EvalWeights(),
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
        topology=TopologyGenome(
            entry_node="bbb",
            nodes=[
                NodeGenome(
                    id="aaa",
                    role="r",
                    strategy="direct",
                    system_prompt="mmm",
                    model="m",
                    temperature=0.5,
                    max_tokens=100,
                    max_tool_rounds=1,
                ),
                NodeGenome(
                    id="bbb",
                    role="r",
                    strategy="direct",
                    system_prompt="mmm",
                    model="m",
                    temperature=0.5,
                    max_tokens=100,
                    max_tool_rounds=1,
                ),
                NodeGenome(
                    id="ccc",
                    role="r",
                    strategy="direct",
                    system_prompt="mmm",
                    model="m",
                    temperature=0.5,
                    max_tokens=100,
                    max_tool_rounds=1,
                ),
            ],
            edges=[],
            max_cycles=1,
            beam_width=1,
            use_scout=False,
        ),
    )

    # L155/L158/L159 propose_candidates boundary: <, ==, and > len(PROPOSAL_TIPS)
    n_tips = len(PROPOSAL_TIPS)
    for req_n in (n_tips - 1, n_tips, n_tips + 2):
        idx = {"k": 0}

        async def _uniq_llm(_p: str, _i: dict[str, int] = idx) -> str:
            _i["k"] += 1
            return f"cand-{_i['k']}"

        cands = await propose_candidates(
            g3, g3.topology.nodes[1], "proxy_ifeval", 0.5, "fb", _uniq_llm, req_n
        )
        assert len(cands) == req_n

    # L175/L176/L178 propose_candidates: exception continues, empty/same/dup skipped, < prompt accepted
    seq_replies: list[Any] = [
        RuntimeError("transient"),
        "   ",
        "".join(["m", "mm"]),  # non-interned copy of node.system_prompt
        "aaa",  # < "mmm" -> kills != -> < and <=
        "aaa",  # duplicate -> kills and->or
        "zzz",  # > "mmm"
    ]
    seq_it = iter(seq_replies)

    async def _seq_llm(_p: str) -> str:
        nxt = next(seq_it)
        if isinstance(nxt, Exception):
            raise nxt
        return str(nxt)

    out_cands = await propose_candidates(
        g3, g3.topology.nodes[1], "proxy_ifeval", 0.5, "fb", _seq_llm, len(seq_replies)
    )
    assert out_cands == ["aaa", "zzz"]

    # L188/L189/L190/L199 spawn_challenger exact id/name/generation & non-interned target node update
    child = spawn_challenger(g3, "".join(["b", "bb"]), "NEW_PROMPT")
    assert len(child.id) == 12
    assert child.name == "reflect-abcdef"
    assert child.generation == 2
    assert [n.system_prompt for n in child.topology.nodes] == ["mmm", "NEW_PROMPT", "mmm"]

    # L225/L226/L228 _target_node non-interned match & missing fallback to nodes[0]
    g3_non_intern = g3.model_copy(deep=True)
    g3_non_intern.topology.entry_node = "".join(["b", "bb"])
    assert _target_node(g3_non_intern).id == "bbb"
    g3_miss = g3.model_copy(deep=True)
    g3_miss.topology.entry_node = "no-such-node"
    assert _target_node(g3_miss).id == "aaa"

    # L251 _attribute_failure_to_node catches Exception -> None
    async def _boom(_p: str) -> str:
        raise RuntimeError("boom")

    assert await _attribute_failure_to_node(g3, "trace", _boom) is None

    # L281 _select_target_node non-interned attributed node id matches exact node (kills >= and is)
    async def _pick_bbb(_p: str) -> str:
        return "".join(["b", "bb"])

    picked = await _select_target_node(g3, "trace", _pick_bbb, node_attribution=True)
    assert picked.id == "bbb"

    # L303/L308/L309/L311 _triage_candidates: prefilter=None preserves all; filter/deprioritize/allow routing
    _, ord_none, def_none = _triage_candidates(
        ["c1", "c2"], g3, g3.topology.nodes[1], "proxy_ifeval", None
    )
    assert ord_none == ["c1", "c2"] and def_none == []

    pf_tri = _ReflectFakePrefilter({"c_filt": "filter", "c_dep": "dep", "c_ok": "allow"})
    _, ord_pf, def_pf = _triage_candidates(
        ["c_filt", "c_dep", "c_ok"],
        g3,
        g3.topology.nodes[1],
        "proxy_ifeval",
        pf_tri,  # type: ignore[arg-type]
    )
    assert ord_pf == ["c_ok"] and def_pf == ["c_dep"]
    await _assert_reflect_eval_and_improve_contracts(g3, _seq_llm, _ReflectFakePrefilter)
    await _assert_reflect_sampling_and_node_selection_contracts(g3)
