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
