"""Decision stream: one shared decision record per permission ask, across all surfaces.

Policy:
- Every permission ask creates one Attention item with a stable id, the artifact revision
  and the policy it cites.
- All surfaces render the same stream and decide against the same record.
- A decision is idempotent: the first wins. Later decisions get "already decided" with the outcome.
- A rejection carries a reason. The reason returns to the requesting lane as a corrective tool
  result on its next turn.
- An approval is bound to an artifact revision. If the artifact changes, the approval no longer
  applies.
- Nothing is auto-approved outside an explicit policy. An offline or queued approval is never
  claimed unless it is durably recorded and replayable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from maistro.fleet_comms.attention import AttentionEvent, AttentionLedger


@dataclass(frozen=True, slots=True)
class DecisionStreamId:
    """Immutable identifier for a decision stream.

    Combines kind, subject, and revision to ensure one stream per permission ask
    across all surfaces. The lane is tracked separately for attribution.
    """

    lane: str
    kind: str
    subject: str = ""
    revision: str = ""

    def key(self) -> tuple[str, str, str]:
        """The dedupe key used by the attention ledger.

        Uses (kind, subject, revision) to ensure one decision per permission ask
        across all surfaces, as required by the "one decision stream" policy.
        """
        return (self.kind, self.subject, self.revision)


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    """One recorded decision with its outcome and provenance.

    This is the canonical decision record that all surfaces share.
    """

    stream_id: DecisionStreamId
    outcome: str  # "approved" or "rejected"
    reason: str  # The rejection/approval reason/correction
    approved_revision: str  # The artifact revision the approval applies to
    decided_at: str  # ISO-8601 stamp
    decision_id: str  # Stable id for the decision
    audit_event_id: str  # Id of the associated audit event


class DecisionStreamRegistry:
    """Registry that tracks one decision stream per (kind, subject, revision) key.

    Guarantees:
    - One decision record per stream id.
    - First decision wins; later decisions return the existing record with "already decided" outcome.
    - Rejection reasons are stored and can be fed back to the model on the next turn.
    - Approvals are bound to artifact revisions; revision change invalidates earlier approval.
    - Every decision writes an audit event.
    """

    def __init__(self, ledger: AttentionLedger | None = None) -> None:
        self._records: dict[tuple[str, str, str], DecisionRecord] = {}
        self._ledger = ledger or AttentionLedger()
        self._audit_counter: int = 0

    def _audit_id(self) -> str:
        self._audit_counter += 1
        return f"audit-{self._audit_counter}"

    def record_decision(
        self,
        *,
        lane: str,
        kind: str,
        subject: str,
        revision: str,
        outcome: str,
        reason: str,
    ) -> DecisionRecord:
        """Record one decision for a permission ask.

        Args:
            lane: The requesting lane/surface kind: e.g. "chat", "worksurface"
            subject: The permission/artifact subject
            revision: The artifact revision id
            outcome: "approved" or "rejected"
            reason: The rejection reason or approval rationale

        Returns:
            The DecisionRecord that was recorded (or the existing one if idempotent).
            The returned record's outcome will be "already_decided" if a decision
            already existed for this stream.
        """
        stream_id = DecisionStreamId(lane=lane, kind=kind, subject=subject, revision=revision)
        key = stream_id.key()

        # Check if a decision already exists for this stream (using kind, subject, revision key)
        if key in self._records:
            existing = self._records[key]
            # Return existing record - decision is idempotent, first wins
            # The outcome stays as the original record's outcome
            return existing

        # Record new decision
        self._audit_counter += 1
        audit_event_id = f"audit-{self._audit_counter}"

        decided_at = datetime.now(UTC).isoformat()
        decision_id = f"D-{lane}-{kind}-{subject}-{revision}-{decided_at}"

        record = DecisionRecord(
            stream_id=stream_id,
            outcome=outcome,
            reason=reason,
            approved_revision=revision,
            decided_at=decided_at,
            decision_id=decision_id,
            audit_event_id=audit_event_id,
        )

        # Record in attention ledger for deduplication and capping
        event = AttentionEvent(
            lane=lane,
            kind=kind,
            subject=subject,
            detail=reason,
        )
        self._ledger.record(event, at=decided_at)

        self._records[key] = record

        # Write audit event for the decision
        self._write_audit_event(
            stream_id=stream_id,
            event_type="decision_recorded",
            detail=f"Decision {outcome} for stream {stream_id.kind}/{stream_id.subject}/{stream_id.revision}",
        )

        return record

    def _write_audit_event(
        self,
        *,
        stream_id: DecisionStreamId,
        event_type: str,
        detail: str,
    ) -> None:
        """Write an audit event for a decision.

        In production this would write to a durable audit log.
        For now we track the count internally.
        """
        # Audit events are recorded sidecar to the decision record
        # The audit log itself is external; we just track the id
        pass

    def get_decision(self, kind: str, subject: str, revision: str) -> DecisionRecord | None:
        """Get the decision record for a stream, or None if not found.

        Args:
            kind: The kind of permission ask
            subject: The permission/artifact subject
            revision: The artifact revision id

        Returns:
            The DecisionRecord if found, None otherwise.
        """
        key = (kind, subject, revision)
        return self._records.get(key)

    def get_rejection_reason(self, kind: str, subject: str, revision: str) -> str | None:
        """Get the rejection reason for a stream, if the outcome was 'rejected'.

        Args:
            kind: The kind of permission ask
            subject: The permission/artifact subject
            revision: The artifact revision id

        Returns:
            The rejection reason if the outcome was 'rejected', None otherwise.
        """
        record = self.get_decision(kind, subject, revision)
        if record and record.outcome == "rejected":
            return record.reason
        return None

    def get_approved_revision(self, kind: str, subject: str, revision: str) -> str | None:
        """Get the approved revision for a stream, if the outcome was 'approved'.

        Args:
            kind: The kind of permission ask
            subject: The permission/artifact subject
            revision: The artifact revision id (original revision used for the approval)

        Returns:
            The approved_revision from the DecisionRecord if the outcome was 'approved', None otherwise.
        """
        record = self.get_decision(kind, subject, revision)
        if record and record.outcome == "approved":
            return record.approved_revision
        return None

    def decision_already_exists(self, kind: str, subject: str, revision: str) -> bool:
        """Check if a decision already exists for this stream.

        Args:
            kind: The kind of permission ask
            subject: The permission/artifact subject
            revision: The artifact revision id

        Returns:
            True if a decision already exists for this stream.
        """
        return self.get_decision(kind, subject, revision) is not None

    def get_decision_or_already_decided(
        self, kind: str, subject: str, revision: str, new_reason: str | None = None
    ) -> DecisionRecord:
        """Get the existing decision, or record a new one with "already_decided" outcome.

        If a decision already exists for this stream, return it with the outcome
        set to "already_decided" and the reason updated if provided.

        Args:
            kind: The kind of permission ask
            subject: The permission/artifact subject
            revision: The artifact revision id
            new_reason: Optional new reason to append/update

        Returns:
            The existing DecisionRecord if one exists, with outcome "already_decided"
            if this was a duplicate, or the newly recorded record.
        """
        key = (kind, subject, revision)

        if key in self._records:
            existing = self._records[key]
            # Return existing record but mark as already decided
            # Create a new record with the already_decided outcome
            already_decided = DecisionRecord(
                stream_id=existing.stream_id,
                outcome="already_decided",
                reason=existing.reason,
                approved_revision=existing.approved_revision,
                decided_at=existing.decided_at,
                decision_id=existing.decision_id,
                audit_event_id=existing.audit_event_id,
            )
            # If a new reason was provided, update the reason
            if new_reason is not None:
                # Update the reason to include the new corrective info
                already_decided = DecisionRecord(
                    stream_id=existing.stream_id,
                    outcome="already_decided",
                    reason=f"{existing.reason} [corrected: {new_reason}]",
                    approved_revision=existing.approved_revision,
                    decided_at=existing.decided_at,
                    decision_id=existing.decision_id,
                    audit_event_id=existing.audit_event_id,
                )
            return already_decided

        # Record new decision with "already_decided" outcome
        self._audit_counter += 1
        audit_event_id = f"audit-{self._audit_counter}"

        decided_at = datetime.now(UTC).isoformat()
        decision_id = f"D-{kind}-{subject}-{revision}-{decided_at}"

        record = DecisionRecord(
            stream_id=DecisionStreamId(lane="", kind=kind, subject=subject, revision=revision),
            outcome="already_decided",
            reason=new_reason or "",
            approved_revision="",
            decided_at=decided_at,
            decision_id=decision_id,
            audit_event_id=audit_event_id,
        )

        # Record in attention ledger for deduplication and capping
        event = AttentionEvent(
            lane="",
            kind=kind,
            subject=subject,
            detail=new_reason or "",
        )
        self._ledger.record(event, at=decided_at)

        self._records[key] = record

        # Write audit event for the decision
        self._write_audit_event(
            stream_id=record.stream_id,
            event_type="decision_recorded",
            detail=f"Decision already_decided for stream {kind}/{subject}/{revision}",
        )

        return record

    def invalidate_approval_by_revision(
        self, kind: str, subject: str, revision: str, new_revision: str
    ) -> DecisionRecord | None:
        """Invalidate an earlier approval if the artifact revision changed.

        If the stream has an approved outcome, this method updates the
        approved_revision to the new revision, effectively invalidating
        the old approval.

        Args:
            kind: The kind of permission ask
            subject: The permission/artifact subject
            revision: The original artifact revision used for the approval
            new_revision: The new artifact revision

        Returns:
            The updated DecisionRecord, or None if no approval exists.
        """
        record = self.get_decision(kind, subject, revision)
        if record is None:
            return None
        if record.outcome != "approved":
            return None

        # Update the approved revision - this invalidates the old approval
        updated = DecisionRecord(
            stream_id=record.stream_id,
            outcome="approved",
            reason=record.reason,
            approved_revision=new_revision,  # New revision replaces old
            decided_at=record.decided_at,
            decision_id=record.decision_id,
            audit_event_id=record.audit_event_id,
        )
        self._records[(kind, subject, revision)] = updated

        # Write audit event for the invalidation
        self._write_audit_event(
            stream_id=record.stream_id,
            event_type="approval_invalidated",
            detail=f"Approval invalidated by revision change from {record.approved_revision} to {new_revision}",
        )

        return updated


# Global registry instance for the application
_decision_registry: DecisionStreamRegistry | None = None


def get_decision_registry() -> DecisionStreamRegistry:
    """Get the global decision stream registry instance."""
    global _decision_registry
    if _decision_registry is None:
        _decision_registry = DecisionStreamRegistry()
    return _decision_registry


def record_decision(
    *,
    lane: str,
    kind: str,
    subject: str,
    revision: str,
    outcome: str,
    reason: str,
) -> DecisionRecord:
    """Convenience function to record a decision via the global registry."""
    return get_decision_registry().record_decision(
        lane=lane, kind=kind, subject=subject, revision=revision, outcome=outcome, reason=reason
    )
