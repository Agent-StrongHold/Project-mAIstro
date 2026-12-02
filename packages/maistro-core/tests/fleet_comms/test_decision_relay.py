"""Decision relay protocol: provenance and the relayability boundary.

SPEC-286: rulings that touch gates, ownership, policy, quota, spend,
security, merges, or closure are posted by the owner themselves; the relay
refuses to speak for the owner there. Every executed relay carries
provenance — actor, time, and the verbatim ruling text.
"""

from __future__ import annotations

import pytest

from maistro.fleet_comms.decision_relay import (
    OWNER_MUST_POST_SCOPES,
    DecisionLedger,
    RelayProhibited,
    RelayVerdict,
    Ruling,
    UnattributedRelay,
    UnknownRuling,
    classify_ruling,
)

pytestmark = pytest.mark.contract("behavioral")


def _ruling(decision_id: str = "D-1", scopes: tuple[str, ...] = ("status",)) -> Ruling:
    return Ruling(
        decision_id=decision_id,
        text="keep the lane open, re-verify only",
        owner="BlakeMatthews-dev",
        issue="#2627",
        scopes=scopes,
        decided_at="2026-12-02T09:00:00",
    )


@pytest.mark.parametrize(
    ("scopes", "expected"),
    [
        (("status",), RelayVerdict.RELAYABLE),
        (("status", "milestone"), RelayVerdict.RELAYABLE),
        (("gates",), RelayVerdict.OWNER_MUST_POST),
        (("ownership",), RelayVerdict.OWNER_MUST_POST),
        (("policy",), RelayVerdict.OWNER_MUST_POST),
        (("quota",), RelayVerdict.OWNER_MUST_POST),
        (("spend",), RelayVerdict.OWNER_MUST_POST),
        (("security",), RelayVerdict.OWNER_MUST_POST),
        (("merge",), RelayVerdict.OWNER_MUST_POST),
        (("closure",), RelayVerdict.OWNER_MUST_POST),
    ],
)
@pytest.mark.ac("SPEC-286/AC-5")
def test_scope_decides_relayability(scopes: tuple[str, ...], expected: RelayVerdict) -> None:
    assert classify_ruling(_ruling(scopes=scopes)) is expected


def test_owner_must_post_scope_set_is_exactly_the_documented_boundary() -> None:
    assert (
        frozenset(
            {"gates", "ownership", "policy", "quota", "spend", "security", "merge", "closure"}
        )
        == OWNER_MUST_POST_SCOPES
    )


@pytest.mark.ac("SPEC-286/AC-5")
def test_relay_carries_full_provenance() -> None:
    ledger = DecisionLedger()
    ledger.record(_ruling())
    relayed = ledger.relay("D-1", relayed_by="fleet-assistant", relayed_at="2026-12-02T09:01:00")
    assert relayed.relayed_by == "fleet-assistant"
    assert relayed.relayed_at == "2026-12-02T09:01:00"
    assert relayed.provenance_text == "keep the lane open, re-verify only"
    assert relayed.issue == "#2627"
    assert ledger.pending_relays() == ()


@pytest.mark.ac("SPEC-286/AC-5")
def test_relaying_an_owner_must_post_ruling_is_prohibited() -> None:
    ledger = DecisionLedger()
    ledger.record(_ruling("D-2", scopes=("gates",)))
    with pytest.raises(RelayProhibited):
        ledger.relay("D-2", relayed_by="fleet-assistant", relayed_at="2026-12-02T09:01:00")


def test_relaying_is_idempotent() -> None:
    ledger = DecisionLedger()
    ledger.record(_ruling())
    first = ledger.relay("D-1", relayed_by="a", relayed_at="2026-12-02T09:01:00")
    again = ledger.relay("D-1", relayed_by="b", relayed_at="2026-12-02T09:02:00")
    assert again is first  # provenance of the executed relay never mutates


@pytest.mark.ac("SPEC-286/AC-5")
def test_anonymous_relay_is_rejected() -> None:
    ledger = DecisionLedger()
    ledger.record(_ruling())
    with pytest.raises(UnattributedRelay):
        ledger.relay("D-1", relayed_by="", relayed_at="2026-12-02T09:01:00")


def test_unknown_ruling_cannot_be_relayed_or_marked() -> None:
    ledger = DecisionLedger()
    with pytest.raises(UnknownRuling):
        ledger.relay("ghost", relayed_by="a", relayed_at="t")
    with pytest.raises(UnknownRuling):
        ledger.mark_owner_posted("ghost", posted_at="t")


@pytest.mark.ac("SPEC-286/AC-5")
def test_re_recording_a_ruling_with_different_text_is_a_protocol_error() -> None:
    ledger = DecisionLedger()
    ledger.record(_ruling())
    tampered = Ruling(
        decision_id="D-1",
        text="actually merge it",
        owner="BlakeMatthews-dev",
        issue="#2627",
        scopes=("status",),
        decided_at="2026-12-02T09:00:00",
    )
    with pytest.raises(Exception, match="already recorded"):
        ledger.record(tampered)


def test_owner_must_post_loop_closes_via_mark_owner_posted() -> None:
    ledger = DecisionLedger()
    ledger.record(_ruling("D-3", scopes=("policy",)))
    assert ledger.awaiting_owner_posting()[0].decision_id == "D-3"
    ruling = ledger.mark_owner_posted("D-3", posted_at="2026-12-02T10:00:00")
    assert ruling.decision_id == "D-3"
    assert ledger.awaiting_owner_posting() == ()


def test_pending_relays_lists_only_unrelayed_relayable_rulings() -> None:
    ledger = DecisionLedger()
    ledger.record(_ruling("D-1"))
    ledger.record(_ruling("D-4"))
    ledger.record(_ruling("D-5", scopes=("gates",)))
    pending = ledger.pending_relays()
    assert {r.decision_id for r in pending} == {"D-1", "D-4"}
    ledger.relay("D-1", relayed_by="fleet-assistant", relayed_at="t")
    assert {r.decision_id for r in ledger.pending_relays()} == {"D-4"}
