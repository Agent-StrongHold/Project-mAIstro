"""Close-at-merge reconciliation sweep (#2625 scar 1: ledger drift).

Fleet scar #1: merged work never closed its ledger rows, circular dependency
holds accumulated, and the fleet stalled fleet-wide. The fix class is that
close-at-merge is mandatory and the ledger is sweepable: one predicate that
lists every merged work item whose closure evidence is missing, so drift is
found by a sweep instead of by a stall.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MergeRecord:
    """Machine evidence that a work item merged, pinned to a merge SHA.

    A record without ``merge_sha`` is not evidence: the sweep treats it as
    unclosed until it is repaired, the same way certification refuses an
    unpinned replay.
    """

    work_id: str
    merge_sha: str


@dataclass(frozen=True, slots=True)
class ClosureRecord:
    """Machine evidence that a work item's ledger row closed at merge."""

    work_id: str
    closed_at_merge: bool


def unclosed_merges(
    merges: Iterable[MergeRecord],
    closures: Iterable[ClosureRecord],
) -> tuple[str, ...]:
    """Every merged work item whose ledger row did not close at merge.

    A work item counts as closed only with an explicit ``closed_at_merge``
    closure record; a closure with a false flag, a missing closure, or a merge
    record with no pinned SHA all leave the row open to the sweep. The result
    preserves merge order and reports each work item once.
    """
    closed = {closure.work_id for closure in closures if closure.closed_at_merge}
    seen: set[str] = set()
    unclosed: list[str] = []
    for merge in merges:
        if merge.work_id in seen:
            continue
        seen.add(merge.work_id)
        if not merge.merge_sha or merge.work_id not in closed:
            unclosed.append(merge.work_id)
    return tuple(unclosed)


__all__ = ["ClosureRecord", "MergeRecord", "unclosed_merges"]
