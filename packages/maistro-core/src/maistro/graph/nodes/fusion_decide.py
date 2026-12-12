"""`fusion.decide` — Human per-file accept/reject decision via Attention.

This is stage 5 of the Best-of-N fusion contract (#2827). The node creates an Attention
item with per-file/hunk accept and reject options. The first decision wins.
A rejection carries a reason and becomes a correction to the judge or the lane.
"""

from __future__ import annotations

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


class FusionDecideFailed(RuntimeError):
    """Decision failed or timed out without resolution."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"fusion.decide: {reason}")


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
            # Parse human decision from Attention response
            decisions = resumed.get("file_decisions", [])
            timed_out = bool(resumed.get("timed_out", False))

            file_decisions = []
            accepted_hunks = []
            rejected_hunks = []
            deferred_hunks = []

            for fd in decisions:
                file_path = fd.get("file_path", "")
                hunks = []
                for hunk in fd.get("hunks", []):
                    decision = HunkDecision(
                        file_path=file_path,
                        hunk_index=hunk.get("hunk_index", 0),
                        decision=hunk.get("decision", "defer"),
                        reason=hunk.get("reason", ""),
                        candidate_lane_id=hunk.get("candidate_lane_id", ""),
                    )
                    hunks.append(decision)
                    if decision.decision == "accept":
                        accepted_hunks.append(decision)
                    elif decision.decision == "reject":
                        rejected_hunks.append(decision)
                    else:
                        deferred_hunks.append(decision)

                # Determine overall file decision
                accept_count = sum(1 for h in hunks if h.decision == "accept")
                reject_count = sum(1 for h in hunks if h.decision == "reject")
                defer_count = sum(1 for h in hunks if h.decision == "defer")

                if accept_count == len(hunks) and hunks:
                    overall = "accept"
                elif reject_count == len(hunks) and hunks:
                    overall = "reject"
                elif accept_count > 0 and (reject_count > 0 or defer_count > 0):
                    overall = "partial"
                else:
                    overall = "defer"

                file_decisions.append(
                    FileDecision(
                        file_path=file_path,
                        hunks=hunks,
                        overall=overall,
                    )
                )

            decision_summary = {
                "total_files": len(file_decisions),
                "accepted_hunks": len(accepted_hunks),
                "rejected_hunks": len(rejected_hunks),
                "deferred_hunks": len(deferred_hunks),
            }

            return FusionDecideOut(
                proposal_id=inputs.proposal_id,
                file_decisions=file_decisions,
                accepted_hunks=accepted_hunks,
                rejected_hunks=rejected_hunks,
                deferred_hunks=deferred_hunks,
                decision_summary=decision_summary,
                timed_out=timed_out,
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
