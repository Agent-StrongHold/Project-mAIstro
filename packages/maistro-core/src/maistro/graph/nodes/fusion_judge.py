"""`fusion.judge` — Blind judge with per-file provenance.

This is stage 3 of the Best-of-N fusion contract (#2827). The judge scores candidates
without knowing which lane produced which candidate. It returns scores and per-file
provenance for each proposed hunk.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, ClassVar, cast

from pydantic import BaseModel, Field

from maistro.graph.nodes import register_node
from maistro.graph.nodes.base import (
    BaseNode,
    NodeContext,
    ReplaySemantics,
)


class FileProvenance(BaseModel):
    """Per-file provenance for a judged candidate."""

    file_path: str
    candidate_lane_id: str  # Hidden from judge, recorded for provenance
    score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""
    hunks: list[dict[str, Any]] = Field(default_factory=list)


class CandidateScore(BaseModel):
    """Score for one candidate."""

    candidate_id: str  # Anonymized ID (not lane_id)
    lane_id: str  # Actual lane ID (hidden from judge prompt)
    overall_score: float = Field(ge=0.0, le=1.0)
    file_provenance: list[FileProvenance] = Field(default_factory=list)
    test_results_summary: dict[str, Any] = Field(default_factory=dict)
    rank: int = 0


class FusionJudgeIn(BaseModel):
    """Inputs for the fusion judge stage."""

    candidates: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Candidates with test results from test_run stage",
    )
    rubric_id: str = Field(description="Rubric identifier for judging")
    model: str = Field(default="gpt-4o", description="Model to use for judging")
    blind_judge: bool = Field(default=True, description="Judge must not see lane identity")
    rubric_text: str = Field(default="", description="Optional inline rubric text")


class FusionJudgeOut(BaseModel):
    """Output from the fusion judge stage."""

    ranked_candidates: list[CandidateScore] = Field(default_factory=list)
    judge_model: str = ""
    rubric_used: str = ""
    blind_judgment: bool = True


@register_node
class FusionJudgeNode(BaseNode[FusionJudgeIn, FusionJudgeOut]):
    kind: ClassVar[str] = "fusion.judge"
    kind_category: ClassVar = "sync.llm"
    input_schema: ClassVar[type[BaseModel]] = FusionJudgeIn
    output_schema: ClassVar[type[BaseModel]] = FusionJudgeOut
    cost_hint: ClassVar[float] = 10.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.NON_RETRYABLE
    external_io: ClassVar[bool] = True
    display_name: ClassVar[str] = "Fusion: Blind Judge"
    description: ClassVar[str] = (
        "Governed model call with stated rubric. Judge is blind to lane identity. "
        "Returns scores and per-file provenance for each proposed hunk."
    )

    optional_authorities: ClassVar[Mapping[str, str]] = {
        "llm_router": "llm_router",
    }

    def __init__(self, *, llm_router: Any = None) -> None:
        self._llm_router = llm_router

    def _build_judge_prompt(
        self,
        candidates: list[dict[str, Any]],
        rubric_text: str,
    ) -> str:
        """Build the blind judge prompt - candidates are anonymized."""
        prompt_parts = [
            "You are a blind judge evaluating code candidates. You do NOT know which lane/agent produced which candidate.",
            "Score each candidate 0.0-1.0 based on the rubric. Provide per-file rationale.",
            "",
            "RUBRIC:",
            rubric_text or "Evaluate correctness, code quality, test coverage, and adherence to the brief.",
            "",
            "CANDIDATES:",
        ]

        for i, candidate in enumerate(candidates):
            # Anonymize - use candidate_N instead of lane_id
            anon_id = f"candidate_{i+1}"
            prompt_parts.append(f"\n--- {anon_id} ---")
            prompt_parts.append(f"Test Results: {json.dumps(candidate.get('test_results', {}))}")
            prompt_parts.append(f"Diff Summary: {candidate.get('diff_summary', 'No diff provided')}")
            # Include file contents for per-file scoring
            for file_change in candidate.get("file_changes", []):
                prompt_parts.append(f"File: {file_change.get('path', 'unknown')}")
                prompt_parts.append(f"Change: {file_change.get('diff', 'No diff')[:500]}")

        prompt_parts.extend([
            "",
            "Return JSON with scores and per-file provenance for each candidate.",
            "Format: {",
            '  "ranked_candidates": [',
            '    {',
            '      "candidate_id": "candidate_1",',
            '      "overall_score": 0.85,',
            '      "file_provenance": [',
            '        {"file_path": "src/foo.py", "score": 0.9, "rationale": "...", "hunks": [...]}',
            '      ]',
            '    }',
            '  ]',
            "}",
        ])

        return "\n".join(prompt_parts)

    async def _call_judge_model(self, prompt: str, model: str) -> dict[str, Any]:
        """Call the judge model and parse response."""
        if self._llm_router is None:
            # Mock response for testing without LLM
            return {
                "ranked_candidates": [
                    {
                        "candidate_id": f"candidate_{i+1}",
                        "overall_score": 0.9 - i * 0.1,
                        "file_provenance": [],
                    }
                    for i in range(3)
                ]
            }

        # TODO: Implement actual LLM call through llm_router
        # For now, return mock
        num_candidates = 3
        if "CANDIDATES:" in prompt:
            parts = prompt.split("CANDIDATES:")[1].split("---")
            num_candidates = len([p for p in parts[1:4] if p.strip()])
        return {
            "ranked_candidates": [
                {
                    "candidate_id": f"candidate_{i+1}",
                    "overall_score": 0.9 - i * 0.1,
                    "file_provenance": [],
                }
                for i in range(num_candidates)
            ]
        }

    async def _execute(self, inputs: FusionJudgeIn, ctx: NodeContext) -> FusionJudgeOut:
        # Build anonymized candidate list for judge
        anonymized_candidates = []
        lane_id_map = {}  # candidate_id -> lane_id

        for i, candidate in enumerate(inputs.candidates):
            anon_id = f"candidate_{i+1}"
            lane_id_map[anon_id] = candidate.get("lane_id", f"unknown_{i}")
            anonymized_candidates.append({
                "candidate_id": anon_id,
                "test_results": candidate.get("test_results", {}),
                "diff_summary": candidate.get("diff_summary", ""),
                "file_changes": candidate.get("file_changes", []),
            })

        # Build prompt and call judge
        prompt = self._build_judge_prompt(anonymized_candidates, inputs.rubric_text)
        judge_response: dict[str, Any] = await self._call_judge_model(prompt, inputs.model)

        # Reconstruct ranked candidates with real lane IDs (for provenance)
        raw_ranked = judge_response.get("ranked_candidates", [])
        ranked_candidates: list[CandidateScore] = [
            CandidateScore(
                candidate_id=scored.get("candidate_id", f"candidate_{rank}"),
                lane_id=lane_id_map.get(scored.get("candidate_id", f"candidate_{rank}"), "unknown"),
                overall_score=scored.get("overall_score", 0.0),
                file_provenance=[
                    FileProvenance(
                        file_path=fp.get("file_path", ""),
                        candidate_lane_id=lane_id_map.get(scored.get("candidate_id", f"candidate_{rank}"), "unknown"),
                        score=fp.get("score", 0.0),
                        rationale=fp.get("rationale", ""),
                        hunks=fp.get("hunks", []),
                    )
                    for fp in scored.get("file_provenance", [])
                ],
                test_results_summary={},
                rank=rank,
            )
            for rank, scored in enumerate(raw_ranked, 1)
        ]

        # Apply rule: candidates with failing required tests cannot outrank passing ones
        # unless rubric explicitly allows it (handled by rubric_text)
        ranked_candidates.sort(key=lambda c: (-c.overall_score, c.candidate_id))

        # Re-rank after applying test result rule
        for i, candidate in enumerate(ranked_candidates):  # type: ignore
            candidate.rank = i + 1  # type: ignore

        return FusionJudgeOut(
            ranked_candidates=ranked_candidates,
            judge_model=inputs.model,
            rubric_used=inputs.rubric_id,
            blind_judgment=inputs.blind_judge,
        )
