"""Fusion judge, propose provenance, and fan-out import-surface tests (#2827).

Covers the acceptance criteria that live in node behavior:

- the judge is blind to lane identity (a test proves it — #2827 AC 2);
- test results reach the judge before scores, and a candidate whose required
  tests failed cannot outrank a passing one unless the rubric allows it, with
  the applied rule recorded in the output (#2827 AC 3);
- every proposed hunk carries per-file provenance (#2827 AC 4);
- importing the runs store does not cycle through the fusion fan-out node's
  child-run launch path.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import subprocess
import sys
from pathlib import Path

import pytest

from maistro.graph.nodes import get_node
from maistro.graph.nodes.base import NodeContext
from maistro.graph.nodes.fusion_judge import (
    FusionJudgeIn,
    FusionJudgeNode,
    _anonymized_candidates,
    _build_judge_prompt,
    _parse_judge_response,
)
from maistro.graph.nodes.fusion_propose import FusionProposeIn, FusionProposeNode

MAISTRO_CORE_SRC = (Path(__file__).resolve().parents[3] / "src").resolve()


def _judge_context() -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="fusion_judge",
        workspace_id="ws",
        project_id="proj",
        metadata={},
    )


def _propose_context() -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="fusion_propose",
        workspace_id="ws",
        project_id="proj",
        metadata={},
    )


def _candidate(lane_id: str, *, total: int, passed: int, required_passed: bool = True) -> dict:
    return {
        "lane_id": lane_id,
        "test_results": {
            "total_tests": total,
            "passed_tests": passed,
            "failed_tests": total - passed,
            "required_tests_passed": required_passed,
        },
        "diff_summary": f"diff for {lane_id}",
        "file_changes": [{"path": "src/x.py", "diff": "+x = 1"}],
    }


def test_judge_prompt_is_blind_to_lane_identity() -> None:
    """The prompt the judge model sees never carries a lane identity (#2827 AC 2)."""

    candidates = [
        _candidate("lane-001-4f19c2ab", total=10, passed=10),
        _candidate("lane-002-9b7de310", total=10, passed=8),
    ]
    anonymized, lane_map = _anonymized_candidates(candidates)
    prompt = _build_judge_prompt(anonymized, rubric_text="")

    for candidate in candidates:
        assert candidate["lane_id"] not in prompt
    assert "lane-001-4f19c2ab" not in prompt
    assert "lane-002-9b7de310" not in prompt
    # Candidates appear under anonymized ids, tests included.
    assert "--- candidate_1 ---" in prompt
    assert "--- candidate_2 ---" in prompt
    assert "Test Results:" in prompt
    # The reconstruction map stays in the node, not in the prompt.
    assert lane_map["candidate_1"] == "lane-001-4f19c2ab"


def _offline_out(node: FusionJudgeNode, inputs: FusionJudgeIn, ctx: NodeContext):
    return asyncio.run(node._execute(inputs, ctx))


def test_failing_required_tests_cannot_outrank_passing() -> None:
    """Required-test failure dominates score in the default rule (#2827 AC 3)."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            _candidate("lane-a", total=10, passed=9, required_passed=False),
            _candidate("lane-b", total=10, passed=6, required_passed=True),
        ],
    )

    out = _offline_out(node, inputs, ctx)

    # The offline ranking scores pass-rate 0.9 vs 0.6 — yet the failing-required
    # candidate cannot take the top rank.
    assert out.required_test_rule_enforced is True
    assert out.ranked_candidates[0].lane_id == "lane-b"
    assert out.ranked_candidates[0].required_tests_passed is True
    assert out.ranked_candidates[1].required_tests_passed is False
    assert out.ranked_candidates[1].overall_score == pytest.approx(0.9)
    # Ranks are re-assigned after the rule, and stage-2 results travel with them.
    assert [c.rank for c in out.ranked_candidates] == [1, 2]
    assert out.ranked_candidates[1].test_results_summary["total_tests"] == 10


def test_rubric_override_lets_failing_candidate_outrank_and_records_it() -> None:
    """The rubric's explicit override wins — and the output shows it did (#2827 AC 3)."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            _candidate("lane-a", total=10, passed=9, required_passed=False),
            _candidate("lane-b", total=10, passed=6, required_passed=True),
        ],
        allow_failing_required_to_outrank=True,
    )

    out = _offline_out(node, inputs, ctx)

    assert out.required_test_rule_enforced is False
    assert out.ranked_candidates[0].lane_id == "lane-a"
    assert out.ranked_candidates[0].required_tests_passed is False


def test_offline_fallback_reports_no_model_judgment() -> None:
    """No binding declared: no model scores are invented, and the output says so."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            _candidate("lane-a", total=4, passed=4),
            _candidate("lane-b", total=0, passed=0),
        ],
    )

    out = _offline_out(node, inputs, ctx)

    assert out.fallback_used is True
    assert out.judge_model == ""
    # Deterministic: a fully passing candidate outranks a candidate with no tests.
    assert out.ranked_candidates[0].overall_score == pytest.approx(1.0)
    assert out.ranked_candidates[1].overall_score == pytest.approx(0.0)


def test_governed_judge_response_parsing_is_fail_closed() -> None:
    """The governed path parses the judge JSON and refuses to invent scores."""

    plain = '{"ranked_candidates": [{"candidate_id": "candidate_1", "overall_score": 0.8}]}'
    fenced = f"```json\n{plain}\n```"
    prose = f"Verdict follows:\n{plain}\nThat is all."
    for content in (plain, fenced, prose):
        parsed = _parse_judge_response(content)
        assert parsed["ranked_candidates"][0]["overall_score"] == 0.8

    with pytest.raises(ValueError, match="no JSON object"):
        _parse_judge_response("the judge declines to answer")
    with pytest.raises(ValueError, match="missing ranked_candidates"):
        _parse_judge_response('{"scores": [1, 2, 3]}')


def test_proposed_hunks_carry_per_file_provenance() -> None:
    """Every proposed hunk names its lane, judge score, and rationale (#2827 AC 4)."""

    node = FusionProposeNode()
    ctx = _propose_context()
    inputs = FusionProposeIn(
        ranked_candidates=[
            {
                "candidate_id": "candidate_1",
                "lane_id": "lane-001-4f19c2ab",
                "overall_score": 0.9,
                "judge_model": "gpt-4o",
                "rubric_used": "r1",
                "blind_judgment": True,
                "file_provenance": [
                    {
                        "file_path": "src/x.py",
                        "score": 0.9,
                        "rationale": "correct fix",
                        "hunks": [{"old_content": "a", "new_content": "b"}],
                    }
                ],
            }
        ],
        test_results=[
            {"lane_id": "lane-001-4f19c2ab", "passed": True, "required_tests_passed": True}
        ],
    )

    out = asyncio.run(node._execute(inputs, ctx))

    assert out.proposal_id
    files = {f.file_path: f for f in out.proposal.proposed_files}
    assert set(files) == {"src/x.py"}
    hunks = files["src/x.py"].hunks
    assert len(hunks) == 1
    hunk = hunks[0]
    assert hunk.candidate_lane_id == "lane-001-4f19c2ab"
    assert hunk.judge_score == pytest.approx(0.9)
    assert hunk.candidate_score == pytest.approx(0.9)
    assert hunk.judge_rationale == "correct fix"
    assert files["src/x.py"].candidates_affected == ["lane-001-4f19c2ab"]
    # Stage-2 results reach the proposal surface by lane.
    assert out.proposal.test_results_by_lane["lane-001-4f19c2ab"]["passed"] is True


def test_runs_store_import_does_not_cycle_through_fan_out() -> None:
    """Importing maistro.runs.store must not walk the fusion fan-out import path.

    Regression: fusion_fan_out imported maistro.graph.durable_runs at module
    top level, closing store -> graph -> nodes -> durable_runs -> runs.store.
    """

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import maistro.runs.store; import maistro.graph.nodes; print('ok')",
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(MAISTRO_CORE_SRC)},
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout


def test_fan_out_child_run_launch_imports_lazily() -> None:
    """The child-run launch path resolves durable runs at call time, not import time."""

    node_cls = get_node("fusion.fan_out")
    source = inspect.getsource(node_cls._launch_lane)
    assert "from maistro.graph.durable_runs import run_durable_graph" in source
