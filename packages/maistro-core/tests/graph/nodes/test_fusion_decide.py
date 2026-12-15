"""fusion.decide behavior: first decision wins, rejections carry reasons (#2827 AC 5).

The decide stage is the only path from a fusion proposal to merge-back: without
a recorded human answer the node pauses (Attention), and the answer it resumes
with is parsed into per-file/per-hunk outcomes exactly once.
"""

from __future__ import annotations

from maistro.graph.nodes.base import NodeContext
from maistro.graph.nodes.fusion_decide import FusionDecideIn, FusionDecideNode


def _ctx(node_id: str = "fusion_decide", **answers) -> NodeContext:
    ctx = NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id=node_id,
        workspace_id="ws",
        project_id="proj",
        metadata={},
    )
    if answers:
        ctx.metadata["hitl_answers"] = {node_id: answers["answers"]}
    return ctx


_PROPOSAL_INPUTS = FusionDecideIn(
    proposal_id="fusion-prop-abc123",
    proposed_files=[{"file_path": "src/x.py", "hunks": []}],
    ranked_candidates=[{"candidate_id": "candidate_1", "lane_id": "lane-001"}],
)


async def test_no_answer_pauses_for_attention() -> None:
    """Without a recorded decision the stage pauses — nothing is decided yet."""

    node = FusionDecideNode()
    result = await node.run(_PROPOSAL_INPUTS.model_dump(), _ctx())
    assert result.status == "paused"


async def test_resumed_decisions_join_the_proposal_hunks_they_decided_on() -> None:
    """A decided hunk is the proposed hunk: content and lane join from the proposal.

    The Attention answer names the hunk (file, index, accept/reject); the
    proposal carries what the hunk is. The accepted hunks merge-back receives
    must be applyable work orders — old/new content joined from the very hunk
    the human decided on — not bare file names and indexes (#2827 AC 5/6).
    """

    node = FusionDecideNode()
    inputs = FusionDecideIn(
        proposal_id="fusion-prop-abc123",
        proposed_files=[
            {
                "file_path": "src/x.py",
                "hunks": [
                    {
                        "file_path": "src/x.py",
                        "hunk_index": 0,
                        "old_content": "line1\nline2\n",
                        "new_content": "line1\nline2-changed\n",
                        "candidate_lane_id": "lane-001-4f19c2ab",
                    }
                ],
            }
        ],
        ranked_candidates=[],
    )
    ctx = _ctx(
        answers={
            "file_decisions": [
                {
                    "file_path": "src/x.py",
                    "hunks": [
                        {"hunk_index": 0, "decision": "accept", "reason": "tests pass"}
                        # Note: no content and no lane id in the answer —
                        # the proposal is where both come from.
                    ],
                }
            ]
        }
    )
    result = await node.run(inputs.model_dump(), ctx)
    assert result.success
    accepted = result.output.accepted_hunks
    assert len(accepted) == 1
    hunk = accepted[0]
    assert hunk.file_path == "src/x.py" and hunk.hunk_index == 0
    assert hunk.old_content == "line1\nline2\n"
    assert hunk.new_content == "line1\nline2-changed\n"
    assert hunk.candidate_lane_id == "lane-001-4f19c2ab"

    # The serialized work order merge-back receives carries the content.
    assert hunk.model_dump()["old_content"] == "line1\nline2\n"


async def test_resume_parses_per_file_decisions() -> None:
    """A resumed Attention answer becomes per-hunk accept/reject outcomes."""

    node = FusionDecideNode()
    ctx = _ctx(
        answers={
            "file_decisions": [
                {
                    "file_path": "src/x.py",
                    "hunks": [
                        {
                            "hunk_index": 0,
                            "decision": "accept",
                            "reason": "",
                            "candidate_lane_id": "lane-001-4f19c2ab",
                        },
                        {
                            "hunk_index": 1,
                            "decision": "reject",
                            "reason": "wrong error path",
                            "candidate_lane_id": "lane-001-4f19c2ab",
                        },
                    ],
                }
            ]
        }
    )
    result = await node.run(_PROPOSAL_INPUTS.model_dump(), ctx)
    assert result.status == "completed"

    out = result.output
    assert out.proposal_id == "fusion-prop-abc123"
    assert len(out.file_decisions) == 1
    assert out.file_decisions[0].overall == "partial"
    assert len(out.accepted_hunks) == 1
    assert len(out.rejected_hunks) == 1
    assert out.decision_summary == {
        "total_files": 1,
        "accepted_files": 0,
        "rejected_files": 0,
        "partial_files": 1,
        "accepted_hunks": 1,
        "rejected_hunks": 1,
        "deferred_hunks": 0,
        "corrections_by_lane": {"lane-001-4f19c2ab": 1},
    }
    # The rejection carries its reason — the correction signal back to the
    # judge or the lane (#2827 stage 5), grouped by lane in the summary.
    assert out.rejected_hunks[0].reason == "wrong error path"
    assert out.rejected_hunks[0].candidate_lane_id == "lane-001-4f19c2ab"


async def test_resume_all_accept_and_all_reject_roll_up() -> None:
    """File-level overall reflects a unanimous accept and a unanimous reject."""

    node = FusionDecideNode()

    accept_ctx = _ctx(
        answers={
            "file_decisions": [
                {
                    "file_path": "src/a.py",
                    "hunks": [{"hunk_index": 0, "decision": "accept"}],
                }
            ]
        }
    )
    out = (await node.run(_PROPOSAL_INPUTS.model_dump(), accept_ctx)).output
    assert out.file_decisions[0].overall == "accept"

    reject_ctx = _ctx(
        answers={
            "file_decisions": [
                {
                    "file_path": "src/a.py",
                    "hunks": [{"hunk_index": 0, "decision": "reject", "reason": "n/a"}],
                }
            ]
        }
    )
    out = (await node.run(_PROPOSAL_INPUTS.model_dump(), reject_ctx)).output
    assert out.file_decisions[0].overall == "reject"


async def test_resume_timeout_records_timed_out() -> None:
    """A timed-out Attention item is visible in the output, undecided."""

    node = FusionDecideNode()
    ctx = _ctx(answers={"timed_out": True, "file_decisions": []})
    result = await node.run(_PROPOSAL_INPUTS.model_dump(), ctx)
    assert result.status == "completed"
    assert result.output.timed_out is True
    assert result.output.accepted_hunks == []
