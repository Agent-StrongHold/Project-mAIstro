"""`fusion.decide` — Human per-file accept/reject decision via Attention.

This is stage 5 of the Best-of-N fusion contract (#2827). The node creates an Attention
item with per-file/hunk accept and reject options. The first decision wins.
A rejection carries a reason and becomes a correction to the judge or the lane.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from maistro.graph.nodes import register_node
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HUMAN_DECISION,
    BaseNode,
    NodeContext,
    ReplaySemantics,
    hitl_resume_at,
    pause_until,
)


class HunkDecision(BaseModel):
    """Decision for a single hunk."""

    file_path: str
    hunk_index: int
    decision: Literal["accept", "reject", "defer"]
    reason: str = ""
    candidate_lane_id: str = ""
    # The hunk's own content, joined from the proposal the human decided on.
    # Without it the merge-back stage would receive a work order of bare file
    # names and indexes — nothing it can apply to the Project's branch.
    old_content: str = ""
    new_content: str = ""


class FileDecision(BaseModel):
    """Decisions for all hunks in a file."""

    file_path: str
    hunks: list[HunkDecision] = Field(default_factory=list)
    overall: Literal["accept", "reject", "partial", "defer"] = "defer"


class FusionDecideIn(BaseModel):
    """Inputs for the fusion decide stage."""

    proposal_id: str = Field(description="Proposal identifier from propose stage")
    proposed_files: list[dict[str, Any]] = Field(
        default_factory=list, description="Files with hunks from propose stage"
    )
    ranked_candidates: list[dict[str, Any]] = Field(
        default_factory=list, description="Ranked candidates for context"
    )
    timeout_seconds: int = Field(default=86400, gt=0, description="Decision timeout")
    per_file_decision: bool = Field(default=True, description="Enable per-file/hunk decisions")


class FusionDecideOut(BaseModel):
    """Output from the fusion decide stage."""

    proposal_id: str = ""
    file_decisions: list[FileDecision] = Field(default_factory=list)
    accepted_hunks: list[HunkDecision] = Field(default_factory=list)
    rejected_hunks: list[HunkDecision] = Field(default_factory=list)
    deferred_hunks: list[HunkDecision] = Field(default_factory=list)
    decision_summary: dict[str, Any] = Field(default_factory=dict)
    timed_out: bool = False


def _proposal_hunk_index(
    proposed_files: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, int], dict[str, Any]]:
    """Index the proposal's hunks by (file_path, hunk_index).

    The proposal is the human's source of truth for what a hunk contains: the
    decision surface shows it, and the decision it returns is joined back to
    the very hunk it decided on — content and candidate provenance included.
    """

    index: dict[tuple[str, int], dict[str, Any]] = {}
    for file_data in proposed_files:
        file_path = str(file_data.get("file_path", ""))
        for hunk in file_data.get("hunks", []) or []:
            key = (file_path, int(hunk.get("hunk_index", 0)))
            index.setdefault(key, dict(hunk))
    return index


def _hunk_decision(
    hunk: Mapping[str, Any],
    proposal: Mapping[str, Any] | None,
    file_path: str,
) -> HunkDecision:
    """One human hunk decision as recorded by Attention, joined to its proposal.

    The answer names the hunk; the proposal carries what the hunk is. The file
    path, content and candidate provenance come from the decision's file scope
    and the proposal hunk, falling back to what the answer itself serialized,
    so the decided hunk is the proposed hunk.
    """

    return HunkDecision(
        file_path=str(hunk.get("file_path", "") or file_path),
        hunk_index=int(hunk.get("hunk_index", 0)),
        decision=hunk.get("decision", "defer"),
        reason=str(hunk.get("reason", "")),
        candidate_lane_id=str(
            hunk.get("candidate_lane_id", "") or (proposal or {}).get("candidate_lane_id", "")
        ),
        old_content=str(hunk.get("old_content", "") or (proposal or {}).get("old_content", "")),
        new_content=str(hunk.get("new_content", "") or (proposal or {}).get("new_content", "")),
    )


def _file_overall(hunks: list[HunkDecision]) -> Literal["accept", "reject", "partial", "defer"]:
    """Roll per-hunk decisions up to the file-level outcome."""

    accept_count = sum(1 for h in hunks if h.decision == "accept")
    reject_count = sum(1 for h in hunks if h.decision == "reject")
    if hunks and accept_count == len(hunks):
        return "accept"
    if hunks and reject_count == len(hunks):
        return "reject"
    if accept_count > 0:
        return "partial"
    return "defer"


def _classify_hunks(
    hunks: list[HunkDecision],
) -> tuple[list[HunkDecision], list[HunkDecision], list[HunkDecision]]:
    """Split one file's hunks into accepted / rejected / deferred outcomes."""

    accepted: list[HunkDecision] = []
    rejected: list[HunkDecision] = []
    deferred: list[HunkDecision] = []
    for hunk in hunks:
        if hunk.decision == "accept":
            accepted.append(hunk)
        elif hunk.decision == "reject":
            rejected.append(hunk)
        else:
            deferred.append(hunk)
    return accepted, rejected, deferred


def _corrections_by_lane(rejected_hunks: list[HunkDecision]) -> dict[str, int]:
    """Rejected hunks grouped by their lane: the correction signal (stage 5)."""

    corrections: dict[str, int] = {}
    for hunk in rejected_hunks:
        lane = hunk.candidate_lane_id or "unknown"
        corrections[lane] = corrections.get(lane, 0) + 1
    return corrections


def _decision_summary(
    file_decisions: list[FileDecision],
    accepted_hunks: list[HunkDecision],
    rejected_hunks: list[HunkDecision],
    deferred_hunks: list[HunkDecision],
) -> dict[str, Any]:
    """The decide surface's rollup: file outcomes, hunk counts, corrections."""

    overall_counts = Counter(fd.overall for fd in file_decisions)
    return {
        "total_files": len(file_decisions),
        "accepted_files": overall_counts.get("accept", 0),
        "rejected_files": overall_counts.get("reject", 0),
        "partial_files": overall_counts.get("partial", 0),
        "accepted_hunks": len(accepted_hunks),
        "rejected_hunks": len(rejected_hunks),
        "deferred_hunks": len(deferred_hunks),
        "corrections_by_lane": _corrections_by_lane(rejected_hunks),
    }


def _parse_resumed_decisions(
    resumed: Mapping[str, Any],
    proposal_id: str,
    proposal_index: dict[tuple[str, int], dict[str, Any]],
) -> FusionDecideOut:
    """Parse the human decision Attention returned for this proposal."""

    file_decisions: list[FileDecision] = []
    accepted_hunks: list[HunkDecision] = []
    rejected_hunks: list[HunkDecision] = []
    deferred_hunks: list[HunkDecision] = []

    for fd in resumed.get("file_decisions", []):
        fd_file_path = str(fd.get("file_path", ""))
        # Canonical hunk order (by the proposal's hunk index) so the accepted
        # hunk sequence — and therefore merge-back — replays identically
        # regardless of the order the surface serialized the answers in (AC 1).
        hunks = sorted(
            (
                _hunk_decision(
                    hunk,
                    proposal_index.get((fd_file_path, int(hunk.get("hunk_index", 0)))),
                    fd_file_path,
                )
                for hunk in fd.get("hunks", [])
            ),
            key=lambda hunk: hunk.hunk_index,
        )
        accepted, rejected, deferred = _classify_hunks(hunks)
        accepted_hunks.extend(accepted)
        rejected_hunks.extend(rejected)
        deferred_hunks.extend(deferred)
        file_decisions.append(
            FileDecision(
                file_path=str(fd.get("file_path", "")),
                hunks=hunks,
                overall=_file_overall(hunks),
            )
        )

    decision_summary = _decision_summary(
        file_decisions, accepted_hunks, rejected_hunks, deferred_hunks
    )

    return FusionDecideOut(
        proposal_id=proposal_id,
        file_decisions=file_decisions,
        accepted_hunks=accepted_hunks,
        rejected_hunks=rejected_hunks,
        deferred_hunks=deferred_hunks,
        decision_summary=decision_summary,
        timed_out=bool(resumed.get("timed_out", False)),
    )


@register_node
class FusionDecideNode(BaseNode[FusionDecideIn, FusionDecideOut]):
    kind: ClassVar[str] = "fusion.decide"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = FusionDecideIn
    output_schema: ClassVar[type[BaseModel]] = FusionDecideOut
    cost_hint: ClassVar[float] = 0.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    external_io: ClassVar[bool] = False
    display_name: ClassVar[str] = "Fusion: Human Decide"
    description: ClassVar[str] = (
        "Present fusion proposal to human for per-file/hunk accept/reject via Attention. "
        "First decision wins. Rejection carries reason as correction."
    )

    async def _execute(self, inputs: FusionDecideIn, ctx: NodeContext) -> FusionDecideOut:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        resumed = answers.get(ctx.node_id)

        if resumed is not None:
            return _parse_resumed_decisions(
                resumed,
                inputs.proposal_id,
                _proposal_hunk_index(inputs.proposed_files),
            )

        # Build Attention payload for human review
        pause_metadata = {
            "proposal_id": inputs.proposal_id,
            "proposed_files": inputs.proposed_files,
            "ranked_candidates": inputs.ranked_candidates,
            "per_file_decision": inputs.per_file_decision,
            "timeout_seconds": inputs.timeout_seconds,
        }

        resume_at = hitl_resume_at(ctx, inputs.timeout_seconds, resumed=resumed)
        pause_until(
            PAUSE_AWAITING_HUMAN_DECISION,
            resume_at=resume_at,
            metadata=pause_metadata,
        )
        return FusionDecideOut()  # unreachable
