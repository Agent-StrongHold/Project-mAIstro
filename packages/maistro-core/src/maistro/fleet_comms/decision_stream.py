"""Decision stream: one shared decision record per permission ask, across surfaces.

The #2828 contract. Every surface — chat, a worksurface, a script — renders the
same stream and decides against the same record, because there is only one
record per ask: the stream is keyed by ``(kind, subject, revision)``, so the
deciding lane is attribution, never identity. The policies, each enforced where
it can be proven:

- **First decision wins.** A decision is idempotent: a later decision for the
  same ask returns the existing record with ``already_decided`` set, carrying
  the original outcome. It neither overwrites the record nor mints a second
  one.
- **A rejection is a correction.** The rejection reason is retrievable and is
  composed into the corrective tool result the requesting lane receives on its
  next turn — so it retries differently instead of repeating the same request.
- **An approval is bound to an artifact revision.** When a new decision arrives
  for the same subject at a different revision, the artifact has changed: the
  earlier approval no longer applies (recorded, not rewritten — the record
  keeps its history and an ``approval_invalidated`` audit event is written).
- **Every decision writes an audit event.** The audit trail is queryable, so
  "what was decided" is replayable from the stream itself.
- **One inbox.** Decision events land on the same :class:`AttentionLedger` the
  asks surface on; nothing here opens a second inbox. Extends #1049.

Nothing is auto-approved outside an explicit policy: this module records and
reports decisions; it never grants one.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from uuid import uuid4

from maistro.fleet_comms.attention import AttentionEvent, AttentionLedger

if TYPE_CHECKING:
    from maistro.fleet_comms.decision_store import SqliteDecisionStreamStore

#: The only outcomes a decision may carry. A stream whose decision is neither
#: of these is not a decision.
OUTCOMES: frozenset[str] = frozenset({"approved", "rejected"})

#: Audit event types the stream writes.
DECISION_RECORDED = "decision_recorded"
APPROVAL_INVALIDATED = "approval_invalidated"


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
        """The dedupe key used by the decision stream registry.

        Uses (kind, subject, revision) so one permission ask is one decision
        stream across all surfaces, as required by the #2828 contract.
        """
        return (self.kind, self.subject, self.revision)


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    """One recorded decision with its outcome and provenance.

    This is the canonical decision record that all surfaces share. It is
    immutable: invalidation does not rewrite history, it stamps the record
    with the revision that superseded it.
    """

    stream_id: DecisionStreamId
    outcome: str  # "approved" or "rejected"
    reason: str  # The rejection reason / approval rationale / correction
    approved_revision: str  # The artifact revision the approval applies to
    decided_at: str  # ISO-8601 stamp
    decision_id: str  # Stable id for the decision
    invalidated_by_revision: str = ""  # Non-empty when a revision change ended this approval


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """The response a deciding surface gets back from the stream.

    ``already_decided`` is the #2828 idempotency echo: the first decision wins,
    and a later decision for the same ask learns that it was already decided,
    with the original outcome attached.
    """

    record: DecisionRecord
    already_decided: bool


@dataclass(frozen=True, slots=True)
class DecideOutcome:
    """What one store transaction decided.

    ``already_decided`` means the first decision won and this call did not
    write anything: the record of record is the existing one. The durable
    stores (memory and SQLite) implement the same decide transaction, so a
    caller cannot tell from the result whether the store kept the record in a
    dict or committed it to a file shared with other processes.
    """

    record: DecisionRecord
    already_decided: bool


@dataclass(frozen=True, slots=True)
class DecisionAuditEvent:
    """One audit event: a decision recorded, or an approval invalidated.

    A ``decision_recorded`` event names the decision it recorded
    (``decision_id``); an ``approval_invalidated`` event names no decision —
    the superseding decision is in its detail. The trail is the replayable
    provenance of the stream.
    """

    event_id: str
    event_type: str  # "decision_recorded" or "approval_invalidated"
    kind: str
    subject: str
    revision: str
    detail: str
    at: str  # ISO-8601 stamp, the stream's one clock
    decision_id: str = ""  # The decision this event recorded, when it did


class MemoryDecisionStreamStore:
    """Process-local decision-stream storage.

    The default store: a dict and a list, exactly the semantics the registry
    has always had. Surfaces in one process that compose their own
    :class:`DecisionStreamRegistry` without a durable store keep deciding
    against one in-memory stream. Cross-process sharing needs a durable store
    (:class:`~maistro.fleet_comms.decision_store.SqliteDecisionStreamStore`);
    this class exists so the registry has one decide/get/audit protocol for
    both, and the two implementations cannot drift apart.
    """

    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str], DecisionRecord] = {}
        self._audit: list[DecisionAuditEvent] = []
        self._audit_counter: int = 0

    def decide(
        self,
        *,
        lane: str,
        kind: str,
        subject: str,
        revision: str,
        outcome: str,
        reason: str,
        decided_at: str,
    ) -> DecideOutcome:
        """One decide transaction: first decision wins, later ones echo it."""
        key = (kind, subject, revision)
        existing = self._records.get(key)
        if existing is not None:
            return DecideOutcome(record=existing, already_decided=True)
        self._invalidate_stale_approvals(
            kind=kind, subject=subject, revision=revision, at=decided_at
        )
        decision_id = uuid4().hex
        self._append_audit(
            event_type=DECISION_RECORDED,
            kind=kind,
            subject=subject,
            revision=revision,
            detail=f"Decision {outcome} for {kind}/{subject}@{revision} by {lane}",
            at=decided_at,
            decision_id=decision_id,
        )
        record = DecisionRecord(
            stream_id=DecisionStreamId(lane=lane, kind=kind, subject=subject, revision=revision),
            outcome=outcome,
            reason=reason,
            approved_revision=revision,
            decided_at=decided_at,
            decision_id=decision_id,
        )
        self._records[key] = record
        return DecideOutcome(record=record, already_decided=False)

    def get(self, kind: str, subject: str, revision: str) -> DecisionRecord | None:
        """The decision record for one ask, or ``None`` when not yet decided."""
        return self._records.get((kind, subject, revision))

    def audit_events(self) -> tuple[DecisionAuditEvent, ...]:
        """The stream's audit trail, in write order."""
        return tuple(self._audit)

    def _append_audit(
        self,
        *,
        event_type: str,
        kind: str,
        subject: str,
        revision: str,
        detail: str,
        at: str,
        decision_id: str = "",
    ) -> DecisionAuditEvent:
        self._audit_counter += 1
        event = DecisionAuditEvent(
            event_id=f"audit-{self._audit_counter}",
            event_type=event_type,
            kind=kind,
            subject=subject,
            revision=revision,
            detail=detail,
            at=at,
            decision_id=decision_id,
        )
        self._audit.append(event)
        return event

    def _invalidate_stale_approvals(
        self, *, kind: str, subject: str, revision: str, at: str
    ) -> None:
        """End every still-valid approval of this subject at another revision.

        The artifact changed — that is why a new revision is being decided at
        all — so an approval bound to the old revision no longer applies. The
        invalidated record keeps its history: it is stamped with the revision
        that superseded it, and an ``approval_invalidated`` audit event is
        written. Nothing is rewritten away.
        """
        for key, record in list(self._records.items()):
            if (
                key[0] == kind
                and key[1] == subject
                and key[2] != revision
                and record.outcome == "approved"
                and record.invalidated_by_revision == ""
            ):
                self._records[key] = replace(record, invalidated_by_revision=revision)
                self._append_audit(
                    event_type=APPROVAL_INVALIDATED,
                    kind=kind,
                    subject=subject,
                    revision=key[2],
                    detail=(
                        f"Approval of {key[2]} superseded by the decision at revision "
                        f"{revision}; the approval no longer applies"
                    ),
                    at=at,
                )


class DecisionStreamRegistry:
    """Registry that tracks one decision stream per (kind, subject, revision) key.

    Guarantees:
    - One decision record per stream id; the first decision wins.
    - Later decisions get ``already_decided`` with the original outcome.
    - Rejection reasons are retrievable for the requesting lane's next turn.
    - A revision change ends an earlier approval of the same subject.
    - Every decision (and every invalidation) writes an audit event.

    The storage behind those guarantees is a decision-stream store. The
    default keeps the stream in this process
    (:class:`MemoryDecisionStreamStore`); a durable store —
    :class:`~maistro.fleet_comms.decision_store.SqliteDecisionStreamStore` —
    makes independently composed roots and real separate processes decide
    against the same rows, which is what one decision stream across surfaces
    means when the surfaces do not share a process.
    """

    def __init__(
        self,
        ledger: AttentionLedger | None = None,
        *,
        store: MemoryDecisionStreamStore | SqliteDecisionStreamStore | None = None,
    ) -> None:
        self._store: MemoryDecisionStreamStore | SqliteDecisionStreamStore = (
            store if store is not None else MemoryDecisionStreamStore()
        )
        self._ledger = ledger if ledger is not None else AttentionLedger()

    def record_decision(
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
        """Record one decision for a permission ask. The first decision wins.

        Args:
            lane: The deciding surface/lane, e.g. ``"chat"`` or ``"worksurface"``.
                Attribution only — the stream is shared across surfaces.
            kind: The kind of permission ask.
            subject: The permission/artifact subject.
            revision: The artifact revision the decision cites.
            outcome: ``"approved"`` or ``"rejected"``.
            reason: The rejection reason (the correction) or approval rationale.
            at: The caller's ISO-8601 stamp — one clock for the stream.

        Returns:
            A :class:`DecisionResult` carrying the record of record for this
            ask. For a repeat decision the record is the existing one and
            ``already_decided`` is ``True``.
        """
        if outcome not in OUTCOMES:
            raise ValueError(f"outcome must be one of {sorted(OUTCOMES)}, got {outcome!r}")
        outcome_from_store = self._store.decide(
            lane=lane,
            kind=kind,
            subject=subject,
            revision=revision,
            outcome=outcome,
            reason=reason,
            decided_at=at,
        )

        # The decision lands on the same attention ledger the asks surface on
        # (#1049): one inbox, no second one. The detail names the revision so
        # the row says which artifact revision the latest decision decided —
        # the ledger collapses repeats by (lane, kind, subject), and the row
        # must never show an outcome older than the decision that arrived last.
        # A repeat decision writes nothing: the first decision already put the
        # outcome on the inbox that recorded it.
        if not outcome_from_store.already_decided:
            revision_note = f" at {revision}" if revision else ""
            self._ledger.record(
                AttentionEvent(
                    lane=lane,
                    kind=kind,
                    subject=subject,
                    detail=f"decision {outcome}{revision_note}: {reason}",
                ),
                at=at,
            )
        return DecisionResult(
            record=outcome_from_store.record,
            already_decided=outcome_from_store.already_decided,
        )

    def get_decision(self, kind: str, subject: str, revision: str) -> DecisionRecord | None:
        """The decision record for one ask, or ``None`` when not yet decided."""
        return self._store.get(kind, subject, revision)

    def get_rejection_reason(self, kind: str, subject: str, revision: str) -> str | None:
        """The rejection reason for one ask, or ``None`` if it was not rejected."""
        record = self.get_decision(kind, subject, revision)
        if record is not None and record.outcome == "rejected":
            return record.reason
        return None

    def approval_applies(self, kind: str, subject: str, revision: str) -> bool:
        """Whether an approval still applies to this artifact revision.

        True only when the ask was approved at exactly this revision — the
        record must cite the revision it is consulted for — and the approval
        has not been invalidated by a later revision of the same subject.
        """
        record = self.get_decision(kind, subject, revision)
        return (
            record is not None
            and record.outcome == "approved"
            and record.approved_revision == revision
            and record.invalidated_by_revision == ""
        )

    def audit_events(self) -> tuple[DecisionAuditEvent, ...]:
        """The stream's audit trail, in write order."""
        return self._store.audit_events()


# Global registry instance: the one decision stream shared by every surface in
# this process. Composition roots (FleetComms) may compose their own registry
# instead; the global exists so surfaces that only import the module still
# decide against the same stream.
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
    at: str,
) -> DecisionResult:
    """Convenience function to record a decision via the global registry."""
    return get_decision_registry().record_decision(
        lane=lane,
        kind=kind,
        subject=subject,
        revision=revision,
        outcome=outcome,
        reason=reason,
        at=at,
    )
