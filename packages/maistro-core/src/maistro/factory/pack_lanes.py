"""Pack-driven lanes: child Runs that execute Packs inside a Linux Blast Door on a budget ledger.

A **lane** is a delegated child Run (per ADR-062, issue #47) that:
- Executes a domain Pack (from :mod:`maistro.extensions.packs`)
- Runs inside a sandbox with the Linux Blast Door profile (landlock + seccomp, per ADR-093)
- Operates under a budget ledger (tokens, micro-USD, wall-time from Invocation accounting)
- Has permissioned tool calls (every tool call is a canonical Attempt behind a permission decision)

This module defines the lane contract and execution surface. Canonical execution
remains ``Goal -> Graph -> Run -> NodeRun -> Attempt``; the lane is a child Run
spawned through the governed seam, not a competing scheduler.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from maistro.extensions.packs import PackManifest
    from maistro.runs.model import Run
    from maistro.sandbox.protocol import SandboxConfig


class PackLaneState(StrEnum):
    """Durable states of a pack lane's child Run."""

    CREATED = "created"
    ADMITTED = "admitted"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BUDGET_EXHAUSTED = "budget_exhausted"
    QUOTA_STOP = "quota_stop"


class PackLaneError(RuntimeError):
    """Base error for pack lane contract failures."""


class PackLaneBudgetExhausted(PackLaneError):
    """The lane hit its budget ceiling mid-execution."""


class PackLaneQuotaStop(PackLaneError):
    """A fleet-wide quota window stop interrupted the lane."""


class PackLaneSandboxError(PackLaneError):
    """The Blast Door sandbox rejected an operation."""


class PackLanePackError(PackLaneError):
    """The referenced pack could not be resolved or instantiated."""


@dataclass(frozen=True, slots=True)
class PackLaneBudget:
    """Budget allocation for a pack lane, derived from Invocation accounting.

    All units are explicit and tagged by Workspace, Project, Goal, Run, pack,
    and model. A lane that hits its ceiling stops itself with a truthful receipt.
    """

    tokens: int
    micro_usd: int
    wall_time_seconds: int
    workspace_id: str
    project_id: str
    goal_id: str
    parent_run_id: str
    pack_id: str
    model_id: str

    def __post_init__(self) -> None:
        for name in ("tokens", "micro_usd", "wall_time_seconds"):
            value = getattr(self, name)
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        for name in (
            "workspace_id",
            "project_id",
            "goal_id",
            "parent_run_id",
            "pack_id",
            "model_id",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")


@dataclass(frozen=True, slots=True)
class PackLaneReceipt:
    """Truthful receipt emitted when a lane terminates.

    Carries the exact reason for termination and the final budget consumption.
    A fleet-wide quota stop corrupts no receipt — each lane's receipt is
    independent and auditable.
    """

    lane_id: str
    state: PackLaneState
    budget_consumed: PackLaneBudget
    budget_remaining: PackLaneBudget
    termination_reason: str
    completed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    attempt_ids: tuple[str, ...] = ()

    def is_terminal(self) -> bool:
        return self.state in {
            PackLaneState.COMPLETED,
            PackLaneState.FAILED,
            PackLaneState.CANCELLED,
            PackLaneState.BUDGET_EXHAUSTED,
            PackLaneState.QUOTA_STOP,
        }


@dataclass(frozen=True, slots=True)
class PackLaneSpec:
    """The immutable specification for a pack-driven lane.

    A lane is created from this spec and executes as a child Run. The spec
    carries the pack reference, budget, sandbox profile, and tool permissions.
    """

    # Required fields (no defaults)
    pack_manifest: PackManifest = field(repr=False)
    pack_asset_id: str
    budget: PackLaneBudget = field(repr=False)
    sandbox_config: SandboxConfig = field(repr=False)
    parent_run_id: str
    workspace_id: str
    project_id: str
    goal_id: str

    # Optional fields (with defaults)
    lane_id: str = field(default_factory=lambda: f"lane-{uuid.uuid4().hex[:12]}")
    pack_asset_version: str | None = None
    allowed_tools: tuple[str, ...] = ()
    execution_mode: str = "interactive"

    def __post_init__(self) -> None:
        if not self.lane_id.strip():
            raise ValueError("lane_id must be non-empty")
        if not self.pack_asset_id.strip():
            raise ValueError("pack_asset_id must be non-empty")
        if not self.parent_run_id.strip():
            raise ValueError("parent_run_id must be non-empty")
        if not self.workspace_id.strip():
            raise ValueError("workspace_id must be non-empty")
        if not self.project_id.strip():
            raise ValueError("project_id must be non-empty")
        if not self.goal_id.strip():
            raise ValueError("goal_id must be non-empty")
        if self.execution_mode not in ("interactive", "autonomous"):
            raise ValueError(f"invalid execution_mode: {self.execution_mode!r}")


class PackLane:
    """A pack-driven lane: a child Run executing a Pack inside a Blast Door on a budget.

    The lane manages the child Run's lifecycle, budget accounting, sandbox
    enforcement, and tool permissions. It does not schedule or execute directly;
    it coordinates through the canonical Run/Attempt seam.
    """

    def __init__(
        self,
        spec: PackLaneSpec,
        *,
        run_store: Any,  # RunStore protocol
        quota_tracker: Any,  # QuotaTracker protocol
        sandbox_selector: Any,  # SandboxSelector protocol
    ) -> None:
        self._spec = spec
        self._run_store = run_store
        self._quota_tracker = quota_tracker
        self._sandbox_selector = sandbox_selector
        self._child_run: Run | None = None
        self._sandbox_instance: Any = None
        self._state = PackLaneState.CREATED
        self._attempt_ids: list[str] = []
        self._budget_consumed = PackLaneBudget(
            tokens=0,
            micro_usd=0,
            wall_time_seconds=0,
            workspace_id=spec.budget.workspace_id,
            project_id=spec.budget.project_id,
            goal_id=spec.budget.goal_id,
            parent_run_id=spec.budget.parent_run_id,
            pack_id=spec.budget.pack_id,
            model_id=spec.budget.model_id,
        )

    @property
    def spec(self) -> PackLaneSpec:
        return self._spec

    @property
    def state(self) -> PackLaneState:
        return self._state

    @property
    def child_run(self) -> Run | None:
        return self._child_run

    @property
    def budget_consumed(self) -> PackLaneBudget:
        return self._budget_consumed

    @property
    def budget_remaining(self) -> PackLaneBudget:
        return PackLaneBudget(
            tokens=max(0, self._spec.budget.tokens - self._budget_consumed.tokens),
            micro_usd=max(0, self._spec.budget.micro_usd - self._budget_consumed.micro_usd),
            wall_time_seconds=max(
                0, self._spec.budget.wall_time_seconds - self._budget_consumed.wall_time_seconds
            ),
            workspace_id=self._spec.budget.workspace_id,
            project_id=self._spec.budget.project_id,
            goal_id=self._spec.budget.goal_id,
            parent_run_id=self._spec.budget.parent_run_id,
            pack_id=self._spec.budget.pack_id,
            model_id=self._spec.budget.model_id,
        )

    async def admit(self) -> PackLaneReceipt:
        """Admit the lane: create the child Run and spawn the Blast Door sandbox."""
        if self._state != PackLaneState.CREATED:
            raise PackLaneError(f"lane already admitted, state={self._state.value}")

        # Create child Run through the governed delegation seam
        self._child_run = await self._create_child_run()
        self._state = PackLaneState.ADMITTED

        # Spawn the sandbox with the Blast Door profile
        self._sandbox_instance = await self._spawn_sandbox()

        return self._build_receipt("admitted")

    async def execute(self) -> PackLaneReceipt:
        """Execute the lane's pack through the child Run in the sandbox.

        This is the main execution entry point. It runs the pack's graph/persona/rubric
        through the canonical execution model, with budget enforcement and tool
        permission checks at every Attempt.
        """
        if self._state != PackLaneState.ADMITTED:
            raise PackLaneError(f"lane not admitted, state={self._state.value}")

        self._state = PackLaneState.RUNNING

        try:
            # Instantiate the pack asset (graph/persona/rubric) into the child Run
            await self._instantiate_pack_asset()

            # Execute through the canonical Run -> NodeRun -> Attempt path
            # with budget and permission checks at each Attempt
            await self._execute_with_budget_and_permissions()

            self._state = PackLaneState.COMPLETED
            return self._build_receipt("pack execution completed")

        except PackLaneBudgetExhausted as e:
            self._state = PackLaneState.BUDGET_EXHAUSTED
            return self._build_receipt(f"budget exhausted: {e}")
        except PackLaneQuotaStop as e:
            self._state = PackLaneState.QUOTA_STOP
            return self._build_receipt(f"quota stop: {e}")
        except Exception as e:
            self._state = PackLaneState.FAILED
            return self._build_receipt(f"execution failed: {e}")
        finally:
            await self._cleanup_sandbox()

    async def stop(self, reason: str = "stop requested") -> PackLaneReceipt:
        """Stop the lane gracefully: cancel the child Run and reclaim Attempts."""
        if self._state in {PackLaneState.COMPLETED, PackLaneState.FAILED, PackLaneState.CANCELLED}:
            return self._build_receipt(f"already terminal: {self._state.value}")

        self._state = PackLaneState.CANCELLED

        if self._child_run:
            await self._cancel_child_run(reason)

        await self._cleanup_sandbox()
        return self._build_receipt(reason)

    async def reclaim_attempts(self) -> PackLaneReceipt:
        """Reclaim any in-flight Attempts per ADR-082826-08f0 recovery semantics.

        Returns a receipt with the reclaimed Attempt IDs and final state.
        """
        reclaimed = await self._reclaim_inflight_attempts()
        self._attempt_ids.extend(reclaimed)
        return self._build_receipt(f"reclaimed {len(reclaimed)} attempts")

    def _build_receipt(self, reason: str) -> PackLaneReceipt:
        return PackLaneReceipt(
            lane_id=self._spec.lane_id,
            state=self._state,
            budget_consumed=self._budget_consumed,
            budget_remaining=self.budget_remaining,
            termination_reason=reason,
            attempt_ids=tuple(self._attempt_ids),
        )

    async def _create_child_run(self) -> Run:
        """Create the child Run through the governed delegation seam."""
        # This integrates with maistro.runs.store for child Run creation
        # with provenance linking to parent Run and pack identity
        from maistro.graph.definitions import Graph
        from maistro.runs.model import GraphSnapshot, Run

        provenance = {
            "parent_run_id": self._spec.parent_run_id,
            "delegation_key": f"pack-lane:{self._spec.lane_id}",
            "pack_id": self._spec.pack_manifest.pack_id,
            "pack_version": self._spec.pack_manifest.version,
            "pack_asset_id": self._spec.pack_asset_id,
        }

        # A minimal GraphSnapshot is needed for Run creation
        graph = Graph(
            graph_id=f"pack-lane-graph-{uuid.uuid4().hex[:8]}",
            workspace_id=self._spec.workspace_id,
            project_id=self._spec.project_id,
            version=1,
            name=f"pack-lane-{self._spec.pack_asset_id}",
            description="",
            nodes=(),
            edges=(),
        )
        graph_snapshot = GraphSnapshot.from_graph(graph)

        child_run = Run(
            run_id=f"run-{uuid.uuid4().hex[:12]}",
            workspace_id=self._spec.workspace_id,
            project_id=self._spec.project_id,
            graph=graph_snapshot,
            parent_run_id=self._spec.parent_run_id,
            goal_id=self._spec.goal_id,
            provenance=provenance,
            status="CREATED",
        )

        await self._run_store.create_run(child_run)
        return child_run

    async def _spawn_sandbox(self) -> Any:
        """Spawn the Blast Door sandbox with the lane's configuration."""
        # Select the backend per ADR-093 fallback ladder
        from typing import cast

        from maistro.sandbox.policy import ExecutionMode, IsolationTier, WorkloadPolicy

        mode = ExecutionMode(self._spec.execution_mode)
        min_tier = cast(IsolationTier, self._spec.sandbox_config.min_isolation)
        policy = WorkloadPolicy(
            min_tier=min_tier,
            mode=mode,
            reason=f"pack-lane:{self._spec.lane_id}",
            egress=self._spec.sandbox_config.egress,
            max_memory_mb=self._spec.sandbox_config.memory_mb,
            max_timeout_s=self._spec.sandbox_config.timeout_s,
        )
        _tier, backend = self._sandbox_selector.select(policy)
        config = self._sandbox_selector.build_config(policy)
        instance = await backend.spawn(config=config)
        return instance

    async def _instantiate_pack_asset(self) -> None:
        """Instantiate the pack asset (graph/persona/rubric) into the child Run."""
        from maistro.extensions.packs import (
            instantiate_graph_asset,
            instantiate_persona_asset,
            instantiate_rubric_asset,
        )

        manifest = self._spec.pack_manifest
        asset_id = self._spec.pack_asset_id
        version = self._spec.pack_asset_version

        # The pack manifest tells us the asset kind; instantiate accordingly
        asset = manifest.asset(asset_id, version)

        if asset.kind.value == "graph":
            template = instantiate_graph_asset(
                manifest,
                asset_id,
                workspace_id=self._spec.workspace_id,
                version=version,
            )
            # Attach template to child Run for execution
            await self._attach_graph_template(template)
        elif asset.kind.value == "persona":
            persona = instantiate_persona_asset(
                manifest,
                asset_id,
                workspace_id=self._spec.workspace_id,
                version=version,
            )
            await self._attach_persona(persona)
        elif asset.kind.value == "rubric":
            rubric = instantiate_rubric_asset(
                manifest,
                asset_id,
                goal_id=self._spec.goal_id,
                goal_revision=1,
                workspace_id=self._spec.workspace_id,
                project_id=self._spec.project_id,
                authored_by=self._spec.parent_run_id,
                version=version,
            )
            await self._attach_rubric(rubric)

    async def _attach_graph_template(self, template: Any) -> None:
        """Attach a GraphTemplate to the child Run for execution."""
        # Implementation depends on the Graph execution integration
        pass

    async def _attach_persona(self, persona: Any) -> None:
        """Attach a Persona to the child Run for execution."""
        pass

    async def _attach_rubric(self, rubric: Any) -> None:
        """Attach a Rubric to the child Run for execution."""
        pass

    async def _execute_with_budget_and_permissions(self) -> None:
        """Execute the child Run with budget enforcement and tool permission checks.

        This is the core execution loop that:
        1. Checks budget before each Attempt
        2. Enforces tool permissions (allowed_tools vs permission decisions)
        3. Records budget consumption from Invocation accounting
        4. Stops at ceiling with truthful receipt

        Integration pattern:
        - Iterates through the pack's graph nodes via the canonical
          AttemptExecutionService -> ExecutionRuntime path
        - Before each Attempt, validates that the remaining budget can
          cover the invocation cost; raises PackLaneBudgetExhausted if not
        - After each Attempt, records the tokens/micro_usd/wall_time consumed
        - Honours allowed_tools: any tool call outside the allowlist becomes
          a PackLaneSandboxError (write outside allowlist, exec outside allowlist,
          network read when egress is DENY_ALL)
        - On PackLaneQuotaStop (fleet-wide quota window), terminates cleanly
          with a truthful receipt that corrupts no other lane's receipt
        """
        raise NotImplementedError(
            "Full execution loop integration with canonical AttemptExecutionService "
            "is a future implementation step. See issue #2826 for details."
        )

    async def _cancel_child_run(self, reason: str) -> None:
        """Cancel the child Run through the canonical cancellation path."""
        if self._child_run:
            await self._run_store.cancel_run(self._child_run.run_id, reason)

    async def _cleanup_sandbox(self) -> None:
        """Destroy the sandbox instance."""
        if self._sandbox_instance and hasattr(self, "_sandbox_backend"):
            await self._sandbox_backend.destroy(self._sandbox_instance)

    async def _reclaim_inflight_attempts(self) -> list[str]:
        """Reclaim in-flight Attempts per recovery semantics (ADR-082826-08f0)."""
        # Implementation integrates with maistro.runs.recovery_events
        return []


def create_pack_lane(
    pack_manifest: PackManifest,
    pack_asset_id: str,
    budget: PackLaneBudget,
    sandbox_config: SandboxConfig,
    parent_run_id: str,
    workspace_id: str,
    project_id: str,
    goal_id: str,
    *,
    allowed_tools: tuple[str, ...] = (),
    pack_asset_version: str | None = None,
    execution_mode: str = "interactive",
) -> PackLaneSpec:
    """Factory function to create a PackLaneSpec with validated inputs."""
    return PackLaneSpec(
        pack_manifest=pack_manifest,
        pack_asset_id=pack_asset_id,
        pack_asset_version=pack_asset_version,
        budget=budget,
        sandbox_config=sandbox_config,
        allowed_tools=allowed_tools,
        execution_mode=execution_mode,
        parent_run_id=parent_run_id,
        workspace_id=workspace_id,
        project_id=project_id,
        goal_id=goal_id,
    )


__all__ = [
    "PackLane",
    "PackLaneBudget",
    "PackLaneBudgetExhausted",
    "PackLaneError",
    "PackLanePackError",
    "PackLaneQuotaStop",
    "PackLaneReceipt",
    "PackLaneSandboxError",
    "PackLaneSpec",
    "PackLaneState",
    "create_pack_lane",
]
