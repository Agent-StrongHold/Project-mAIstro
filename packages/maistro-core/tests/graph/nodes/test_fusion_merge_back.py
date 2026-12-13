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

from maistro.graph.durable_runs import InMemoryDurableRunStore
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


def _git(*args: str, cwd: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


_WHOLE_FILE_HUNKS = [
    {
        "file_path": "src/x.py",
        "old_content": "line1\nline2\nline3\n",
        "new_content": "line1\nline2\nline3-changed\n",
    }
]


async def test_merge_resolves_its_worktree_from_the_target_branch(tmp_path) -> None:
    """Stage 6 applies to a checkout of the target branch, not to a scratch dir.

    The seed-default `worktree_base_path` is a non-repository scratch root;
    the merge worktree must instead be resolved from `target_branch` of the
    Project's repository, committed, and fast-forwarded onto the branch.
    """

    repo = _git_repo(tmp_path)
    _git("branch", "feature/fusion", cwd=repo)
    before_sha = _git("rev-parse", "feature/fusion", cwd=repo)

    node = FusionMergeBackNode()
    result = await node.run(
        FusionMergeBackIn(
            proposal_id="fusion-prop-1",
            accepted_hunks=_WHOLE_FILE_HUNKS,
            target_branch="feature/fusion",
            repo_path=repo,
            # Left at the non-repository default on purpose: the node must
            # ignore it as a merge target and resolve the branch worktree.
        ).model_dump(),
        _ctx(),
    )
    assert result.status == "completed"
    out = result.output
    assert out.merged_files == 1
    assert out.merge_commit_sha is not None

    # The branch was fast-forwarded to the merge commit.
    after_sha = _git("rev-parse", "feature/fusion", cwd=repo)
    assert after_sha == out.merge_commit_sha
    assert after_sha != before_sha
    branch_file = _git("show", "feature/fusion:src/x.py", cwd=repo)
    assert "line3-changed" in branch_file

    # The throwaway merge worktree is gone.
    worktrees = _git("worktree", "list", cwd=repo)
    assert "fusion-merge" not in worktrees


async def test_partial_hunks_on_one_file_all_apply(tmp_path) -> None:
    """Two partial hunks in one file both land (the whole-file patch failure mode).

    The rejected naive `@@ -1,N +1,M @@` patch format could only replace whole
    files; line-anchored content application applies each hunk's own old/new
    block, so partial edits to different regions of one file merge together.
    """

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "fusion@example.com")
    git("config", "user.name", "Fusion Test")
    body = "".join(f"line{i}\n" for i in range(1, 31))
    (repo / "big.py").write_text(body)
    git("add", "-A")
    git("commit", "-q", "-m", "seed")
    _git("branch", "feature/fusion", cwd=str(repo))

    node = FusionMergeBackNode()
    result = await node.run(
        FusionMergeBackIn(
            proposal_id="fusion-prop-1",
            accepted_hunks=[
                {
                    "file_path": "big.py",
                    "old_content": "line5\n",
                    "new_content": "line5-fixed\n",
                },
                {
                    "file_path": "big.py",
                    "old_content": "line25\nline26\n",
                    "new_content": "line25-rewritten\nline26\n",
                },
            ],
            target_branch="feature/fusion",
            repo_path=str(repo),
        ).model_dump(),
        _ctx(),
    )
    assert result.status == "completed"
    out = result.output
    assert out.merge_results[0].status == "merged"
    assert out.merge_results[0].hunks_applied == 2

    merged = _git("show", "feature/fusion:big.py", cwd=str(repo))
    assert "line5-fixed\n" in merged
    assert "line25-rewritten\n" in merged
    # `git show` output is stripped of its trailing newline by the helper.
    assert merged.startswith("line1\n") and merged.endswith("line30")


async def test_new_file_hunk_creates_the_file_on_the_branch(tmp_path) -> None:
    """A hunk with empty old content creates a new file on the target branch."""

    repo = _git_repo(tmp_path)
    _git("branch", "feature/fusion", cwd=repo)

    node = FusionMergeBackNode()
    result = await node.run(
        FusionMergeBackIn(
            proposal_id="fusion-prop-1",
            accepted_hunks=[
                {
                    "file_path": "src/new_module.py",
                    "old_content": "",
                    "new_content": "VALUE = 42\n",
                }
            ],
            target_branch="feature/fusion",
            repo_path=repo,
        ).model_dump(),
        _ctx(),
    )
    assert result.status == "completed"
    assert result.output.merged_files == 1
    assert "VALUE = 42" in _git("show", "feature/fusion:src/new_module.py", cwd=repo)


async def test_missing_file_is_a_conflict_not_a_silent_skip(tmp_path) -> None:
    """A modification hunk against a file the branch does not have conflicts."""

    repo = _git_repo(tmp_path)
    _git("branch", "feature/fusion", cwd=repo)

    node = FusionMergeBackNode()
    with pytest.raises(FusionMergeBackFailed) as exc_info:
        await node._execute(
            FusionMergeBackIn(
                proposal_id="fusion-prop-1",
                accepted_hunks=[
                    {
                        "file_path": "src/absent.py",
                        "old_content": "old\n",
                        "new_content": "new\n",
                    }
                ],
                target_branch="feature/fusion",
                repo_path=repo,
            ),
            _ctx(),
        )
    assert "conflict" in str(exc_info.value)


async def test_executor_path_walks_the_merge_back_child_run(tmp_path) -> None:
    """With the durable store wired, the child Run is walked, not hand-settled.

    The child Run carries its own completed merge-back NodeRun on the spine,
    and its accepted outcome is the parent node's output.
    """

    repo = _git_repo(tmp_path)
    _git("branch", "feature/fusion", cwd=repo)

    canonical_store, project_id, parent_run_id, node_run_id = await _store_with_project()
    durable_store = InMemoryDurableRunStore()
    node = FusionMergeBackNode(
        run_store=durable_store,
        canonical_run_store=canonical_store,
    )
    result = await node.run(
        FusionMergeBackIn(
            proposal_id="fusion-prop-1",
            accepted_hunks=_WHOLE_FILE_HUNKS,
            target_branch="feature/fusion",
            repo_path=repo,
        ).model_dump(),
        _ctx(project_id=project_id, run_id=parent_run_id, node_run_id=node_run_id),
    )
    assert result.status == "completed"
    out = result.output

    assert out.child_run_id is not None
    assert out.merged_files == 1
    child = await canonical_store.get_run(out.child_run_id)
    assert child is not None
    assert child.status is RunStatus.COMPLETED
    assert child.parent_run_id == parent_run_id
    # The branch really moved.
    assert _git("rev-parse", "feature/fusion", cwd=repo) == out.merge_commit_sha
