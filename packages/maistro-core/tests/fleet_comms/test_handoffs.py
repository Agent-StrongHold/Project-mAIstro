"""Agent-to-agent contract: handoffs, unblock announcements, cert evidence.

SPEC-286 acceptance: agent-to-agent handoffs need no human relay. These
tests fail if a dependency announcement requires anything but the two agents
(a declaration and an announcement) to reach its consumer.
"""

from __future__ import annotations

import pytest

from maistro.fleet_comms.handoffs import (
    ACTIVITY_CERT_EVIDENCE,
    ACTIVITY_HANDOFF,
    ACTIVITY_UNBLOCK,
    CertEvidence,
    DependencyDeclaration,
    HandoffBoard,
    HandoffRecord,
    PrerequisiteLanded,
)

pytestmark = pytest.mark.contract("behavioral")


def _handoff(handoff_id: str = "H-1", to_lane: str = "B") -> HandoffRecord:
    return HandoffRecord(
        handoff_id=handoff_id,
        from_lane="A",
        to_lane=to_lane,
        work_id="W-100",
        artifacts=("packages/x/src/a.py",),
        note="implements the seam",
        handed_at="2026-12-02T08:00:00",
    )


def test_handoff_publish_and_consume_round_trip() -> None:
    board = HandoffBoard()
    board.publish_handoff(_handoff())
    open_handoffs = board.handoffs_to("B")
    assert len(open_handoffs) == 1
    assert open_handoffs[0].from_lane == "A"
    consumed = board.consume_handoff("H-1", lane="B")
    assert consumed.work_id == "W-100"
    assert board.handoffs_to("B") == ()


def test_handoffs_are_private_to_their_receiving_lane() -> None:
    board = HandoffBoard()
    board.publish_handoff(_handoff(to_lane="B"))
    board.publish_handoff(_handoff(handoff_id="H-2", to_lane="C"))
    assert len(board.handoffs_to("C")) == 1
    with pytest.raises(LookupError):
        board.consume_handoff("H-1", lane="C")  # C cannot take B's handoff


@pytest.mark.ac("SPEC-286/AC-6")
def test_dependency_announcement_unblocks_without_a_human() -> None:
    """Lane B declares it waits on W-9; lane A announces the landing; the
    board routes the announcement to B. Nobody relays anything by hand."""
    board = HandoffBoard()
    board.declare_dependency(
        DependencyDeclaration(work_id="W-9", dependent_lane="B", declared_at="2026-12-02T08:00:00")
    )
    assert board.ready_for("B") == ()  # declared, not yet landed

    unblocked = board.announce_prerequisite(
        PrerequisiteLanded(
            announcement_id="A-1",
            work_id="W-9",
            producer_lane="A",
            evidence_ref="PR #2600",
            landed_at="2026-12-02T09:00:00",
        )
    )
    assert unblocked == ("B",)
    ready = board.ready_for("B")
    assert len(ready) == 1
    assert ready[0].work_id == "W-9"
    assert ready[0].producer_lane == "A"


@pytest.mark.ac("SPEC-286/AC-6")
def test_two_waiters_are_unblocked_by_one_announcement() -> None:
    board = HandoffBoard()
    for lane in ("B", "C"):
        board.declare_dependency(
            DependencyDeclaration(work_id="W-9", dependent_lane=lane, declared_at="t")
        )
    unblocked = board.announce_prerequisite(
        PrerequisiteLanded(
            announcement_id="A-1", work_id="W-9", producer_lane="A", evidence_ref="", landed_at="t"
        )
    )
    assert set(unblocked) == {"B", "C"}
    assert len(board.ready_for("B")) == 1
    assert len(board.ready_for("C")) == 1


def test_announcement_without_waiters_unblocks_nobody() -> None:
    board = HandoffBoard()
    unblocked = board.announce_prerequisite(
        PrerequisiteLanded(
            announcement_id="A-1",
            work_id="W-404",
            producer_lane="A",
            evidence_ref="",
            landed_at="t",
        )
    )
    assert unblocked == ()
    assert board.ready_for("B") == ()


@pytest.mark.ac("SPEC-286/AC-6")
def test_consuming_removes_only_your_own_ready_announcement() -> None:
    board = HandoffBoard()
    board.declare_dependency(
        DependencyDeclaration(work_id="W-9", dependent_lane="B", declared_at="t")
    )
    board.announce_prerequisite(
        PrerequisiteLanded(
            announcement_id="A-1", work_id="W-9", producer_lane="A", evidence_ref="", landed_at="t"
        )
    )
    landed = board.consume_announcement("A-1", lane="B")
    assert landed.announcement_id == "A-1"
    assert board.ready_for("B") == ()
    with pytest.raises(LookupError):
        board.consume_announcement("A-1", lane="B")  # already consumed
    with pytest.raises(LookupError):
        board.consume_announcement("A-1", lane="C")  # never B's to begin with


@pytest.mark.ac("SPEC-286/AC-6")
def test_cert_evidence_publish_and_retrieval() -> None:
    board = HandoffBoard()
    board.publish_cert_evidence(
        CertEvidence(
            work_id="W-100",
            contract_ref="SPEC-286",
            sha="091f4604e1e2a27b5303b65f5ca4fe4c679a241d",
            proof_ref="ci-run-42",
            published_at="2026-12-02T10:00:00",
        )
    )
    evidence = board.cert_evidence_for("W-100")
    assert len(evidence) == 1
    assert evidence[0].sha == "091f4604e1e2a27b5303b65f5ca4fe4c679a241d"
    assert board.cert_evidence_for("W-999") == ()


def test_activity_since_is_the_digest_cursor() -> None:
    board = HandoffBoard()
    board.publish_handoff(_handoff())  # at 08:00
    board.announce_prerequisite(
        PrerequisiteLanded(
            announcement_id="A-1",
            work_id="W-9",
            producer_lane="A",
            evidence_ref="PR #1",
            landed_at="2026-12-02T09:00:00",
        )
    )
    board.publish_cert_evidence(
        CertEvidence(
            work_id="W-100",
            contract_ref="c",
            sha="s",
            proof_ref="p",
            published_at="2026-12-02T10:00:00",
        )
    )
    kinds = [entry.kind for entry in board.activity_since(None)]
    assert kinds == [ACTIVITY_HANDOFF, ACTIVITY_UNBLOCK, ACTIVITY_CERT_EVIDENCE]
    later = board.activity_since("2026-12-02T09:00:00")
    assert [entry.kind for entry in later] == [ACTIVITY_CERT_EVIDENCE]
    assert board.activity_since("2026-12-02T11:00:00") == ()
