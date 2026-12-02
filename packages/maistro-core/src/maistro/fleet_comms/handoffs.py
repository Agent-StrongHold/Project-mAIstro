"""Agent-to-agent contract: lane-to-lane handoffs without a human relay.

SPEC-286's third channel. Lane-to-lane coordination used to be implicit —
PR cross-references and a rarely-used intercom. The contract makes three
kinds of coordination first-class records on one board, so a handoff, an
unblock announcement, or a certificate needs no human in the loop:

- **Handoffs**: a lane hands work to another lane with artifacts and a note.
- **Dependency announcements**: a lane declares "I wait on work W"; when W's
  producer announces "my prerequisite landed — you're unblocked", the board
  routes the announcement to every waiting lane. Lane B polls
  :meth:`HandoffBoard.ready_for` and consumes — no human relay anywhere in
  that path.
- **Cert-evidence publication**: a certified work item publishes its
  contract, pinned SHA, and proof reference; dependent lanes read evidence
  instead of trusting prose.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final


@dataclass(frozen=True, slots=True)
class HandoffRecord:
    """A lane-to-lane work handoff."""

    handoff_id: str
    from_lane: str
    to_lane: str
    work_id: str
    artifacts: tuple[str, ...]
    note: str
    handed_at: str


@dataclass(frozen=True, slots=True)
class DependencyDeclaration:
    """A lane's declaration that it waits on a work item."""

    work_id: str
    dependent_lane: str
    declared_at: str


@dataclass(frozen=True, slots=True)
class PrerequisiteLanded:
    """A producer's announcement that its prerequisite work landed."""

    announcement_id: str
    work_id: str
    producer_lane: str
    evidence_ref: str
    landed_at: str


@dataclass(frozen=True, slots=True)
class CertEvidence:
    """Published certification evidence for a work item."""

    work_id: str
    contract_ref: str
    sha: str
    proof_ref: str
    published_at: str


#: Activity kinds the board records for the daily digest's "what moved" feed.
ACTIVITY_HANDOFF: Final[str] = "handoff"
ACTIVITY_UNBLOCK: Final[str] = "unblock"
ACTIVITY_CERT_EVIDENCE: Final[str] = "cert-evidence"


@dataclass(frozen=True, slots=True)
class BoardActivity:
    """One board event, tagged for the digest's moved feed."""

    kind: str
    at: str
    summary: str
    work_id: str


@dataclass
class HandoffBoard:
    """The lane-to-lane coordination surface.

    All state is in-memory; the live fleet's board is downstream tooling that
    adopts these records (SPEC-286 documents the reconciliation). The board
    never pages the owner — routing work between lanes is exactly what must
    NOT need a human relay.
    """

    _handoffs: list[HandoffRecord] = field(default_factory=list, init=False, repr=False)
    _declarations: dict[str, list[DependencyDeclaration]] = field(
        default_factory=dict, init=False, repr=False
    )
    _announcements: dict[str, PrerequisiteLanded] = field(
        default_factory=dict, init=False, repr=False
    )
    _ready: dict[str, list[PrerequisiteLanded]] = field(
        default_factory=dict, init=False, repr=False
    )
    _consumed: set[tuple[str, str]] = field(default_factory=set, init=False, repr=False)
    _certs: dict[str, list[CertEvidence]] = field(default_factory=dict, init=False, repr=False)
    _activity: list[BoardActivity] = field(default_factory=list, init=False, repr=False)

    def publish_handoff(self, record: HandoffRecord) -> HandoffRecord:
        """Record one lane-to-lane handoff."""
        self._handoffs.append(record)
        summary = (
            f"{record.from_lane} handed {record.work_id} to {record.to_lane} "
            f"({len(record.artifacts)} artifact(s))"
        )
        if record.note:
            summary = f"{summary}: {record.note}"
        self._activity.append(
            BoardActivity(
                kind=ACTIVITY_HANDOFF,
                at=record.handed_at,
                summary=summary,
                work_id=record.work_id,
            )
        )
        return record

    def handoffs_to(self, lane: str) -> tuple[HandoffRecord, ...]:
        """Handoffs addressed to one lane that the lane has not consumed."""
        return tuple(
            record
            for record in self._handoffs
            if record.to_lane == lane and (record.handoff_id, lane) not in self._consumed
        )

    def consume_handoff(self, handoff_id: str, *, lane: str) -> HandoffRecord:
        """Mark a handoff consumed by its receiving lane."""
        for record in self._handoffs:
            if record.handoff_id == handoff_id and record.to_lane == lane:
                self._consumed.add((handoff_id, lane))
                return record
        raise LookupError(f"no open handoff {handoff_id} addressed to {lane}")

    def declare_dependency(self, declaration: DependencyDeclaration) -> DependencyDeclaration:
        """A lane declares it waits on a work item."""
        self._declarations.setdefault(declaration.work_id, []).append(declaration)
        return declaration

    def announce_prerequisite(self, landed: PrerequisiteLanded) -> tuple[str, ...]:
        """A producer announces its work landed; waiting lanes become ready.

        Returns the lanes that this announcement unblocked. Routing the
        announcement onto the board IS the delivery — no human relays it.
        """
        self._announcements[landed.announcement_id] = landed
        unblocked: list[str] = []
        for declaration in self._declarations.get(landed.work_id, []):
            self._ready.setdefault(declaration.dependent_lane, []).append(landed)
            unblocked.append(declaration.dependent_lane)
        self._activity.append(
            BoardActivity(
                kind=ACTIVITY_UNBLOCK,
                at=landed.landed_at,
                summary=(
                    f"{landed.producer_lane} landed {landed.work_id} "
                    f"(evidence {landed.evidence_ref}), unblocking {len(unblocked)} lane(s)"
                ),
                work_id=landed.work_id,
            )
        )
        return tuple(unblocked)

    def ready_for(self, lane: str) -> tuple[PrerequisiteLanded, ...]:
        """Unblock announcements waiting for one lane to consume."""
        return tuple(self._ready.get(lane, ()))

    def consume_announcement(self, announcement_id: str, *, lane: str) -> PrerequisiteLanded:
        """Mark an unblock announcement consumed by the dependent lane."""
        waiting = self._ready.get(lane, [])
        for landed in waiting:
            if landed.announcement_id == announcement_id:
                waiting.remove(landed)
                return landed
        raise LookupError(f"no ready announcement {announcement_id} for {lane}")

    def publish_cert_evidence(self, evidence: CertEvidence) -> CertEvidence:
        """Publish certification evidence for a work item."""
        self._certs.setdefault(evidence.work_id, []).append(evidence)
        self._activity.append(
            BoardActivity(
                kind=ACTIVITY_CERT_EVIDENCE,
                at=evidence.published_at,
                summary=(
                    f"cert evidence for {evidence.work_id}: contract "
                    f"{evidence.contract_ref} at {evidence.sha}, proof {evidence.proof_ref}"
                ),
                work_id=evidence.work_id,
            )
        )
        return evidence

    def cert_evidence_for(self, work_id: str) -> tuple[CertEvidence, ...]:
        """Published cert evidence for one work item."""
        return tuple(self._certs.get(work_id, ()))

    def activity_since(self, after: str | None) -> tuple[BoardActivity, ...]:
        """Board events strictly after ``after`` (all of it when ``None``).

        Stamps are the callers' ISO-8601 strings and compare
        lexicographically, so the digest cursor lives in the same space.
        """
        if after is None:
            return tuple(self._activity)
        return tuple(entry for entry in self._activity if entry.at > after)
