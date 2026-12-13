"""`fusion.merge_back` — Apply accepted hunks to the Project's branch.

This is stage 6 of the Best-of-N fusion contract (#2827). The node takes the human's
per-file/hunk decisions and applies the accepted hunks to the target branch.
A conflict returns to Propose or to the human. Merge-back is itself a canonical Run.

Production shape: the merge work is applied to a throwaway git worktree created
from the *target branch* (`git worktree add --detach <tmp> <target_branch>`),
not to whatever directory `worktree_base_path` happens to name — that input is
an override for a caller that already holds a checked-out worktree (the lane
worktrees). After the accepted hunks are committed in the throwaway worktree,
the target branch is fast-forwarded to the merge commit with a compare-and-swap
`git update-ref`, so a branch that moved mid-merge surfaces as a conflict
instead of a lost update.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from maistro.graph.nodes import register_node
from maistro.graph.nodes.base import (
    BaseNode,
    NodeContext,
    ReplaySemantics,
)
from maistro.graph.nodes.fusion_paths import FUSION_WORKTREE_ROOT


class MergeResult(BaseModel):
    """Result of merging one file."""

    file_path: str
    status: Literal["merged", "conflict", "skipped", "error"]
    hunks_applied: int = 0
    error: str | None = None


class FusionMergeBackIn(BaseModel):
    """Inputs for the fusion merge-back stage."""

    proposal_id: str = Field(description="Proposal identifier")
    accepted_hunks: list[dict[str, Any]] = Field(
        default_factory=list, description="Accepted hunks from decide stage"
    )
    target_branch: str = Field(default="main", description="Target branch for merge")
    conflict_strategy: Literal["return_to_propose", "return_to_human", "abort"] = Field(
        default="return_to_propose", description="How to handle merge conflicts"
    )
    worktree_base_path: str = Field(
        default=str(FUSION_WORKTREE_ROOT),
        description=(
            "Explicit worktree to merge into. Only honored when it is an actual "
            "git checkout; otherwise the merge worktree is resolved from "
            "target_branch instead, so the default never points the merge at a "
            "non-repository scratch directory."
        ),
    )
    repo_path: str = Field(
        default="",
        description=(
            "The Project's repository the merge worktree is resolved from. "
            "Empty means the current working repository."
        ),
    )
    record_child_run: bool = Field(
        default=True,
        description=(
            "Admit and execute the merge-back as a canonical child Run. The "
            "merge-back child graph sets this False so the canonical Run owns "
            "exactly one walker execution."
        ),
    )


class FusionMergeBackOut(BaseModel):
    """Output from the fusion merge-back stage."""

    merge_results: list[MergeResult] = Field(default_factory=list)
    merged_files: int = 0
    conflicted_files: int = 0
    skipped_files: int = 0
    error_files: int = 0
    merge_commit_sha: str | None = None
    child_run_id: str | None = None


class FusionMergeBackFailed(RuntimeError):
    """Merge-back failed."""

    def __init__(self, reason: str, *, child_run_id: str = "") -> None:
        self.child_run_id = child_run_id
        super().__init__(f"fusion.merge_back: {reason}")


@register_node
class FusionMergeBackNode(BaseNode[FusionMergeBackIn, FusionMergeBackOut]):
    kind: ClassVar[str] = "fusion.merge_back"
    kind_category: ClassVar = "composite"
    input_schema: ClassVar[type[BaseModel]] = FusionMergeBackIn
    output_schema: ClassVar[type[BaseModel]] = FusionMergeBackOut
    cost_hint: ClassVar[float] = 3.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.NON_RETRYABLE
    external_io: ClassVar[bool] = True
    display_name: ClassVar[str] = "Fusion: Merge Back"
    description: ClassVar[str] = (
        "Apply accepted hunks to the Project's branch as a canonical Run. "
        "Conflicts return to Propose or human. Merge-back is itself a canonical Run."
    )

    # Required: durable run store for merge-back run, canonical run store for admission
    required_authorities: ClassVar[Mapping[str, str]] = {
        "run_store": "graph_run_store",
        "canonical_run_store": "run_store",
    }
    optional_authorities: ClassVar[Mapping[str, str]] = {
        "node_resolver": "node_resolver",
    }

    def __init__(
        self,
        *,
        run_store: Any = None,
        canonical_run_store: Any = None,
        node_resolver: Any = None,
    ) -> None:
        self._run_store = run_store
        self._canonical_run_store = canonical_run_store
        self._node_resolver = node_resolver
        self._runtime = None

    def _apply_hunks_to_file(
        self,
        file_path: str,
        hunks: list[dict[str, Any]],
        worktree_path: str,
    ) -> MergeResult:
        """Apply hunks to one file by line-anchored content replacement.

        A hunk carries its own old/new content, so it applies iff its old
        content matches exactly one contiguous block of lines in the current
        file. A hunk whose path does not stay inside the merge worktree — an
        absolute path, a ``..`` climb, or a symlink that resolves out — is
        refused without touching the filesystem: accepted hunks come from
        judged candidates, and a work order may never be an arbitrary-write
        primitive.
        """
        worktree_root = Path(worktree_path).resolve()
        candidate_path = Path(worktree_path) / file_path
        full_path = candidate_path.resolve()
        if not full_path.is_relative_to(worktree_root):
            return MergeResult(
                file_path=file_path,
                status="error",
                error=(f"refused: hunk path {file_path!r} resolves outside the merge worktree"),
            )

        if full_path.exists():
            current_lines = full_path.read_text().splitlines(keepends=True)
        else:
            current_lines = []

        applied = self._apply_hunks_to_lines(
            file_path, hunks, current_lines, file_exists=full_path.exists()
        )
        if isinstance(applied, MergeResult):
            return applied
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text("".join(applied))
        hunks_applied = len(hunks)
        return MergeResult(
            file_path=file_path,
            status="merged",
            hunks_applied=hunks_applied,
        )

    def _apply_hunks_to_lines(
        self,
        file_path: str,
        hunks: list[dict[str, Any]],
        current_lines: list[str],
        *,
        file_exists: bool,
    ) -> list[str] | MergeResult:
        """Apply hunks sequentially to the file's lines (or refuse one).

        Zero matches (or a file that does not exist) is a conflict, and more
        than one match is refused as ambiguous rather than guessed at. A hunk
        with empty old content is a new-file hunk: it creates the file and
        conflicts if the file already has content.
        """
        for hunk in hunks:
            old_content = str(hunk.get("old_content", ""))
            new_content = str(hunk.get("new_content", ""))
            old_lines = old_content.splitlines(keepends=True)
            new_lines = new_content.splitlines(keepends=True)

            if not old_lines:
                if current_lines:
                    return MergeResult(
                        file_path=file_path,
                        status="conflict",
                        error=f"new-file hunk for {file_path} but the file already has content",
                    )
                current_lines = list(new_lines)
                continue

            matches = [
                start
                for start in range(len(current_lines) - len(old_lines) + 1)
                if current_lines[start : start + len(old_lines)] == old_lines
            ]
            if not matches:
                return MergeResult(
                    file_path=file_path,
                    status="conflict",
                    error=(
                        f"hunk does not apply to {file_path}: its old content "
                        "matches no line block in the current file"
                        + ("" if file_exists else " (file does not exist)")
                    ),
                )
            if len(matches) > 1:
                return MergeResult(
                    file_path=file_path,
                    status="conflict",
                    error=(
                        f"hunk for {file_path} matches {len(matches)} line blocks; "
                        "refusing an ambiguous application"
                    ),
                )

            start = matches[0]
            current_lines = (
                current_lines[:start] + new_lines + current_lines[start + len(old_lines) :]
            )

        return current_lines

    def _group_hunks_by_file(
        self, accepted_hunks: list[dict[str, Any]]
    ) -> dict[str, list[dict[str, Any]]]:
        """Group accepted hunks by file path."""
        file_hunks: dict[str, list[dict[str, Any]]] = {}
        for hunk in accepted_hunks:
            file_path = hunk.get("file_path", "")
            if file_path:
                file_hunks.setdefault(file_path, []).append(hunk)
        return file_hunks

    def _is_git_checkout(self, path: str) -> bool:
        """Whether `path` is an existing git working tree."""
        if not path or not Path(path).is_dir():
            return False
        result = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            cwd=path,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"

    def _resolve_merge_worktree(self, inputs: FusionMergeBackIn) -> tuple[str, bool]:
        """Resolve the worktree the merge is applied in.

        Returns `(worktree_path, resolved_from_branch)`. An explicit
        `worktree_base_path` that is an actual git checkout is honored as the
        merge target; anything else — including the non-repository default
        scratch root — is ignored, and a throwaway worktree is created from
        the target branch of the Project's repository instead.
        """
        override = inputs.worktree_base_path
        if override and self._is_git_checkout(override):
            return override, False

        repo_path = inputs.repo_path or os.getcwd()
        base = Path(tempfile.mkdtemp(prefix="fusion-merge-"))
        worktree_path = str(base / "merge")
        result = subprocess.run(
            ["git", "worktree", "add", "--detach", worktree_path, inputs.target_branch],
            capture_output=True,
            text=True,
            cwd=repo_path,
        )
        if result.returncode != 0:
            shutil.rmtree(base, ignore_errors=True)
            raise FusionMergeBackFailed(
                f"failed to resolve a merge worktree from target branch "
                f"{inputs.target_branch!r} in {repo_path}: {result.stderr.strip()}"
            )
        return worktree_path, True

    def _fast_forward_target_branch(self, inputs: FusionMergeBackIn, merge_commit_sha: str) -> None:
        """Fast-forward the target branch to the merge commit (compare-and-swap).

        The merge commit's parent is the branch tip the worktree was created
        from, so the move is a fast-forward unless the branch moved while the
        merge was being applied — which is a conflict, not a lost update.
        """
        repo_path = inputs.repo_path or os.getcwd()
        branch_ref = f"refs/heads/{inputs.target_branch}"

        current = subprocess.run(
            ["git", "rev-parse", inputs.target_branch],
            capture_output=True,
            text=True,
            cwd=repo_path,
        )
        if current.returncode != 0:
            raise FusionMergeBackFailed(
                f"target branch {inputs.target_branch!r} is no longer resolvable: "
                f"{current.stderr.strip()}"
            )
        old_sha = current.stdout.strip()
        if old_sha == merge_commit_sha:
            return

        ancestor = subprocess.run(
            ["git", "merge-base", "--is-ancestor", old_sha, merge_commit_sha],
            capture_output=True,
            text=True,
            cwd=repo_path,
        )
        if ancestor.returncode != 0:
            raise FusionMergeBackFailed(
                f"target branch {inputs.target_branch!r} moved during merge-back (non-fast-forward)"
            )

        update = subprocess.run(
            ["git", "update-ref", branch_ref, merge_commit_sha, old_sha],
            capture_output=True,
            text=True,
            cwd=repo_path,
        )
        if update.returncode != 0:
            raise FusionMergeBackFailed(
                f"failed to fast-forward {branch_ref} to {merge_commit_sha}: "
                f"{update.stderr.strip()}"
            )

    def _cleanup_worktree(self, repo_path: str, worktree_path: str) -> None:
        """Best-effort removal of the throwaway merge worktree.

        Cleanup failure is never allowed to mask the merge outcome: the commit
        is already reachable from the target branch at this point.
        """
        subprocess.run(
            ["git", "worktree", "remove", "--force", worktree_path],
            capture_output=True,
            cwd=repo_path,
        )
        shutil.rmtree(Path(worktree_path).parent, ignore_errors=True)

    def _merge_back_child_graph(self, inputs: FusionMergeBackIn, ctx: NodeContext) -> Any:
        """The child graph the merge-back Run owns: one merge-back apply node.

        The child carries the full merge plan in its node parameters (it is
        the work order the canonical walker executes) and `record_child_run`
        False, so the child Run is walked exactly once with no grandchild.
        """
        from maistro.graph.definitions import Graph, Node

        return Graph(
            workspace_id=str(ctx.workspace_id),
            project_id=str(ctx.project_id),
            name=f"fusion-merge-back-{inputs.proposal_id}",
            nodes=[
                Node(
                    node_id="merge_back_apply",
                    node_type="fusion.merge_back",
                    parameters={
                        "proposal_id": inputs.proposal_id,
                        "accepted_hunks": inputs.accepted_hunks,
                        "target_branch": inputs.target_branch,
                        "conflict_strategy": inputs.conflict_strategy,
                        "repo_path": inputs.repo_path,
                        "record_child_run": False,
                    },
                )
            ],
            metadata={"entry_node": "merge_back_apply"},
        )

    def _apply_hunks_to_files(
        self, file_hunks: Mapping[str, list[dict[str, Any]]], worktree_path: str
    ) -> tuple[list[MergeResult], int, int, int, int]:
        """Apply hunks to files and return results with counts."""
        merge_results = []
        merged = 0
        conflicted = 0
        skipped = 0
        errored = 0

        for file_path, hunks in file_hunks.items():
            result = self._apply_hunks_to_file(file_path, hunks, worktree_path)
            merge_results.append(result)

            if result.status == "merged":
                merged += 1
            elif result.status == "conflict":
                conflicted += 1
            elif result.status == "skipped":
                skipped += 1
            else:
                errored += 1

        return merge_results, merged, conflicted, skipped, errored

    def _handle_conflicts(self, conflicted: int, strategy: str) -> None:
        """Handle conflicts based on strategy, raising if needed."""
        if conflicted == 0:
            return
        messages = {
            "return_to_propose": f"{conflicted} file(s) had merge conflicts; returning to propose stage",
            "return_to_human": f"{conflicted} file(s) had merge conflicts; returning to human for resolution",
            "abort": f"{conflicted} file(s) had merge conflicts; aborting merge",
        }
        raise FusionMergeBackFailed(
            messages.get(strategy, f"{conflicted} file(s) had merge conflicts")
        )

    async def _commit_merge(self, worktree_path: str, merged: int) -> str | None:
        """Commit the merge if there are changes, return commit SHA."""
        if merged == 0:
            return None
        try:
            subprocess.run(
                ["git", "add", "-A"],
                capture_output=True,
                cwd=worktree_path,
                check=True,
            )
            commit_msg = f"fusion: merge proposal {merged} file(s)"
            subprocess.run(
                ["git", "commit", "-m", commit_msg],
                capture_output=True,
                cwd=worktree_path,
                check=True,
            )
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                cwd=worktree_path,
                check=True,
            )
            return result.stdout.strip()
        except subprocess.CalledProcessError as exc:
            raise FusionMergeBackFailed(f"Failed to commit merge: {exc}") from exc

    async def _admit_merge_back_run(
        self,
        inputs: FusionMergeBackIn,
        ctx: NodeContext,
        file_hunks: Mapping[str, list[dict[str, Any]]],
        child_graph: Any,
    ) -> str | None:
        """Record the merge-back as a canonical child Run on the spine (stage 6).

        The Run is admitted before any merge work starts, with the full merge
        plan in its provenance; the canonical walker then owns its execution
        and terminal state. Without a canonical run store there is no spine to
        record on and the node degrades to applying directly.
        """

        if self._canonical_run_store is None or not inputs.record_child_run:
            return None

        from maistro.runs.model import RunStatus

        admitted = await self._canonical_run_store.create_run(
            child_graph,
            parent_run_id=ctx.run_id,
            parent_node_run_id=ctx.node_run_id or None,
            actor_principal_id=ctx.user_id,
            provenance={
                "admission_source": "fusion.merge_back",
                "proposal_id": inputs.proposal_id,
                "target_branch": inputs.target_branch,
                "conflict_strategy": inputs.conflict_strategy,
                "files": sorted(file_hunks),
                "hunk_count": sum(len(hunks) for hunks in file_hunks.values()),
            },
            initial_status=RunStatus.QUEUED,
        )
        return str(admitted.run_id)

    async def _settle_merge_back_run(
        self,
        child_run_id: str | None,
        *,
        result: Mapping[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        """Transition the merge-back child Run to its terminal state."""

        if child_run_id is None or self._canonical_run_store is None:
            return

        from maistro.runs.model import RunStatus

        # The run lifecycle requires the RUNNING hop before any terminal state
        # (RUN_TRANSITIONS: queued -> running -> completed/failed).
        await self._canonical_run_store.transition_run(child_run_id, RunStatus.RUNNING)
        if error is None:
            await self._canonical_run_store.transition_run(
                child_run_id, RunStatus.COMPLETED, result=dict(result or {})
            )
        else:
            await self._canonical_run_store.transition_run(
                child_run_id, RunStatus.FAILED, error=error
            )

    def _child_node_resolver(self) -> Any:
        """The node resolver for the merge-back child Run.

        The caller-provided resolver (the container's) is preferred; the
        fallback constructs a bare merge-back node. Either way the child's
        own inputs carry `record_child_run: False`, so the child Run is the
        leaf of the merge-back execution — no grandchild Run.
        """
        if self._node_resolver is not None:
            return self._node_resolver

        def resolve(node_id: str, graph: Any) -> FusionMergeBackNode:
            return FusionMergeBackNode()

        return resolve

    def _merge_back_out_from_record(self, record: Any, child_run_id: str) -> FusionMergeBackOut:
        """Rebuild the merge-back output from the child Run's accepted outcome."""
        from maistro.runs.model import RunStatus

        for node_run in record.node_runs:
            if node_run.node_id != "merge_back_apply":
                continue
            if node_run.status is not RunStatus.COMPLETED or node_run.result is None:
                continue
            payload = dict(node_run.result)
            # The child ran without its own canonical store, so its own output
            # names no child Run; the parent's admitted child Run is the
            # identity a caller follows on the spine.
            payload["child_run_id"] = child_run_id
            return FusionMergeBackOut.model_validate(payload)
        raise FusionMergeBackFailed(
            "merge-back child Run completed without a merge-back outcome",
            child_run_id=child_run_id,
        )

    async def _execute_as_child_run(
        self,
        inputs: FusionMergeBackIn,
        ctx: NodeContext,
        file_hunks: Mapping[str, list[dict[str, Any]]],
    ) -> FusionMergeBackOut:
        """Stage 6 as a canonical Run: admit, then let the walker execute it.

        The child Run is walked by the same durable executor every other Run
        uses, so the merge-back has real NodeRuns/Attempts on the spine
        instead of a hand-settled status.
        """
        from maistro.graph.durable_runs import run_durable_graph
        from maistro.runs.model import RunStatus

        child_graph = self._merge_back_child_graph(inputs, ctx)
        child_run_id = await self._admit_merge_back_run(inputs, ctx, file_hunks, child_graph)
        if child_run_id is None:
            # No canonical spine to carry the child Run: apply inline rather
            # than walking an orphan run nobody recorded.
            return await self._execute_inline(inputs, ctx, file_hunks)

        try:
            record = await run_durable_graph(
                child_graph,
                store=self._run_store,
                node_resolver=self._child_node_resolver(),
                actor_principal_id=ctx.user_id,
                run_id=child_run_id,
                run_store=self._canonical_run_store,
                parent_run_id=ctx.run_id,
                parent_node_run_id=ctx.node_run_id or None,
                provenance={
                    "admission_source": "fusion.merge_back",
                    "proposal_id": inputs.proposal_id,
                    "target_branch": inputs.target_branch,
                },
            )
        except FusionMergeBackFailed as exc:
            exc.child_run_id = exc.child_run_id or child_run_id
            raise
        except Exception as exc:
            raise FusionMergeBackFailed(
                f"merge-back child Run failed: {exc}", child_run_id=child_run_id
            ) from exc

        if record.run.status is RunStatus.FAILED:
            raise FusionMergeBackFailed(
                str(record.run.error or "merge-back child Run failed"),
                child_run_id=child_run_id,
            )
        return self._merge_back_out_from_record(record, child_run_id)

    async def _execute_inline(
        self,
        inputs: FusionMergeBackIn,
        ctx: NodeContext,
        file_hunks: Mapping[str, list[dict[str, Any]]],
    ) -> FusionMergeBackOut:
        """Apply the merge in-process (no durable store wired to walk a child).

        The merge worktree is resolved from the target branch unless an actual
        git checkout was passed explicitly; a branch-resolved worktree is
        fast-forwarded onto the merge commit and then removed.
        """
        worktree_path, resolved_from_branch = self._resolve_merge_worktree(inputs)
        child_run_id = await self._admit_merge_back_run(
            inputs, ctx, file_hunks, self._merge_back_child_graph(inputs, ctx)
        )

        repo_path = inputs.repo_path or os.getcwd()
        try:
            merge_results, merged_files, conflicted_files, skipped_files, error_files = (
                self._apply_hunks_to_files(file_hunks, worktree_path)
            )
            self._handle_conflicts(conflicted_files, inputs.conflict_strategy)
            merge_commit_sha = await self._commit_merge(worktree_path, merged_files)
            if resolved_from_branch and merge_commit_sha is not None:
                self._fast_forward_target_branch(inputs, merge_commit_sha)
        except FusionMergeBackFailed as exc:
            await self._settle_merge_back_run(child_run_id, error=str(exc))
            # The failure carries the identity of the child Run it failed, so
            # callers can find the terminal record on the spine.
            exc.child_run_id = child_run_id or ""
            raise
        finally:
            if resolved_from_branch:
                self._cleanup_worktree(repo_path, worktree_path)

        await self._settle_merge_back_run(
            child_run_id,
            result={
                "merge_commit_sha": merge_commit_sha,
                "merged_files": merged_files,
                "conflicted_files": conflicted_files,
                "skipped_files": skipped_files,
                "error_files": error_files,
            },
        )

        return FusionMergeBackOut(
            merge_results=merge_results,
            merged_files=merged_files,
            conflicted_files=conflicted_files,
            skipped_files=skipped_files,
            error_files=error_files,
            merge_commit_sha=merge_commit_sha,
            child_run_id=child_run_id,
        )

    async def _execute(self, inputs: FusionMergeBackIn, ctx: NodeContext) -> FusionMergeBackOut:
        file_hunks = self._group_hunks_by_file(inputs.accepted_hunks)

        # Stage 6 is a canonical Run when the graph continuation store is wired
        # (the merge-back child Run is walked by the durable executor); the
        # inline path remains for callers with no durable store to walk with.
        if self._run_store is not None and inputs.record_child_run:
            return await self._execute_as_child_run(inputs, ctx, file_hunks)
        return await self._execute_inline(inputs, ctx, file_hunks)
