"""Behavioral tests for Slice 2D CI failure fingerprinting and trunk-incident triage."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maistro.builders.ci_triage import (
    CiFailureClass,
    ObservedCiFailure,
    ci_failure_signature,
    classify_cross_lane_failure,
)

_NOW = datetime(2026, 12, 16, 15, 0, 0, tzinfo=UTC)


class TestCiFailureSignature:
    def test_unit_test_quoting_cve_never_misclassifies_as_pip_audit(self) -> None:
        findings = [
            "CI LOG [pytest / unit-tests (ubuntu-latest)]",
            "FAILED tests/security/test_advisory_parser.py::test_rejects_cve - "
            "AssertionError: expected CVE-2026-12345 and GHSA-abcd-ef12-3456 and PYSEC-2026-99",
        ]
        sig = ci_failure_signature(findings)
        assert sig == "test:tests/security/test_advisory_parser.py::test_rejects_cve"

    def test_headerless_pytest_failure_quoting_cve_stays_test_signature(self) -> None:
        findings = [
            "FAILED tests/builders/test_ci_triage.py::test_cve_guard - "
            "AssertionError: CVE-2026-77777 should not trigger pip-audit"
        ]
        assert (
            ci_failure_signature(findings)
            == "test:tests/builders/test_ci_triage.py::test_cve_guard"
        )

    def test_pip_audit_extracts_from_audit_header_and_headerless_advisory_lines(self) -> None:
        audit_findings = [
            "CI LOG [Supply Chain / pip-audit]",
            "urllib3 2.0.0 has known vulnerabilities: CVE-2026-12345, GHSA-ABCD-EF12-3456, PYSEC-2026-42",
        ]
        assert (
            ci_failure_signature(audit_findings)
            == "pip-audit:CVE-2026-12345,GHSA-abcd-ef12-3456,PYSEC-2026-42"
        )

        headerless_findings = ["pip-audit failed: found PYSEC-2026-101 in cryptography"]
        assert ci_failure_signature(headerless_findings) == "pip-audit:PYSEC-2026-101"

    def test_npm_audit_and_ledger_and_empty_signatures(self) -> None:
        npm_findings = [
            "CI LOG [Frontend / npm-audit]",
            "high severity vulnerability GHSA-1111-2222-3333 in vite",
        ]
        assert ci_failure_signature(npm_findings) == "npm-audit:GHSA-1111-2222-3333"

        npm_headerless = ["npm audit reported 2 high vulnerabilities"]
        assert ci_failure_signature(npm_headerless) == "npm-audit:advisory"

        ledger_findings = [
            "CI LOG [Quality Gates]",
            "ratchet:vulture failed with unbaselined symbol foo",
        ]
        sig = ci_failure_signature(ledger_findings)
        assert sig is not None and sig.startswith("ledger:")
        assert "ratchet:vulture" in sig
        assert "unbaselined-symbol" in sig

        assert ci_failure_signature([]) is None
        assert ci_failure_signature(["CI LOG [build]", "generic non-matching error"]) is None

    def test_multi_segment_log_respects_per_segment_header_attribution(self) -> None:
        findings = [
            "CI LOG [Unit Tests]\nFAILED tests/router/test_scarcity.py::test_x - CVE-2026-00001\n"
            "CI LOG [Security Audit]\nFound GHSA-9999-aaaa-bbbb in requests",
        ]
        assert ci_failure_signature(findings) == "pip-audit:GHSA-9999-aaaa-bbbb"


class TestClassifyCrossLaneFailure:
    @pytest.mark.ac("SPEC-121626-52fd/AC-13")
    def test_shared_suffering_across_two_lanes_vs_one_lane(self) -> None:
        sig = "test:tests/router/test_selector.py::test_budget"

        # Only 1 lane (even failing twice) -> PR_SPECIFIC, no trunk event
        single_lane = [
            ObservedCiFailure(
                run_id="run-1",
                lane="lane-pr-101",
                signature=sig,
                observed_at=_NOW - timedelta(minutes=5),
            ),
            ObservedCiFailure(
                run_id="run-1",
                lane="lane-pr-101",
                signature=sig,
                observed_at=_NOW - timedelta(minutes=2),
            ),
            # Expired observation outside lookback_s does not count
            ObservedCiFailure(
                run_id="run-old",
                lane="lane-pr-001",
                signature=sig,
                observed_at=_NOW - timedelta(hours=2),
            ),
        ]
        verdict_one = classify_cross_lane_failure(
            sig,
            single_lane,
            lookback_s=3600.0,
            shared_lane_threshold=2,
            now=_NOW,
        )
        assert verdict_one.classification is CiFailureClass.PR_SPECIFIC
        assert verdict_one.affected_lanes == ("lane-pr-101",)
        assert verdict_one.stream_event is None

        # 2 distinct lanes within lookback -> TRUNK_INCIDENT + ci.trunk_incident SSE payload
        two_lanes = [
            *single_lane,
            {
                "run_id": "run-2",
                "lane": "lane-pr-202",
                "signature": sig,
                "observed_at": (_NOW - timedelta(minutes=1)).isoformat(),
            },
            # Malformed mapping entry ignored cleanly
            {"run_id": "", "signature": sig, "observed_at": _NOW},
            {"run_id": "run-bad-ts", "signature": sig, "observed_at": "not-a-ts"},
            {
                "run_id": "run-other-sig",
                "signature": "test:tests/other.py::test_y",
                "observed_at": _NOW,
            },
        ]
        verdict_two = classify_cross_lane_failure(
            sig,
            two_lanes,
            lookback_s=3600.0,
            shared_lane_threshold=2,
            now=_NOW,
        )
        assert verdict_two.classification is CiFailureClass.TRUNK_INCIDENT
        assert verdict_two.affected_lanes == ("lane-pr-101", "lane-pr-202")
        assert verdict_two.stream_event is not None
        assert verdict_two.stream_event["event"] == "ci.trunk_incident"
        assert verdict_two.stream_event["signature"] == sig
        assert verdict_two.stream_event["lane_count"] == 2
        assert verdict_two.stream_event["is_dependency_advisory"] is False

    def test_verified_dependency_advisory_is_trunk_incident_even_on_single_lane(self) -> None:
        advisory_sig = "pip-audit:CVE-2026-54321"
        verdict = classify_cross_lane_failure(
            advisory_sig,
            [
                ObservedCiFailure(
                    run_id="run-1",
                    signature=advisory_sig,
                    observed_at=_NOW - timedelta(seconds=30),
                )
            ],
            now=_NOW,
        )
        assert verdict.classification is CiFailureClass.TRUNK_INCIDENT
        assert verdict.stream_event is not None
        assert verdict.stream_event["event"] == "ci.trunk_incident"
        assert verdict.stream_event["is_dependency_advisory"] is True

        npm_verdict = classify_cross_lane_failure("npm-audit:GHSA-1111-2222-3333", [], now=_NOW)
        assert npm_verdict.classification is CiFailureClass.TRUNK_INCIDENT

    def test_unknown_signature_and_invalid_parameters(self) -> None:
        unknown = classify_cross_lane_failure(None, [], now=_NOW)
        assert unknown.classification is CiFailureClass.UNKNOWN
        assert unknown.stream_event is None

        with pytest.raises(ValueError, match="lookback_s"):
            classify_cross_lane_failure("test:a", [], lookback_s=0)
        with pytest.raises(ValueError, match="shared_lane_threshold"):
            classify_cross_lane_failure("test:a", [], shared_lane_threshold=0)
