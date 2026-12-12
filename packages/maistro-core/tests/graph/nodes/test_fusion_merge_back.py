"""fusion.merge_back behavior: the merge-back is itself a canonical Run (#2827 stage 6).

The merge-back node owns two contracts:
- the accepted hunks are applied to the merge worktree, with conflicts raised
  per the declared strategy, and
- the Run that owns the merge-back exists on the canonical spine: admitted as
  a child of the fusion Run with the merge plan in its provenance, then
  transitioned to its terminal state with the outcome.
"""

from __future__ import annotations

import subprocess

import pytest

from maistro.graph.nodes.base import NodeContext
from maistro.graph.nodes.fusion_merge_back import (
    FusionMergeBackFailed,
    FusionMergeBackIn,
    FusionMergeBackNode,
)
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.store import InMemoryRunStore


def _ctx(
    node_id: str = "fusion_merge_back",
    project_id: str = "project-1",
    run_id: str = "run-1",
    node_run_id: str = "node-run-1",
) -> NodeContext:
    return NodeContext(
        run_id=run_id,
        dag_id="dag-1",
        node_id=node_id,
        node_run_id=node_run_id,
        attempt_id="attempt-1",
        user_id="user-1",
        workspace_id="ws-1",
        project_id=project_id,
    )


async def _store_with_project() -> tuple[InMemoryRunStore, str, str, str]:
    """A canonical run store, its project id, and an admitted parent run + NodeRun."""

    from maistro.graph.definitions import Graph, Node

    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("ws-1")
    store = InMemoryRunStore(project_store=project_store)
    parent = await store.create_run(
        Graph(
            workspace_id="ws-1",
            project_id=root.project_id,
            name="fusion-parent",
            nodes=[
                Node(
                    node_id="fusion_merge_back",
                    node_type="fusion.merge_back",
                    parameters={},
                )
            ],
            metadata={"entry_node": "fusion_merge_back"},
        ),
        actor_principal_id="user-1",
    )
    node_run = await store.create_node_run(parent.run_id, node_id="fusion_merge_back")
    return store, root.project_id, parent.run_id, node_run.node_run_id


def _git_repo(tmp_path) -> str:
    """A real git repo with one tracked file, configured for commits."""
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "fusion@example.com")
    git("config", "user.name", "Fusion Test")
    (repo / "src").mkdir()
    (repo / "src" / "x.py").write_text("line1\nline2\nline3\n")
    git("add", "-A")
    git("commit", "-q", "-m", "seed", "--allow-empty")
    return str(repo)


async def test_no_store_applies_directly_without_child_run(tmp_path) -> None:
    """Without a canonical run store there is no spine: apply, no child Run."""

    repo = _git_repo(tmp_path)
    node = FusionMergeBackNode()
    result = await node.run(
        FusionMergeBackIn(
            proposal_id="fusion-prop-1",
            accepted_hunks=[
                {
                    "file_path": "src/x.py",
                    "old_content": "line1\nline2\nline3\n",
                    "new_content": "line1\nline2\nline3-changed\n",
                }
            ],
            target_branch="main",
            worktree_base_path=repo,
        ).model_dump(),
        _ctx(),
    )
    assert result.status == "completed"
    out = result.output
    assert out.child_run_id is None
    assert out.merged_files == 1
    assert out.merge_results[0].status == "merged"
    assert out.merge_results[0].hunks_applied == 1
    # The change really landed in the repo.
    assert "line3-changed" in (tmp_path / "repo" / "src" / "x.py").read_text()
    assert out.merge_commit_sha is not None


async def test_merge_back_is_a_canonical_child_run(tmp_path) -> None:
    """The merge-back admits a child Run with the plan, then completes it (stage 6)."""

    repo = _git_repo(tmp_path)
    store, project_id, parent_run_id, node_run_id = await _store_with_project()
    node = FusionMergeBackNode(canonical_run_store=store)
    result = await node.run(
        FusionMergeBackIn(
            proposal_id="fusion-prop-1",
            accepted_hunks=[
                {
                    "file_path": "src/x.py",
                    "old_content": "line1\nline2\nline3\n",
                    "new_content": "line1\nline2\nline3-changed\n",
                }
            ],
            target_branch="main",
            worktree_base_path=repo,
        ).model_dump(),
        _ctx(project_id=project_id, run_id=parent_run_id, node_run_id=node_run_id),
    )
    assert result.status == "completed"
    out = result.output
    assert out.child_run_id is not None

    child = await store.get_run(out.child_run_id)
    assert child is not None
    assert child.status is RunStatus.COMPLETED
    assert child.parent_run_id == parent_run_id
    assert child.provenance["admission_source"] == "fusion.merge_back"
    assert child.provenance["proposal_id"] == "fusion-prop-1"
    assert child.provenance["target_branch"] == "main"
    assert child.provenance["files"] == ["src/x.py"]
    assert child.provenance["hunk_count"] == 1
    # The terminal record carries the merge outcome.
    assert child.result["merge_commit_sha"] == out.merge_commit_sha
    assert child.result["merged_files"] == 1


async def test_conflict_fails_the_child_run_and_raises(tmp_path) -> None:
    """A merge conflict raises per the strategy and terminalizes the child Run as FAILED."""

    repo = _git_repo(tmp_path)
    # Diverge the file so the accepted hunk no longer applies.
    (tmp_path / "repo" / "src" / "x.py").write_text("someone else edited line1\nline2\nline3\n")

    store, project_id, parent_run_id, node_run_id = await _store_with_project()
    node = FusionMergeBackNode(canonical_run_store=store)
    # Called directly so the raise itself is observable: Node.run() wraps node
    # failures into a failed result envelope.
    with pytest.raises(FusionMergeBackFailed) as exc_info:
        await node._execute(
            FusionMergeBackIn(
                proposal_id="fusion-prop-1",
                accepted_hunks=[
                    {
                        "file_path": "src/x.py",
                        "old_content": "line1\nline2\nline3\n",
                        "new_content": "line1\nline2\nline3-changed\n",
                    }
                ],
                target_branch="main",
                worktree_base_path=repo,
            ),
            _ctx(project_id=project_id, run_id=parent_run_id, node_run_id=node_run_id),
        )

    # The failure carries the identity of the child Run that failed.
    assert exc_info.value.child_run_id
    child = await store.get_run(exc_info.value.child_run_id)
    assert child is not None
    assert child.status is RunStatus.FAILED
    assert child.parent_run_id == parent_run_id
    assert child.error is not None and "merge conflict" in child.error
