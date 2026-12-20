from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest

from maistro_evolve import fitness as fitness_mod
from maistro_evolve.curriculum import RESERVED_BENCHMARK_PREFIX
from maistro_evolve.fitness import (
    _ELO_FLOOR,
    _ELO_SPREAD,
    _HARD_GATE_THRESHOLDS,
    _check_hard_gate,
    _cost_efficiency,
    _diversity_bonus,
    _elo_bonus,
    _evidence_hash,
    _latency_efficiency,
    _weighted_eval_score,
    compute_fitness,
    hard_gate_threshold,
    hard_gate_thresholds,
)
from maistro_evolve.objective import DEFAULT_OBJECTIVE
from maistro_evolve.types import DAGTopology, EvalWeights, NodeGenome, PipelineGenome


def _genome(eval_scores=None, harness_params=None):
    return PipelineGenome(
        id="test-g1",
        name="test",
        topology=DAGTopology(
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
        eval_weights=EvalWeights(),
        eval_scores=eval_scores or {},
        harness_params=harness_params or {},
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


class TestHardGate:
    def test_empty_scores_fails(self):
        g = _genome()
        passed, failures = _check_hard_gate(g)
        assert not passed
        assert len(failures) > 0

    def test_all_scores_above_gate_passes(self):
        scores = {k: v + 0.1 for k, v in _HARD_GATE_THRESHOLDS.items()}
        g = _genome(eval_scores=scores)
        passed, failures = _check_hard_gate(g)
        assert passed
        assert failures == []

    def test_one_below_gate_fails(self):
        scores = {k: v + 0.1 for k, v in _HARD_GATE_THRESHOLDS.items()}
        scores["proxy_ifeval"] = 0.1
        g = _genome(eval_scores=scores)
        passed, failures = _check_hard_gate(g)
        assert not passed
        assert any("proxy_ifeval" in f for f in failures)

    def test_gate_thresholds_cover_every_registered_proxy_benchmark(self):
        """Derived from the registry, not hand-listed.

        The previous version asserted a hardcoded set of 8 including `osworld`,
        which cannot produce a score at all (`run_osworld` raises and is not
        registered). That made the enumeration look complete while gating a
        benchmark that never runs — and it would not have noticed a newly
        registered benchmark arriving with no threshold.
        """
        from maistro_evolve.benchmarks import PROXY_BENCHMARKS

        assert set(PROXY_BENCHMARKS) <= set(_HARD_GATE_THRESHOLDS)

    def test_unrunnable_osworld_is_not_gated(self):
        """Both spellings: the registry uses `proxy_`-prefixed identifiers
        (SPEC-202), so asserting only the bare name would pass vacuously while
        a `proxy_osworld` entry sat in the threshold dict gating nothing."""
        from maistro_evolve.benchmarks import PROXY_BENCHMARKS

        for name in ("osworld", "proxy_osworld"):
            assert name not in PROXY_BENCHMARKS
            assert name not in _HARD_GATE_THRESHOLDS

    def test_benchmark_without_a_tuned_threshold_still_gets_gated(self):
        """The fail-open hole: the gate used to iterate the threshold dict and
        test `if bench in scores`, so any benchmark absent from that dict passed
        unconditionally — including `code_rsi`, the only one the RSI loop scores.
        """
        passed, failures = _check_hard_gate(_genome(eval_scores={"code_rsi": 0.0}))
        assert not passed
        assert any("code_rsi" in f and "default floor" in f for f in failures)

    def test_rejected_rsi_fix_cannot_breed(self):
        """`code_rsi` collapses to exactly 0.0 when the fix is rejected or the
        test signal is stubbed. Such a genome used to pass the gate and compete
        on cost/latency/diversity alone."""
        genome = _genome(eval_scores={"code_rsi": 0.0})
        assert compute_fitness(genome, [genome]).total == 0.0

    def test_a_real_rsi_score_still_passes(self):
        """Fail-closed must not mean fail-always: a subset run scoring one
        genuine benchmark still breeds."""
        passed, failures = _check_hard_gate(_genome(eval_scores={"code_rsi": 0.636}))
        assert passed and failures == []

    def test_subset_runs_are_not_penalised_for_skipped_benchmarks(self):
        """The property the old implementation got right, preserved."""
        passed, failures = _check_hard_gate(_genome(eval_scores={"ifeval": 0.9}))
        assert passed and failures == []

    @pytest.mark.ac("SPEC-282/AC-7")
    def test_self_generated_scores_fail_the_hard_gate(self):
        """SPEC-282 AC-7: curriculum practice scores are not external evidence.

        A perfect self-generated score alongside genuine external evidence
        still fails the gate — the practice number cannot satisfy it, and the
        failure names the reserved key so the refusal is legible.
        """
        passed, failures = _check_hard_gate(
            _genome(
                eval_scores={
                    "proxy_ifeval": 0.9,
                    "self_generated/challenge-1": 1.0,
                }
            )
        )
        assert not passed
        assert any("self_generated/challenge-1" in f for f in failures)

    @pytest.mark.ac("SPEC-282/AC-7")
    def test_genome_scored_only_on_curriculum_cannot_breed(self):
        """SPEC-282 AC-7: no external evidence means no hard-gate pass — even
        with a perfect self-generated score."""
        genome = _genome(eval_scores={"self_generated/challenge-1": 1.0})
        passed, failures = _check_hard_gate(genome)
        assert not passed
        assert any("no external benchmarks" in f for f in failures)
        result = compute_fitness(genome, [genome])
        assert not result.passed_hard_gate
        assert result.total == 0.0


class TestWeightedEvalScore:
    def test_empty_scores_returns_zero(self):
        g = _genome()
        assert _weighted_eval_score(g) == 0.0

    def test_all_ones(self):
        scores = dict.fromkeys(EvalWeights.model_fields, 1.0)
        g = _genome(eval_scores=scores)
        assert abs(_weighted_eval_score(g) - 1.0) < 0.001

    def test_all_zeros(self):
        scores = dict.fromkeys(EvalWeights.model_fields, 0.0)
        g = _genome(eval_scores=scores)
        assert _weighted_eval_score(g) == 0.0

    def test_partial_scores(self):
        scores = {"proxy_ifeval": 0.8, "proxy_bfcl": 0.6}
        g = _genome(eval_scores=scores)
        score = _weighted_eval_score(g)
        assert 0.0 < score < 1.0

    @pytest.mark.ac("SPEC-282/AC-7")
    def test_self_generated_scores_do_not_drive_the_weighted_score(self):
        """SPEC-282 AC-7: curriculum practice scores are excluded outright.

        Naive inclusion would both add the practice score at the default
        weight (0.15 * 1.0) and shift the renormalisation denominator,
        lifting 0.5 of external evidence to ~0.75. Exclusion keeps the
        weighted score driven by external benchmarks only.
        """
        g = _genome(eval_scores={"proxy_ifeval": 0.5, "self_generated/challenge-1": 1.0})
        assert _weighted_eval_score(g) == pytest.approx(0.5)


class TestCostEfficiency:
    def test_missing_cost_is_unknown_not_perfect(self):
        # #853: absence of a cost measurement is scored pessimistically
        # (None -> missing-evidence credit), never as a perfect free run.
        g = _genome(harness_params={})
        assert _cost_efficiency(g) is None

    def test_zero_cost_is_not_evidence_of_a_measured_free_run(self):
        g = _genome(harness_params={"total_cost_usd": 0.0})
        assert _cost_efficiency(g) is None

    def test_high_cost(self):
        g = _genome(harness_params={"total_cost_usd": 10.0})
        eff = _cost_efficiency(g)
        assert 0.0 < eff < 1.0

    def test_inversely_proportional(self):
        g1 = _genome(harness_params={"total_cost_usd": 1.0})
        g2 = _genome(harness_params={"total_cost_usd": 5.0})
        assert _cost_efficiency(g1) > _cost_efficiency(g2)


class TestLatencyEfficiency:
    def test_missing_latency_is_unknown_not_perfect(self):
        # #853: same missing-data policy as cost.
        g = _genome(harness_params={})
        assert _latency_efficiency(g) is None

    def test_inversely_proportional(self):
        g1 = _genome(harness_params={"avg_latency_seconds": 1.0})
        g2 = _genome(harness_params={"avg_latency_seconds": 10.0})
        assert _latency_efficiency(g1) > _latency_efficiency(g2)


class TestComputeFitness:
    def test_failed_hard_gate_zero_fitness(self):
        g = _genome(eval_scores={"proxy_ifeval": 0.1})
        fitness = compute_fitness(g, [g])
        assert fitness.total == 0.0
        assert not fitness.passed_hard_gate

    def test_passed_hard_gate_nonzero_fitness(self):
        scores = {k: v + 0.2 for k, v in _HARD_GATE_THRESHOLDS.items()}
        g = _genome(eval_scores=scores)
        fitness = compute_fitness(g, [g])
        assert fitness.passed_hard_gate
        assert fitness.total > 0.0

    def test_fitness_term_weights_sum_to_one(self):
        # Weights live on the population-owned objective since #853.
        total = sum(DEFAULT_OBJECTIVE.fitness_term_weights.model_dump().values())
        assert abs(total - 1.0) < 0.001

    def test_higher_eval_scores_higher_fitness(self):
        scores_low = {k: v + 0.05 for k, v in _HARD_GATE_THRESHOLDS.items()}
        scores_high = dict.fromkeys(_HARD_GATE_THRESHOLDS, 0.9)
        g_low = _genome(eval_scores=scores_low)
        g_high = _genome(eval_scores=scores_high)
        f_low = compute_fitness(g_low, [g_low])
        f_high = compute_fitness(g_high, [g_high])
        assert f_high.total > f_low.total

    def test_elo_bonus_requires_battle_evidence(self):
        # #853: a never-battled genome (no elo_battles evidence) earns nothing
        # from the Elo term — existence is not head-to-head evidence.
        scores = dict.fromkeys(_HARD_GATE_THRESHOLDS, 0.8)
        g = _genome(eval_scores=scores, harness_params={"avg_elo": 1400.0})
        assert _elo_bonus(g) is None

    def test_elo_bonus_increases_fitness(self):
        scores = dict.fromkeys(_HARD_GATE_THRESHOLDS, 0.8)
        g_no_elo = _genome(eval_scores=scores, harness_params={})
        g_with_elo = _genome(
            eval_scores=scores,
            harness_params={"avg_elo": 1400.0, "elo_battles": 12},
        )
        f_no = compute_fitness(g_no_elo, [g_no_elo])
        f_yes = compute_fitness(g_with_elo, [g_with_elo])
        assert f_yes.total > f_no.total

    def test_diversity_bonus_zero_when_population_has_no_other_genomes(self):
        # population length is >= 2 but every entry shares the genome's own
        # id, so the "other.id != genome.id" filter leaves distances empty.
        scores = dict.fromkeys(_HARD_GATE_THRESHOLDS, 0.8)
        g = _genome(eval_scores=scores)
        fitness = compute_fitness(g, [g, g])
        assert fitness.diversity_bonus == 0.0

    def test_diversity_bonus_positive_when_population_has_a_distinct_genome(self):
        scores = dict.fromkeys(_HARD_GATE_THRESHOLDS, 0.8)
        g = _genome(eval_scores=scores)
        other = _genome(eval_scores=scores)
        other.id = "test-g2"
        other.topology.nodes[0].temperature = 0.9
        fitness = compute_fitness(g, [g, other])
        assert fitness.diversity_bonus > 0.0

    def test_capability_score_is_immune_to_context_terms(self):
        # #853: Elo/diversity are context terms with explicit roles; they may
        # reorder candidates within their bounded share but can never move the
        # measured capability score.
        scores = dict.fromkeys(_HARD_GATE_THRESHOLDS, 0.8)
        plain = _genome(eval_scores=scores)
        padded = _genome(
            eval_scores=scores,
            harness_params={"avg_elo": 1400.0, "elo_battles": 50},
        )
        other = _genome(eval_scores=scores)
        other.id = "other-genome"
        other.topology.nodes[0].temperature = 0.95
        f_plain = compute_fitness(plain, [plain, other])
        f_padded = compute_fitness(padded, [padded, other])
        assert f_padded.capability_score == pytest.approx(f_plain.capability_score)
        assert f_padded.total > f_plain.total


class TestFitnessMutationContracts:
    """Comprehensive mutation contracts for thresholds, efficiency, diversity, Elo, evidence hash, and total formula."""

    def test_thresholds_constants_and_gate_boundaries(self) -> None:
        assert hard_gate_thresholds() == {
            "proxy_ifeval": 0.25,
            "proxy_bfcl": 0.20,
            "proxy_swebench": 0.15,
            "proxy_tau_bench": 0.20,
            "proxy_gaia": 0.30,
            "proxy_ragas": 0.25,
            "proxy_terminalbench": 0.20,
            "ifeval": 0.25,
            "bfcl": 0.20,
        }
        assert _ELO_FLOOR == 1000.0
        assert _ELO_SPREAD == 400.0
        assert hard_gate_threshold("proxy_ifeval") == 0.25
        assert hard_gate_threshold("unlisted_bench") == 0.01

        # Exact threshold passes hard gate (score < threshold, not <=)
        passed, failures = _check_hard_gate(_genome(eval_scores={"proxy_ifeval": 0.25}))
        assert passed is True
        assert failures == []

        # _weighted_eval_score: curriculum key sorted BEFORE external key ("zzz_ext" > "self_gen:a")
        g_mixed = _genome(
            eval_scores={
                f"{RESERVED_BENCHMARK_PREFIX}a": 1.0,
                "zzz_ext": 0.6,
            }
        )
        assert _weighted_eval_score(g_mixed) == pytest.approx(0.6)
        # Only curriculum key -> total_weight == 0 -> exact 0.0
        g_curr = _genome(eval_scores={f"{RESERVED_BENCHMARK_PREFIX}only": 0.9})
        assert _weighted_eval_score(g_curr) == 0.0

    def test_cost_latency_and_elo_efficiency_boundaries(self) -> None:
        # _cost_efficiency: ValueError, TypeError, <=0 (negative and 0), positive
        assert _cost_efficiency(_genome(harness_params={"total_cost_usd": "bad"})) is None
        assert _cost_efficiency(_genome(harness_params={"total_cost_usd": object()})) is None
        assert _cost_efficiency(_genome(harness_params={"total_cost_usd": -0.5})) is None
        assert _cost_efficiency(_genome(harness_params={"total_cost_usd": 0.0})) is None
        assert _cost_efficiency(_genome(harness_params={"total_cost_usd": 2.0})) == pytest.approx(
            1.0 / 3.0
        )

        # _latency_efficiency: ValueError, TypeError, <=0 (negative and 0), positive
        assert _latency_efficiency(_genome(harness_params={"avg_latency_seconds": "bad"})) is None
        assert (
            _latency_efficiency(_genome(harness_params={"avg_latency_seconds": object()})) is None
        )
        assert _latency_efficiency(_genome(harness_params={"avg_latency_seconds": -0.5})) is None
        assert _latency_efficiency(_genome(harness_params={"avg_latency_seconds": 0.0})) is None
        assert _latency_efficiency(
            _genome(harness_params={"avg_latency_seconds": 2.0})
        ) == pytest.approx(1.0 / 3.0)

        # _elo_bonus: invalid battles, <=0 battles, valid battles=1, missing/invalid/<=0/clamped avg_elo
        assert _elo_bonus(_genome(harness_params={"elo_battles": "bad", "avg_elo": 1200})) is None
        assert (
            _elo_bonus(_genome(harness_params={"elo_battles": object(), "avg_elo": 1200})) is None
        )
        assert _elo_bonus(_genome(harness_params={"elo_battles": -1, "avg_elo": 1200})) is None
        assert _elo_bonus(_genome(harness_params={"elo_battles": 0, "avg_elo": 1200})) is None
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1})) is None
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1, "avg_elo": "bad"})) is None
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1, "avg_elo": object()})) is None
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1, "avg_elo": -50.0})) is None
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1, "avg_elo": 0.0})) is None
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1, "avg_elo": 0.5})) == 0.0
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1, "avg_elo": 900.0})) == 0.0
        assert _elo_bonus(
            _genome(harness_params={"elo_battles": 1, "avg_elo": 1200.0})
        ) == pytest.approx(0.5)
        assert _elo_bonus(_genome(harness_params={"elo_battles": 1, "avg_elo": 1600.0})) == 1.0

    def test_diversity_bonus_evidence_hash_and_exact_total_formula(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        g_aaa = _genome(eval_scores={"proxy_ifeval": 0.8})
        g_aaa.id = "g_aaa"
        g_mid = _genome(
            eval_scores={"proxy_ifeval": 0.8},
            harness_params={
                "total_cost_usd": 2.0,
                "avg_latency_seconds": 3.0,
                "elo_battles": 5,
                "avg_elo": 1200.0,
            },
        )
        g_mid.id = "g_mid"
        g_mid_dup = _genome(eval_scores={"proxy_ifeval": 0.8})
        g_mid_dup.id = "g_mid".encode("ascii").decode("ascii")
        g_zzz = _genome(eval_scores={"proxy_ifeval": 0.8})
        g_zzz.id = "g_zzz"

        # len(population) < 2 -> exact 0.0 (both empty and 1 OTHER genome, kills < 2 -> < 1!)
        assert _diversity_bonus(g_mid, []) == 0.0
        assert _diversity_bonus(g_mid, [g_aaa]) == 0.0

        # Controlled trait vectors for exact distance, clamping, and 9-decimal rounding in _evidence_hash
        vec_map = {
            "g_aaa": [0.1234567894],
            "g_mid": [2.1234567894],
            "g_zzz": [5.1234567894],
        }
        monkeypatch.setattr(fitness_mod, "trait_vector", lambda g: vec_map.get(g.id, [0.0]))
        # Distances from g_mid (2.1234567894): to g_aaa = 2.0, to g_zzz = 3.0; g_mid_dup excluded!
        # avg_dist = (2.0 + 3.0) / 2 = 2.5 -> min(2.5 / 5.0, 1.0) = 0.5
        assert _diversity_bonus(g_mid, [g_aaa, g_mid_dup, g_zzz]) == pytest.approx(0.5)
        # Clamped at 1.0 when avg_dist > 5.0
        vec_map_far = {"g_aaa": [0.0], "g_mid": [10.0], "g_zzz": [20.0]}
        monkeypatch.setattr(fitness_mod, "trait_vector", lambda g: vec_map_far[g.id])
        assert _diversity_bonus(g_mid, [g_aaa, g_mid, g_zzz]) == 1.0

        # Restore vec_map and verify exact compute_fitness total formula + missing_evidence + failed gate capability=0.0
        monkeypatch.setattr(fitness_mod, "trait_vector", lambda g: vec_map.get(g.id, [0.0]))
        fc = compute_fitness(g_mid, [g_aaa, g_mid_dup, g_zzz], DEFAULT_OBJECTIVE)
        fw = DEFAULT_OBJECTIVE.fitness_term_weights
        expected_total = (
            0.8 * fw.eval_score
            + (1.0 / 3.0) * fw.cost_efficiency
            + (1.0 / 4.0) * fw.latency_efficiency
            + 0.5 * fw.diversity_bonus
            + 0.5 * fw.elo_bonus
        ) * 100.0
        assert fc.total == pytest.approx(expected_total, abs=1e-9)
        assert fc.missing_evidence == []

        failed = compute_fitness(_genome(eval_scores={"proxy_ifeval": 0.01}), [])
        assert failed.passed_hard_gate is False
        assert failed.capability_score == 0.0
        assert failed.missing_evidence == ["cost_efficiency", "latency_efficiency", "elo_bonus"]

        # Exact _evidence_hash verification: tests _num (None, ValueError, TypeError, round(..., 9)),
        # self_traits/population_traits round(..., 9), gid != genome.id (non-interned), and sort_keys=True
        sort_keys_seen: list[bool] = []
        orig_dumps = fitness_mod.json.dumps

        def spy_dumps(obj: object, **kwargs: object) -> str:
            if "sort_keys" in kwargs:
                sort_keys_seen.append(bool(kwargs["sort_keys"]))
            return orig_dumps(obj, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(fitness_mod.json, "dumps", spy_dumps)
        g_hash = _genome(
            eval_scores={"b_num": 0.1234567894},
            harness_params={
                "total_cost_usd": 2.0,
                "avg_latency_seconds": None,
                "avg_elo": "bad",
                "elo_battles": object(),
            },
        )
        g_hash.id = "g_mid"
        got_hash = _evidence_hash(g_hash, [g_aaa, g_mid_dup, g_zzz], DEFAULT_OBJECTIVE)
        assert sort_keys_seen[-1] is True
        expected_payload = {
            "objective": DEFAULT_OBJECTIVE.model_dump(),
            "eval_scores": {"b_num": 0.123456789},
            "cost_evidence": 2.0,
            "latency_evidence": None,
            "elo_evidence": None,
            "elo_battles_evidence": None,
            "transfer_evidence": None,
            "transfer_epsilon": fitness_mod.TRANSFER_EPSILON,
            "approved_for_promotion": False,
            "self_traits": [2.123456789],
            "population_traits": [
                ("g_aaa", [0.123456789]),
                ("g_zzz", [5.123456789]),
            ],
        }
        expected_blob = orig_dumps(expected_payload, sort_keys=True, separators=(",", ":"))
        assert got_hash == hashlib.sha256(expected_blob.encode("utf-8")).hexdigest()

        # _diversity_bonus returns 0.0 whenever len(population) < 2, even if population
        # contains a distinct genome (kills L277 len(population) < 2 -> < 1)
        assert fitness_mod._diversity_bonus(g_hash, [g_aaa]) == 0.0
