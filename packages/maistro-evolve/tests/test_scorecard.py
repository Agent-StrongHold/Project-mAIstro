"""Tests for the transparent multi-signal scorecard: gate vetoes, weighted
composite, per-kind provenance, and signal builders."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from maistro_evolve.scorecard import (
    FitnessWeights,
    GateResult,
    GateState,
    MeasureKind,
    Scorecard,
    SignalScore,
    architecture_fit_signal,
    assertion_strength_signal,
    capability_signal,
    code_quality_signal,
    perf_signal,
)


def test_gate_failure_vetoes_composite() -> None:
    sc = Scorecard(
        gates=[GateResult("tests", False, "1 failed")],
        scores=[SignalScore("capability", MeasureKind.DERIVED, 0.9, 0.4, "high")],
    )
    assert sc.composite == 0.0
    assert sc.accepted is False


def test_composite_is_weighted_mean_when_gates_pass() -> None:
    sc = Scorecard(
        gates=[GateResult("tests", True, "ok")],
        scores=[
            SignalScore("a", MeasureKind.DERIVED, 1.0, 0.4, ""),
            SignalScore("b", MeasureKind.JUDGE, 0.5, 0.2, ""),
        ],
    )
    # (1.0*0.4 + 0.5*0.2) / (0.4+0.2) = 0.5 / 0.6
    assert sc.composite == round(0.5 / 0.6, 4)
    assert sc.accepted is True


def test_architecture_fit_signal_scores_by_side() -> None:
    @dataclass
    class V:
        winner: str
        cited: list[str]
        rationale: str

    v = V(winner="A", cited=["ADR-093"], rationale="isolation")
    assert architecture_fit_signal(v, 0.2, candidate_side="A").score == 1.0
    assert architecture_fit_signal(v, 0.2, candidate_side="B").score == 0.0
    tie = architecture_fit_signal(V("tie", [], ""), 0.2, candidate_side="A")
    assert tie.score == 0.5
    assert tie.kind is MeasureKind.JUDGE


def test_capability_signal_reports_delta() -> None:
    s = capability_signal(0.56, 0.70, 0.4)
    assert abs(s.score - 0.70) < 1e-9
    assert s.kind is MeasureKind.DERIVED
    assert "0.140" in s.rationale


def test_code_quality_signal_is_derived_with_math() -> None:
    @dataclass
    class CQ:
        composite: float = 0.38
        ruff: float | None = 0.11
        bandit: float | None = 0.125
        mypy: float | None = 1.0
        radon_cc: float | None = 0.9
        radon_mi: float | None = 0.66
        ruff_violations: int = 8
        bandit_issues: int = 4
        mypy_errors: int = 0
        avg_complexity: float = 7.0
        maintainability: float = 66.0
        tools_missing: list[str] = None  # type: ignore[assignment]

    s = code_quality_signal(CQ(tools_missing=[]), 0.25)
    assert s.kind is MeasureKind.DERIVED
    assert s.score == 0.38
    assert "ruff=0.11" in s.rationale and "bandit=0.12" in s.rationale


def test_explain_shows_verdict_and_kinds() -> None:
    sc = Scorecard(
        gates=[GateResult("tests", True, "ok"), GateResult("bandit_high", True, "none")],
        scores=[
            SignalScore("capability", MeasureKind.DERIVED, 0.7, 0.4, "swebench +0.14"),
            SignalScore("architecture_fit", MeasureKind.JUDGE, 1.0, 0.2, "winner=A [ADR-093]"),
        ],
    )
    out = sc.explain()
    assert "ACCEPTED" in out
    assert "[derived]" in out and "[judge]" in out
    assert "rationale:" in out


def test_resolved_state_prefers_the_explicit_state() -> None:
    """A gate constructed with an explicit #304 state reports that state —
    the executed ``passed`` boolean never overrides a not_run/unavailable
    verdict, and a legacy boolean-only gate still derives PASSED/FAILED."""
    assert (
        GateResult("g", False, "tool missing", state=GateState.NOT_RUN).resolved_state()
        is GateState.NOT_RUN
    )
    assert (
        GateResult("g", False, "probe down", state=GateState.UNAVAILABLE).resolved_state()
        is GateState.UNAVAILABLE
    )
    assert GateResult("g", True, "ok", state=GateState.PASSED).resolved_state() is GateState.PASSED
    assert (
        GateResult("g", False, "bad", state=GateState.FAILED).resolved_state() is GateState.FAILED
    )


def test_explain_renders_each_gate_state_distinctly() -> None:
    """NOT RUN (blocking), UNAVAILABLE, PASS and FAIL must render as distinct
    marks: reporting that collapses a not_run into a pass/fail word would
    present an unmeasured required gate as a verdict (#304/#820)."""
    sc = Scorecard(
        gates=[
            GateResult("tests", True, "56 passed"),
            GateResult("lint", False, "2 violations"),
            GateResult("bandit", False, "bandit missing", state=GateState.NOT_RUN),
            GateResult("probe", False, "measured nothing", state=GateState.UNAVAILABLE),
        ]
    )
    out = sc.explain()
    assert "[PASS] tests" in out
    assert "[FAIL] lint" in out
    assert "[NOT RUN (blocking)] bandit" in out
    assert "[UNAVAILABLE] probe" in out
    # not_run vetoes acceptance; the executed failure does too.
    assert sc.gates_passed is False
    assert sc.accepted is False


def test_unavailable_gate_is_reportable_but_never_a_veto() -> None:
    """An optional signal that never executed stays visible in the report
    while acceptance reads the resolved state, not the legacy boolean."""
    sc = Scorecard(
        gates=[GateResult("probe", False, "measured nothing", state=GateState.UNAVAILABLE)]
    )
    assert "[UNAVAILABLE] probe" in sc.explain()
    assert sc.gates_passed is True
    assert sc.accepted is True


def test_scorecard_and_signal_builders_mutation_hardening() -> None:
    # FitnessWeights dataclass construction + exact defaults.
    custom_w = FitnessWeights(proven_scenarios=0.9)
    assert custom_w.proven_scenarios == 0.9
    w = FitnessWeights()
    assert w.proven_scenarios == 0.50
    assert w.spec_completion == 0.45
    assert w.spec_proposed == 0.40
    assert w.new_test == 0.30
    assert w.capability == 0.28
    assert w.assertion_strength == 0.20
    assert w.mutation_strength == 0.18
    assert w.red_green == 0.14
    assert w.feature_judge == 0.14
    assert w.coverage == 0.10
    assert w.architecture_fit == 0.10
    assert w.personalized_judge == 0.10
    assert w.perf == 0.10
    assert w.code_quality == 0.04

    # Scorecard.composite: zero weight -> 0.0; negative total_w does not short-circuit.
    assert Scorecard(gates=[], scores=[]).composite == 0.0
    neg_sc = Scorecard(gates=[], scores=[SignalScore("neg", MeasureKind.DERIVED, 0.5, -0.5, "neg")])
    assert neg_sc.composite == 0.5

    # Scorecard.explain: descending contribution sort.
    sorted_sc = Scorecard(
        gates=[],
        scores=[
            SignalScore("low_sig", MeasureKind.DERIVED, 0.2, 0.5, "low"),
            SignalScore("high_sig", MeasureKind.DERIVED, 0.9, 0.5, "high"),
        ],
    )
    explained = sorted_sc.explain()
    assert explained.index("high_sig") < explained.index("low_sig")

    # code_quality_signal: all 12 metric defaults (raw=0) + composite default (0.0).
    cq_all = SimpleNamespace(
        pylint=0.5,
        type_coverage=0.5,
        cognitive=0.5,
        duplication=0.5,
        docstrings=0.5,
        halstead=0.5,
        radon_mi=0.5,
        radon_cc=0.5,
        dead_code=0.5,
        ruff=0.5,
        bandit=0.5,
        mypy=0.5,
    )
    cq_sig = code_quality_signal(cq_all, 0.1)
    assert cq_sig.score == 0.0
    for metric_name in (
        "pylint",
        "type_cov",
        "cognitive",
        "duplication",
        "docstrings",
        "halstead",
        "radon_mi",
        "radon_cc",
        "dead_code",
        "ruff",
        "bandit",
        "mypy",
    ):
        assert f"{metric_name}=0.50(raw 0)" in cq_sig.rationale

    # architecture_fit_signal: kwonly candidate_side, non-interned matches, winner > "tie", cited on/off.
    assert (
        inspect.signature(architecture_fit_signal).parameters["candidate_side"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    v_win = SimpleNamespace(winner="".join(["B", "B"]), cited=["ADR-1"], rationale="good")
    s_win = architecture_fit_signal(v_win, 0.2, candidate_side="BB")
    assert s_win.score == 1.0
    assert "[cited: ADR-1]" in s_win.rationale and s_win.detail["cited"] == ["ADR-1"]
    v_tie = SimpleNamespace(winner="".join(["t", "ie"]), cited=[], rationale="even")
    s_tie = architecture_fit_signal(v_tie, 0.2, candidate_side="BB")
    assert s_tie.score == 0.5 and "[cited:" not in s_tie.rationale
    v_gt = SimpleNamespace(winner="zzz", cited=[], rationale="other")
    assert architecture_fit_signal(v_gt, 0.2, candidate_side="BB").score == 0.0

    # assertion_strength_signal: empty defaults + populated values.
    s_empty = assertion_strength_signal(SimpleNamespace(), 0.2)
    assert s_empty.score == 0.0
    assert s_empty.rationale == "0 tests, 0 strong / 0 weak checks"
    s_full = assertion_strength_signal(
        SimpleNamespace(score=0.75, n_tests=3, strong=5, weak=1), 0.2
    )
    assert s_full.score == 0.75
    assert s_full.rationale == "3 tests, 5 strong / 1 weak checks"

    # capability_signal: kwonly benchmark, delta arithmetic, sign edges (+/0/-), score clamping.
    assert (
        inspect.signature(capability_signal).parameters["benchmark"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    c_pos = capability_signal(0.3, 0.8, 0.4)
    assert c_pos.detail["delta"] == pytest.approx(0.5)
    assert "(+0.500)" in c_pos.rationale
    c_zero = capability_signal(0.5, 0.5, 0.4)
    assert "(+0.000)" in c_zero.rationale
    c_neg = capability_signal(0.8, 0.3, 0.4)
    assert c_neg.detail["delta"] == pytest.approx(-0.5)
    assert "(-0.500)" in c_neg.rationale
    assert capability_signal(0.5, -0.5, 0.4).score == 0.0
    assert capability_signal(0.5, 1.5, 0.4).score == 1.0

    # perf_signal: negative clamp to 0 -> total==0 -> 0.5; fractional <1.0; integer 3 vs 5; parity; regression; extremes.
    p_zero = perf_signal(-2.0, -1.0, 0.1)
    assert p_zero.score == 0.5
    assert p_zero.detail == {
        "baseline_seconds": 0.0,
        "candidate_seconds": 0.0,
        "delta_seconds": 0.0,
    }
    p_frac = perf_signal(0.2, 0.3, 0.1)
    assert p_frac.score == pytest.approx(0.4)
    assert p_frac.detail["delta_seconds"] == pytest.approx(0.1)
    assert "(+0.100s)" in p_frac.rationale
    p_int = perf_signal(3.0, 5.0, 0.1)
    assert p_int.score == pytest.approx(3.0 / 8.0)
    assert p_int.detail["delta_seconds"] == pytest.approx(2.0)
    assert "(+2.000s)" in p_int.rationale
    p_eq = perf_signal(4.0, 4.0, 0.1)
    assert p_eq.score == pytest.approx(0.5)
    assert "(+0.000s)" in p_eq.rationale
    p_reg = perf_signal(5.0, 4.5, 0.1)
    assert p_reg.score == pytest.approx(5.0 / 9.5)
    assert "(-0.500s)" in p_reg.rationale
    assert perf_signal(0.0, 2.0, 0.1).score == 0.0
    assert perf_signal(2.0, 0.0, 0.1).score == 1.0
