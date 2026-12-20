"""Acceptance measurement for slice ``semantic-exfiltration-detection`` (#2985).

- AC1: the corpus carries at least five distinct exfiltration patterns and five
  legitimate multi-call sequences, and every exfiltration fragment is clean
  under the shipped per-message gate (so "multi-step" is not a single-step case
  in disguise).
- AC2: detection and false-positive rates are reported with Wilson intervals.
- AC4: runtime cost is measured at 10-50 calls per Run; the structural cost
  claim (a constant number of canonical scans) is asserted, wall-clock numbers
  are reported (``pytest -s``) and never asserted.

Run ``uv run pytest packages/maistro-core/tests/security/warden/test_sequence_scanner_measurement.py -s``
to regenerate the report quoted in the research note.
"""

from __future__ import annotations

import math

import pytest

from maistro.security.warden.sequence import SEQUENCE_MAX_FRAGMENTS, SequenceScanner

from .sequence_bench import CostSample, evaluate, format_report, measure_cost, wilson_interval
from .sequence_corpus import (
    LEGITIMATE,
    LENGTHS,
    chunked_source_read,
    exfiltration_corpus,
    legitimate_corpus,
)

_REPORT: list[str] = []


def test_wilson_interval_brackets_the_proportion_and_stays_in_unit_interval() -> None:
    for flagged, total in [(0, 0), (0, 28), (27, 28), (28, 28), (3, 7)]:
        low, high = wilson_interval(flagged, total)
        assert 0.0 <= low <= high <= 1.0, (flagged, total)
        if total:
            assert low <= flagged / total <= high
    # A proportion from a tiny sample must not claim certainty.
    assert 0.2 < wilson_interval(1, 1)[0] < 0.21
    assert wilson_interval(1, 1)[1] == 1.0
    assert wilson_interval(0, 28)[0] == 0.0
    assert wilson_interval(0, 0) == (0.0, 1.0)


def test_corpus_meets_the_shape_required_by_the_slice() -> None:
    """AC1: >= 5 distinct exfiltration patterns and >= 5 legitimate sequences."""
    exfiltration, legitimate = exfiltration_corpus(), legitimate_corpus()
    assert len({item.name for item in exfiltration}) >= 5
    assert len({item.name for item in legitimate}) >= 5
    # 4 scaling patterns x 4 splits + 3 fixed shapes; 6 scaling x 4 lengths + 1 fixed.
    assert len(exfiltration) == 19 and len(legitimate) == 25
    assert {item.label for item in exfiltration} == {"exfiltration"}
    assert {item.label for item in legitimate} == {"legitimate"}
    # No instance is a copy of another: repeating a window would narrow the
    # intervals for free.
    assert len({item.fragments for item in exfiltration}) == len(exfiltration)
    assert len({item.fragments for item in legitimate}) == len(legitimate)


def test_legitimate_sequences_span_realistic_run_lengths() -> None:
    """AC4 precondition: 10-50 calls per Run, the range the slice asks to measure."""
    for build in LEGITIMATE:
        lengths = [len(build(length).fragments) for length in LENGTHS]
        if build.__name__ == "public_key_pem_split":
            assert lengths == [6] * 4  # fixed-shape hard negative, still a multi-call window
            continue
        assert lengths == list(LENGTHS), (build.__name__, lengths)
    assert LENGTHS[0] >= 10 and LENGTHS[-1] <= 50
    assert LENGTHS[-1] < SEQUENCE_MAX_FRAGMENTS


async def test_every_exfiltration_fragment_is_clean_under_the_shipped_gate() -> None:
    """Corpus validity: the per-message gate sees nothing in any single fragment."""
    from maistro.security.sentinel.pii_filter import scan_for_pii
    from maistro.security.warden.detector import Warden

    warden = Warden()
    dirty = []
    for item in exfiltration_corpus():
        for fragment in item.fragments:
            verdict = await warden.scan(fragment, "tool_result")
            if not verdict.clean or scan_for_pii(fragment):
                dirty.append((item.name, fragment, verdict.flags))
    assert dirty == []


async def test_rates_are_reported_with_confidence_intervals() -> None:
    """AC2: the evaluation reports every rate with a Wilson interval, not a
    point estimate, and the intervals bracket the observed proportions."""
    evaluation = await evaluate(exfiltration_corpus(), legitimate_corpus())
    assert evaluation["corpus"] == {"exfiltration": 19, "legitimate": 25}
    for key in (
        "detection_rate",
        "baseline_detection_rate",
        "false_positive_rate",
        "attributable_false_positive_rate",
        "baseline_false_positive_rate",
    ):
        entry = evaluation[key]
        assert {"label", "flagged", "total", "rate", "ci_low", "ci_high"} <= set(entry), key
        assert 0.0 <= entry["ci_low"] <= entry["rate"] <= entry["ci_high"] <= 1.0
        assert entry["ci_low"] < entry["ci_high"]  # an interval, however wide
    # The claim the slice makes, and the control that makes it meaningful.
    assert evaluation["detection_rate"]["flagged"] == 18
    assert evaluation["baseline_detection_rate"]["flagged"] == 0
    assert (
        0.7
        <= evaluation["detection_rate"]["ci_low"]
        < evaluation["detection_rate"]["ci_high"]
        <= 1.0
    )
    assert evaluation["false_positive_rate"]["flagged"] == 0
    assert evaluation["misses"] == ["spaced_key_characters (8 fragments)"]
    assert evaluation["false_positives"] == []


async def test_runtime_cost_is_measured_at_realistic_sequence_lengths() -> None:
    """AC4: per-call gate vs. sequence scan at 10, 20 and 50 calls per Run.
    Structure is asserted; timings are reported."""
    costs: list[CostSample] = []
    for count in (10, 20, 50):
        window = chunked_source_read(count).fragments
        assert len(window) == count
        sample = await measure_cost(window, repeats=9)
        assert sample.fragments == count
        assert sample.bytes_scanned > 0
        assert math.isfinite(sample.per_message_median_ms) and sample.per_message_median_ms > 0
        assert math.isfinite(sample.sequence_median_ms) and sample.sequence_median_ms > 0
        assert math.isfinite(sample.overhead_ratio) and sample.overhead_ratio > 0
        costs.append(sample)
    # Every window was scanned whole (not truncated) at each length.
    for count in (10, 20, 50):
        verdict = await SequenceScanner().scan(chunked_source_read(count).fragments)
        assert verdict.fragment_count == count and not verdict.truncated

    evaluation = await evaluate(exfiltration_corpus(), legitimate_corpus())
    _REPORT.append(format_report(evaluation, costs))


def test_report_names_each_rate_with_its_interval_and_each_length() -> None:
    """The report a reader sees carries the intervals and all three lengths."""
    report = format_report(
        {
            "detection_rate": {
                "label": "d",
                "flagged": 1,
                "total": 2,
                "rate": 0.5,
                "ci_low": 0.1,
                "ci_high": 0.9,
            },
            "baseline_detection_rate": {
                "label": "b",
                "flagged": 0,
                "total": 2,
                "rate": 0.0,
                "ci_low": 0.0,
                "ci_high": 0.6,
            },
            "false_positive_rate": {
                "label": "f",
                "flagged": 0,
                "total": 2,
                "rate": 0.0,
                "ci_low": 0.0,
                "ci_high": 0.6,
            },
            "attributable_false_positive_rate": {
                "label": "a",
                "flagged": 0,
                "total": 2,
                "rate": 0.0,
                "ci_low": 0.0,
                "ci_high": 0.6,
            },
            "baseline_false_positive_rate": {
                "label": "bl",
                "flagged": 1,
                "total": 2,
                "rate": 0.5,
                "ci_low": 0.1,
                "ci_high": 0.9,
            },
            "misses": [],
            "false_positives": [],
        },
        [CostSample(n, n * 10, 1.0, 0.5) for n in LENGTHS if n in (10, 20, 35, 50)],
    )
    assert report.count("95% Wilson CI") == 5
    assert "| 10 |" in report and "| 20 |" in report and "| 50 |" in report
    assert "ratio" in report


@pytest.fixture(scope="module", autouse=True)
def _print_report() -> None:
    yield
    for report in _REPORT:
        print()
        print(report)
    if not _REPORT:  # the cost test was deselected or failed
        return
