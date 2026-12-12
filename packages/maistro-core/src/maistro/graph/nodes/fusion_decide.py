"""`fusion.decide` — Human per-file accept/reject decision via Attention.

This is stage 5 of the Best-of-N fusion contract (#2827). The node creates an Attention
item with per-file/hunk accept and reject options. The first decision wins.
A rejection carries a reason and becomes a correction to the judge or the lane.
"""

from __future__ import annotations

from collections.abc import Mapping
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
    decision_summary: dict[str, int] = Field(default_factory=dict)
    timed_out: bool = False


def _hunk_decision(hunk: Mapping[str, Any]) -> HunkDecision:
    """One human hunk decision as recorded by Attention."""

    return HunkDecision(
        file_path=str(hunk.get("file_path", "")),
        hunk_index=int(hunk.get("hunk_index", 0)),
        decision=hunk.get("decision", "defer"),
        reason=str(hunk.get("reason", "")),
        candidate_lane_id=str(hunk.get("candidate_lane_id", "")),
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


def _parse_resumed_decisions(resumed: Mapping[str, Any], proposal_id: str) -> FusionDecideOut:
    """Parse the human decision Attention returned for this proposal."""

    file_decisions: list[FileDecision] = []
    accepted_hunks: list[HunkDecision] = []
    rejected_hunks: list[HunkDecision] = []
    deferred_hunks: list[HunkDecision] = []

    for fd in resumed.get("file_decisions", []):
        hunks = [_hunk_decision(hunk) for hunk in fd.get("hunks", [])]
        for hunk in hunks:
            if hunk.decision == "accept":
                accepted_hunks.append(hunk)
            elif hunk.decision == "reject":
                rejected_hunks.append(hunk)
            else:
                deferred_hunks.append(hunk)
        file_decisions.append(
            FileDecision(
                file_path=str(fd.get("file_path", "")),
                hunks=hunks,
                overall=_file_overall(hunks),
            )
        )

    return FusionDecideOut(
        proposal_id=proposal_id,
        file_decisions=file_decisions,
        accepted_hunks=accepted_hunks,
        rejected_hunks=rejected_hunks,
        deferred_hunks=deferred_hunks,
        decision_summary={
            "total_files": len(file_decisions),
            "accepted_hunks": len(accepted_hunks),
            "rejected_hunks": len(rejected_hunks),
            "deferred_hunks": len(deferred_hunks),
        },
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
            return _parse_resumed_decisions(resumed, inputs.proposal_id)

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
