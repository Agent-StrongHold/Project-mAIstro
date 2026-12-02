"""Scar-1 contract tests: the close-at-merge ledger sweep.

#2625 scar 1: merged work never closed its ledger rows, circular dependency
holds accumulated, and the fleet stalled fleet-wide. Every test here fails if
the sweep can miss an open row — the drift the sweep exists to find.
"""

from __future__ import annotations

import pytest

from maistro.factory.ledger_reconcile import (
    ClosureRecord,
    MergeRecord,
    unclosed_merges,
)

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.scope("unit"),
]


def _merge(work_id: str, merge_sha: str = "f" * 40) -> MergeRecord:
    return MergeRecord(work_id=work_id, merge_sha=merge_sha)


def test_merged_and_closed_work_is_not_reported() -> None:
    merges = [_merge("w1")]
    closures = [ClosureRecord(work_id="w1", closed_at_merge=True)]

    assert unclosed_merges(merges, closures) == ()


def test_merged_without_closure_is_drift() -> None:
    """The exact scar: merge landed, ledger row never closed."""
    merges = [_merge("w1")]

    assert unclosed_merges(merges, []) == ("w1",)


def test_closure_with_false_flag_is_still_open() -> None:
    """A closure record that did not close at merge leaves the row open."""
    merges = [_merge("w1")]
    closures = [ClosureRecord(work_id="w1", closed_at_merge=False)]

    assert unclosed_merges(merges, closures) == ("w1",)


def test_merge_record_without_a_pinned_sha_is_open() -> None:
    """A merge without a SHA is not evidence: the row stays open to the sweep."""
    merges = [_merge("w1", merge_sha="")]
    closures = [ClosureRecord(work_id="w1", closed_at_merge=True)]

    assert unclosed_merges(merges, closures) == ("w1",)


def test_duplicate_merge_records_report_once() -> None:
    """The ledger is swept per work item, not per record."""
    merges = [_merge("w1"), _merge("w1", merge_sha="e" * 40)]

    assert unclosed_merges(merges, []) == ("w1",)


def test_sweep_preserves_merge_order() -> None:
    merges = [_merge("w3"), _merge("w1"), _merge("w2")]

    assert unclosed_merges(merges, []) == ("w3", "w1", "w2")


def test_empty_inputs_sweep_to_nothing() -> None:
    """The degenerate path: no merges is no drift, not an error."""
    assert unclosed_merges([], []) == ()


def test_mixed_ledger_reports_only_the_open_rows() -> None:
    """One sweep separates a healthy row from the drift beside it."""
    merges = [_merge("w1"), _merge("w2"), _merge("w3")]
    closures = [ClosureRecord(work_id="w1", closed_at_merge=True)]

    assert unclosed_merges(merges, closures) == ("w2", "w3")
