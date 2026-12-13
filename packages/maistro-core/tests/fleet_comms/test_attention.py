"""Noise policy: attention must be bounded and deduplicated.

The 57-'surface-overlap'-labels precedent: fifty-seven identical emissions
must collapse into one ledger entry with a repeat count, and no volume of
events may grow the ledger past its caps.
"""

from __future__ import annotations

import pytest

from maistro.fleet_comms.attention import (
    DEFAULT_DEDUPE_WINDOW_SECONDS,
    DEFAULT_PER_LANE_CAP,
    DEFAULT_TOTAL_CAP,
    AttentionEvent,
    AttentionLedger,
)

pytestmark = pytest.mark.contract("behavioral")


@pytest.mark.ac("SPEC-286/AC-4")
def test_identical_repeats_collapse_into_one_entry() -> None:
    ledger = AttentionLedger()
    event = AttentionEvent(lane="L2311", kind="surface-overlap", subject="pkg/x")
    for index in range(57):
        entry = ledger.record(event, at=f"2026-12-02T08:00:{index:02d}")
    assert entry is not None
    assert ledger.entries() == (entry,)
    assert entry.occurrences == 57
    assert ledger.entries()[0].first_at == "2026-12-02T08:00:00"
    assert ledger.entries()[0].last_at == "2026-12-02T08:00:56"


def test_repeat_within_window_reflects_the_latest_occurrence() -> None:
    """A repeat inside the window collapses into its row, and the row says what
    the signal looked like at its ``last_at``: the detail follows the latest
    occurrence, so a row never carries news older than the stamp next to it.
    An empty-detail repeat erases nothing."""
    ledger = AttentionLedger()
    ledger.record(
        AttentionEvent(lane="L", kind="overlap", subject="s", detail="first sighting"),
        at="2026-12-02T08:00:00",
    )
    # A repeat with no detail must not erase what the row already says.
    ledger.record(AttentionEvent(lane="L", kind="overlap", subject="s"), at="2026-12-02T08:01:00")
    entry = ledger.record(
        AttentionEvent(lane="L", kind="overlap", subject="s", detail="changed shape"),
        at="2026-12-02T08:02:00",
    )
    assert entry is not None
    assert entry.occurrences == 3
    assert entry.detail == "changed shape"
    assert entry.first_at == "2026-12-02T08:00:00"
    assert entry.last_at == "2026-12-02T08:02:00"
    assert ledger.entries()[0].detail == "changed shape"


def test_differing_subjects_do_not_merge() -> None:
    ledger = AttentionLedger(per_lane_cap=99, total_cap=99)
    for subject in ("a", "b", "c"):
        ledger.record(
            AttentionEvent(lane="L", kind="surface-overlap", subject=subject),
            at="2026-12-02T08:00:00",
        )
    assert len(ledger.entries()) == 3


@pytest.mark.ac("SPEC-286/AC-4")
def test_repeat_after_window_expires_starts_a_fresh_entry() -> None:
    ledger = AttentionLedger(dedupe_window_seconds=60)
    event = AttentionEvent(lane="L", kind="surface-overlap", subject="s")
    ledger.record(event, at="2026-12-02T08:00:00")
    ledger.record(event, at="2026-12-02T08:00:59")  # inside the window
    fresh = ledger.record(event, at="2026-12-02T08:02:00")  # past it
    assert fresh is not None
    assert fresh.occurrences == 1
    assert fresh.first_at == "2026-12-02T08:02:00"
    assert len(ledger.entries()) == 1


@pytest.mark.ac("SPEC-286/AC-4")
def test_events_over_cap_are_counted_never_stored() -> None:
    ledger = AttentionLedger(per_lane_cap=2, total_cap=10)
    for index in range(3):
        entry = ledger.record(
            AttentionEvent(lane="chatty", kind="overlap", subject=f"s{index}"),
            at="2026-12-02T08:00:00",
        )
    assert entry is None  # the third event from one lane is suppressed
    assert len(ledger.entries()) == 2
    assert ledger.suppressed() == 1
    # Suppression is visible, not silent, and the count accumulates.
    ledger.record(
        AttentionEvent(lane="chatty", kind="overlap", subject="s3"), at="2026-12-02T08:01:00"
    )
    assert ledger.suppressed() == 2


@pytest.mark.ac("SPEC-286/AC-4")
def test_total_cap_binds_even_across_lanes() -> None:
    ledger = AttentionLedger(per_lane_cap=99, total_cap=3)
    for index in range(5):
        entry = ledger.record(
            AttentionEvent(lane=f"L{index}", kind="overlap", subject="s"),
            at="2026-12-02T08:00:00",
        )
    assert entry is None
    assert len(ledger.entries()) == 3
    assert ledger.suppressed() == 2


def test_degenerate_paths() -> None:
    ledger = AttentionLedger()
    entry = ledger.record(
        AttentionEvent(lane="L", kind="overlap", subject="s", detail="the wall"),
        at="2026-12-02T08:00:00",
    )
    assert entry is not None
    assert entry.detail == "the wall"
    assert entry.subject == "s"
    empty = AttentionLedger()
    assert empty.entries() == ()
    assert empty.suppressed() == 0


def test_default_policy_shape_is_the_documented_noise_policy() -> None:
    assert DEFAULT_PER_LANE_CAP == 5
    assert DEFAULT_TOTAL_CAP == 25
    assert DEFAULT_DEDUPE_WINDOW_SECONDS == 12 * 3600
    ledger = AttentionLedger()
    assert ledger.per_lane_cap == DEFAULT_PER_LANE_CAP
    assert ledger.total_cap == DEFAULT_TOTAL_CAP
    assert ledger.dedupe_window_seconds == DEFAULT_DEDUPE_WINDOW_SECONDS


def test_malformed_stamp_is_rejected_not_swallowed() -> None:
    ledger = AttentionLedger()
    first = ledger.record(
        AttentionEvent(lane="L", kind="overlap", subject="a"), at="2026-12-02T08:00:00"
    )
    assert first is not None
    with pytest.raises(ValueError):
        ledger.record(AttentionEvent(lane="L", kind="overlap", subject="a"), at="not-a-stamp")
