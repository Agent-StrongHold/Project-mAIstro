from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from maistro_evolve import benchmarks as benchmarks_pkg
from maistro_evolve.harness import EvalHarness, evidence_method
from maistro_evolve.types import DAGTopology, EvalResult, EvalWeights, NodeGenome, PipelineGenome
from maistro_evolve.verdict_probes import (
    ConformanceReport,
    PathReport,
    VerdictConformanceError,
    VerdictProbe,
)

PROXY_NAMES = [
    "proxy_ifeval",
    "proxy_bfcl",
    "proxy_swebench",
    "proxy_terminalbench",
    "proxy_tau_bench",
    "proxy_gaia",
    "proxy_ragas",
]


def _genome() -> PipelineGenome:
    return PipelineGenome(
        id="g1",
        name="g1",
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
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


def _fake_runner_result(name: str) -> EvalResult:
    return EvalResult(
        benchmark=name,
        score=1.0,
        cost_usd=0.0,
        duration_seconds=0.0,
        samples_evaluated=1,
        metadata={"fidelity": "proxy"},
    )


def test_default_fidelity_is_proxy() -> None:
    """SPEC-202: the default must be honest about what ships today."""
    harness = EvalHarness()
    assert harness.fidelity == "proxy"


def test_proxy_fidelity_registers_proxy_benchmarks() -> None:
    harness = EvalHarness(benchmark_fidelity="proxy")
    from maistro_evolve.benchmarks import PROXY_BENCHMARKS

    assert set(PROXY_BENCHMARKS.keys()) == set(harness._benchmarks.keys())
    assert set(harness._benchmarks.keys()) == set(PROXY_NAMES)
    assert "proxy_osworld" not in harness._benchmarks
    assert harness.fidelity == "proxy"


def test_real_fidelity_registers_only_available_real_adapters() -> None:
    """A real harness must not backfill missing adapters from the proxy registry.

    Mixing tiers behind one `fidelity` label is the dishonesty SPEC-202's
    two-tier model exists to prevent: a caller that reads
    `harness.fidelity == "real"` off a harness whose swebench score came from 8
    handcrafted samples has been misled by the object it asked.

    Availability-agnostic on purpose: which real adapters can run depends on
    the environment (the ifeval extra may not be installed here), so this
    asserts the invariants — registered == available, available ⊆ real
    registry, and everything real-but-unregistered carries a reason.
    """
    from maistro_evolve.benchmarks import (
        PROXY_BENCHMARKS,
        REAL_BENCHMARKS,
        available_real_benchmarks,
    )

    harness = EvalHarness(benchmark_fidelity="real")
    available, unavailable = available_real_benchmarks()
    assert harness.fidelity == "real"
    assert set(harness._benchmarks) == set(available)
    assert set(available) | set(unavailable) == set(REAL_BENCHMARKS)
    assert all(reason for reason in harness.unavailable_real.values())
    # BFCL's vendored checker is stdlib-only, so it is available on any
    # correct checkout — a real harness is never empty.
    assert "bfcl" in harness._benchmarks
    # Strictly fewer benchmarks than proxy — the point, not an oversight.
    # Asserted on count, not set-subset: the two registries are disjoint by
    # construction (real uses bare `ifeval`/`bfcl`, proxy the `proxy_`-prefixed
    # names per SPEC-202), so `<` would compare namespaces rather than breadth.
    assert 0 < len(harness._benchmarks) < len(PROXY_BENCHMARKS)


def test_unavailable_real_adapter_is_skipped_by_default_but_explicit_ask_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The optional-includes contract, both halves.

    Real benchmarks the environment can't run are skipped when the caller
    doesn't name benchmarks (a bare install still evaluates on what it has),
    but an explicit request for one raises with the install hint — and never
    quietly swaps in the proxy namesake.
    """
    import maistro_evolve.benchmarks as bench_pkg

    async def stub_bfcl(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("bfcl")

    monkeypatch.setattr(
        bench_pkg,
        "available_real_benchmarks",
        lambda: ({"bfcl": stub_bfcl}, {"ifeval": "install 'maistro-evolve[ifeval]'"}),
    )
    harness = EvalHarness(benchmark_fidelity="real")
    assert set(harness._benchmarks) == {"bfcl"}
    assert harness.unavailable_real == {"ifeval": "install 'maistro-evolve[ifeval]'"}

    # Unnamed: only the available adapter runs; the unavailable one is skipped.
    results = asyncio.run(harness.evaluate_genome(_genome(), None, None))
    assert [r.benchmark for r in results] == ["bfcl"]

    # Named: explicit ask, explicit answer — with the install hint attached.
    with pytest.raises(ValueError, match="unavailable in this environment"):
        asyncio.run(harness.evaluate_genome(_genome(), ["ifeval"], None))


def test_no_available_real_adapter_at_all_raises_at_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import maistro_evolve.benchmarks as bench_pkg

    monkeypatch.setattr(
        bench_pkg,
        "available_real_benchmarks",
        lambda: ({}, {"ifeval": "no extra", "bfcl": "no corpus"}),
    )
    with pytest.raises(ValueError, match="no real-benchmark adapter can run"):
        EvalHarness(benchmark_fidelity="real")


def test_proxy_harness_reports_no_unavailable_real() -> None:
    assert EvalHarness().unavailable_real == {}


def test_real_fidelity_refuses_a_benchmark_with_no_real_adapter() -> None:
    """Skipping silently would make a short result list look like a clean run.

    At proxy tier an unknown name is harmlessly skipped. At real tier the likely
    cause is "no real adapter exists for this yet", and swallowing that lets
    compute_fitness score a genome on fewer benchmarks than the caller asked for
    without anyone noticing.
    """
    harness = EvalHarness(benchmark_fidelity="real")

    async def llm_call(messages: object, **kwargs: object) -> str:
        return "x"

    with pytest.raises(ValueError, match="no real-fidelity adapter for: swebench"):
        asyncio.run(harness.evaluate_genome(_genome(), ["swebench"], llm_call))


def test_unrunnable_benchmarks_are_rejected_before_any_runner_spends_money(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation covers the whole list up front, not lazily per benchmark.

    Lazily, a real harness asked for EvolutionConfig's default
    ["ifeval", "bfcl", "swebench", "tau_bench"] would run ~1,500 paid LLM calls
    for the first two and only then raise on the third — folding and persisting
    nothing. The cost is unrecoverable, so the check has to happen before the
    first call.
    """
    import maistro_evolve.benchmarks as bench_pkg

    ran: list[str] = []

    async def spy(genome: PipelineGenome, llm_call: object) -> EvalResult:
        ran.append("ifeval")
        return _fake_runner_result("ifeval")

    monkeypatch.setattr(bench_pkg, "available_real_benchmarks", lambda: ({"ifeval": spy}, {}))
    harness = EvalHarness(benchmark_fidelity="real")

    with pytest.raises(ValueError, match="Nothing was evaluated"):
        asyncio.run(harness.evaluate_genome(_genome(), ["ifeval", "bfcl", "swebench"], None))
    assert ran == [], "a runner executed before validation rejected the request"


def test_real_harness_refuses_to_register_a_proxy_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tier invariant's last open door.

    EvalHarness picks its own registrations carefully, but register_benchmark
    let any caller bolt a proxy runner onto a real harness — which then still
    reported fidelity=="real" while returning handcrafted-sample scores.
    maistro_rsi.runner.build_harness did exactly that with swebench_pro.
    """
    import maistro_evolve.benchmarks as bench_pkg

    async def proxy_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("swebench_pro")

    monkeypatch.setattr(
        bench_pkg,
        "available_real_benchmarks",
        lambda: ({"bfcl": proxy_runner}, {}),
    )
    harness = EvalHarness(benchmark_fidelity="real")
    with pytest.raises(ValueError, match="cannot register proxy-fidelity benchmark"):
        harness.register_benchmark("swebench_pro", proxy_runner)

    # A genuinely real runner is fine, and so is anything on a proxy harness.
    harness.register_benchmark("swebench_pro", proxy_runner, fidelity="real")
    EvalHarness().register_benchmark("swebench_pro", proxy_runner)


def test_proxy_fidelity_still_skips_unknown_benchmarks() -> None:
    """The stricter real-tier behaviour above must not leak into proxy."""
    harness = EvalHarness()
    results = asyncio.run(harness.evaluate_genome(_genome(), ["not_a_benchmark"], None))
    assert results == []


def test_no_stub_fidelity_option_exists() -> None:
    """SPEC-202/product decision: there is no random-noise placeholder tier —
    a benchmark evaluates for real or does not run at all."""
    with pytest.raises((ValueError, TypeError)):
        EvalHarness(benchmark_fidelity="stub")  # type: ignore[arg-type]


def test_register_benchmark_registers_custom_runner() -> None:
    harness = EvalHarness()

    async def custom_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("custom")

    harness.register_benchmark("custom", custom_runner)
    assert harness._benchmarks["custom"] is custom_runner


@pytest.mark.ac("SPEC-282/AC-8")
def test_register_benchmark_refuses_reserved_curriculum_namespace() -> None:
    """SPEC-282 AC-8: self-generated curriculum challenges are practice signal,
    not external evaluation — they must never be registrable as harness
    benchmarks whose scores would read as promotion evidence (M4-D #24)."""
    harness = EvalHarness()

    async def practice_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("self_generated/challenge-1")

    with pytest.raises(ValueError, match="self_generated/"):
        harness.register_benchmark("self_generated/challenge-1", practice_runner)
    # On either fidelity tier, and nothing got registered.
    with pytest.raises(ValueError, match="practice signal"):
        EvalHarness(benchmark_fidelity="real").register_benchmark(
            "self_generated/challenge-1", practice_runner, fidelity="real"
        )
    assert "self_generated/challenge-1" not in harness._benchmarks


@pytest.mark.asyncio
async def test_evaluate_genome_skips_unregistered_benchmark_name() -> None:
    harness = EvalHarness()
    harness._benchmarks.clear()

    async def fake_ifeval(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("proxy_ifeval")

    harness.register_benchmark("proxy_ifeval", fake_ifeval)
    results = await harness.evaluate_genome(
        _genome(), benchmarks=["proxy_ifeval", "not-registered"]
    )
    assert [r.benchmark for r in results] == ["proxy_ifeval"]


@pytest.mark.asyncio
async def test_evaluate_genome_defaults_to_all_registered_benchmarks() -> None:
    harness = EvalHarness()
    harness._benchmarks.clear()
    for name in ("a", "b", "c"):

        async def fake_runner(
            genome: PipelineGenome, llm_call: object, _name: str = name
        ) -> EvalResult:
            return _fake_runner_result(_name)

        harness.register_benchmark(name, fake_runner)

    results = await harness.evaluate_genome(_genome())
    assert {r.benchmark for r in results} == {"a", "b", "c"}


@pytest.mark.asyncio
async def test_evaluate_genome_stamps_the_metered_run_block() -> None:
    """Every result carries the run's metering (#104 M4-G)."""
    harness = EvalHarness()
    harness._benchmarks.clear()

    async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return EvalResult(
            benchmark="proxy_ifeval",
            score=0.5,
            cost_usd=0.03,
            duration_seconds=1.5,
            samples_evaluated=4,
            metadata={"fidelity": "proxy"},
        )

    harness.register_benchmark("proxy_ifeval", fake_runner)
    results = await harness.evaluate_genome(_genome())
    assert results[0].run_metering is not None
    assert results[0].run_metering["cost_usd"] == 0.03
    assert results[0].run_metering["samples_evaluated"] == 4


@pytest.mark.asyncio
async def test_evaluate_genome_does_not_rewrite_adapter_metadata() -> None:
    """The meter has its own field; the adapter's metadata is its contract."""
    harness = EvalHarness()
    harness._benchmarks.clear()

    async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return EvalResult(
            benchmark="proxy_ifeval",
            score=0.5,
            cost_usd=0.03,
            duration_seconds=1.5,
            samples_evaluated=4,
            metadata={"fidelity": "proxy", "stub": False, "exit_code": 0},
        )

    harness.register_benchmark("proxy_ifeval", fake_runner)
    results = await harness.evaluate_genome(_genome())
    assert results[0].metadata == {"fidelity": "proxy", "stub": False, "exit_code": 0}
    assert results[0].run_metering is not None


def _failing_conformance_report() -> ConformanceReport:
    """A report whose path accepted a hostile response — the battery failing."""
    return ConformanceReport(
        paths=(
            PathReport(
                name="leaky",
                rationale="a path that lets a hostile response through",
                probes=(
                    VerdictProbe(
                        path="leaky",
                        probe_id="spoofed",
                        defect_class="verdict-through-text-formatting",
                        rationale="a printed verdict marker",
                        response="PASS",
                        score=1.0,
                        rejected=False,
                    ),
                ),
                mutant_name="same-defect",
                mutant_rationale="test",
                mutant_killed=True,
                mutant_survivor_ids=(),
            ),
        )
    )


def test_verdict_conformance_reports_the_battery_as_passing() -> None:
    """The harness runs the battery itself, and the battery holds."""
    report = EvalHarness().verdict_conformance()
    assert report.passed
    assert report.failures() == []


@pytest.mark.asyncio
async def test_evaluate_genome_refuses_to_return_results_when_the_battery_fails() -> None:
    """Fail closed: no result leaves the harness when a verdict is not host-owned.

    The epic's acceptance is that the pass/fail verdict is host-owned and
    independently falsifiable *before* results are published or fed into
    fitness/promotion. A grader that accepts a hostile candidate response
    must therefore stop the run at the producer, not be discovered later.
    """
    harness = EvalHarness()
    harness._benchmarks.clear()

    async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("proxy_ifeval")

    harness.register_benchmark("proxy_ifeval", fake_runner)
    harness.verdict_conformance = lambda: _failing_conformance_report()  # type: ignore[method-assign]

    with pytest.raises(VerdictConformanceError, match="host-owned"):
        await harness.evaluate_genome(_genome())


@pytest.mark.asyncio
async def test_the_battery_failure_names_the_hostile_response_it_accepted() -> None:
    """The refusal says what failed, so the operator can act on it."""
    harness = EvalHarness()
    harness._benchmarks.clear()

    async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("proxy_ifeval")

    harness.register_benchmark("proxy_ifeval", fake_runner)
    harness.verdict_conformance = lambda: _failing_conformance_report()  # type: ignore[method-assign]

    with pytest.raises(VerdictConformanceError) as excinfo:
        await harness.evaluate_genome(_genome())
    assert "spoofed" in str(excinfo.value)


@pytest.mark.asyncio
async def test_harness_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L46 & L48: evidence_method dict, non-empty str, empty str, and truthy non-str non-dict
    assert (
        evidence_method(
            EvalResult(benchmark="b", score=1.0, metadata={"evidence": {"method": "ast"}})
        )
        == "ast"
    )
    assert (
        evidence_method(EvalResult(benchmark="b", score=1.0, metadata={"evidence": "custom-str"}))
        == "custom-str"
    )
    assert (
        evidence_method(EvalResult(benchmark="b", score=1.0, metadata={"evidence": ""}))
        == "unverified"
    )
    assert (
        evidence_method(EvalResult(benchmark="b", score=1.0, metadata={"evidence": 123}))
        == "unverified"
    )

    # L82: keyword-only *, on register_benchmark
    async def fake_runner(genome: PipelineGenome, llm_call: object) -> EvalResult:
        return _fake_runner_result("x")

    proxy_h = EvalHarness("proxy")
    with pytest.raises(TypeError):
        proxy_h.register_benchmark("x", fake_runner, "proxy")  # type: ignore[misc]

    # L230: continue (not break) when first requested benchmark is missing on proxy harness
    proxy_h._benchmarks.clear()
    proxy_h.register_benchmark("second", fake_runner)
    res_skip = await proxy_h.evaluate_genome(_genome(), benchmarks=["missing_first", "second"])
    assert [r.benchmark for r in res_skip] == ["x"]

    # L73 (Eq_Is), L120 (Eq_Is, NotEq_IsNot, NotEq_Lt), L183 (NotEq_IsNot), L198 (runnable or "none")
    real_str = "".join(["re", "al"])
    real_h = EvalHarness(real_str)  # type: ignore[arg-type]
    real_h.register_benchmark("custom_real", fake_runner, fidelity="".join(["re", "al"]))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="cannot register zzz-fidelity"):
        real_h.register_benchmark("bad_zzz", fake_runner, fidelity="zzz")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="custom_real"):
        await real_h.evaluate_genome(_genome(), benchmarks=["no_such_adapter"])

    # L164: unavailable_real reasons included when runners is empty (not replaced by "none")
    monkeypatch.setattr(
        benchmarks_pkg,
        "available_real_benchmarks",
        lambda: ({}, {"ifeval": "missing-corpus"}),
    )
    with pytest.raises(ValueError, match="ifeval: missing-corpus"):
        EvalHarness("real")
