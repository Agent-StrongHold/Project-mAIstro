"""Noise policy: bounded, deduplicated attention.

The second half of SPEC-286's escalation design. Today the fleet's attention
channels are unbounded — 57 identical "surface overlap" labels once polluted
the monitors, and the attention log grows without limit. The policy here is
that fix class by construction:

- **Deduplicate**: events with the same ``(lane, kind, subject)`` key inside
  the dedupe window collapse into one entry carrying a ``occurrences``.
  Fifty-seven repeats of the same overlap are one entry that says ``x57``,
  not fifty-seven rows. The row speaks for its latest occurrence: a repeat
  that arrives with a detail replaces the row's detail, so the entry never
  carries news older than the ``last_at`` stamp beside it (an empty-detail
  repeat erases nothing).
- **Bound**: the ledger holds at most ``total_cap`` entries and at most
  ``per_lane_cap`` entries per lane. Events over a cap are *counted*
  (:meth:`AttentionLedger.suppressed`), never silently dropped and never
  stored — the ledger cannot grow without bound no matter how chatty the
  fleet gets, and the digest surfaces the suppressed count so truncation is
  visible to the owner.
- **Expire**: a repeat arriving after the dedupe window from the entry's
  first sighting starts a fresh entry — a renewed signal still surfaces, it
  just cannot accumulate unbounded history.

One ledger is fed from one clock: stamps are ISO-8601 strings from a single
source, so ordering and window arithmetic stay well-defined.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

#: Caps and window defaults, named so callers can assert the policy shape.
DEFAULT_PER_LANE_CAP: Final[int] = 5
DEFAULT_TOTAL_CAP: Final[int] = 25
DEFAULT_DEDUPE_WINDOW_SECONDS: Final[int] = 12 * 3600


@dataclass(frozen=True, slots=True)
class AttentionEvent:
    """One raw attention emission from a lane or supervisor."""

    lane: str
    kind: str
    subject: str = ""
    detail: str = ""


@dataclass(frozen=True, slots=True)
class AttentionEntry:
    """A deduplicated, bounded ledger row."""

    lane: str
    kind: str
    subject: str
    detail: str
    first_at: str
    last_at: str
    occurrences: int


@dataclass
class _MutableEntry:
    """Internal mutable accumulator behind one ledger row."""

    lane: str
    kind: str
    subject: str
    detail: str
    first_at: str
    last_at: str
    occurrences: int = 1

    def freeze(self) -> AttentionEntry:
        return AttentionEntry(
            lane=self.lane,
            kind=self.kind,
            subject=self.subject,
            detail=self.detail,
            first_at=self.first_at,
            last_at=self.last_at,
            occurrences=self.occurrences,
        )


@dataclass
class AttentionLedger:
    """Bounded, deduplicated record of attention events.

    Caps and window are policy, not accidents: ``per_lane_cap`` keeps one
    chatty lane from crowding out the rest, ``total_cap`` bounds the ledger
    the owner sees, and ``dedupe_window_seconds`` decides how long a repeat
    counts as a repeat rather than news.
    """

    per_lane_cap: int = DEFAULT_PER_LANE_CAP
    total_cap: int = DEFAULT_TOTAL_CAP
    dedupe_window_seconds: int = DEFAULT_DEDUPE_WINDOW_SECONDS
    _rows: dict[tuple[str, str, str], _MutableEntry] = field(
        default_factory=dict, init=False, repr=False
    )
    _order: list[tuple[str, str, str]] = field(default_factory=list, init=False, repr=False)
    _suppressed: int = field(default=0, init=False, repr=False)

    def record(self, event: AttentionEvent, *, at: str) -> AttentionEntry | None:
        """Record one event; dedupe inside the window, suppress over caps.

        ``at`` is the caller's ISO-8601 observation stamp. Returns the entry
        the event landed in, or ``None`` when a cap suppressed it (the event
        is still counted — see :meth:`suppressed`). A repeat inside the window
        advances the row's ``last_at`` and ``occurrences`` and, when the
        arriving event carries a detail, the row's detail — the row always
        describes its latest occurrence, never a stale first sighting.
        """
        key = (event.lane, event.kind, event.subject)
        existing = self._rows.get(key)
        if existing is not None:
            if _seconds_between(existing.first_at, at) < self.dedupe_window_seconds:
                existing.occurrences += 1
                existing.last_at = at
                if event.detail:
                    existing.detail = event.detail
                return existing.freeze()
            # Window expired: the old sighting ages out of dedupe and this
            # event competes for capacity as a fresh signal.
            self._drop(key)

        if len(self._order) >= self.total_cap or self._lane_count(event.lane) >= self.per_lane_cap:
            self._suppressed += 1
            return None

        row = _MutableEntry(
            lane=event.lane,
            kind=event.kind,
            subject=event.subject,
            detail=event.detail,
            first_at=at,
            last_at=at,
        )
        self._rows[key] = row
        self._order.append(key)
        return row.freeze()

    def entries(self) -> tuple[AttentionEntry, ...]:
        """The bounded ledger rows, oldest first."""
        return tuple(self._rows[key].freeze() for key in self._order)

    def suppressed(self) -> int:
        """Events counted but not stored because a cap was full."""
        return self._suppressed

    def _lane_count(self, lane: str) -> int:
        return sum(1 for key in self._order if key[0] == lane)

    def _drop(self, key: tuple[str, str, str]) -> None:
        self._rows.pop(key, None)
        if key in self._order:
            self._order.remove(key)


def _seconds_between(earlier: str, later: str) -> int:
    """Second distance between two ISO-8601 stamps from the same clock."""
    start = datetime.fromisoformat(earlier)
    end = datetime.fromisoformat(later)
    return int((end - start).total_seconds())
