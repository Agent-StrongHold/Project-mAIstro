"""`fusion.propose` — Create ranked proposal with diffs and test results.

This is stage 4 of the Best-of-N fusion contract (#2827). The node takes the judge's
ranked candidates and creates a structured proposal with diffs, test results, and
per-file provenance for human review.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from maistro.graph.nodes import register_node
from maistro.graph.nodes.base import (
    BaseNode,
    NodeContext,
    ReplaySemantics,
)


class ProposedHunk(BaseModel):
    """A proposed hunk with provenance."""

    file_path: str
    hunk_index: int
    old_content: str
    new_content: str
    candidate_lane_id: str
    candidate_score: float
    judge_score: float
    judge_rationale: str = ""


class ProposedFile(BaseModel):
    """A file with proposed hunks from multiple candidates."""

    file_path: str
    hunks: list[ProposedHunk] = Field(default_factory=list)
    candidates_affected: list[str] = Field(default_factory=list)


class FusionProposal(BaseModel):
    """Complete fusion proposal for human review."""

    proposal_id: str
    ranked_candidates: list[dict[str, Any]] = Field(default_factory=list)
    proposed_files: list[ProposedFile] = Field(default_factory=list)
    test_results_by_lane: dict[str, Any] = Field(default_factory=dict)
    judge_metadata: dict[str, Any] = Field(default_factory=dict)


class FusionProposeIn(BaseModel):
    """Inputs for the fusion propose stage."""

    ranked_candidates: list[dict[str, Any]] = Field(
        default_factory=list, description="Ranked candidates from judge"
    )
    test_results: list[dict[str, Any]] = Field(
        default_factory=list, description="Test results from test_run stage"
    )
    # Judge metadata, filled by field name from the judge stage's output (the
    # canonical executor merges immediate-predecessor outputs into these
    # inputs). Read from the stage's own output fields, never re-derived from
    # inside a candidate dict.
    judge_model: str = Field(default="", description="Model that judged the candidates")
    rubric_used: str = Field(default="", description="Rubric the judge scored against")
    blind_judgment: bool = Field(default=True, description="Judge was blind to lane identity")
    fallback_used: bool = Field(
        default=False,
        description="Judge fell back to the deterministic offline ranking (no model call)",
    )
    max_candidates: int = Field(default=4, ge=1, le=8, description="Max candidates in proposal")


class FusionProposeOut(BaseModel):
    """Output from the fusion propose stage."""

    proposal: FusionProposal
    proposal_id: str = ""
    # The proposal's per-file hunks, flattened to dicts and named for the
    # canonical executor's downstream input merge: the decide stage's
    # `proposed_files` static input fills from this field by name, so the
    # Attention payload (and through it merge-back's work order) carries the
    # content and per-file provenance the proposal actually contains.
    proposed_files: list[dict[str, Any]] = Field(default_factory=list)
    # The ranked candidates, named for the decide stage's `ranked_candidates`
    # input for the same reason: the decision surface shows the ranking the
    # proposal was built from, without re-deriving it from the judge's record.
    ranked_candidates: list[dict[str, Any]] = Field(default_factory=list)


def _test_results_by_lane(test_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Index the test-run stage's results by lane for the proposal surface."""

    by_lane: dict[str, Any] = {}
    for tr in test_results:
        lane_id = tr.get("lane_id", "")
        if lane_id:
            by_lane[lane_id] = tr
    return by_lane


def _deterministic_proposal_id(
    candidates: list[dict[str, Any]], test_results: list[dict[str, Any]]
) -> str:
    """Derive the proposal id from the proposal's content.

    The propose stage is PURE: its replay contract (AC 1) is that identical
    inputs reproduce identical output, so the id is a content hash, not a
    random mint. Two fusion cycles that judge the same candidates over the
    same test results propose the same bytes and therefore the same id.
    """

    payload = json.dumps(
        {"candidates": candidates, "test_results": test_results},
        sort_keys=True,
        default=str,
    )
    return f"fusion-prop-{hashlib.sha256(payload.encode()).hexdigest()[:12]}"


def _add_provenance_hunks(
    proposed_file: ProposedFile,
    provenance: Mapping[str, Any],
    lane_id: str,
    overall_score: float,
) -> None:
    """Fold one judged file's hunks into the proposal, provenance attached."""

    for hunk_data in provenance.get("hunks", []):
        hunk_index = len(proposed_file.hunks)
        candidate_lane_id = lane_id
        judge_rationale = str(provenance.get("rationale", ""))
        proposed_file.hunks.append(
            ProposedHunk(
                file_path=proposed_file.file_path,
                hunk_index=hunk_index,
                old_content=str(hunk_data.get("old_content", "")),
                new_content=str(hunk_data.get("new_content", "")),
                candidate_lane_id=candidate_lane_id,
                candidate_score=overall_score,
                judge_score=float(provenance.get("score", 0.0)),
                judge_rationale=judge_rationale,
            )
        )


def _collect_proposed_files(
    candidates: list[dict[str, Any]],
) -> list[ProposedFile]:
    """Build per-file hunks from every candidate's per-file provenance."""

    file_map: dict[str, ProposedFile] = {}
    for candidate in candidates:
        lane_id = str(candidate.get("lane_id", ""))
        overall_score = float(candidate.get("overall_score", 0.0))

        for provenance in candidate.get("file_provenance", []):
            file_path = str(provenance.get("file_path", ""))
            if not file_path:
                continue

            if file_path not in file_map:
                file_map[file_path] = ProposedFile(file_path=file_path)

            proposed_file = file_map[file_path]
            proposed_file.candidates_affected.append(lane_id)
            _add_provenance_hunks(proposed_file, provenance, lane_id, overall_score)

    return list(file_map.values())


@register_node
class FusionProposeNode(BaseNode[FusionProposeIn, FusionProposeOut]):
    kind: ClassVar[str] = "fusion.propose"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = FusionProposeIn
    output_schema: ClassVar[type[BaseModel]] = FusionProposeOut
    cost_hint: ClassVar[float] = 1.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.PURE
    external_io: ClassVar[bool] = False
    display_name: ClassVar[str] = "Fusion: Propose"
    description: ClassVar[str] = (
        "Create ranked proposal with diffs, test results, and per-file provenance "
        "for human per-file accept/reject decision."
    )

    async def _execute(self, inputs: FusionProposeIn, ctx: NodeContext) -> FusionProposeOut:
        # Limit to max_candidates
        candidates = inputs.ranked_candidates[: inputs.max_candidates]
        proposal_id = _deterministic_proposal_id(candidates, inputs.test_results)
        test_results_by_lane = _test_results_by_lane(inputs.test_results)
        judge_metadata = {
            "judge_model": inputs.judge_model,
            "rubric_used": inputs.rubric_used,
            "blind_judgment": inputs.blind_judgment,
            "fallback_used": inputs.fallback_used,
        }

        proposal = FusionProposal(
            proposal_id=proposal_id,
            ranked_candidates=candidates,
            proposed_files=_collect_proposed_files(candidates),
            test_results_by_lane=test_results_by_lane,
            judge_metadata=judge_metadata,
        )

        return FusionProposeOut(
            proposal=proposal,
            proposal_id=proposal_id,
            proposed_files=[file.model_dump() for file in proposal.proposed_files],
            ranked_candidates=candidates,
        )
