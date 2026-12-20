"""Stage 3 (ADR-070126-6386): code_rsi drives EvolutionCycle.

The tournament's competitors stop being a fixed roster and become an evolving
genome population: a genome is scored by the code fix its config produces
(the code_rsi benchmark), and EvolutionCycle culls/breeds toward the configs
that fix code best. These tests pin the bridge + the evolution wiring with a
fast injected fix-and-score (no real agents/network).
"""

from __future__ import annotations

import pytest

from maistro_evolve.diversity import _random_genome
from maistro_evolve.population import PopulationStore
from maistro_evolve.types import EvalResult, NodeGenome
from maistro_rsi.evolve_bridge import (
    genome_to_competitor,
    make_code_rsi_runner,
    run_evolution,
    seed_population,
)


@pytest.mark.ac("ADR-070126-6386/stage3")
def test_genome_to_competitor_uses_entry_node() -> None:
    g = _random_genome()
    entry = next(n for n in g.topology.nodes if n.id == g.topology.entry_node)
    comp = genome_to_competitor(g)
    assert comp.model == entry.model
    # _random_genome() seeds a FixerGenome (ADR-070126-6386 v2) on every node, so
    # the competitor's sampling knobs come from the fixer's own dials, not the
    # bare node field — see test_genome_to_competitor_without_fixer_falls_back_to_node
    # for the pre-genome legacy path. reasoning_effort and temperature are mutually
    # exclusive at the LLM callable (reasoning_effort wins), so the random fixer
    # projects onto exactly one of them.
    if entry.fixer.reasoning_effort is None:
        assert comp.temperature == entry.fixer.temperature
        assert comp.reasoning_effort is None
    else:
        assert comp.temperature is None
        assert comp.reasoning_effort == entry.fixer.reasoning_effort.value
    assert comp.prompt is not None  # the fixer's slots are rendered into it


@pytest.mark.ac("ADR-070126-6386/stage3")
def test_genome_to_competitor_without_fixer_falls_back_to_node() -> None:
    g = _random_genome()
    entry = next(n for n in g.topology.nodes if n.id == g.topology.entry_node)
    entry.fixer = None  # legacy genome, predates the typed strategy layer
    comp = genome_to_competitor(g)
    assert comp.model == entry.model
    assert comp.temperature == entry.temperature
    assert comp.prompt is None


@pytest.mark.ac("ADR-070126-6386/stage3")
def test_seed_population_tops_up_never_buries_a_lineage() -> None:
    # A persisted population is the lineage (evolved slots + written learnings):
    # resuming a run must top up to n, not add n fresh randoms on top.
    from maistro_evolve.population import PopulationStore

    store = PopulationStore()
    seed_population(store, 4)
    lineage_ids = {g.id for g in store.list_all()}
    assert len(lineage_ids) == 4
    seed_population(store, 4)  # resume with a full population: no-op
    assert {g.id for g in store.list_all()} == lineage_ids
    for gid in list(lineage_ids)[:2]:
        store.remove(gid)  # a cull shrank the population
    seed_population(store, 4)  # resume: top up the 2 missing, keep the 2 evolved
    survivors = {g.id for g in store.list_all()}
    assert len(survivors) == 4
    assert len(survivors & lineage_ids) == 2


@pytest.mark.ac("ADR-070126-6386/stage3")
async def test_code_rsi_runner_scores_genome_by_its_fix() -> None:
    async def fake_fix_and_score(comp, target):  # type: ignore[no-untyped-def]
        return (True, 0.7, False)  # accepted, composite, is_stub

    runner = make_code_rsi_runner(fake_fix_and_score, "pkg/x.py")
    res = await runner(_random_genome(), None)
    assert isinstance(res, EvalResult)
    assert res.benchmark == "code_rsi"
    assert res.score == 0.7


@pytest.mark.ac("ADR-070126-6386/stage3")
async def test_runner_honours_gate_veto_and_stub() -> None:
    async def vetoed(comp, target):  # type: ignore[no-untyped-def]
        return (False, 0.9, False)

    async def stubbed(comp, target):  # type: ignore[no-untyped-def]
        return (True, 0.9, True)

    assert (await make_code_rsi_runner(vetoed, "x.py")(_random_genome(), None)).score == 0.0
    assert (await make_code_rsi_runner(stubbed, "x.py")(_random_genome(), None)).score == 0.0


@pytest.mark.ac("ADR-070126-6386/stage3")
async def test_population_evolves_under_code_rsi(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import random

    from maistro_evolve.cycle import EvolutionConfig
    from maistro_evolve.harness import EvalHarness
    from maistro_evolve.population import PopulationStore

    # Evolve's randomness is unseeded (module gotcha) and this test asserts an
    # emergent outcome (offspring survive 3 cycles of culling) — flaky ~1-in-6
    # unpinned. Fix the seed so the trajectory is deterministic.
    random.seed(20260703)

    store = PopulationStore(db_path=tmp_path / "pop.db")
    seed_population(store, 6)

    async def fix_and_score(comp, target):  # type: ignore[no-untyped-def]
        # A fake preference: genomes whose fixer model name contains a digit
        # score higher, so evolution has a gradient to climb.
        strong = any(c.isdigit() for c in comp.model)
        return (True, 0.9 if strong else 0.3, False)

    harness = EvalHarness()
    harness.register_benchmark("code_rsi", make_code_rsi_runner(fix_and_score, "x.py"))
    cfg = EvolutionConfig(
        target_benchmarks=["code_rsi"], population_size=6, eval_batch_size=6, tournament_size=2
    )
    await run_evolution(store, harness, cycles=3, config=cfg)

    genomes = store.list_all()
    # The population was actually evaluated on code_rsi and bred (a real cycle ran).
    assert any(g.eval_scores.get("code_rsi") is not None for g in genomes)
    assert any(g.generation > 0 for g in genomes)  # offspring were created
    assert store.get_champion() is not None


@pytest.mark.ac("ADR-070126-6386/stage3")
async def test_run_evolution_emits_attribution_report_each_cycle(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """M4-A8 (#115): the production driver emits the producer-credit report
    once per cycle, so the search's own improvement signal (which operator
    produced what, and how it scored) is auditable from a live run's logs."""
    import random

    import structlog

    from maistro_evolve.attribution import ATTRIBUTION_SCHEMA_VERSION
    from maistro_evolve.cycle import EvolutionConfig
    from maistro_evolve.harness import EvalHarness
    from maistro_evolve.population import PopulationStore

    random.seed(20260703)
    store = PopulationStore(db_path=tmp_path / "pop.db")
    seed_population(store, 4)

    async def fix_and_score(comp, target):  # type: ignore[no-untyped-def]
        return (True, 0.9 if any(c.isdigit() for c in comp.model) else 0.3, False)

    harness = EvalHarness()
    harness.register_benchmark("code_rsi", make_code_rsi_runner(fix_and_score, "x.py"))
    cfg = EvolutionConfig(
        target_benchmarks=["code_rsi"],
        population_size=4,
        eval_batch_size=4,
        tournament_size=2,
        reconfirm_per_cycle=0,
    )
    with structlog.testing.capture_logs() as logs:
        await run_evolution(store, harness, cycles=2, config=cfg)

    emissions = [e for e in logs if e["event"] == "evolve_attribution_report"]
    assert len(emissions) == 2  # once per cycle, in order
    assert [e["cycle"] for e in emissions] == [0, 1]
    # Cycle 0 evaluates only the seed genomes, which are unattributable by
    # design (outside the credit system) — the report is still emitted, just
    # empty. Cycle 1 evaluates the bred children, which carry CandidateOrigin
    # stamps and are therefore credited to their producers.
    first = emissions[0]["report"]
    assert first["schema"] == ATTRIBUTION_SCHEMA_VERSION
    assert first["events"] == []
    last = emissions[1]["report"]
    assert last["schema"] == ATTRIBUTION_SCHEMA_VERSION
    # Credited producers show up in the folded per-producer view beside the
    # raw append-only event log.
    assert last["events"], "bred children carry origins and are credited"
    assert last["producers"]
    for row in last["producers"]:
        assert row["attempts"] >= 1
        assert "repeated_regressor" in row


@pytest.mark.ac("ADR-070126-6386/stage3")
def test_seed_population_topup_continues_rotation(tmp_path) -> None:  # type: ignore[no-untyped-def]
    # Codex P2 (#250): a top-up must CONTINUE the round-robin past already-seeded
    # models, not restart at 0 (which re-covers m-a/m-b and starves m-c).
    from maistro_evolve.population import PopulationStore

    store = PopulationStore(db_path=tmp_path / "pop.db")
    seed_population(store, 1, models=["m-a", "m-b", "m-c"])  # existing seed -> m-a
    seed_population(store, 3, models=["m-a", "m-b", "m-c"])  # top-up must add m-b, m-c
    models = {genome_to_competitor(g).model for g in store.list_all()}
    assert models == {"m-a", "m-b", "m-c"}


def test_evolve_bridge_mutation_contracts(tmp_path) -> None:  # type: ignore[no-untyped-def]
    # L47: entry_node matching with non-interned string, ordered [aaa, mid, zzz] and [zzz, mid, aaa],
    # plus missing entry_node falling back to nodes[0] (not nodes[1] or nodes[-1])
    base = _random_genome()
    n_aaa = NodeGenome(
        id="aaa_node",
        role="coder",
        strategy="direct",
        model="m-aaa",
        temperature=0.1,
        max_tokens=256,
        system_prompt="",
        max_tool_rounds=1,
    )
    n_mid = n_aaa.model_copy(update={"id": "mid_node", "model": "m-mid"})
    n_zzz = n_aaa.model_copy(update={"id": "zzz_node", "model": "m-zzz"})

    g_asc = base.model_copy(
        update={
            "topology": base.topology.model_copy(
                update={"nodes": [n_aaa, n_mid, n_zzz], "entry_node": "".join(["mid_", "node"])}
            )
        }
    )
    assert genome_to_competitor(g_asc).model == "m-mid"

    g_desc = base.model_copy(
        update={
            "topology": base.topology.model_copy(
                update={"nodes": [n_zzz, n_mid, n_aaa], "entry_node": "".join(["mid_", "node"])}
            )
        }
    )
    assert genome_to_competitor(g_desc).model == "m-mid"

    g_fallback = base.model_copy(
        update={
            "topology": base.topology.model_copy(
                update={"nodes": [n_aaa, n_mid, n_zzz], "entry_node": "missing_node"}
            )
        }
    )
    assert genome_to_competitor(g_fallback).model == "m-aaa"

    # L115: (existing + i) % len(seed_models) with existing=6 -> 6%3==0 (kills 6-3==3 IndexError),
    # and existing=2, i=0..2 -> (2+1)%3==0 != (2<<1)%3==1 and != (2+1)&3==3 IndexError!
    store = PopulationStore(db_path=tmp_path / "pop_rot.db")
    seed_population(store, 2, models=["m0", "m1", "m2"])
    before_mid = {g.id for g in store.list_all()}
    seed_population(store, 5, models=["m0", "m1", "m2"])
    added_mid = [g for g in store.list_all() if g.id not in before_mid]
    assert sorted(genome_to_competitor(g).model for g in added_mid) == ["m0", "m1", "m2"]
    assert [genome_to_competitor(g).model for g in added_mid] == ["m2", "m0", "m1"]
    seed_population(store, 6, models=["m0", "m1", "m2"])
    before_wrap = {g.id for g in store.list_all()}
    seed_population(store, 7, models=["m0", "m1", "m2"])
    added_wrap = [g for g in store.list_all() if g.id not in before_wrap]
    assert [genome_to_competitor(g).model for g in added_wrap] == ["m0"]
