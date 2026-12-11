"""Shared verdict record for maistro-factory machine contracts (#2625).

Every factory contract predicate answers one question with a machine-readable
``Verdict`` instead of prose. The Fleet's scar #2 (#2625) was a prose marker
treated as a machine contract, which held lanes forever; these records are the
opposite shape: a boolean and a reason, produced only by code that inspected
real state.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Verdict:
    """The only contract answer maistro-factory emits: boolean plus reason."""

    ok: bool
    reason: str


__all__ = ["Verdict"]
