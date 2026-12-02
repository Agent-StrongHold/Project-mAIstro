"""The single owner-facing daily digest.

SPEC-286's dashboard consolidation, in its smallest honest form: instead of
the owner cross-reading the hub, a quota board, and ``fleet-status.json``,
one digest per day carries the four things the issue names — what moved,
what's blocked, what needs a ruling, and what made noise (bounded attention,
with its suppressed count so truncation is visible).

The builder composes the other fleet-comms ledgers and is the *only* caller
that drains the owner relay during a digest build. Calling
:meth:`OwnerDigestBuilder.build` twice for the same day returns the same
digest — one daily digest is a structural guarantee, not a discipline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from maistro.fleet_comms.attention import AttentionEntry, AttentionLedger
from maistro.fleet_comms.decision_relay import DecisionLedger, Ruling
from maistro.fleet_comms.escalation import (
    EscalationAction,
    EscalationDecision,
    LoggedDecision,
    OwnerPage,
    OwnerRelay,
)
from maistro.fleet_comms.handoffs import BoardActivity, HandoffBoard


@dataclass(frozen=True, slots=True)
class OwnerDigest:
    """One day's owner-facing digest."""

    day: date
    moved: tuple[str, ...]
    blocked: tuple[str, ...]
    needs_ruling: tuple[str, ...]
    outbound: tuple[str, ...]
    attention: tuple[AttentionEntry, ...]
    suppressed_attention: int

    def render(self) -> str:
        """Render the digest as the owner-facing text surface."""
        lines = [f"# Owner digest — {self.day.isoformat()}"]
        _section(lines, "What moved", self.moved)
        _section(lines, "What's blocked", self.blocked)
        _section(lines, "What needs a ruling", self.needs_ruling)
        _section(lines, "Outbound relays", self.outbound)
        attention_rows = [
            f"- {entry.lane}: {entry.kind} {entry.subject} x{entry.occurrences} "
            f"(first {entry.first_at}, last {entry.last_at}) {entry.detail}".rstrip()
            for entry in self.attention
        ]
        attention_rows.append(f"- suppressed (over cap): {self.suppressed_attention}")
        _section(lines, "Attention (bounded)", tuple(attention_rows))
        return "\n".join(lines)


def _section(lines: list[str], header: str, rows: tuple[str, ...]) -> None:
    lines.append("")
    lines.append(f"## {header}")
    if not rows:
        lines.append("- (nothing)")
    else:
        lines.extend(rows)


def _page_line(page: OwnerPage) -> str:
    return (
        f"[{page.lane}] {page.condition.value}: {page.reason} "
        f"(rule {page.rule}, paged {page.paged_at})"
    )


def _decision_line(decision: EscalationDecision) -> str:
    return (
        f"[{decision.lane}] {decision.condition.value} → {decision.action.value}: {decision.reason}"
    )


def _ruling_line(ruling: Ruling) -> str:
    return (
        f"{ruling.decision_id} on {ruling.issue} from {ruling.owner} "
        f"(ruled {ruling.decided_at}): {ruling.text}"
    )


@dataclass
class OwnerDigestBuilder:
    """Compose one daily digest from the fleet-comms ledgers.

    ``_cursor`` is the ISO-8601 stamp of the last build; each build covers
    activity strictly after it, so a digest is a day's delta, not the whole
    history. Builds are one-per-day: a second build for an already-built day
    returns the first digest unchanged (no re-drain, no double count).
    """

    relay: OwnerRelay
    attention: AttentionLedger
    decisions: DecisionLedger
    board: HandoffBoard
    _built: dict[date, OwnerDigest] = field(default_factory=dict, init=False, repr=False)
    _cursor: str | None = field(default=None, init=False, repr=False)

    def build(self, day: date) -> OwnerDigest:
        """Build (or return the already-built) digest for ``day``.

        The build drains the relay — the daily build is itself a poll cycle,
        so pages recorded since the previous poll land in this digest or the
        next one, never later.
        """
        built = self._built.get(day)
        if built is not None:
            return built

        pages = self.relay.poll()
        activity = self.board.activity_since(self._cursor)
        logged_decisions = self.relay.decisions_since(self._cursor)

        moved = tuple(f"{entry.at} {entry.summary}" for entry in activity)
        blocked = tuple(
            _decision_line(logged.decision)
            for logged in logged_decisions
            if logged.decision.action is not EscalationAction.NONE
        )
        ruling_rows = [_page_line(page) for page in pages]
        ruling_rows.extend(
            _ruling_line(ruling) for ruling in self.decisions.awaiting_owner_posting()
        )
        outbound = tuple(
            f"{ruling.decision_id} on {ruling.issue} queued for relay"
            for ruling in self.decisions.pending_relays()
        )

        digest = OwnerDigest(
            day=day,
            moved=moved,
            blocked=blocked,
            needs_ruling=tuple(ruling_rows),
            outbound=outbound,
            attention=self.attention.entries(),
            suppressed_attention=self.attention.suppressed(),
        )
        self._built[day] = digest
        self._cursor = _newest_stamp(self._cursor, pages, activity, logged_decisions)
        return digest


def _newest_stamp(
    current: str | None,
    pages: tuple[OwnerPage, ...],
    activity: tuple[BoardActivity, ...],
    logged_decisions: tuple[LoggedDecision, ...],
) -> str | None:
    """Advance the cursor past everything this build consumed."""
    stamps = [page.paged_at for page in pages]
    stamps.extend(entry.at for entry in activity)
    stamps.extend(logged.stamp for logged in logged_decisions)
    if current is not None:
        stamps.append(current)
    return max(stamps) if stamps else None
