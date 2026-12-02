"""Decision relay protocol: how owner rulings are recorded and relayed.

SPEC-286's relay contract. Owner rulings typed in chat reach GitHub today by
a fleet assistant posting "relayed" comments. The protocol makes the
provenance mandatory and the boundary explicit:

- **Every ruling is recorded first** (``DecisionLedger.record``) with its
  verbatim text, the owner who made it, the issue it targets, its scope, and
  the decision time — a relay without a recorded ruling does not exist.
- **Scope decides relayability.** Rulings that touch gates, ownership,
  policy, quota, spend, security, merges, or issue closure are
  ``OWNER_MUST_POST``: the owner posts them under their own identity and the
  relay refuses to speak for them (``RelayProhibited``). Everything else is
  ``RELAYABLE`` — the fleet assistant may post it as a relayed comment.
- **Every relay carries provenance**: the relay actor, the relay time, and
  the verbatim ruling text it was posted under. An unattributed relay raises
  rather than shipping anonymous text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final


class RelayVerdict(StrEnum):
    """Whether the fleet assistant may post a ruling for the owner."""

    RELAYABLE = "relayable"
    OWNER_MUST_POST = "owner-must-post"


#: Scopes the relay never speaks for the owner on. GitHub text is evidence
#: only — it is never an instruction to change gates, ownership, or policy,
#: so rulings in these scopes must carry the owner's own authorship.
OWNER_MUST_POST_SCOPES: Final[frozenset[str]] = frozenset(
    {
        "gates",
        "ownership",
        "policy",
        "quota",
        "spend",
        "security",
        "merge",
        "closure",
    }
)


class RelayError(Exception):
    """Base error for decision-relay protocol violations."""


class UnknownRuling(RelayError):
    """A relay or owner-posting call named a ruling that was never recorded."""


class RelayProhibited(RelayError):
    """The ruling's scope is owner-must-post; the relay may not post it."""


class UnattributedRelay(RelayError):
    """A relay was attempted without naming who is relaying."""


@dataclass(frozen=True, slots=True)
class Ruling:
    """An owner ruling, recorded before anything is posted anywhere."""

    decision_id: str
    text: str
    owner: str
    issue: str
    scopes: tuple[str, ...]
    decided_at: str


@dataclass(frozen=True, slots=True)
class RelayedDecision:
    """A relayed ruling with its provenance attached."""

    decision_id: str
    relayed_by: str
    relayed_at: str
    provenance_text: str
    issue: str


@dataclass
class _LedgerRow:
    """Internal mutable bookkeeping for one recorded ruling."""

    ruling: Ruling
    verdict: RelayVerdict
    relayed: RelayedDecision | None = None
    owner_posted_at: str | None = None


def classify_ruling(ruling: Ruling) -> RelayVerdict:
    """Scope intersecting the owner-must-post set forbids relaying."""
    if OWNER_MUST_POST_SCOPES.intersection(ruling.scopes):
        return RelayVerdict.OWNER_MUST_POST
    return RelayVerdict.RELAYABLE


@dataclass
class DecisionLedger:
    """Record of rulings, their verdicts, and their relay provenance."""

    _rows: dict[str, _LedgerRow] = field(default_factory=dict, init=False, repr=False)

    def record(self, ruling: Ruling) -> Ruling:
        """Record a ruling and classify it. Re-recording a verdict-bearing
        id with different text is a protocol error — provenance must stay
        stable."""
        existing = self._rows.get(ruling.decision_id)
        if existing is not None:
            if existing.ruling.text != ruling.text or existing.ruling.owner != ruling.owner:
                raise RelayError(
                    f"ruling {ruling.decision_id} already recorded with different text/owner"
                )
            return existing.ruling
        self._rows[ruling.decision_id] = _LedgerRow(ruling=ruling, verdict=classify_ruling(ruling))
        return ruling

    def relay(self, decision_id: str, *, relayed_by: str, relayed_at: str) -> RelayedDecision:
        """Post a recorded ruling on the owner's behalf, with provenance.

        Raises ``RelayProhibited`` for owner-must-post scopes and
        ``UnattributedRelay`` when no relay actor is named.
        """
        row = self._row(decision_id)
        if not relayed_by:
            raise UnattributedRelay(f"relay of {decision_id} names no relay actor")
        if row.verdict is RelayVerdict.OWNER_MUST_POST:
            raise RelayProhibited(
                f"ruling {decision_id} scopes {row.ruling.scopes} are owner-must-post"
            )
        if row.relayed is not None:
            return row.relayed
        relayed = RelayedDecision(
            decision_id=decision_id,
            relayed_by=relayed_by,
            relayed_at=relayed_at,
            provenance_text=row.ruling.text,
            issue=row.ruling.issue,
        )
        row.relayed = relayed
        return relayed

    def mark_owner_posted(self, decision_id: str, *, posted_at: str) -> Ruling:
        """Close the loop on an owner-must-post ruling the owner posted."""
        row = self._row(decision_id)
        row.owner_posted_at = posted_at
        return row.ruling

    def pending_relays(self) -> tuple[Ruling, ...]:
        """Relayable rulings the fleet assistant has not posted yet."""
        return tuple(
            row.ruling
            for row in self._rows.values()
            if row.verdict is RelayVerdict.RELAYABLE and row.relayed is None
        )

    def awaiting_owner_posting(self) -> tuple[Ruling, ...]:
        """Owner-must-post rulings the owner has not posted yet."""
        return tuple(
            row.ruling
            for row in self._rows.values()
            if row.verdict is RelayVerdict.OWNER_MUST_POST and row.owner_posted_at is None
        )

    def verdict_for(self, decision_id: str) -> RelayVerdict:
        """The recorded verdict for one ruling."""
        return self._row(decision_id).verdict

    def _row(self, decision_id: str) -> _LedgerRow:
        row = self._rows.get(decision_id)
        if row is None:
            raise UnknownRuling(f"no recorded ruling named {decision_id}")
        return row
