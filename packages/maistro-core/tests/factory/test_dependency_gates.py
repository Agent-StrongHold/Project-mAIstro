"""Scar-2 contract tests: gates verify machine state, prose never decides.

#2625 scar 2: prose markers (``DEPENDENCY_BLOCKED``) treated as machine
contracts held lanes forever. Every test here fails if a gate ever branches on
marker text instead of a landing record.
"""

from __future__ import annotations

import pytest

from maistro.factory.dependency_gates import (
    DependencyClaim,
    LandingRecord,
    gate_is_satisfied,
    prose_only_claim,
)

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.scope("unit"),
]


def _claim(
    marker: str = "DEPENDENCY_BLOCKED",
    landing: LandingRecord | None = None,
) -> DependencyClaim:
    return DependencyClaim(
        work_id="worker-2",
        depends_on_work_id="worker-1",
        marker_text=marker,
        landing=landing,
    )


@pytest.mark.parametrize(
    "marker",
    ["DEPENDENCY_BLOCKED", "BLOCKED", "LANDED", "verified by me, honest"],
    ids=["blocked-marker", "blocked-short", "landed-marker", "prose-sentence"],
)
def test_prose_never_satisfies_a_gate(marker: str) -> None:
    """A claim with only marker text fails the gate regardless of the words.

    The scar is symmetric: a loud ``LANDED`` marker must open no gate, and a
    loud ``DEPENDENCY_BLOCKED`` marker must close no one else's.
    """
    verdict = gate_is_satisfied(_claim(marker=marker), landings={})

    assert verdict.ok is False
    assert "no landing record" in verdict.reason
    assert "prose is not machine state" in verdict.reason


def test_prose_only_claim_is_detected_for_certification_triage() -> None:
    """A marker with no landing record is prose-only: certification refuses it."""
    assert prose_only_claim(_claim()) is True


def test_attached_landing_record_satisfies_the_gate() -> None:
    """Machine evidence attached to the claim decides, the marker never does."""
    landing = LandingRecord(work_id="worker-1", develop_sha="a" * 40)

    verdict = gate_is_satisfied(_claim(landing=landing), landings={})

    assert verdict.ok is True
    assert landing.develop_sha in verdict.reason


def test_registry_landing_record_satisfies_the_gate() -> None:
    """The shared landing registry is the other machine-evidence route."""
    landings = {"worker-1": LandingRecord(work_id="worker-1", develop_sha="b" * 40)}

    verdict = gate_is_satisfied(_claim(marker="DEPENDENCY_BLOCKED"), landings)

    assert verdict.ok is True


def test_landing_record_naming_a_different_work_item_is_refused() -> None:
    """A landing keyed under one work id cannot vouch for another."""
    landing = LandingRecord(work_id="worker-9", develop_sha="c" * 40)

    verdict = gate_is_satisfied(_claim(landing=landing), landings={})

    assert verdict.ok is False
    assert "worker-9" in verdict.reason
    assert "worker-1" in verdict.reason


def test_unpinned_landing_record_is_refused() -> None:
    """A landing without a develop SHA is not evidence; the gate stays shut."""
    landing = LandingRecord(work_id="worker-1", develop_sha="")

    verdict = gate_is_satisfied(_claim(landing=landing), landings={})

    assert verdict.ok is False
    assert "develop SHA" in verdict.reason


def test_a_work_item_cannot_gate_on_itself() -> None:
    """The degenerate cycle: self-dependency is refused before any evidence read."""
    claim = DependencyClaim(
        work_id="worker-1",
        depends_on_work_id="worker-1",
        marker_text="",
        landing=LandingRecord(work_id="worker-1", develop_sha="d" * 40),
    )

    verdict = gate_is_satisfied(claim, landings={})

    assert verdict.ok is False
    assert "cannot gate on itself" in verdict.reason
