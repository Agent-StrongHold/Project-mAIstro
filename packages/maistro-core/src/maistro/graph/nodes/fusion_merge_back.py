"""`fusion.merge_back` — Apply accepted hunks to the Project's branch.

This is stage 6 of the Best-of-N fusion contract (#2827). The node takes the human's
per-file/hunk decisions and applies the accepted hunks to the target branch.
A conflict returns to Propose or to the human. Merge-back is itself a canonical Run.
"""

from __future__ import annotations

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
        default=str(FUSION_WORKTREE_ROOT), description="Base path for worktrees"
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
        """Apply hunks to a file using git apply."""
        full_path = Path(worktree_path) / file_path

        if not full_path.exists():
            return MergeResult(
                file_path=file_path,
                status="error",
                error=f"File does not exist: {file_path}",
            )

        # Create a patch file from hunks
        patch_lines = []
        for hunk in hunks:
            old_content = hunk.get("old_content", "")
            new_content = hunk.get("new_content", "")

            # Generate unified diff format
            patch_lines.append(f"--- a/{file_path}")
            patch_lines.append(f"+++ b/{file_path}")

            old_lines = old_content.splitlines(keepends=True)
            new_lines = new_content.splitlines(keepends=True)

            # Simple hunk generation (in production, use difflib)
            patch_lines.append(f"@@ -1,{len(old_lines)} +1,{len(new_lines)} @@")
            for line in old_lines:
                patch_lines.append(f"-{line.rstrip()}")
            for line in new_lines:
                patch_lines.append(f"+{line.rstrip()}")

        if not patch_lines:
            return MergeResult(file_path=file_path, status="skipped")

        patch_content = "\n".join(patch_lines) + "\n"

        # Write patch to temp file and apply
        with tempfile.NamedTemporaryFile(mode="w", suffix=".patch", delete=False) as f:
            f.write(patch_content)
            patch_file = f.name

        try:
            result = subprocess.run(
                ["git", "apply", "--check", patch_file],
                capture_output=True,
                text=True,
                cwd=worktree_path,
            )

            if result.returncode != 0:
                # Check if it's a conflict
                if "does not apply" in result.stderr or "patch does not apply" in result.stderr:
                    return MergeResult(
                        file_path=file_path,
                        status="conflict",
                        error=result.stderr.strip(),
                    )
                return MergeResult(
                    file_path=file_path,
                    status="error",
                    error=result.stderr.strip(),
                )

            # Apply the patch
            result = subprocess.run(
                ["git", "apply", patch_file],
                capture_output=True,
                text=True,
                cwd=worktree_path,
            )

            if result.returncode != 0:
                return MergeResult(
                    file_path=file_path,
                    status="error",
                    error=result.stderr.strip(),
                )

            hunks_applied = len(hunks)
            return MergeResult(
                file_path=file_path,
                status="merged",
                hunks_applied=hunks_applied,
            )

        finally:
            Path(patch_file).unlink(missing_ok=True)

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

    def _apply_hunks_to_files(
        self, file_hunks: dict[str, list[dict[str, Any]]], worktree_path: str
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
    ) -> str | None:
        """Record the merge-back as a canonical child Run on the spine (stage 6).

        The merge-back work is applied here, but the Run that owns it is a
        first-class child of the fusion Run: admitted before the apply with
        the full merge plan in its provenance, then transitioned to its
        terminal state with the outcome. Without a canonical run store there
        is no spine to record on and the node degrades to applying directly.
        """

        if self._canonical_run_store is None:
            return None

        # Imported lazily (agent_synth_dag / fusion.fan_out precedent):
        # maistro.graph.definitions transitively imports maistro.runs.store,
        # which the eager node sweep must not walk back into.
        from maistro.graph.definitions import Graph, Node
        from maistro.runs.model import RunStatus

        child_graph = Graph(
            workspace_id=str(ctx.workspace_id),
            project_id=str(ctx.project_id),
            name=f"fusion-merge-back-{inputs.proposal_id}",
            nodes=[
                Node(
                    node_id="merge_back_apply",
                    node_type="fusion.merge_back",
                    parameters={
                        "proposal_id": inputs.proposal_id,
                        "target_branch": inputs.target_branch,
                        "conflict_strategy": inputs.conflict_strategy,
                    },
                )
            ],
            metadata={"entry_node": "merge_back_apply"},
        )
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

    async def _execute(self, inputs: FusionMergeBackIn, ctx: NodeContext) -> FusionMergeBackOut:
        worktree_path = inputs.worktree_base_path

        file_hunks = self._group_hunks_by_file(inputs.accepted_hunks)
        child_run_id = await self._admit_merge_back_run(inputs, ctx, file_hunks)

        try:
            merge_results, merged_files, conflicted_files, skipped_files, error_files = (
                self._apply_hunks_to_files(file_hunks, worktree_path)
            )
            self._handle_conflicts(conflicted_files, inputs.conflict_strategy)
            merge_commit_sha = await self._commit_merge(worktree_path, merged_files)
        except FusionMergeBackFailed as exc:
            await self._settle_merge_back_run(child_run_id, error=str(exc))
            # The failure carries the identity of the child Run it failed, so
            # callers can find the terminal record on the spine.
            exc.child_run_id = child_run_id or ""
            raise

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
