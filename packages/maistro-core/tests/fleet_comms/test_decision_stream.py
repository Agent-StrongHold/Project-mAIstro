"""One decision stream across surfaces, and a rejection is a correction (#2828).

Every permission ask is one stream keyed by (kind, subject, revision): two
surfaces deciding the same ask get one outcome, a rejection reaches the
requesting lane's next turn as a corrective tool result, an approval dies when
the artifact revision changes, and every decision writes an audit event. The
stream extends #1049's attention ledger — one inbox, never a second one.

Issue #2828 criteria mapped:
- AC-1 two surfaces, one decision -> test_two_surfaces_get_one_decision,
  test_global_stream_is_shared_across_surfaces,
  test_rejected_ask_reflects_the_reason_on_the_shared_inbox (both surfaces
  reading the one inbox reflect the same outcome, with the reason verbatim)
- AC-2 rejection reason reaches the lane's next turn ->
  test_rejection_reason_composes_the_corrective_tool_result,
  test_rejected_ask_reflects_the_reason_on_the_shared_inbox
- AC-3 revision change invalidates an earlier approval ->
  test_revision_change_invalidates_an_earlier_approval
- AC-4 every decision writes an audit event -> test_every_decision_writes_an_audit_event
"""

from __future__ import annotations

import pathlib
import sqlite3

import pytest

import maistro.fleet_comms as fleet_comms
from maistro.fleet_comms import cli
from maistro.fleet_comms.decision_store import SqliteDecisionStreamStore
from maistro.fleet_comms.decision_stream import (
    APPROVAL_INVALIDATED,
    DECISION_RECORDED,
    DecisionStreamRegistry,
    get_decision_registry,
)
from maistro.fleet_comms.layer import FleetComms

pytestmark = pytest.mark.contract("behavioral")

DAY = "2026-12-12"


@pytest.fixture(autouse=True)
def _fresh_global_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """The global registry is process-wide state; each test starts from empty."""
    monkeypatch.setattr("maistro.fleet_comms.decision_stream._decision_registry", None)


def test_two_surfaces_get_one_decision() -> None:
    """AC-1: the chat surface decides first; the worksurface deciding the same
    ask learns it was already decided, with the first outcome attached."""
    registry = DecisionStreamRegistry()

    first = registry.record_decision(
        lane="chat",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="approved",
        reason="staging verified",
        at=f"{DAY}T09:00:00",
    )
    second = registry.record_decision(
        lane="worksurface",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="rejected",
        reason="too risky",
        at=f"{DAY}T09:05:00",
    )

    assert first.already_decided is False
    assert second.already_decided is True
    # Exactly one outcome: the first decision wins, the later one echoes it.
    assert second.record.decision_id == first.record.decision_id
    assert second.record.outcome == "approved"
    assert second.record.reason == "staging verified"
    # The deciding lane is attribution, not identity: the stream key carries
    # no lane, so both surfaces read the same record.
    assert first.record.stream_id.key() == ("infra-effect", "deploy/db-migration", "rev-41")
    assert registry.get_decision("infra-effect", "deploy/db-migration", "rev-41") is first.record


def test_global_stream_is_shared_across_surfaces() -> None:
    """AC-1: surfaces that only import the module still decide against the
    same stream — the global registry is the one stream in-process."""
    fleet_comms.record_decision(
        lane="chat",
        kind="tool-permission",
        subject="browser.fetch",
        revision="rev-7",
        outcome="approved",
        reason="read-only",
        at=f"{DAY}T09:00:00",
    )
    other_surface_view = get_decision_registry().get_decision(
        "tool-permission", "browser.fetch", "rev-7"
    )
    assert other_surface_view is not None
    assert other_surface_view.outcome == "approved"


def test_rejection_reason_composes_the_corrective_tool_result() -> None:
    """AC-2: the rejection reason returns to the requesting lane as a
    corrective tool result on its next turn, and the corrective text carries
    the reason verbatim — that is the boundary the model sees."""
    layer = FleetComms()
    rejection = "staging credentials expired; rerun the smoke suite before deploying"

    echoed = cli.run_envelope(
        {
            "day": DAY,
            "commands": [
                {
                    "op": "decide",
                    "lane": "chat",
                    "kind": "infra-effect",
                    "subject": "deploy/db-migration",
                    "revision": "rev-41",
                    "outcome": "rejected",
                    "reason": rejection,
                    "at": f"{DAY}T09:00:00",
                },
            ],
        },
        layer,
    )
    # The decision surfaced on the shared attention ledger (one inbox).
    assert "deploy/db-migration" in echoed

    correction = layer.corrective_result("infra-effect", "deploy/db-migration", "rev-41")
    assert correction is not None
    # The reason reaches the lane's next turn verbatim.
    assert rejection in correction
    assert "retry differently" in correction

    # An approved ask is not a correction; an undecided one is not either.
    layer.decide(
        lane="worksurface",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-42",
        outcome="approved",
        reason="staging green",
        at=f"{DAY}T10:00:00",
    )
    approved = layer.corrective_result("infra-effect", "deploy/db-migration", "rev-42")
    assert approved is not None
    assert "still applies" in approved
    assert layer.corrective_result("infra-effect", "deploy/db-migration", "rev-99") is None


def test_revision_change_invalidates_an_earlier_approval() -> None:
    """AC-3: an approval is bound to an artifact revision. When the artifact
    changes (a new decision at a new revision), the earlier approval no longer
    applies — and the lane is told so, instead of riding a stale approval."""
    registry = DecisionStreamRegistry()
    registry.record_decision(
        lane="chat",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="approved",
        reason="staging verified",
        at=f"{DAY}T09:00:00",
    )
    assert registry.approval_applies("infra-effect", "deploy/db-migration", "rev-41") is True

    registry.record_decision(
        lane="worksurface",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-42",
        outcome="approved",
        reason="re-reviewed after schema change",
        at=f"{DAY}T09:30:00",
    )

    stale = registry.get_decision("infra-effect", "deploy/db-migration", "rev-41")
    assert stale is not None
    assert stale.invalidated_by_revision == "rev-42"
    assert registry.approval_applies("infra-effect", "deploy/db-migration", "rev-41") is False
    assert registry.approval_applies("infra-effect", "deploy/db-migration", "rev-42") is True

    # The lane holding the old approval learns it expired, with the revision
    # that superseded it.
    layer = FleetComms(decision_stream=registry)
    correction = layer.corrective_result("infra-effect", "deploy/db-migration", "rev-41")
    assert correction is not None
    assert "no longer applies" in correction
    assert "rev-42" in correction


def test_every_decision_writes_an_audit_event() -> None:
    """AC-4: every decision writes an audit event; a repeat decision writes no
    second record and no second event — exactly one outcome per ask."""
    registry = DecisionStreamRegistry()
    registry.record_decision(
        lane="chat",
        kind="tool-permission",
        subject="browser.fetch",
        revision="rev-7",
        outcome="approved",
        reason="read-only",
        at=f"{DAY}T09:00:00",
    )
    registry.record_decision(
        lane="worksurface",
        kind="tool-permission",
        subject="shell.exec",
        revision="rev-3",
        outcome="rejected",
        reason="unreviewed command",
        at=f"{DAY}T09:10:00",
    )
    # Repeat decision: idempotent, no new record, no new event.
    registry.record_decision(
        lane="worksurface",
        kind="tool-permission",
        subject="browser.fetch",
        revision="rev-7",
        outcome="rejected",
        reason="late second thoughts",
        at=f"{DAY}T09:20:00",
    )

    events = registry.audit_events()
    recorded = [event for event in events if event.event_type == DECISION_RECORDED]
    assert len(recorded) == 2
    assert {event.subject for event in recorded} == {"browser.fetch", "shell.exec"}
    # Each decision is traceable from its audit event (the provenance link
    # lives on the audit side).
    browser = registry.get_decision("tool-permission", "browser.fetch", "rev-7")
    assert browser is not None
    assert recorded[0].decision_id == browser.decision_id
    assert recorded[0].at == f"{DAY}T09:00:00"

    # The audit trail is the replayable record of what was decided.
    layer = FleetComms(decision_stream=registry)
    echo = cli._apply({"op": "decision_audit"}, layer)
    assert "decision audit: 2 event(s)" in echo
    assert "decision_recorded tool-permission/browser.fetch@rev-7" in echo


def test_invalidated_approval_writes_an_audit_event() -> None:
    """AC-4: the revision-change invalidation is audited too — the trail shows
    both the superseding decision and the approval that died."""
    registry = DecisionStreamRegistry()
    registry.record_decision(
        lane="chat",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="approved",
        reason="staging verified",
        at=f"{DAY}T09:00:00",
    )
    registry.record_decision(
        lane="worksurface",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-42",
        outcome="approved",
        reason="re-reviewed after schema change",
        at=f"{DAY}T09:30:00",
    )

    invalidations = [
        event for event in registry.audit_events() if event.event_type == APPROVAL_INVALIDATED
    ]
    assert len(invalidations) == 1
    assert invalidations[0].revision == "rev-41"
    assert invalidations[0].at == f"{DAY}T09:30:00"
    assert "rev-42" in invalidations[0].detail


def test_a_new_revision_decision_updates_the_shared_inbox_row() -> None:
    """The one inbox reflects the current decision. A later decision at a new
    revision collapses into the same (lane, kind, subject) row — one inbox —
    and the row shows the outcome it last heard, naming that revision: a
    rejection followed by an approval must not leave the owner reading a
    stale rejection as the row's detail. The audit trail still carries both
    decisions (AC-4 is untouched by the projection's dedupe)."""
    layer = FleetComms()
    layer.decide(
        lane="chat",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="rejected",
        reason="too risky before the rollback plan",
        at=f"{DAY}T09:00:00",
    )
    layer.decide(
        lane="chat",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-42",
        outcome="approved",
        reason="rollback plan attached, re-reviewed",
        at=f"{DAY}T09:30:00",
    )

    entries = layer.attention.entries()
    # One inbox, one row: the decisions collapse into it.
    assert len(entries) == 1
    assert entries[0].occurrences == 2
    # The row reflects the latest decision, naming its revision and reason.
    assert "decision approved" in entries[0].detail
    assert "rev-42" in entries[0].detail
    assert "rollback plan attached, re-reviewed" in entries[0].detail
    assert "too risky before the rollback plan" not in entries[0].detail
    # The audit trail still carries both decisions, oldest first.
    recorded = [e for e in layer.decision_audit() if e.event_type == DECISION_RECORDED]
    assert [event.revision for event in recorded] == ["rev-41", "rev-42"]


def test_rejected_outcome_values_are_validated() -> None:
    """Only decided outcomes exist on the stream; anything else is refused."""
    registry = DecisionStreamRegistry()
    with pytest.raises(ValueError, match="outcome"):
        registry.record_decision(
            lane="chat",
            kind="tool-permission",
            subject="shell.exec",
            revision="rev-3",
            outcome="maybe",
            reason="indecisive",
            at=f"{DAY}T09:00:00",
        )
    assert registry.audit_events() == ()


def test_decisions_land_on_the_shared_attention_ledger() -> None:
    """One inbox (#1049): decisions surface on the same bounded attention
    ledger the layer composes, never a second one."""
    layer = FleetComms()
    layer.report_attention(
        fleet_comms.AttentionEvent(
            lane="chat", kind="permission-ask", subject="deploy/db-migration"
        ),
        at=f"{DAY}T08:00:00",
    )
    layer.decide(
        lane="chat",
        kind="permission-ask",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="approved",
        reason="staging verified",
        at=f"{DAY}T09:00:00",
    )

    entries = layer.attention.entries()
    # One inbox: the ask and its decision collapsed into one bounded entry
    # (the ledger dedupes by lane/kind/subject), not a second stream.
    assert len(entries) == 1
    assert entries[0].subject == "deploy/db-migration"
    assert entries[0].occurrences == 2
    # And the row reflects the outcome: reading the one inbox shows the
    # decision, not just the ask it answered.
    assert "decision approved" in entries[0].detail
    assert "rev-41" in entries[0].detail


def test_rejected_ask_reflects_the_reason_on_the_shared_inbox() -> None:
    """AC-1 "both reflect it" + AC-2: a rejection decided from a different
    surface than the one that asked is visible to every surface reading the
    one inbox, carrying the outcome and the reason verbatim. The ledger keys
    its rows by (lane, kind, subject), so the deciding surface's write lands
    under its own lane — still the same single ledger, never a second inbox —
    and the correction the lane's next turn fetches says the same thing."""
    layer = FleetComms()
    rejection = "cost guard: the staging quota is exhausted this week"
    layer.report_attention(
        fleet_comms.AttentionEvent(
            lane="worksurface", kind="tool-permission", subject="shell.exec"
        ),
        at=f"{DAY}T08:00:00",
    )
    layer.decide(
        lane="chat",
        kind="tool-permission",
        subject="shell.exec",
        revision="rev-3",
        outcome="rejected",
        reason=rejection,
        at=f"{DAY}T09:00:00",
    )

    entries = layer.attention.entries()
    # One ledger: the ask entry (the asking lane) and the decision entry (the
    # deciding surface) are both rows of the same inbox — no second inbox.
    assert {(entry.lane, entry.kind, entry.subject) for entry in entries} == {
        ("worksurface", "tool-permission", "shell.exec"),
        ("chat", "tool-permission", "shell.exec"),
    }
    decision_entry = next(entry for entry in entries if entry.lane == "chat")
    # The decision entry reflects the outcome and the reason verbatim — any
    # surface reading the inbox sees the same correction.
    assert "decision rejected" in decision_entry.detail
    assert rejection in decision_entry.detail
    # And the corrective result the lane's next turn fetches says the same thing.
    correction = layer.corrective_result("tool-permission", "shell.exec", "rev-3")
    assert correction is not None
    assert rejection in correction


def test_two_roots_over_one_durable_store_get_one_decision(tmp_path: pathlib.Path) -> None:
    """AC-1 across composition boundaries: two independently composed roots
    deciding through one durable store share exactly one outcome. With the
    default memory store each root kept a private dict and both decisions
    were recorded — the contradiction the acceptance probes caught."""
    store = SqliteDecisionStreamStore(tmp_path / "stream.sqlite3")
    root_a = FleetComms(decision_stream=DecisionStreamRegistry(store=store))
    root_b = FleetComms(decision_stream=DecisionStreamRegistry(store=store))
    first = root_a.decide(
        lane="chat",
        kind="tool-permission",
        subject="shell.exec",
        revision="rev-3",
        outcome="approved",
        reason="read-only",
        at=f"{DAY}T09:00:00",
    )
    second = root_b.decide(
        lane="worksurface",
        kind="tool-permission",
        subject="shell.exec",
        revision="rev-3",
        outcome="rejected",
        reason="second opinion",
        at=f"{DAY}T09:10:00",
    )
    assert first.already_decided is False
    assert second.already_decided is True
    # One record: the second root echoes the first decision, decision id and
    # outcome included — it does not mint a contradicting record.
    assert second.record.decision_id == first.record.decision_id
    assert second.record.outcome == "approved"
    assert second.record.stream_id.lane == "chat"


def test_durable_audit_replays_after_a_restart(tmp_path: pathlib.Path) -> None:
    """AC-4 across a restart: the audit trail and the decision records live
    in the store, so a freshly composed root over the same file replays the
    trail and answers consults exactly as the root that decided."""
    path = tmp_path / "stream.sqlite3"
    first = DecisionStreamRegistry(store=SqliteDecisionStreamStore(path))
    first.record_decision(
        lane="chat",
        kind="tool-permission",
        subject="browser.fetch",
        revision="rev-7",
        outcome="approved",
        reason="read-only",
        at=f"{DAY}T09:00:00",
    )
    first.record_decision(
        lane="worksurface",
        kind="tool-permission",
        subject="shell.exec",
        revision="rev-3",
        outcome="rejected",
        reason="unreviewed command",
        at=f"{DAY}T09:10:00",
    )

    # A restart: a brand-new registry over the same file, no shared memory.
    restarted = DecisionStreamRegistry(store=SqliteDecisionStreamStore(path))
    events = restarted.audit_events()
    assert len(events) == 2
    assert [event.event_type for event in events] == [DECISION_RECORDED, DECISION_RECORDED]
    browser = restarted.get_decision("tool-permission", "browser.fetch", "rev-7")
    assert browser is not None
    assert browser.decision_id == events[0].decision_id
    assert restarted.approval_applies("tool-permission", "browser.fetch", "rev-7") is True
    shell = restarted.get_decision("tool-permission", "shell.exec", "rev-3")
    assert shell is not None
    assert shell.outcome == "rejected"
    layer = FleetComms(decision_stream=restarted)
    correction = layer.corrective_result("tool-permission", "shell.exec", "rev-3")
    assert correction is not None
    assert "unreviewed command" in correction


def test_revision_invalidation_is_shared_across_roots(tmp_path: pathlib.Path) -> None:
    """AC-3 across roots: a decision at a new revision recorded by one root
    ends the earlier approval recorded by another root over the same store —
    the first root reads the stamped record back, and the invalidation is on
    the shared audit trail."""
    path = tmp_path / "stream.sqlite3"
    root_a = DecisionStreamRegistry(store=SqliteDecisionStreamStore(path))
    root_a.record_decision(
        lane="chat",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="approved",
        reason="staging verified",
        at=f"{DAY}T09:00:00",
    )

    root_b = DecisionStreamRegistry(store=SqliteDecisionStreamStore(path))
    root_b.record_decision(
        lane="worksurface",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-42",
        outcome="approved",
        reason="re-reviewed after schema change",
        at=f"{DAY}T09:30:00",
    )

    # Root A still holds its pre-invalidation registry: the stamped record is
    # read back from the store, not from a shared in-memory object.
    stale = root_a.get_decision("infra-effect", "deploy/db-migration", "rev-41")
    assert stale is not None
    assert stale.invalidated_by_revision == "rev-42"
    assert root_a.approval_applies("infra-effect", "deploy/db-migration", "rev-41") is False
    invalidations = [
        event for event in root_a.audit_events() if event.event_type == APPROVAL_INVALIDATED
    ]
    assert len(invalidations) == 1
    assert invalidations[0].at == f"{DAY}T09:30:00"
    assert "rev-42" in invalidations[0].detail
    layer = FleetComms(decision_stream=root_a)
    correction = layer.corrective_result("infra-effect", "deploy/db-migration", "rev-41")
    assert correction is not None
    assert "no longer applies" in correction


def test_a_failed_decide_transaction_rolls_back_cleanly(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Degenerate path: an error mid-decide leaves no partial record and no
    partial audit event — the transaction rolls back, the ask stays
    undecided, and the next decide over the same file works."""
    store = SqliteDecisionStreamStore(tmp_path / "stream.sqlite3")

    def _fail_after_record_insert(**kwargs: object) -> object:
        raise sqlite3.OperationalError("injected mid-transaction failure")

    # The record INSERT happens before the first audit append, so failing
    # there proves the rollback undoes a partial transaction, not an empty one.
    monkeypatch.setattr(store, "_append_audit", _fail_after_record_insert)
    registry = DecisionStreamRegistry(store=store)
    with pytest.raises(sqlite3.OperationalError):
        registry.record_decision(
            lane="chat",
            kind="infra-effect",
            subject="deploy/db-migration",
            revision="rev-41",
            outcome="approved",
            reason="staging verified",
            at=f"{DAY}T09:00:00",
        )
    assert store.get("infra-effect", "deploy/db-migration", "rev-41") is None
    assert store.audit_events() == ()

    restarted = DecisionStreamRegistry(store=SqliteDecisionStreamStore(tmp_path / "stream.sqlite3"))
    result = restarted.record_decision(
        lane="chat",
        kind="infra-effect",
        subject="deploy/db-migration",
        revision="rev-41",
        outcome="approved",
        reason="staging verified",
        at=f"{DAY}T09:05:00",
    )
    assert result.already_decided is False


def test_registry_without_a_store_keeps_the_process_local_memory_stream() -> None:
    """The default store is the process-local memory stream — the pinned
    semantics of every pre-existing registry test. Two registries without a
    durable store are still two independent streams; sharing across processes
    is what the durable store is for."""
    local = DecisionStreamRegistry()
    other = DecisionStreamRegistry()
    local.record_decision(
        lane="chat",
        kind="tool-permission",
        subject="shell.exec",
        revision="rev-3",
        outcome="approved",
        reason="read-only",
        at=f"{DAY}T09:00:00",
    )
    assert other.get_decision("tool-permission", "shell.exec", "rev-3") is None
    assert other.audit_events() == ()
    assert local.get_decision("tool-permission", "shell.exec", "rev-3") is not None
