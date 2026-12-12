"""`fusion` — Best-of-N fusion as a canonical Graph (M3-E, #2827).

This seed implements the six-stage fusion contract:
1. **Fan-out** — N lane child Runs on private worktrees with the same pack and brief
2. **Test-run** — Each candidate's tests run on its own copy before judging
3. **Judge** — One governed model call with a stated rubric, blind to lane identity
4. **Propose** — A ranked set with diffs and test results
5. **Decide** — One Attention item with per-file accept and reject
6. **Merge-back** — A child Run applies the accepted hunks to the Project's branch

The graph is expressed as a canonical DAG of registered node kinds so it can be
edited in DagBuilder, mutated by the optimizer, and A/B-tested by topology_compare.
"""

from __future__ import annotations

from typing import Any

from maistro.graph.nodes.fusion_decide import FusionDecideNode
from maistro.graph.nodes.fusion_fan_out import FusionFanOutNode
from maistro.graph.nodes.fusion_judge import FusionJudgeNode
from maistro.graph.nodes.fusion_merge_back import FusionMergeBackNode
from maistro.graph.nodes.fusion_paths import FUSION_WORKTREE_ROOT
from maistro.graph.nodes.fusion_propose import FusionProposeNode
from maistro.graph.nodes.fusion_test_run import FusionTestRunNode


def fusion_seed() -> dict[str, Any]:
    """Return a fresh fusion DAG spec ready to feed to validate_dag() + run_durable_dag() + register().

    Returns a NEW dict every call so callers can mutate without shared state.
    """
    return {
        "id": "fusion",
        "name": "Best-of-N Fusion",
        "description": (
            "Run N independent lanes on the same brief, test each candidate, "
            "judge blind with per-file provenance, present to human for per-file "
            "decision, merge accepted hunks back to the Project branch."
        ),
        "use_case": "factory_fusion",
        # Six stages = six traversal waves minimum; budget covers parallel fan-out.
        # The stage kinds come from the registered node classes themselves, not
        # string literals: the seed cannot drift from the registry silently.
        "max_cycles": 12,
        "nodes": [
            {
                "id": "fusion_fan_out",
                "kind": FusionFanOutNode.kind,
                "inputs": {
                    "pack_id": "",
                    "brief": "",
                    "lane_count": 4,
                    "total_budget_seconds": 3600,
                    "worktree_base_path": str(FUSION_WORKTREE_ROOT),
                },
            },
            {
                "id": "fusion_test_run",
                "kind": FusionTestRunNode.kind,
                "inputs": {
                    "required_test_patterns": ["test_*.py"],
                    "timeout_seconds": 300,
                },
            },
            {
                "id": "fusion_judge",
                "kind": FusionJudgeNode.kind,
                "inputs": {
                    "rubric_id": "",
                    "model": "gpt-4o",
                    "blind_judge": True,
                    # Empty = deterministic offline ranking (fallback_used in the
                    # output). A governed completion requires a pre-authorized
                    # model.chat binding; the judge never silently fakes one.
                    "binding_id": "",
                    "allow_failing_required_to_outrank": False,
                },
            },
            {
                "id": "fusion_propose",
                "kind": FusionProposeNode.kind,
                "inputs": {
                    "max_candidates": 4,
                },
            },
            {
                "id": "fusion_decide",
                "kind": FusionDecideNode.kind,
                "inputs": {
                    "timeout_seconds": 86400,
                    "per_file_decision": True,
                },
            },
            {
                "id": "fusion_merge_back",
                "kind": FusionMergeBackNode.kind,
                "inputs": {
                    "target_branch": "main",
                    "conflict_strategy": "return_to_propose",
                },
            },
        ],
        "edges": [
            {"from_node": "fusion_fan_out", "to_node": "fusion_test_run"},
            {"from_node": "fusion_test_run", "to_node": "fusion_judge"},
            {"from_node": "fusion_judge", "to_node": "fusion_propose"},
            {"from_node": "fusion_propose", "to_node": "fusion_decide"},
            {"from_node": "fusion_decide", "to_node": "fusion_merge_back"},
        ],
        "entry_node": "fusion_fan_out",
    }
