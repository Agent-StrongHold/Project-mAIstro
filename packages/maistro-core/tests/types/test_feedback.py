"""Tests for maistro.types.feedback — RLHF feedback loop dataclasses."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, is_dataclass

import pytest

from maistro.types.feedback import (
    _INFERRED_CONFIDENCE_STEPS,
    Claim,
    ClaimProvenance,
    ReviewFinding,
    ReviewResult,
    Severity,
    ViolationCategory,
    ViolationMetrics,
)


class TestFindingsPerPr:
    def test_zero_prs_reviewed_returns_zero(self) -> None:
        metrics = ViolationMetrics(agent_id="a1")
        assert metrics.findings_per_pr == 0.0

    def test_computes_average(self) -> None:
        metrics = ViolationMetrics(agent_id="a1", total_prs_reviewed=4, total_findings=8)
        assert metrics.findings_per_pr == 2.0


class TestTrend:
    def test_insufficient_data_below_three_entries(self) -> None:
        metrics = ViolationMetrics(agent_id="a1", findings_per_pr_history=[1.0, 2.0])
        assert metrics.trend == "insufficient_data"

    def test_improving_when_recent_average_drops(self) -> None:
        metrics = ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[5.0, 5.0, 5.0, 0.0, 0.0, 0.0]
        )
        assert metrics.trend == "improving"

    def test_regressing_when_recent_average_rises(self) -> None:
        metrics = ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.0, 0.0, 0.0, 5.0, 5.0, 5.0]
        )
        assert metrics.trend == "regressing"

    def test_stable_when_delta_within_threshold(self) -> None:
        metrics = ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[2.0, 2.0, 2.0, 2.0, 2.0, 2.0]
        )
        assert metrics.trend == "stable"

    def test_uses_first_three_as_older_when_fewer_than_six_entries(self) -> None:
        metrics = ViolationMetrics(agent_id="a1", findings_per_pr_history=[5.0, 5.0, 5.0, 0.0])
        # len < 6 -> older = history[:3] = [5.0, 5.0, 5.0]; recent = last 3 = [5.0, 5.0, 0.0]
        assert metrics.trend == "improving"


def test_feedback_mutation_contracts() -> None:
    # L61/L72-L82 _INFERRED_CONFIDENCE_STEPS & _resolve_confidence across all provenances
    assert _INFERRED_CONFIDENCE_STEPS == (0.55, 0.65, 0.75, 0.85, 0.95)
    assert Claim(text="c", provenance=ClaimProvenance.INFERRED).confidence == 0.55
    for step in (0.55, 0.65, 0.75, 0.85, 0.95):
        assert (
            Claim(text="c", provenance=ClaimProvenance.INFERRED, confidence=step).confidence == step
        )
    with pytest.raises(ValueError, match="INFERRED"):
        Claim(text="c", provenance=ClaimProvenance.INFERRED, confidence=0.60)
    for non_inferred in (ClaimProvenance.EXTRACTED, ClaimProvenance.AMBIGUOUS):
        assert Claim(text="c", provenance=non_inferred).confidence is None
        with pytest.raises(ValueError, match="must not set confidence"):
            Claim(text="c", provenance=non_inferred, confidence=0.55)

    # L86/L99/L117 @dataclass(frozen=True) & L108/L135/L136 exact defaults == 0
    claim = Claim(text="x")
    assert is_dataclass(claim)
    with pytest.raises(FrozenInstanceError):
        claim.text = "y"  # type: ignore[misc]

    finding = ReviewFinding(
        category=ViolationCategory.SECURITY,
        severity=Severity.HIGH,
        file_path="a.py",
        description="d",
        suggestion="s",
    )
    assert is_dataclass(finding)
    assert finding.line_number == 0
    with pytest.raises(FrozenInstanceError):
        finding.line_number = 9  # type: ignore[misc]

    result = ReviewResult(
        pr_number=1, agent_id="a1", findings=(finding,), approved=True, summary="ok"
    )
    assert is_dataclass(result)
    with pytest.raises(FrozenInstanceError):
        result.approved = False  # type: ignore[misc]

    empty_m = ViolationMetrics(agent_id="a1")
    assert empty_m.total_prs_reviewed == 0
    assert empty_m.total_findings == 0

    # L142/L144 findings_per_pr true division (kills //) & negative prs does not return 0.0 (kills <= 0)
    assert (
        ViolationMetrics(agent_id="a1", total_prs_reviewed=2, total_findings=3).findings_per_pr
        == 1.5
    )
    assert (
        ViolationMetrics(agent_id="a1", total_prs_reviewed=-1, total_findings=3).findings_per_pr
        == -3.0
    )

    # L150-L159 trend slice & threshold exact boundary pins
    # len == 3 -> stable (kills < 4 and <= 3)
    assert (
        ViolationMetrics(agent_id="a1", findings_per_pr_history=[1.0, 1.0, 1.0]).trend == "stable"
    )
    # len == 5: older = history[:3] ([2,2,0] avg=4/3) == recent ([0,2,2] avg=4/3) -> stable
    # (kills history[:2] and len >= 5 which both give older=[2,2] avg=2.0 -> improving)
    assert (
        ViolationMetrics(agent_id="a1", findings_per_pr_history=[2.0, 2.0, 0.0, 2.0, 2.0]).trend
        == "stable"
    )
    # len == 6: older = history[-6:-3]:
    # [3,0,0, 0,0,0] -> older avg=1.0, recent avg=0 -> improving (kills [-5:-3])
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[3.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        ).trend
        == "improving"
    )
    # [0,0,3, 0,0,0] -> older avg=1.0, recent avg=0 -> improving (kills [-6:-4], [-6:~3], recent[-4:], recent[~3:])
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.0, 0.0, 3.0, 0.0, 0.0, 0.0]
        ).trend
        == "improving"
    )
    # [0,0,0, 3,0,0] -> older avg=0, recent avg=1.0 -> regressing (kills [-6:-2], recent[-2:])
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.0, 0.0, 0.0, 3.0, 0.0, 0.0]
        ).trend
        == "regressing"
    )
    # len == 7: [100, 0,0,0, 0,0,0] -> older[-6:-3] = [0,0,0] -> stable (kills ==6, <=6, <6, >=7, [-7:-3], AddNot)
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        ).trend
        == "stable"
    )
    # len == 8: [0,0, 0,9,0, 0,0,0] -> older[-6:-3]=[0,9,0] avg=3.0 -> improving (kills [-6:+3]/[2:3]=[0] -> stable)
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.0, 0.0, 0.0, 9.0, 0.0, 0.0, 0.0, 0.0]
        ).trend
        == "improving"
    )
    # true division in recent_avg & older_avg + delta > 0.5 / < -0.5 vs > 1.5 / < -1.5
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.0, 0.0, 0.0, 0.0, 0.0, 2.0]
        ).trend
        == "regressing"
    )
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.0, 0.0, 2.0, 0.0, 0.0, 0.0]
        ).trend
        == "improving"
    )
    # exact boundaries delta == -0.5 and delta == +0.5 -> stable (kills <= -0.5 and >= 0.5)
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.5, 0.5, 0.5, 0.0, 0.0, 0.0]
        ).trend
        == "stable"
    )
    assert (
        ViolationMetrics(
            agent_id="a1", findings_per_pr_history=[0.0, 0.0, 0.0, 0.5, 0.5, 0.5]
        ).trend
        == "stable"
    )
