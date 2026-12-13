"""`fusion.fan_out` — Spawn N lane child Runs on private worktrees with the same pack and brief.

This is stage 1 of the Best-of-N fusion contract (#2827). The node creates N isolated
worktrees, each with a copy of the pack and brief, and launches a child Run for each
lane. Each child Run executes the same graph (the pack-driven lane graph) independently.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from maistro.graph.nodes import register_node
from maistro.graph.nodes.base import (
    BaseNode,
    NodeContext,
    ReplaySemantics,
)
from maistro.graph.nodes.fusion_paths import FUSION_WORKTREE_ROOT


class FanOutLane(BaseModel):
    """One lane's execution context."""

    lane_id: str
    worktree_path: str
    run_id: str | None = None
    status: str = "pending"
    error: str | None = None


class FusionFanOutIn(BaseModel):
    """Inputs for the fusion fan-out stage."""

    pack_id: str = Field(description="The pack identifier to fan out")
    brief: str = Field(description="The brief/goal for all lanes")
    lane_count: int = Field(default=4, ge=1, le=16, description="Number of lanes (N)")
    total_budget_seconds: int = Field(default=3600, gt=0, description="Total budget for all lanes")
    worktree_base_path: str = Field(
        default=str(FUSION_WORKTREE_ROOT), description="Base path for isolated worktrees"
    )
    lane_graph_id: str = Field(
        default="", description="Graph ID for the lane graph (pack-driven lane graph)"
    )


class FusionFanOutOut(BaseModel):
    """Output from the fusion fan-out stage."""

    lanes: list[FanOutLane] = Field(default_factory=list)


class FusionFanOutFailed(RuntimeError):
    """Fan-out failed to launch required lanes."""

    def __init__(self, reason: str, *, lanes_launched: int = 0) -> None:
        self.reason = reason
        self.lanes_launched = lanes_launched
        super().__init__(f"fan_out: {reason} (launched {lanes_launched} lanes)")


@register_node
class FusionFanOutNode(BaseNode[FusionFanOutIn, FusionFanOutOut]):
    kind: ClassVar[str] = "fusion.fan_out"
    kind_category: ClassVar = "composite"
    input_schema: ClassVar[type[BaseModel]] = FusionFanOutIn
    output_schema: ClassVar[type[BaseModel]] = FusionFanOutOut
    cost_hint: ClassVar[float] = 5.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.NON_RETRYABLE
    external_io: ClassVar[bool] = True
    display_name: ClassVar[str] = "Fusion: Fan-out Lanes"
    description: ClassVar[str] = (
        "Spawn N lane child Runs on private worktrees with the same pack and brief. "
        "Each lane runs independently before test and judge stages."
    )

    # Required: durable run store for child runs, canonical run store for admission
    required_authorities: ClassVar[Mapping[str, str]] = {
        "run_store": "graph_run_store",
        "canonical_run_store": "run_store",
    }
    optional_authorities: ClassVar[Mapping[str, str]] = {
        "node_resolver": "node_resolver",
        "template_store": "graph_template_store",
    }

    def __init__(
        self,
        *,
        run_store: Any = None,
        canonical_run_store: Any = None,
        node_resolver: Any = None,
        template_store: Any = None,
    ) -> None:
        self._run_store = run_store
        self._canonical_run_store = canonical_run_store
        self._node_resolver = node_resolver
        self._template_store = template_store
        self._runtime = None

    def _create_worktree(self, base_path: str, lane_id: str) -> str:
        """Create an isolated git worktree for a lane."""
        worktree_path = os.path.join(base_path, lane_id)
        os.makedirs(base_path, exist_ok=True)

        # Create worktree from current HEAD
        result = subprocess.run(
            ["git", "worktree", "add", "--detach", worktree_path, "HEAD"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
        )
        if result.returncode != 0:
            # Worktree might already exist, try to remove and recreate
            if "already exists" in result.stderr or "locked" in result.stderr:
                shutil.rmtree(worktree_path, ignore_errors=True)
                subprocess.run(
                    ["git", "worktree", "remove", "--force", worktree_path],
                    capture_output=True,
                    cwd=os.getcwd(),
                )
                result = subprocess.run(
                    ["git", "worktree", "add", "--detach", worktree_path, "HEAD"],
                    capture_output=True,
                    text=True,
                    cwd=os.getcwd(),
                )
            if result.returncode != 0:
                raise RuntimeError(f"Failed to create worktree {worktree_path}: {result.stderr}")

        return worktree_path

    async def _launch_lane(
        self,
        lane_id: str,
        worktree_path: str,
        pack_id: str,
        brief: str,
        lane_graph_id: str,
        ctx: NodeContext,
    ) -> FanOutLane:
        """Launch a single lane as a child Run."""
        # Imported lazily (agent_synth_dag precedent): maistro.graph.durable_runs
        # transitively imports maistro.runs.store, which imports
        # maistro.graph.definitions — a top-level import here would close a
        # cycle the eager node sweep walks straight into.
        from maistro.graph.definitions import Graph, Node
        from maistro.graph.durable_runs import run_durable_graph

        lane_graph: Graph
        if lane_graph_id:
            # Pack-driven lane graph: resolve the registered GraphTemplate by id
            # and instantiate a fresh lane graph per lane (fresh node identities,
            # so N lanes never share executor state).
            if self._template_store is None:
                raise RuntimeError(
                    f"lane_graph_id={lane_graph_id!r} provided but no "
                    "graph_template_store authority is wired for fusion.fan_out"
                )
            template = await self._template_store.get(lane_graph_id)
            if template is None:
                raise RuntimeError(
                    f"Lane graph template {lane_graph_id!r} not found "
                    f"for workspace {ctx.workspace_id}"
                )
            lane_graph = template.instantiate(
                project_id=str(ctx.project_id),
                name=f"fusion-lane-{lane_id}",
            )
        else:
            # Default fallback: a minimal graph representing the lane work.
            lane_graph = Graph(
                workspace_id=str(ctx.workspace_id),
                project_id=str(ctx.project_id),
                name=f"fusion-lane-{lane_id}",
                nodes=[
                    Node(
                        node_id="lane_work",
                        node_type="agent.spawn_harness",  # Placeholder for actual lane work
                        parameters={
                            "pack_id": pack_id,
                            "brief": brief,
                            "lane_id": lane_id,
                            "worktree_path": worktree_path,
                        },
                    )
                ],
                metadata={"entry_node": "lane_work"},
            )

        # Admit child run on canonical spine
        child_run_id = None
        if self._canonical_run_store is not None:
            from maistro.graph.durable_runs.launch import durable_graph_launch_provenance
            from maistro.runs.model import RunStatus

            admitted = await self._canonical_run_store.create_run(
                lane_graph,
                parent_run_id=ctx.run_id,
                parent_node_run_id=ctx.node_run_id or None,
                actor_principal_id=ctx.user_id,
                provenance={
                    "admission_source": "fusion.fan_out",
                    "pack_id": pack_id,
                    "lane_id": lane_id,
                    "worktree_path": worktree_path,
                    **durable_graph_launch_provenance(
                        blackboard_metadata={
                            "fusion_lane_id": lane_id,
                            "fusion_pack_id": pack_id,
                            "fusion_worktree_path": worktree_path,
                        }
                    ),
                },
                initial_status=RunStatus.QUEUED,
            )
            child_run_id = admitted.run_id

        # Execute the child run
        if self._run_store is not None:
            try:
                child_record = await run_durable_graph(
                    lane_graph,
                    store=self._run_store,
                    node_resolver=self._node_resolver
                    or (
                        lambda node_id, graph: __import__(
                            "maistro.graph.nodes", fromlist=["get_node"]
                        ).get_node("agent.spawn_harness")()
                    ),
                    actor_principal_id=ctx.user_id,
                    run_id=child_run_id,
                    runtime=self._runtime,
                    run_store=self._canonical_run_store,
                    parent_run_id=ctx.run_id,
                    parent_node_run_id=ctx.node_run_id or None,
                    provenance={
                        "admission_source": "fusion.fan_out",
                        "pack_id": pack_id,
                        "lane_id": lane_id,
                        "worktree_path": worktree_path,
                    },
                    blackboard_metadata={
                        "fusion_lane_id": lane_id,
                        "fusion_pack_id": pack_id,
                        "fusion_worktree_path": worktree_path,
                    },
                )
                return FanOutLane(
                    lane_id=lane_id,
                    worktree_path=worktree_path,
                    run_id=child_record.run.run_id,
                    status=child_record.run.status.value,
                )
            except Exception as exc:
                return FanOutLane(
                    lane_id=lane_id,
                    worktree_path=worktree_path,
                    run_id=child_run_id,
                    status="failed",
                    error=str(exc),
                )

        return FanOutLane(
            lane_id=lane_id,
            worktree_path=worktree_path,
            run_id=child_run_id,
            status="admitted",
        )

    async def _execute(self, inputs: FusionFanOutIn, ctx: NodeContext) -> FusionFanOutOut:
        lanes: list[FanOutLane] = []
        launched = 0

        for i in range(inputs.lane_count):
            lane_id = f"lane-{i:03d}-{uuid.uuid4().hex[:8]}"
            try:
                worktree_path = self._create_worktree(inputs.worktree_base_path, lane_id)
                lane = await self._launch_lane(
                    lane_id=lane_id,
                    worktree_path=worktree_path,
                    pack_id=inputs.pack_id,
                    brief=inputs.brief,
                    lane_graph_id=inputs.lane_graph_id,
                    ctx=ctx,
                )
                lanes.append(lane)
                if lane.run_id is not None:
                    launched += 1
            except Exception as exc:
                lanes.append(
                    FanOutLane(
                        lane_id=lane_id,
                        worktree_path="",
                        status="failed",
                        error=str(exc),
                    )
                )

        if launched == 0:
            raise FusionFanOutFailed("No lanes launched successfully", lanes_launched=0)

        return FusionFanOutOut(lanes=lanes)
