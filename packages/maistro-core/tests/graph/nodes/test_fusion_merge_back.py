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
from pathlib import Path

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


# ---------------------------------------------------------------------------
# Stage 6 failure paths: every refusal is attributable and nothing is guessed
# at. These pin the merge-back's own contract — ambiguous applications are
# conflicts, fast-forwards refuse lost races, and child-Run failures carry
# the child Run's identity so callers can follow the record on the spine.
# ---------------------------------------------------------------------------


def _worktree_with_file(tmp_path) -> tuple[str, Path]:
    """A merge worktree holding one file, for direct _apply_hunks_to_file calls."""

    wt = tmp_path / "wt"
    (wt / "src").mkdir(parents=True)
    (wt / "src" / "x.py").write_text("line1\nline2\nline3\n")
    return str(wt), wt


def test_new_file_hunk_on_existing_content_is_a_conflict(tmp_path) -> None:
    """A hunk that creates a file cannot overwrite one that already has content."""

    node = FusionMergeBackNode()
    worktree, _ = _worktree_with_file(tmp_path)

    result = node._apply_hunks_to_file(
        "src/x.py",
        [{"file_path": "src/x.py", "old_content": "", "new_content": "brand new\n"}],
        worktree,
    )

    assert result.status == "conflict"
    assert result.error is not None and "already has content" in result.error
    # The file was not touched.
    assert (tmp_path / "wt" / "src" / "x.py").read_text() == "line1\nline2\nline3\n"


def test_ambiguous_hunk_is_refused_not_guessed_at(tmp_path) -> None:
    """A hunk whose old content matches several blocks is a conflict."""

    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "dup.py").write_text("dup\ndup\n")

    node = FusionMergeBackNode()
    result = node._apply_hunks_to_file(
        "dup.py",
        [{"file_path": "dup.py", "old_content": "dup\n", "new_content": "fixed\n"}],
        str(wt),
    )

    assert result.status == "conflict"
    assert result.error is not None and "matches 2 line blocks" in result.error


def test_merge_worktree_resolution_failure_names_the_branch(tmp_path) -> None:
    """A target branch git cannot check out fails the merge-back before any apply."""

    repo = _git_repo(tmp_path)
    node = FusionMergeBackNode()

    with pytest.raises(FusionMergeBackFailed, match="failed to resolve a merge worktree") as exc:
        node._resolve_merge_worktree(
            FusionMergeBackIn(
                proposal_id="fusion-prop-1",
                target_branch="ghost-branch",
                repo_path=repo,
            )
        )

    assert "ghost-branch" in str(exc.value)


def test_fast_forward_is_a_noop_when_branch_already_at_merge_commit(tmp_path) -> None:
    """Re-driving a settled merge-back must not move the branch again."""

    repo = _git_repo(tmp_path)
    _git("branch", "main", "HEAD", cwd=repo)
    tip = _git("rev-parse", "main", cwd=repo)
    node = FusionMergeBackNode()

    node._fast_forward_target_branch(
        FusionMergeBackIn(proposal_id="p", target_branch="main", repo_path=repo),
        tip,
    )

    assert _git("rev-parse", "main", cwd=repo) == tip


def test_fast_forward_refuses_a_vanished_branch(tmp_path) -> None:
    """A target branch that stopped existing is a failure, not a silent skip."""

    repo = _git_repo(tmp_path)
    node = FusionMergeBackNode()

    with pytest.raises(FusionMergeBackFailed, match="no longer resolvable"):
        node._fast_forward_target_branch(
            FusionMergeBackIn(proposal_id="p", target_branch="ghost", repo_path=repo),
            "0" * 40,
        )


def test_fast_forward_refuses_a_branch_that_moved_during_merge_back(tmp_path) -> None:
    """A lost race — the branch advanced beyond the merge commit's parent —
    is a conflict, never a forced update."""

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "fusion@example.com")
    git("config", "user.name", "Fusion Test")
    (repo / "f.txt").write_text("v1\n")
    git("add", "-A")
    git("commit", "-q", "-m", "c1")
    (repo / "f.txt").write_text("v2\n")
    git("add", "-A")
    git("commit", "-q", "-m", "c2")  # main is here
    main_tip = _git("rev-parse", "main", cwd=str(repo))
    # Diverge from c1, not from main: a commit main cannot be an ancestor of.
    git("checkout", "-q", "--detach", "HEAD~")
    (repo / "other.txt").write_text("parallel work\n")
    git("add", "-A")
    git("commit", "-q", "-m", "parallel")
    parallel_sha = _git("rev-parse", "HEAD", cwd=str(repo))
    git("checkout", "-q", "main")

    node = FusionMergeBackNode()
    with pytest.raises(FusionMergeBackFailed, match="moved during merge-back"):
        node._fast_forward_target_branch(
            FusionMergeBackIn(proposal_id="p", target_branch="main", repo_path=str(repo)),
            parallel_sha,
        )
    # The branch was not moved.
    assert _git("rev-parse", "main", cwd=str(repo)) == main_tip


def test_fast_forward_update_ref_failure_raises(tmp_path, monkeypatch) -> None:
    """A refused ref update fails the fast-forward instead of lying about it."""

    import maistro.graph.nodes.fusion_merge_back as fusion_merge_back

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "fusion@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Fusion Test"], cwd=repo, check=True)
    (repo / "f.txt").write_text("v1\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "c1"], cwd=repo, check=True, capture_output=True)
    c1_sha = _git("rev-parse", "main", cwd=str(repo))
    # A descendant of main: the ancestor check passes, only the ref write fails.
    subprocess.run(["git", "checkout", "-q", "-b", "ahead"], cwd=repo, check=True)
    (repo / "f.txt").write_text("v2\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "c2"], cwd=repo, check=True, capture_output=True)
    ahead_sha = _git("rev-parse", "ahead", cwd=str(repo))
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    real_run = fusion_merge_back.subprocess.run

    def refusing_update_ref(cmd, **kwargs):
        if cmd[:2] == ["git", "update-ref"]:
            return subprocess.CompletedProcess(cmd, 1, "", "refusing update")
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(fusion_merge_back.subprocess, "run", refusing_update_ref)

    node = FusionMergeBackNode()
    with pytest.raises(FusionMergeBackFailed, match="failed to fast-forward"):
        node._fast_forward_target_branch(
            FusionMergeBackIn(proposal_id="p", target_branch="main", repo_path=str(repo)),
            ahead_sha,
        )
    # main did not move.
    assert _git("rev-parse", "main", cwd=str(repo)) == c1_sha


async def test_commit_merge_failure_raises_with_its_cause(tmp_path, monkeypatch) -> None:
    """A git commit failure during merge-back names the git error as the cause."""

    import maistro.graph.nodes.fusion_merge_back as fusion_merge_back

    real_run = fusion_merge_back.subprocess.run

    def failing_commit(cmd, **kwargs):
        if cmd[:2] == ["git", "commit"]:
            raise subprocess.CalledProcessError(1, "git commit")
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(fusion_merge_back.subprocess, "run", failing_commit)

    node = FusionMergeBackNode()
    with pytest.raises(FusionMergeBackFailed, match="Failed to commit merge") as exc:
        await node._commit_merge(str(tmp_path), merged=1)

    assert isinstance(exc.value.__cause__, subprocess.CalledProcessError)


async def test_non_merged_statuses_are_counted_not_dropped(tmp_path) -> None:
    """Every MergeResult status a file can carry is surfaced in the counts, so
    a surface can show skipped or errored files instead of hiding them."""

    node = FusionMergeBackNode()

    def per_file(file_path: str, hunks, worktree_path: str):
        status = "skipped" if file_path == "skipped.py" else "error"
        from maistro.graph.nodes.fusion_merge_back import MergeResult

        return MergeResult(file_path=file_path, status=status, error="injected")

    node._apply_hunks_to_file = per_file  # type: ignore[method-assign]

    results, merged, conflicted, skipped, errored = node._apply_hunks_to_files(
        {"skipped.py": [{}], "broken.py": [{}]}, str(tmp_path)
    )

    assert merged == 0 and conflicted == 0
    assert skipped == 1 and errored == 1
    assert [r.status for r in results] == ["skipped", "error"]


def test_child_node_resolver_prefers_the_callers_resolver() -> None:
    """The container's node resolver owns child-node construction; the bare
    fallback exists only for callers with none."""

    def container_resolver(node_id, graph):  # pragma: no cover - identity probe
        raise AssertionError("not called here")

    node = FusionMergeBackNode(node_resolver=container_resolver)
    assert node._child_node_resolver() is container_resolver


def test_merge_back_out_rebuild_walks_node_runs_and_fails_closed() -> None:
    """The child record's accepted merge-back outcome is the parent's output.

    Non-merge-back node runs are skipped, an unfinished merge-back NodeRun is
    skipped, and a record with no completed outcome fails rather than
    inventing one.
    """

    from types import SimpleNamespace

    from maistro.runs.model import RunStatus

    node = FusionMergeBackNode()
    completed_payload = {
        "merge_results": [{"file_path": "src/x.py", "status": "merged", "hunks_applied": 1}],
        "merged_files": 1,
    }
    record = SimpleNamespace(
        node_runs=[
            SimpleNamespace(node_id="not_merge_back", status=RunStatus.COMPLETED, result=None),
            SimpleNamespace(node_id="merge_back_apply", status=RunStatus.FAILED, result=None),
            SimpleNamespace(
                node_id="merge_back_apply",
                status=RunStatus.COMPLETED,
                result=completed_payload,
            ),
        ]
    )

    out = node._merge_back_out_from_record(record, child_run_id="child-1")
    assert out.child_run_id == "child-1"
    assert out.merged_files == 1

    with pytest.raises(FusionMergeBackFailed, match="without a merge-back outcome"):
        node._merge_back_out_from_record(
            SimpleNamespace(
                node_runs=[
                    SimpleNamespace(
                        node_id="merge_back_apply", status=RunStatus.FAILED, result=None
                    )
                ]
            ),
            child_run_id="child-2",
        )


async def test_no_admitted_child_run_applies_inline(tmp_path) -> None:
    """A durable store with no canonical spine cannot walk a child Run: the
    merge applies inline rather than walking an orphan run nobody recorded."""

    from maistro.graph.durable_runs import InMemoryDurableRunStore

    repo = _git_repo(tmp_path)
    _git("branch", "feature/fusion", cwd=repo)

    node = FusionMergeBackNode(run_store=InMemoryDurableRunStore())
    result = await node.run(
        FusionMergeBackIn(
            proposal_id="fusion-prop-1",
            accepted_hunks=_WHOLE_FILE_HUNKS,
            target_branch="feature/fusion",
            repo_path=repo,
        ).model_dump(),
        _ctx(),
    )
    assert result.status == "completed"
    out = result.output
    assert out.child_run_id is None
    assert out.merged_files == 1
    assert "line3-changed" in _git("show", "feature/fusion:src/x.py", cwd=repo)


async def test_child_run_failure_raises_with_the_child_run_id(tmp_path, monkeypatch) -> None:
    """A walker that dies mid-child-run re-raises with the child Run stamped.

    The walker seam is patched here because the wrapping contract — the raised
    failure carries the child Run's identity — is the node's own, and the
    real walker's crash paths are exercised in test_fusion_crash_recovery.py.
    """

    import maistro.graph.durable_runs as durable_runs
    from maistro.graph.durable_runs import InMemoryDurableRunStore

    async def exploding_walker(*args, **kwargs):
        raise FusionMergeBackFailed("child died mid-walk", child_run_id="")

    monkeypatch.setattr(durable_runs, "run_durable_graph", exploding_walker)

    repo = _git_repo(tmp_path)
    _git("branch", "feature/fusion", cwd=repo)
    store, project_id, parent_run_id, node_run_id = await _store_with_project()
    node = FusionMergeBackNode(
        run_store=InMemoryDurableRunStore(),
        canonical_run_store=store,
    )

    with pytest.raises(FusionMergeBackFailed, match="child died mid-walk") as exc:
        await node._execute(
            FusionMergeBackIn(
                proposal_id="fusion-prop-1",
                accepted_hunks=_WHOLE_FILE_HUNKS,
                target_branch="feature/fusion",
                repo_path=repo,
            ),
            _ctx(project_id=project_id, run_id=parent_run_id, node_run_id=node_run_id),
        )

    assert exc.value.child_run_id, "the admitted child Run id is stamped on the failure"
    child = await store.get_run(exc.value.child_run_id)
    assert child is not None and child.parent_run_id == parent_run_id


async def test_child_walk_infrastructure_failure_wraps_with_child_run_id(
    tmp_path, monkeypatch
) -> None:
    """A walker crash that is not a merge-back failure is wrapped, with the
    original error as the cause and the child Run id attached."""

    import maistro.graph.durable_runs as durable_runs
    from maistro.graph.durable_runs import InMemoryDurableRunStore

    async def exploding_walker(*args, **kwargs):
        raise RuntimeError("walk exploded")

    monkeypatch.setattr(durable_runs, "run_durable_graph", exploding_walker)

    repo = _git_repo(tmp_path)
    _git("branch", "feature/fusion", cwd=repo)
    store, project_id, parent_run_id, node_run_id = await _store_with_project()
    node = FusionMergeBackNode(
        run_store=InMemoryDurableRunStore(),
        canonical_run_store=store,
    )

    with pytest.raises(FusionMergeBackFailed, match="merge-back child Run failed") as exc:
        await node._execute(
            FusionMergeBackIn(
                proposal_id="fusion-prop-1",
                accepted_hunks=_WHOLE_FILE_HUNKS,
                target_branch="feature/fusion",
                repo_path=repo,
            ),
            _ctx(project_id=project_id, run_id=parent_run_id, node_run_id=node_run_id),
        )

    assert "walk exploded" in str(exc.value)
    assert isinstance(exc.value.__cause__, RuntimeError)
    assert exc.value.child_run_id


async def test_failed_child_run_raises_with_its_recorded_error(tmp_path) -> None:
    """A merge-back child Run the walker terminalized as FAILED surfaces its
    recorded error; the child Run stays FAILED on the spine."""

    repo = _git_repo(tmp_path)
    # The child's merge cannot even resolve its worktree: no such branch.
    store, project_id, parent_run_id, node_run_id = await _store_with_project()
    node = FusionMergeBackNode(
        run_store=InMemoryDurableRunStore(),
        canonical_run_store=store,
    )

    with pytest.raises(FusionMergeBackFailed) as exc:
        await node._execute(
            FusionMergeBackIn(
                proposal_id="fusion-prop-1",
                accepted_hunks=_WHOLE_FILE_HUNKS,
                target_branch="ghost-branch",
                repo_path=repo,
            ),
            _ctx(project_id=project_id, run_id=parent_run_id, node_run_id=node_run_id),
        )

    assert exc.value.child_run_id
    child = await store.get_run(exc.value.child_run_id)
    assert child is not None
    assert child.status is RunStatus.FAILED
    assert child.parent_run_id == parent_run_id
    assert "ghost-branch" in str(exc.value)


def test_hunk_path_escaping_the_worktree_is_refused(tmp_path) -> None:
    """A `..` climb in a hunk path writes nothing outside the worktree.

    Accepted hunks come from judged candidates; a work order may never be an
    arbitrary-write primitive. The escaping hunk is refused as an error and
    the filesystem outside the merge worktree is untouched.
    """

    node = FusionMergeBackNode()
    worktree, _ = _worktree_with_file(tmp_path)

    result = node._apply_hunks_to_file(
        "../escaped.txt",
        [{"file_path": "../escaped.txt", "old_content": "", "new_content": "pwned\n"}],
        worktree,
    )

    assert result.status == "error"
    assert result.error is not None and "outside the merge worktree" in result.error
    assert not (tmp_path / "escaped.txt").exists()
    # Nothing was written anywhere by this refused hunk.
    assert not (tmp_path / "wt" / "escaped.txt").exists()


def test_hunk_path_resolving_via_symlink_is_refused(tmp_path) -> None:
    """A symlink inside the worktree that points out is not a write target."""

    node = FusionMergeBackNode()
    worktree, _ = _worktree_with_file(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("original\n")
    (tmp_path / "wt" / "link.txt").symlink_to(outside)

    result = node._apply_hunks_to_file(
        "link.txt",
        [{"file_path": "link.txt", "old_content": "original\n", "new_content": "rewritten\n"}],
        worktree,
    )

    assert result.status == "error"
    assert "outside the merge worktree" in (result.error or "")
    assert outside.read_text() == "original\n"


def test_absolute_hunk_path_is_refused(tmp_path) -> None:
    """An absolute hunk path replaces the join — and is refused for it."""

    node = FusionMergeBackNode()
    worktree, _ = _worktree_with_file(tmp_path)

    result = node._apply_hunks_to_file(
        str(tmp_path / "abs-target.txt"),
        [
            {
                "file_path": str(tmp_path / "abs-target.txt"),
                "old_content": "",
                "new_content": "abs\n",
            }
        ],
        worktree,
    )

    assert result.status == "error"
    assert not (tmp_path / "abs-target.txt").exists()


def test_nested_hunk_path_inside_the_worktree_still_applies(tmp_path) -> None:
    """The containment refusal does not break legitimate nested paths."""

    node = FusionMergeBackNode()
    worktree, _ = _worktree_with_file(tmp_path)

    result = node._apply_hunks_to_file(
        "src/x.py",
        [{"file_path": "src/x.py", "old_content": "line2\n", "new_content": "line2-new\n"}],
        worktree,
    )

    assert result.status == "merged"
    assert result.hunks_applied == 1
    assert (tmp_path / "wt" / "src" / "x.py").read_text() == "line1\nline2-new\nline3\n"
