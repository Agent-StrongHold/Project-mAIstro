"""Dependency gates verify real machine state; prose is never a contract.

Fleet scar #2 (#2625): prose markers (``DEPENDENCY_BLOCKED``) treated as
machine contracts held lanes forever, and heuristics blocked on the fleet's
OWN agents' prose. The fix class is that a dependency gate is satisfied only
by a landing record — real state at a pinned develop SHA — never by marker
text, however loud.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from maistro.factory.verdicts import Verdict


@dataclass(frozen=True, slots=True)
class LandingRecord:
    """Machine evidence that a work item landed, pinned to a develop SHA."""

    work_id: str
    develop_sha: str


@dataclass(frozen=True, slots=True)
class DependencyClaim:
    """A work item's claim that it depends on another work item.

    ``marker_text`` is carried for the record only. No function in this module
    branches on it: prose never decides a gate, which is the scar-2 fix.
    """

    work_id: str
    depends_on_work_id: str
    marker_text: str
    landing: LandingRecord | None = None


def prose_only_claim(claim: DependencyClaim) -> bool:
    """True when the claim asserts its dependency in prose with no machine state.

    Certification refuses such claims outright (#2625 scar 2): a marker string
    is not evidence, so a claim carrying only markers has carried nothing.
    """
    return bool(claim.marker_text) and claim.landing is None


def gate_is_satisfied(
    claim: DependencyClaim,
    landings: Mapping[str, LandingRecord],
) -> Verdict:
    """The gate passes only on machine state: a landing record at a pinned SHA.

    The prose marker is never consulted for the verdict. The landing may be
    attached to the claim or resolved from the shared landing registry; both
    routes require the same machine evidence.
    """
    if claim.work_id == claim.depends_on_work_id:
        return Verdict(ok=False, reason="a work item cannot gate on itself")
    landing = claim.landing or landings.get(claim.depends_on_work_id)
    if landing is None:
        return Verdict(
            ok=False,
            reason=(
                f"dependency {claim.depends_on_work_id!r} has no landing record; "
                "marker prose is not machine state and cannot satisfy the gate"
            ),
        )
    if landing.work_id != claim.depends_on_work_id:
        return Verdict(
            ok=False,
            reason=(
                f"landing record names {landing.work_id!r}, not the claimed "
                f"dependency {claim.depends_on_work_id!r}"
            ),
        )
    if not landing.develop_sha:
        return Verdict(
            ok=False,
            reason="landing record is not pinned to a develop SHA",
        )
    return Verdict(
        ok=True,
        reason=(f"dependency {claim.depends_on_work_id!r} landed at {landing.develop_sha}"),
    )


__all__ = [
    "DependencyClaim",
    "LandingRecord",
    "gate_is_satisfied",
    "prose_only_claim",
]
