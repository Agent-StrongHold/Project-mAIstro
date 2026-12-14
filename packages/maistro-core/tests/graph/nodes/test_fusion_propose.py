"""fusion.propose behavior: deterministic proposals with provenance (#2827 AC 1/3/4).

The propose stage is PURE: identical inputs must reproduce identical output,
so the proposal id is a content hash, never a random mint. Every proposed
hunk carries per-file provenance (which lane produced it, what the judge
scored), and the stage-2 test results travel into the proposal by lane.
"""

from __future__ import annotations

import asyncio

from maistro.graph.nodes.base import NodeContext
from maistro.graph.nodes.fusion_propose import (
    FusionProposeIn,
    FusionProposeNode,
    _deterministic_proposal_id,
    _test_results_by_lane,
)

_RANKED = [
    {
        "lane_id": "lane-001",
        "overall_score": 0.9,
        "judge_model": "gpt-4o",
        "rubric_used": "rubric-1",
        "blind_judgment": True,
        "file_provenance": [
            {
                "file_path": "src/x.py",
                "score": 0.9,
                "rationale": "correct error path",
                "hunks": [
                    {"old_content": "a\n", "new_content": "b\n"},
                ],
            }
        ],
    },
    {
        "lane_id": "lane-002",
        "overall_score": 0.4,
        "file_provenance": [
            {
                "file_path": "src/y.py",
                "score": 0.4,
                "rationale": "missed the brief",
                "hunks": [
                    {"old_content": "1\n", "new_content": "2\n"},
                ],
            }
        ],
    },
]

_TEST_RESULTS = [
    {"lane_id": "lane-001", "passed": True, "required_tests_passed": True},
    {"lane_id": "lane-002", "passed": False, "required_tests_passed": False},
]


def _ctx(node_id: str = "fusion_propose", **metadata) -> NodeContext:
    ctx = NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id=node_id,
        workspace_id="ws",
        project_id="proj",
        metadata=dict(metadata),
    )
    return ctx


async def test_replay_is_deterministic() -> None:
    """Two identical executions produce byte-identical proposals (AC 1)."""

    node = FusionProposeNode()
    inputs = FusionProposeIn(ranked_candidates=_RANKED, test_results=_TEST_RESULTS).model_dump()

    first = await node.run(inputs, _ctx())
    second = await node.run(inputs, _ctx())

    assert first.status == "completed" and second.status == "completed"
    assert second.output == first.output
    proposal = first.output.proposal
    assert proposal.proposal_id == first.output.proposal_id
    assert proposal.proposal_id.startswith("fusion-prop-")


async def test_different_inputs_mint_different_ids() -> None:
    """A content-derived id distinguishes proposals that differ in content."""

    node = FusionProposeNode()
    one = (
        await node.run(
            FusionProposeIn(ranked_candidates=_RANKED, test_results=_TEST_RESULTS).model_dump(),
            _ctx(),
        )
    ).output
    changed = [dict(candidate, overall_score=0.95) for candidate in _RANKED]
    two = (
        await node.run(
            FusionProposeIn(ranked_candidates=changed, test_results=_TEST_RESULTS).model_dump(),
            _ctx(),
        )
    ).output
    assert one.proposal.proposal_id != two.proposal.proposal_id


async def test_every_hunk_carries_per_file_provenance() -> None:
    """Each proposed hunk names the lane that produced it and the judge's call (AC 4)."""

    node = FusionProposeNode()
    result = await node.run(
        FusionProposeIn(ranked_candidates=_RANKED, test_results=_TEST_RESULTS).model_dump(),
        _ctx(),
    )
    proposal = result.output.proposal

    files = {pf.file_path for pf in proposal.proposed_files}
    assert files == {"src/x.py", "src/y.py"}
    hunks = [hunk for pf in proposal.proposed_files for hunk in pf.hunks]
    assert len(hunks) == 2
    for hunk in hunks:
        assert hunk.candidate_lane_id in {"lane-001", "lane-002"}
        assert hunk.candidate_score >= 0.0
        assert hunk.judge_score >= 0.0
        assert hunk.judge_rationale, "the judge's per-file rationale must reach the hunk"
    x_hunk = next(
        hunk for pf in proposal.proposed_files if pf.file_path == "src/x.py" for hunk in pf.hunks
    )
    assert x_hunk.candidate_lane_id == "lane-001"
    assert x_hunk.judge_rationale == "correct error path"


async def test_test_results_reach_the_proposal_by_lane() -> None:
    """Stage-2 verdicts travel into the proposal surface, indexed by lane (AC 3)."""

    node = FusionProposeNode()
    result = await node.run(
        FusionProposeIn(ranked_candidates=_RANKED, test_results=_TEST_RESULTS).model_dump(),
        _ctx(),
    )
    by_lane = result.output.proposal.test_results_by_lane
    assert set(by_lane) == {"lane-001", "lane-002"}
    assert by_lane["lane-002"]["required_tests_passed"] is False


async def test_output_flattens_proposed_files_for_the_downstream_wiring() -> None:
    """`proposed_files` rides the output flat, so decide's input fills by name.

    The canonical executor merges upstream outputs into downstream inputs by
    field name. The proposal nests its files inside `proposal`; the decide
    stage's `proposed_files` input can only fill from a flat output field —
    without it the Attention payload and merge-back's work order are empty.
    """

    node = FusionProposeNode()
    result = await node.run(
        FusionProposeIn(ranked_candidates=_RANKED, test_results=_TEST_RESULTS).model_dump(),
        _ctx(),
    )
    flattened = result.output.proposed_files
    assert flattened, "the output must flatten the proposal's files"
    files = {fd["file_path"] for fd in flattened}
    assert files == {"src/x.py", "src/y.py"}
    hunks = [hunk for fd in flattened for hunk in fd["hunks"]]
    assert len(hunks) == 2
    for hunk in hunks:
        # The flat hunks are the same applyable work orders the nested ones are:
        # content and per-file provenance ride with them.
        assert hunk["old_content"] != "" or hunk["new_content"] != ""
        assert hunk["candidate_lane_id"] in {"lane-001", "lane-002"}
        assert hunk["judge_rationale"] != ""


async def test_max_candidates_bounds_the_ranked_set() -> None:
    """The proposal carries at most max_candidates ranked entries."""

    node = FusionProposeNode()
    result = await node.run(
        FusionProposeIn(
            ranked_candidates=_RANKED, test_results=_TEST_RESULTS, max_candidates=1
        ).model_dump(),
        _ctx(),
    )
    proposal = result.output.proposal
    assert len(proposal.ranked_candidates) == 1
    assert proposal.ranked_candidates[0]["lane_id"] == "lane-001"


# ---------------------------------------------------------------------------
# Determinism edge cases: results without a lane, provenance without a file,
# and two candidates converging on the same file.
# ---------------------------------------------------------------------------


def test_test_results_without_a_lane_id_are_not_indexed() -> None:
    """A test result that names no lane cannot be attributed to one."""

    by_lane = _test_results_by_lane(
        [
            {"lane_id": "", "passed": True},
            {"lane_id": "lane-1", "passed": False},
        ]
    )

    assert set(by_lane) == {"lane-1"}


def test_provenance_entries_without_a_file_path_are_skipped() -> None:
    """A provenance block that names no file proposes nothing for it."""

    node = FusionProposeNode()
    inputs = FusionProposeIn(
        ranked_candidates=[
            {
                "lane_id": "lane-1",
                "overall_score": 0.9,
                "file_provenance": [{"file_path": "", "score": 0.9, "rationale": "no file named"}],
            }
        ],
        test_results=[{"lane_id": "lane-1", "passed": True}],
    )

    out = asyncio.run(node._execute(inputs, _ctx()))

    assert out.proposal.proposed_files == []
    assert out.proposed_files == []


def test_two_candidates_touching_one_file_propose_one_file_with_both_provenances() -> None:
    """Convergent candidates merge into one proposed file carrying both lanes'
    hunks and provenance — not two competing entries for the same path."""

    node = FusionProposeNode()
    inputs = FusionProposeIn(
        ranked_candidates=[
            {
                "lane_id": "lane-1",
                "overall_score": 0.9,
                "file_provenance": [
                    {
                        "file_path": "src/x.py",
                        "score": 0.9,
                        "rationale": "lane-1 fix",
                        "hunks": [{"old_content": "a\n", "new_content": "b\n"}],
                    }
                ],
            },
            {
                "lane_id": "lane-2",
                "overall_score": 0.7,
                "file_provenance": [
                    {
                        "file_path": "src/x.py",
                        "score": 0.7,
                        "rationale": "lane-2 fix",
                        "hunks": [{"old_content": "1\n", "new_content": "2\n"}],
                    }
                ],
            },
        ],
        test_results=[
            {"lane_id": "lane-1", "passed": True, "required_tests_passed": True},
            {"lane_id": "lane-2", "passed": True, "required_tests_passed": True},
        ],
    )

    out = asyncio.run(node._execute(inputs, _ctx()))

    files = {f.file_path: f for f in out.proposal.proposed_files}
    assert set(files) == {"src/x.py"}
    merged = files["src/x.py"]
    assert merged.candidates_affected == ["lane-1", "lane-2"]
    # Each candidate's hunks land under its own lane's provenance.
    assert {h.candidate_lane_id for h in merged.hunks} == {"lane-1", "lane-2"}
    # The proposal id still only depends on the content.
    assert out.proposal_id == _deterministic_proposal_id(
        inputs.ranked_candidates[: inputs.max_candidates], inputs.test_results
    )


async def test_judge_metadata_reads_the_judge_stages_top_level_fields() -> None:
    """Judge metadata comes from the judge output's own fields, by name.

    The canonical executor merges the judge stage's output into these inputs
    by field name; a CandidateScore dict carries none of them, so reading
    them out of candidates[0] (the old behavior) recorded an empty judgment.
    """

    node = FusionProposeNode()
    inputs = FusionProposeIn(
        ranked_candidates=[{"lane_id": "lane-1", "overall_score": 0.9, "file_provenance": []}],
        judge_model="judge-model-x",
        rubric_used="rubric-y",
        blind_judgment=True,
        fallback_used=True,
    )

    out = await node._execute(inputs, _ctx())

    assert out.proposal.judge_metadata == {
        "judge_model": "judge-model-x",
        "rubric_used": "rubric-y",
        "blind_judgment": True,
        "fallback_used": True,
    }


async def test_output_carries_the_ranking_for_the_decide_stage() -> None:
    """The decide stage's `ranked_candidates` input fills from this output.

    The canonical executor merges immediate-predecessor outputs by field
    name: without this field the decision surface would show no ranking even
    though the judge ranked the candidates.
    """

    node = FusionProposeNode()
    inputs = FusionProposeIn(
        ranked_candidates=_RANKED,
        test_results=_TEST_RESULTS,
    )

    out = await node._execute(inputs, _ctx())

    assert out.ranked_candidates == inputs.ranked_candidates[: inputs.max_candidates]
    assert out.proposal.ranked_candidates == out.ranked_candidates
