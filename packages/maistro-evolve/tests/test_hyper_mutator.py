"""LLM hyper-mutator: guided typed-slot mutation with propose→verify acceptance
(ADR-070126-6386 v2). Stub LLM + stub harness — no network, no agents."""

from __future__ import annotations

import inspect
import json
import random
from types import SimpleNamespace
from typing import Any

import pytest

from maistro_evolve.cycle import EvolutionConfig, EvolutionCycle
from maistro_evolve.diversity import _random_genome
from maistro_evolve.fitness import hard_gate_threshold
from maistro_evolve.fixer_genome import FixerGenome, render_system_prompt, to_prompt_payload
from maistro_evolve.hyper_mutator import (
    HYPER_TIPS,
    HyperMutationOutcome,
    _reconcile_verification,
    _weakest,
    build_hyper_prompt,
    entry_node,
    hyper_mutate,
    parse_fixer_proposal,
    propose_fixer_candidates,
    slot_lineage,
    spawn_fixer_challenger,
)
from maistro_evolve.types import EvalResult


def _llm(reply: str):
    async def call(prompt: str) -> str:
        return reply

    return call


class _FakeHarness:
    """evaluate_genome returns a fixed score (optionally stubbed metadata)."""

    def __init__(self, score: float, stub: bool = False) -> None:
        self.score = score
        self.stub = stub
        self.evaluated: list[str] = []

    async def evaluate_genome(self, genome, benchmarks, llm_call=None):  # type: ignore[no-untyped-def]
        self.evaluated.append(genome.id)
        return [
            EvalResult(
                benchmark=benchmarks[0],
                score=self.score,
                metadata={"stub": True} if self.stub else {},
            )
        ]


def _scored_fixer_genome(score: float = 0.5):
    g = _random_genome()
    # Pin the one slot the hyper_mutate tests below propose a value for.
    # _random_genome draws tdd_rigor as round(random.uniform(0, 1), 2) — 101
    # discrete values — and those tests propose {"tdd_rigor": 0.95}.
    # parse_fixer_proposal deliberately rejects a no-op proposal
    # (`return None if candidate == base else candidate`), so a 1-in-101
    # collision produced zero candidates and an outcome reporting the
    # misleading reason="no_candidate_beat_baseline" — a ~1%-per-run flake.
    # Per this package's CLAUDE.md: randomness is unseeded, so don't let a test
    # depend on a random draw differing from a literal.
    entry = next((n for n in g.topology.nodes if n.id == g.topology.entry_node), None)
    if entry is not None and entry.fixer is not None:
        entry.fixer.tdd_rigor = 0.10
    g.eval_scores = {"code_rsi": score}
    g.fitness_score = score * 100
    return g


# --------------------------------------------------------------------------- #
# parse_fixer_proposal
# --------------------------------------------------------------------------- #


def test_partial_proposal_merges_onto_base() -> None:
    base = FixerGenome()
    out = parse_fixer_proposal('{"test_style": "strict_tdd", "tdd_rigor": 0.9}', base)
    assert out is not None
    assert out.test_style.value == "strict_tdd"
    assert out.tdd_rigor == 0.9
    assert out.strategy == base.strategy  # omitted fields keep their value


def test_unknown_keys_ignored_and_floats_clamped() -> None:
    base = FixerGenome()
    out = parse_fixer_proposal('{"tdd_rigor": 7.5, "sparkle": true}', base)
    assert out is not None
    assert out.tdd_rigor == 1.0  # clamped into [0, 1]


def test_bad_enum_rejects_the_whole_proposal() -> None:
    assert parse_fixer_proposal('{"risk": "yolo"}', FixerGenome()) is None


def test_code_fences_and_prose_tolerated() -> None:
    reply = 'Diagnosis: too timid.\n```json\n{"risk": "bold"}\n```'
    out = parse_fixer_proposal(reply, FixerGenome())
    assert out is not None and out.risk.value == "bold"


def test_no_change_or_garbage_is_unusable() -> None:
    base = FixerGenome()
    assert parse_fixer_proposal(json.dumps({}), base) is None
    assert parse_fixer_proposal('{"risk": "balanced"}', base) is None  # identical to base
    assert parse_fixer_proposal("not json", base) is None


def test_memory_fields_are_writable() -> None:
    out = parse_fixer_proposal(
        '{"learned_failures": "docstring-only edits score poorly"}', FixerGenome()
    )
    assert out is not None
    assert out.learned_failures == "docstring-only edits score poorly"


# --------------------------------------------------------------------------- #
# spawn_fixer_challenger / slot_lineage / prompt
# --------------------------------------------------------------------------- #


def test_challenger_carries_new_fixer_and_lineage() -> None:
    g = _scored_fixer_genome()
    new_fixer = FixerGenome(goals="add real tests")
    child = spawn_fixer_challenger(g, new_fixer)
    assert child.id != g.id
    assert child.parent_a_id == g.id
    assert child.generation == g.generation + 1
    assert child.eval_scores == {}
    entry = next(n for n in child.topology.nodes if n.id == child.topology.entry_node)
    assert entry.fixer == new_fixer
    # system_prompt is re-rendered so the visible prompt can't drift from the slots.
    assert entry.system_prompt == render_system_prompt(new_fixer)
    assert child.harness_params["origin"] == "hyper_mutator"


def test_slot_lineage_walks_ancestors_worst_to_best() -> None:
    grandparent = _scored_fixer_genome(0.9)
    parent = _scored_fixer_genome(0.3)
    child = _scored_fixer_genome(0.5)
    parent.parent_a_id = grandparent.id
    child.parent_a_id = parent.id
    lineage = slot_lineage(child, [grandparent, parent, child])
    assert [round(s, 1) for _, s in lineage] == [30.0, 90.0]  # worst → best


def test_prompt_grounds_in_slots_goal_and_lineage() -> None:
    f = FixerGenome(learned_failures="avoid docstring churn")
    prompt = build_hyper_prompt(
        f,
        "code_rsi",
        0.42,
        "tip text",
        lineage=[({"risk": "bold"}, 0.2)],
        goal="produce real tests",
        preferences="never add Co-Authored-By",
    )
    assert "avoid docstring churn" in prompt
    assert "produce real tests" in prompt
    assert "never add Co-Authored-By" in prompt
    assert "0.420" in prompt
    assert "tip text" in prompt
    assert '"risk": "bold"' in prompt


# --------------------------------------------------------------------------- #
# hyper_mutate: propose→verify acceptance
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_accepts_only_a_beating_challenger() -> None:
    g = _scored_fixer_genome(0.5)
    better = _FakeHarness(score=0.8)
    out = await hyper_mutate(
        g, better, _llm('{"tdd_rigor": 0.95}'), benchmarks=["code_rsi"], num_candidates=1
    )
    assert out is not None and out.accepted
    assert out.challenger is not None
    assert out.challenger.parent_a_id == g.id

    worse = _FakeHarness(score=0.2)
    out2 = await hyper_mutate(
        g, worse, _llm('{"tdd_rigor": 0.95}'), benchmarks=["code_rsi"], num_candidates=1
    )
    assert out2 is not None and not out2.accepted
    assert out2.challenger is None
    assert out2.reason == "no_candidate_beat_baseline"


@pytest.mark.asyncio
async def test_stub_scores_are_never_accepted() -> None:
    g = _scored_fixer_genome(0.1)
    stub_harness = _FakeHarness(score=0.99, stub=True)
    out = await hyper_mutate(
        g, stub_harness, _llm('{"risk": "bold"}'), benchmarks=["code_rsi"], num_candidates=1
    )
    assert out is not None and not out.accepted  # SPEC-202: noise is not evidence


@pytest.mark.asyncio
async def test_returns_none_without_fixer_or_llm_or_score() -> None:
    g = _scored_fixer_genome(0.5)
    for n in g.topology.nodes:
        n.fixer = None
    assert await hyper_mutate(g, _FakeHarness(0.9), _llm("{}")) is None  # no fixer

    g2 = _scored_fixer_genome(0.5)
    assert await hyper_mutate(g2, _FakeHarness(0.9), None) is None  # no llm

    g3 = _random_genome()  # never evaluated — no baseline
    assert await hyper_mutate(g3, _FakeHarness(0.9), _llm("{}")) is None


@pytest.mark.asyncio
async def test_llm_errors_yield_no_candidates_not_a_crash() -> None:
    async def boom(prompt: str) -> str:
        raise RuntimeError("gateway down")

    g = _scored_fixer_genome(0.5)
    out = await hyper_mutate(g, _FakeHarness(0.9), boom, benchmarks=["code_rsi"])
    assert out is not None and out.candidate_count == 0 and not out.accepted


# --------------------------------------------------------------------------- #
# cycle routing: typed-fixer genomes go to the hyper-mutator, not reflection
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_self_improve_routes_fixer_genomes_through_hyper_mutator() -> None:
    from maistro_evolve.population import PopulationStore

    store = PopulationStore()
    g = _scored_fixer_genome(0.5)
    store.add(g)
    harness = _FakeHarness(score=0.9)
    cycle = EvolutionCycle(harness=harness)  # type: ignore[arg-type]
    cfg = EvolutionConfig(target_benchmarks=["code_rsi"], self_improve_candidates=1)

    await cycle._self_improve_top(store, cfg, _llm('{"tdd_rigor": 0.9}'))

    genomes = store.list_all()
    children = [x for x in genomes if x.harness_params.get("origin") == "hyper_mutator"]
    assert len(children) == 1  # the accepted challenger joined the population
    parent = next(x for x in genomes if x.id == g.id)
    assert parent.harness_params["last_hyper_mutation"]["accepted"] is True
    assert "hyper_history" in parent.harness_params


class TestHyperMutatorMutationHardening:
    def test_outcome_defaults_entry_node_and_slot_lineage(self) -> None:
        outcome = HyperMutationOutcome(benchmark="code_rsi", baseline_score=0.5)
        assert outcome.candidate_count == 0
        assert outcome.accepted is False

        # entry_node: non-interned match in middle of 3 nodes, fallback to nodes[0], empty -> None.
        base = _scored_fixer_genome(0.5)
        n_a = base.topology.nodes[0].model_copy(deep=True)
        n_a.id = "aaa"
        n_m = base.topology.nodes[0].model_copy(deep=True)
        n_m.id = "mid"
        n_z = base.topology.nodes[0].model_copy(deep=True)
        n_z.id = "zzz"
        base.topology.nodes = [n_a, n_m, n_z]
        base.topology.entry_node = "".join(["m", "id"])
        assert entry_node(base) is n_m

        base.topology.entry_node = "absent"
        assert entry_node(base) is n_a

        base.topology.nodes = []
        assert entry_node(base) is None

        # slot_lineage: 12-hop chain caps at 10; skips missing fixer/score/nodes; breaks on unknown parent.
        chain: list[Any] = []
        prev_id: str | None = None
        for i in range(12):
            anc = _scored_fixer_genome(0.1 + i * 0.05)
            anc.id = f"anc-{i}"
            anc.parent_a_id = prev_id
            anc.fitness_score = 0.1 + i * 0.05
            chain.append(anc)
            prev_id = anc.id
        leaf = _scored_fixer_genome(0.9)
        leaf.parent_a_id = prev_id
        lin = slot_lineage(leaf, chain)
        assert len(lin) == 10

        # Ancestors with empty nodes, fixer=None, or fitness_score=None are skipped cleanly.
        a_no_nodes = _scored_fixer_genome(0.2)
        a_no_nodes.id = "no-nodes"
        a_no_nodes.topology.nodes = []
        a_no_nodes.fitness_score = 0.2
        a_no_nodes.parent_a_id = "missing-parent"

        a_no_fixer = _scored_fixer_genome(0.3)
        a_no_fixer.id = "no-fixer"
        a_no_fixer.topology.nodes[0].fixer = None
        a_no_fixer.fitness_score = 0.3
        a_no_fixer.parent_a_id = "no-nodes"

        a_no_score = _scored_fixer_genome(0.4)
        a_no_score.id = "no-score"
        a_no_score.fitness_score = None
        a_no_score.parent_a_id = "no-fixer"

        a_ok = _scored_fixer_genome(0.5)
        a_ok.id = "ok-anc"
        a_ok.fitness_score = 0.5
        a_ok.parent_a_id = "no-score"

        child = _scored_fixer_genome(0.6)
        child.parent_a_id = "ok-anc"
        lin2 = slot_lineage(child, [a_no_nodes, a_no_fixer, a_no_score, a_ok])
        assert len(lin2) == 1 and lin2[0][1] == 0.5

    def test_prompt_parser_and_spawn_challenger_exact_contracts(self) -> None:
        assert (
            inspect.signature(build_hyper_prompt).parameters["lineage"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(propose_fixer_candidates).parameters["lineage"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(hyper_mutate).parameters["benchmarks"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert inspect.signature(hyper_mutate).parameters["num_candidates"].default == 2

        fixer = FixerGenome(tdd_rigor=0.5, temperature=0.7)
        prompt_no_hist = build_hyper_prompt(fixer, "code_rsi", 0.4, "tip")
        assert json.dumps(to_prompt_payload(fixer), indent=2) in prompt_no_hist
        assert "Prior proposals" not in prompt_no_hist

        prompt_hist = build_hyper_prompt(
            fixer,
            "code_rsi",
            0.4,
            "tip",
            history=[("zeta", 0.2), ("alpha", 0.9)],
        )
        assert "Prior proposals" in prompt_hist
        assert prompt_hist.index("score=0.200  zeta") < prompt_hist.index("score=0.900  alpha")

        # _extract_json_object & parse_fixer_proposal: fences, invalid braces, clamping bounds.
        assert parse_fixer_proposal('```json\n{"tdd_rigor": 0.8}\n```', fixer) is not None
        assert parse_fixer_proposal('{"tdd_rigor": 0.8}', fixer) is not None
        assert parse_fixer_proposal("prose {not valid json} tail", fixer) is None

        clamped_low = parse_fixer_proposal('{"tdd_rigor": -5.0, "temperature": -1.0}', fixer)
        assert (
            clamped_low is not None
            and clamped_low.tdd_rigor == 0.0
            and clamped_low.temperature == 0.0
        )
        mid_temp = parse_fixer_proposal('{"temperature": 0.5}', fixer)
        assert mid_temp is not None and mid_temp.temperature == 0.5
        high_mid = parse_fixer_proposal('{"temperature": 1.5}', fixer)
        assert high_mid is not None and high_mid.temperature == 1.5
        clamped_high = parse_fixer_proposal('{"temperature": 5.0}', fixer)
        assert clamped_high is not None and clamped_high.temperature == 2.0

        # spawn_fixer_challenger: deep copy, exact id[:12], name[:6], gen+1 (3->4 kills |/^), entry match & break.
        parent = _scored_fixer_genome(0.5)
        parent.id = "abcdefghijkl"
        parent.generation = 3
        n_a = parent.topology.nodes[0].model_copy(deep=True)
        n_a.id = "aaa"
        n_m1 = parent.topology.nodes[0].model_copy(deep=True)
        n_m1.id = "mid"
        n_m2 = parent.topology.nodes[0].model_copy(deep=True)
        n_m2.id = "mid"
        n_z = parent.topology.nodes[0].model_copy(deep=True)
        n_z.id = "zzz"
        parent.topology.nodes = [n_a, n_m1, n_m2, n_z]
        parent.topology.entry_node = "".join(["m", "id"])
        orig_parent_fixer = n_m1.fixer

        new_fixer = FixerGenome(tdd_rigor=0.99, risk="bold")
        child = spawn_fixer_challenger(parent, new_fixer)
        assert len(child.id) == 12
        assert child.name == "hyper-abcdef"
        assert child.generation == 4
        assert parent.topology.nodes[1].fixer == orig_parent_fixer
        assert child.topology.nodes[0].fixer != new_fixer
        assert child.topology.nodes[1].fixer == new_fixer
        assert child.topology.nodes[2].fixer != new_fixer  # kills break -> continue
        assert child.topology.nodes[3].fixer != new_fixer

        # _weakest with benchmarks=None vs subset.
        parent.eval_scores = {"b1": 0.1, "b2": 0.5}
        assert _weakest(parent, None) == "b1"
        assert _weakest(parent, ["b2"]) == "b2"

    async def _assert_hyper_mutate_selection_and_margin_contracts(self) -> None:
        # hyper_mutate: prefilter skips 1st, stub skips 2nd, 3rd/4th/5th test best_score > and tie, results[0], margin.
        g = _scored_fixer_genome(0.5)
        proposals = iter(
            [
                '{"tdd_rigor": 0.11}',
                '{"tdd_rigor": 0.22}',
                '{"tdd_rigor": 0.33}',
                '{"tdd_rigor": 0.44}',
                '{"tdd_rigor": 0.55}',
            ]
        )

        async def _prop_llm(_p: str) -> str:
            return next(proposals)

        pf_calls = 0

        class _SkipFirstPF:
            def __init__(self) -> None:
                self.ledger = SimpleNamespace(record=lambda _c, _r: None)

            def decide(self, _c: Any, _b: list[str]) -> Any:
                nonlocal pf_calls
                pf_calls += 1
                return SimpleNamespace(
                    verdict="block" if pf_calls == 1 else "allow", summary=lambda: {}
                )

            def would_filter(self, dec: Any) -> bool:
                return dec.verdict == "block"

            def observe_outcome(self, *_a: Any, **_k: Any) -> None:
                pass

        eval_results = iter(
            [
                [EvalResult(benchmark="code_rsi", score=0.99, metadata={"stub": True})],
                [
                    EvalResult(benchmark="code_rsi", score=0.70, metadata={"evidence": "first"}),
                    EvalResult(benchmark="code_rsi", score=0.10, metadata={"evidence": "wrong"}),
                ],
                [
                    EvalResult(benchmark="code_rsi", score=0.80, metadata={"evidence": "winner"}),
                    EvalResult(benchmark="code_rsi", score=0.10, metadata={"evidence": "wrong"}),
                ],
                [
                    EvalResult(benchmark="code_rsi", score=0.75, metadata={"evidence": "worse"}),
                    EvalResult(benchmark="code_rsi", score=0.95, metadata={"evidence": "wrong"}),
                ],
            ]
        )

        class _SeqHarness:
            async def evaluate_genome(
                self, _genome: Any, _benchmarks: list[str], _llm: Any = None
            ) -> list[EvalResult]:
                return next(eval_results)

        out = await hyper_mutate(
            g,
            _SeqHarness(),  # type: ignore[arg-type]
            _prop_llm,
            benchmarks=["code_rsi"],
            num_candidates=5,
            accept_margin=0.25,
            prefilter=_SkipFirstPF(),  # type: ignore[arg-type]
        )
        assert out is not None and out.accepted is True
        assert out.best_candidate_score == pytest.approx(0.80)
        assert (
            out.best_candidate_slots is not None and out.best_candidate_slots["tdd_rigor"] == 0.44
        )
        assert out.challenger is not None and out.challenger_id == out.challenger.id
        assert out.challenger.eval_scores["code_rsi"] == pytest.approx(0.80)
        assert out.challenger.eval_evidence["code_rsi"] == "winner"

        # Kills L226 (node.id == entry_node -> >=): a non-entry node sorting > entry_node before entry_node.
        multi = _scored_fixer_genome(0.5)
        extra = multi.topology.nodes[0].model_copy(update={"id": "zzz_other", "fixer": None})
        multi.topology.nodes.insert(0, extra)
        spawned = spawn_fixer_challenger(multi, FixerGenome(tdd_rigor=0.93))
        assert spawned.topology.nodes[0].fixer is None
        assert spawned.topology.nodes[1].fixer is not None
        assert spawned.topology.nodes[1].fixer.tdd_rigor == pytest.approx(0.93)

        # Kills L268 (num_candidates <= len(HYPER_TIPS) -> == / is / <):
        # (a) num_candidates=1 calls llm_call exactly once (not len(HYPER_TIPS) times).
        seen_one: list[str] = []

        async def _rec_one(prompt: str) -> str:
            seen_one.append(prompt)
            return '{"tdd_rigor": 0.91}'

        await propose_fixer_candidates(FixerGenome(), "code_rsi", 0.5, _rec_one, num_candidates=1)
        assert len(seen_one) == 1

        # (b) num_candidates == len(HYPER_TIPS) uses random.sample (shuffled), not unshuffled HYPER_TIPS.
        random.seed(42)
        seen_all: list[str] = []

        async def _rec_all(prompt: str) -> str:
            seen_all.append(prompt)
            return '{"tdd_rigor": 0.91}'

        await propose_fixer_candidates(
            FixerGenome(), "code_rsi", 0.5, _rec_all, num_candidates=len(HYPER_TIPS)
        )
        assert len(seen_all) == len(HYPER_TIPS)
        ordered_tips = [next(t for t in HYPER_TIPS if t in prompt) for prompt in seen_all]
        assert ordered_tips != list(HYPER_TIPS)

        # Exact margin tie (0.5 + 0.2 == 0.7) is NOT accepted and challenger_id is None (kills > -> >=, + -> -, L413).
        out_tie = await hyper_mutate(
            _scored_fixer_genome(0.5),
            _FakeHarness(score=0.7),  # type: ignore[arg-type]
            _llm('{"tdd_rigor": 0.91}'),
            benchmarks=["code_rsi"],
            num_candidates=1,
            accept_margin=0.2,
        )
        assert out_tie is not None and out_tie.accepted is False and out_tie.challenger_id is None

    @pytest.mark.asyncio
    async def test_propose_reconcile_and_hyper_mutate_exact_contracts(self) -> None:
        fixer = FixerGenome(tdd_rigor=0.5)
        # num_candidates == len(HYPER_TIPS) (5) and > len(HYPER_TIPS) (11: 11-5=6 differs from all 11 ops).
        calls: list[str] = []

        async def _count_llm(prompt: str) -> str:
            calls.append(prompt)
            return json.dumps({"tdd_rigor": round(0.01 * len(calls), 2)})

        c5 = await propose_fixer_candidates(fixer, "code_rsi", 0.5, _count_llm, len(HYPER_TIPS))
        assert len(calls) == len(HYPER_TIPS) and len(c5) == len(HYPER_TIPS)

        calls.clear()
        c11 = await propose_fixer_candidates(fixer, "code_rsi", 0.5, _count_llm, 11)
        assert len(calls) == 11 and len(c11) == 11

        # First call raises, second returns garbage (None), third returns valid -> continues through both!
        seq = iter(["RAISE", "not-json", '{"risk": "bold"}'])

        async def _seq_llm(_prompt: str) -> str:
            nxt = next(seq)
            if nxt == "RAISE":
                raise RuntimeError("transient")
            return nxt

        c_mixed = await propose_fixer_candidates(fixer, "code_rsi", 0.5, _seq_llm, 3)
        assert len(c_mixed) == 1 and c_mixed[0].risk == "bold"

        # _reconcile_verification: empty, stub in [0] vs [1], prefilter observe_outcome & threshold edges.
        challenger = _scored_fixer_genome(0.5)
        assert _reconcile_verification(None, None, challenger, [], "code_rsi") is False
        stub0 = [
            EvalResult(benchmark="code_rsi", score=0.9, metadata={"stub": True}),
            EvalResult(benchmark="code_rsi", score=0.9, metadata={}),
        ]
        assert _reconcile_verification(None, None, challenger, stub0, "code_rsi") is False

        observed: list[tuple[Any, bool, str]] = []

        class _FakePrefilter:
            def __init__(self) -> None:
                self.ledger = SimpleNamespace(record=lambda _c, _r: None)

            def observe_outcome(self, decision: Any, *, passed: bool, genome_id: str) -> None:
                observed.append((decision.verdict, passed, genome_id))

        pf = _FakePrefilter()
        thresh = hard_gate_threshold("code_rsi")
        real_at = [
            EvalResult(benchmark="code_rsi", score=thresh, metadata={}),
            EvalResult(benchmark="code_rsi", score=0.0, metadata={}),
        ]
        real_above = [
            EvalResult(benchmark="code_rsi", score=thresh + 0.1, metadata={}),
            EvalResult(benchmark="code_rsi", score=0.0, metadata={}),
        ]
        real_below = [
            EvalResult(benchmark="code_rsi", score=max(0.0, thresh - 0.1), metadata={}),
            EvalResult(benchmark="code_rsi", score=1.0, metadata={}),
        ]
        # decision=None and verdict="allow" (non-interned) do NOT call observe_outcome.
        assert _reconcile_verification(pf, None, challenger, real_at, "code_rsi") is True  # type: ignore[arg-type]
        assert (
            _reconcile_verification(
                pf,
                SimpleNamespace(verdict="".join(["al", "low"])),
                challenger,
                real_at,
                "code_rsi",  # type: ignore[arg-type]
            )
            is True
        )
        assert observed == []

        # verdicts < "allow" and > "allow" both call observe_outcome; threshold ==, >, < all checked.
        _reconcile_verification(
            pf, SimpleNamespace(verdict="a_block"), challenger, real_at, "code_rsi"
        )  # type: ignore[arg-type]
        _reconcile_verification(
            pf, SimpleNamespace(verdict="z_block"), challenger, real_above, "code_rsi"
        )  # type: ignore[arg-type]
        _reconcile_verification(
            pf, SimpleNamespace(verdict="z_block"), challenger, real_below, "code_rsi"
        )  # type: ignore[arg-type]
        assert [(v, p) for v, p, _ in observed] == [
            ("a_block", True),
            ("z_block", True),
            ("z_block", False),
        ]
        await self._assert_hyper_mutate_selection_and_margin_contracts()
