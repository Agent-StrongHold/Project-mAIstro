"""The fleet communication layer, composed.

:class:`FleetComms` is the one object the fleet's tooling talks to: lane
observations go in through :meth:`FleetComms.observe_lane`, attention through
:meth:`FleetComms.report_attention`, rulings through
:meth:`FleetComms.record_ruling`, permission-ask decisions through
:meth:`FleetComms.decide`, lane-to-lane coordination through the handoff
methods, and the owner's surfaces come back out through :meth:`FleetComms.poll`
(the poll cycle) and :meth:`FleetComms.daily_digest` (the one daily digest).

It composes the channel modules rather than replacing them — each module's
contract stays independently importable and testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from maistro.fleet_comms.attention import AttentionEntry, AttentionEvent, AttentionLedger
from maistro.fleet_comms.decision_relay import (
    DecisionLedger,
    RelayedDecision,
    Ruling,
)
from maistro.fleet_comms.decision_stream import (
    DecisionAuditEvent,
    DecisionResult,
    DecisionStreamRegistry,
)
from maistro.fleet_comms.digest import OwnerDigest, OwnerDigestBuilder
from maistro.fleet_comms.escalation import (
    EscalationDecision,
    EscalationPolicy,
    LaneSignal,
    OwnerPage,
    OwnerRelay,
)
from maistro.fleet_comms.handoffs import (
    CertEvidence,
    DependencyDeclaration,
    HandoffBoard,
    HandoffRecord,
    PrerequisiteLanded,
)

__all__ = ["FleetComms"]


@dataclass
class FleetComms:
    """Composition root of the fleet communication layer (SPEC-286)."""

    relay: OwnerRelay = field(init=False)
    attention: AttentionLedger = field(init=False)
    decisions: DecisionLedger = field(init=False)
    decision_stream: DecisionStreamRegistry = field(init=False)
    board: HandoffBoard = field(init=False)
    digests: OwnerDigestBuilder = field(init=False)
    _policy: EscalationPolicy = field(init=False, repr=False)

    def __init__(
        self,
        *,
        policy: EscalationPolicy | None = None,
        attention: AttentionLedger | None = None,
        decisions: DecisionLedger | None = None,
        decision_stream: DecisionStreamRegistry | None = None,
        board: HandoffBoard | None = None,
    ) -> None:
        self._policy = policy if policy is not None else EscalationPolicy()
        self.relay = OwnerRelay(self._policy)
        self.attention = attention if attention is not None else AttentionLedger()
        self.decisions = decisions if decisions is not None else DecisionLedger()
        # One inbox: the decision stream lands its events on the same bounded
        # attention ledger the asks surface on (#1049, #2828).
        self.decision_stream = (
            decision_stream
            if decision_stream is not None
            else DecisionStreamRegistry(ledger=self.attention)
        )
        self.board = board if board is not None else HandoffBoard()
        self.digests = OwnerDigestBuilder(
            relay=self.relay,
            attention=self.attention,
            decisions=self.decisions,
            board=self.board,
        )

    # -- escalation channel -------------------------------------------------

    def observe_lane(
        self, signal: LaneSignal, *, now: str
    ) -> tuple[EscalationDecision, OwnerPage | None]:
        """Run one lane observation through the escalation contract."""
        return self.relay.route(signal, now=now)

    def poll(self) -> tuple[OwnerPage, ...]:
        """Drain pending pages. One poll cycle delivers everything pending."""
        return self.relay.poll()

    # -- noise policy -------------------------------------------------------

    def report_attention(self, event: AttentionEvent, *, at: str) -> AttentionEntry | None:
        """Record an attention event through the bounded, deduped ledger."""
        return self.attention.record(event, at=at)

    # -- decision stream (#2828) ---------------------------------------------

    def decide(
        self,
        *,
        lane: str,
        kind: str,
        subject: str,
        revision: str,
        outcome: str,
        reason: str,
        at: str,
    ) -> DecisionResult:
        """Record one permission-ask decision on the shared decision stream.

        The first decision wins; a repeat decision for the same ask comes back
        with ``already_decided`` and the original outcome.
        """
        return self.decision_stream.record_decision(
            lane=lane,
            kind=kind,
            subject=subject,
            revision=revision,
            outcome=outcome,
            reason=reason,
            at=at,
        )

    def corrective_result(self, kind: str, subject: str, revision: str) -> str | None:
        """The corrective tool result the requesting lane sees on its next turn.

        For a rejected ask this carries the rejection reason verbatim, so the
        model retries differently instead of repeating the same request. For an
        approval whose revision has moved on, it says the approval no longer
        applies. ``None`` when there is nothing corrective to say.
        """
        reason = self.decision_stream.get_rejection_reason(kind, subject, revision)
        if reason is not None:
            return (
                f"Permission denied for {kind}/{subject}@{revision}: {reason} "
                "(decision already recorded; retry differently — do not repeat "
                "the same request)"
            )
        record = self.decision_stream.get_decision(kind, subject, revision)
        if record is None:
            return None
        if record.invalidated_by_revision:
            return (
                f"The earlier approval of {kind}/{subject} no longer applies: "
                f"the artifact changed to revision {record.invalidated_by_revision}. "
                "Request approval for the current revision."
            )
        if self.decision_stream.approval_applies(kind, subject, revision):
            return (
                f"Approval of {kind}/{subject}@{revision} still applies "
                "(recorded by the shared decision stream)."
            )
        return None

    def decision_audit(self) -> tuple[DecisionAuditEvent, ...]:
        """The decision stream's audit trail, in write order."""
        return self.decision_stream.audit_events()

    # -- decision relay -----------------------------------------------------

    def record_ruling(self, ruling: Ruling) -> Ruling:
        """Record an owner ruling before anything is posted anywhere."""
        return self.decisions.record(ruling)

    def relay_decision(
        self, decision_id: str, *, relayed_by: str, relayed_at: str
    ) -> RelayedDecision:
        """Post a relayable ruling on the owner's behalf, with provenance."""
        return self.decisions.relay(decision_id, relayed_by=relayed_by, relayed_at=relayed_at)

    def mark_owner_posted(self, decision_id: str, *, posted_at: str) -> Ruling:
        """Close the loop on an owner-must-post ruling the owner posted."""
        return self.decisions.mark_owner_posted(decision_id, posted_at=posted_at)

    # -- agent-to-agent channel ----------------------------------------------

    def publish_handoff(self, record: HandoffRecord) -> HandoffRecord:
        """Record a lane-to-lane handoff on the board."""
        return self.board.publish_handoff(record)

    def handoffs_to(self, lane: str) -> tuple[HandoffRecord, ...]:
        """Open handoffs addressed to one lane."""
        return self.board.handoffs_to(lane)

    def consume_handoff(self, handoff_id: str, *, lane: str) -> HandoffRecord:
        """Mark a handoff consumed by its receiving lane."""
        return self.board.consume_handoff(handoff_id, lane=lane)

    def declare_dependency(self, declaration: DependencyDeclaration) -> DependencyDeclaration:
        """Declare that a lane waits on a work item."""
        return self.board.declare_dependency(declaration)

    def announce_prerequisite(self, landed: PrerequisiteLanded) -> tuple[str, ...]:
        """Announce a landed prerequisite; returns the lanes unblocked."""
        return self.board.announce_prerequisite(landed)

    def ready_for(self, lane: str) -> tuple[PrerequisiteLanded, ...]:
        """Unblock announcements waiting for one lane."""
        return self.board.ready_for(lane)

    def consume_announcement(self, announcement_id: str, *, lane: str) -> PrerequisiteLanded:
        """Mark an unblock announcement consumed by the dependent lane."""
        return self.board.consume_announcement(announcement_id, lane=lane)

    def publish_cert_evidence(self, evidence: CertEvidence) -> CertEvidence:
        """Publish certification evidence for a work item."""
        return self.board.publish_cert_evidence(evidence)

    def cert_evidence_for(self, work_id: str) -> tuple[CertEvidence, ...]:
        """Published cert evidence for one work item."""
        return self.board.cert_evidence_for(work_id)

    # -- owner surfaces -------------------------------------------------------

    def daily_digest(self, day: date) -> OwnerDigest:
        """The one digest for ``day``; second calls return the same one."""
        return self.digests.build(day)
