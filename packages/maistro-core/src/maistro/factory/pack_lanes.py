"""Pack-driven lanes: child Runs that execute Packs inside a Linux Blast Door on a budget ledger.

A **lane** is a delegated child Run (per ADR-062, issue #47) that:
- Executes a domain Pack (from :mod:`maistro.extensions.packs`)
- Runs inside a sandbox with the Linux Blast Door profile (landlock + seccomp, per ADR-093)
- Operates under a budget ledger (tokens, micro-USD, wall-time from Invocation accounting)
- Has permissioned tool calls (every tool call is a canonical Attempt behind a permission decision)

The lane owns *delegation and accounting* for exactly one child Run; it never
schedules, owns, or replays the canonical spine. Every Attempt it accounts for
is created through the canonical Run/Attempt services — the deployment wires
:class:`PackLaneAttemptRunner` to that path (``RunExecutionService.execute_node`` /
``AttemptExecutionService.execute``). Canonical execution remains
``Goal -> Graph -> Run -> NodeRun -> Attempt``.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import structlog

from maistro.runs.model import TERMINAL_ATTEMPT_STATUSES, TERMINAL_RUN_STATUSES, RunStatus

if TYPE_CHECKING:
    from maistro.extensions.packs import PackManifest
    from maistro.runs.model import Attempt
    from maistro.sandbox.protocol import SandboxConfig, SandboxInstance

logger = structlog.get_logger(__name__)

#: A lane carries no work-state vocabulary of its own. Its state IS the child
#: Run's canonical :class:`RunStatus` — ``Goal -> Graph -> Run -> NodeRun ->
#: Attempt`` is the one execution identity, so a parallel lane enum would be
#: exactly the second lifecycle the convergence program forbids. Lane-specific
#: truths (budget exhaustion, fleet quota stops) ride the receipt's
#: ``termination_reason``, never a parallel status vocabulary.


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


def _budget_units(budget: PackLaneBudget) -> dict[str, int]:
    """The three ledger units of a budget, plain for structured logging."""
    return {
        "tokens": budget.tokens,
        "micro_usd": budget.micro_usd,
        "wall_time_seconds": budget.wall_time_seconds,
    }


@dataclass(frozen=True, slots=True)
class PackLaneReceipt:
    """Truthful receipt emitted when a lane terminates.

    ``state`` is the child Run's canonical :class:`RunStatus` — the one
    execution identity — and ``termination_reason`` carries the exact cause
    (``budget exhausted: …``, ``quota stop: …``). A fleet-wide quota stop
    corrupts no receipt — each lane's receipt is independent and auditable.
    """

    lane_id: str
    state: RunStatus
    budget_consumed: PackLaneBudget
    budget_remaining: PackLaneBudget
    termination_reason: str
    completed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    attempt_ids: tuple[str, ...] = ()

    def is_terminal(self) -> bool:
        return self.state in TERMINAL_RUN_STATUSES


@dataclass(frozen=True, slots=True)
class PackLaneAttemptUsage:
    """What one Attempt consumed, in the lane's three ledger units."""

    tokens: int
    micro_usd: int
    wall_time_seconds: int


@dataclass(frozen=True, slots=True)
class PackLaneAttemptRequest:
    """The delegation payload for one canonical Attempt inside the lane.

    ``budget_remaining`` is the ceiling snapshot the physical executor may
    check *during* its turn — that is how a lane stops at its ceiling
    mid-turn rather than only between Attempts. ``permission_gate`` is the
    lane's tool allowlist decision: awaiting it with a tool name either
    returns normally (allowed) or raises :class:`PackLaneSandboxError`
    (denied, fail closed — an empty allowlist denies everything).
    """

    lane_id: str
    run_id: str
    node_id: str
    attempt_index: int
    budget_remaining: PackLaneBudget
    permission_gate: Callable[[str], Awaitable[None]]

    def __post_init__(self) -> None:
        """Fail fast on a malformed delegation payload.

        This is the one object the canonical executor consumes. A lane that
        delegates an empty run/node id or a non-callable permission gate
        would otherwise surface as an opaque executor failure instead of a
        contract error at the seam.
        """
        for name in ("lane_id", "run_id", "node_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be a non-empty string")
        if (
            isinstance(self.attempt_index, bool)
            or not isinstance(self.attempt_index, int)
            or self.attempt_index < 1
        ):
            raise ValueError("attempt_index must be a positive integer")
        if not callable(self.permission_gate):
            raise ValueError("permission_gate must be an awaitable callable")


#: The canonical Attempt seam. A deployment wires this to the Run/Attempt
#: services (``RunExecutionService.execute_node``); the lane never fabricates
#: Attempt identity itself.
PackLaneAttemptRunner = Callable[[PackLaneAttemptRequest], Awaitable["Attempt"]]

#: A read-only view of the fleet quota window. ``True`` means the window is
#: exhausted and the lane must hard-stop with an honest reason. The lane reads
#: this; it never decides quota policy.
PackLaneQuotaGate = Callable[[], Awaitable[bool]]

#: Maps one finished canonical Attempt onto the lane's ledger units.
PackLaneUsageExtractor = Callable[["Attempt"], PackLaneAttemptUsage]

#: ``Attempt.metrics`` key carrying the lane's ledger units. The executor
#: records it from the provider's Invocation accounting.
PACK_LANE_USAGE_METRICS_KEY = "pack_lane_usage"


def default_usage_extractor(attempt: Attempt) -> PackLaneAttemptUsage:
    """Read :data:`PACK_LANE_USAGE_METRICS_KEY` from a canonical Attempt.

    Missing or malformed metrics read as zero consumption — never negative,
    never guessed. Deployments whose Attempts carry usage elsewhere (e.g. an
    ``InvocationUsage`` projection) supply their own extractor.
    """

    def _non_negative_int(raw: object) -> int:
        return raw if type(raw) is int and raw >= 0 else 0

    metrics = attempt.metrics
    usage = metrics.get(PACK_LANE_USAGE_METRICS_KEY) if isinstance(metrics, dict) else None
    if not isinstance(usage, dict):
        return PackLaneAttemptUsage(tokens=0, micro_usd=0, wall_time_seconds=0)
    return PackLaneAttemptUsage(
        tokens=_non_negative_int(usage.get("tokens")),
        micro_usd=_non_negative_int(usage.get("micro_usd")),
        wall_time_seconds=_non_negative_int(usage.get("wall_time_seconds")),
    )


@dataclass(frozen=True, slots=True)
class PackLaneSpec:
    """The immutable specification for a pack-driven lane.

    A lane is created from this spec and executes as a child Run. The spec
    carries the pack reference, the acting principal, the Goal revision the
    child Run is admitted against, the budget, the sandbox profile, and the
    tool permissions.
    """

    # Required fields (no defaults)
    pack_manifest: PackManifest = field(repr=False)
    pack_asset_id: str
    budget: PackLaneBudget = field(repr=False)
    sandbox_config: SandboxConfig = field(repr=False)
    actor_principal_id: str
    parent_run_id: str
    workspace_id: str
    project_id: str
    goal_id: str

    # Optional fields (with defaults)
    lane_id: str = field(default_factory=lambda: f"lane-{uuid.uuid4().hex[:12]}")
    pack_asset_version: str | None = None
    allowed_tools: tuple[str, ...] = ()
    execution_mode: str = "interactive"
    goal_revision: int = 1

    def __post_init__(self) -> None:
        for name in (
            "lane_id",
            "pack_asset_id",
            "actor_principal_id",
            "parent_run_id",
            "workspace_id",
            "project_id",
            "goal_id",
        ):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be non-empty")
        if self.goal_revision < 1:
            raise ValueError("goal_revision must be a positive integer")
        if self.execution_mode not in ("interactive", "autonomous"):
            raise ValueError(f"invalid execution_mode: {self.execution_mode!r}")


class PackLane:
    """A pack-driven lane: a child Run executing a Pack inside a Blast Door on a budget.

    The lane manages the child Run's lifecycle, budget accounting, sandbox
    enforcement, and tool permissions. It does not schedule or execute the
    canonical spine; it delegates each Attempt through
    :data:`PackLaneAttemptRunner` — the deployment's wiring of the canonical
    Run/Attempt services — and accounts for what comes back.
    """

    def __init__(
        self,
        spec: PackLaneSpec,
        *,
        run_store: Any,  # RunStore protocol
        sandbox_selector: Any,  # SandboxSelector protocol
        attempt_runner: PackLaneAttemptRunner,
        quota_gate: PackLaneQuotaGate | None = None,
        usage_extractor: PackLaneUsageExtractor | None = None,
    ) -> None:
        self._spec = spec
        self._run_store = run_store
        self._sandbox_selector = sandbox_selector
        self._attempt_runner = attempt_runner
        self._quota_gate = quota_gate
        self._usage_extractor: PackLaneUsageExtractor = (
            usage_extractor if usage_extractor is not None else default_usage_extractor
        )
        self._child_run: Any | None = None
        self._sandbox_instance: SandboxInstance | None = None
        self._sandbox_backend: Any | None = None
        self._state: RunStatus = RunStatus.CREATED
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
    def state(self) -> RunStatus:
        """The child Run's canonical status as the lane last recorded it."""
        return self._state

    @property
    def child_run(self) -> Any | None:
        return self._child_run

    @property
    def budget_consumed(self) -> PackLaneBudget:
        return self._budget_consumed

    @property
    def budget_remaining(self) -> PackLaneBudget:
        consumed = self.budget_consumed
        return PackLaneBudget(
            tokens=max(0, self._spec.budget.tokens - consumed.tokens),
            micro_usd=max(0, self._spec.budget.micro_usd - consumed.micro_usd),
            wall_time_seconds=max(
                0, self._spec.budget.wall_time_seconds - consumed.wall_time_seconds
            ),
            workspace_id=self._spec.budget.workspace_id,
            project_id=self._spec.budget.project_id,
            goal_id=self._spec.budget.goal_id,
            parent_run_id=self._spec.budget.parent_run_id,
            pack_id=self._spec.budget.pack_id,
            model_id=self._spec.budget.model_id,
        )

    async def admit(self) -> PackLaneReceipt:
        """Admit the lane: resolve the pack asset, create the child Run, spawn the Blast Door.

        The pack's graph asset instantiates as the child Run's canonical Graph
        (``GraphTemplate.instantiate`` → Run); a persona asset instantiates as
        a canonical Persona bound onto the child Run at admission; a rubric
        asset instantiates to prove it resolves in canonical shape (the eval
        seam re-instantiates it when scoring). Unknown assets fail admission
        with :class:`PackLanePackError`.
        """
        if self._child_run is not None:
            raise PackLaneError(f"lane already admitted (child run {self._child_run.run_id!r})")

        graph, persona_id = await self._resolve_pack_asset()

        # A lane executes each graph node as one independent Attempt through the
        # wired runner; it performs no graph traversal of its own. Reject
        # multi-node graphs at admission rather than silently walking them in
        # definition order (which ignores topology and edge conditions).
        if len(graph.nodes) > 1 or graph.edges:
            raise PackLanePackError(
                f"pack graph {graph.graph_id!r} has "
                f"{len(graph.nodes)} node(s) and {len(graph.edges)} edge(s); "
                "pack lanes support only single-node graph assets — non-trivial "
                "traversal must go through the canonical graph executor"
            )

        # Create the child Run through the store's governed delegation seam.
        self._child_run = await self._run_store.create_run(
            graph,
            parent_run_id=self._spec.parent_run_id,
            persona_id=persona_id,
            actor_principal_id=self._spec.actor_principal_id,
            provenance=self._delegation_provenance(),
            goal_id=self._spec.goal_id,
            goal_revision=self._spec.goal_revision,
        )

        # Spawn the sandbox with the Blast Door profile.
        try:
            self._sandbox_instance = await self._spawn_sandbox()
        except Exception as exc:
            # Admission never reached RUNNING. Cancel directly from CREATED.
            self._state = RunStatus.CANCELLED
            await self._settle_child_run(self._state, f"sandbox admission failed: {exc}")
            raise

        return self._build_receipt("admitted")

    async def execute(self) -> PackLaneReceipt:
        """Execute the lane's pack through the child Run in the sandbox.

        This is the main execution entry point. Each of the child Run's graph
        nodes becomes exactly one canonical Attempt through the wired
        runner, gated by the budget check before it, the tool permission
        gate inside it, and the fleet quota gate ahead of it. The lane stops
        itself at its ceiling with a truthful receipt; a fleet-wide quota
        stop yields a distinct, equally truthful one.
        """
        if self._child_run is None:
            raise PackLaneError("lane not admitted; call admit() first")

        if self._sandbox_instance is None:
            raise PackLaneSandboxError("lane has no active sandbox")

        reason = "pack execution completed"
        try:
            await self._transition_child_run(RunStatus.RUNNING)
            self._state = RunStatus.RUNNING
            await self._execute_with_budget_and_permissions()
            self._state = RunStatus.COMPLETED
        except PackLaneBudgetExhausted as e:
            self._state = RunStatus.FAILED
            reason = f"budget exhausted: {e}"
        except PackLaneQuotaStop as e:
            self._state = RunStatus.FAILED
            reason = f"quota stop: {e}"
        except Exception as e:
            self._state = RunStatus.FAILED
            reason = f"execution failed: {e}"
        finally:
            try:
                await self._settle_child_run(self._state, reason)
            except Exception as e:
                # The lane's own decision stands, but the receipt must tell
                # the truth about the child Run's settlement too.
                self._state = RunStatus.FAILED
                reason = f"{reason}; child run settlement failed: {e}"
            await self._cleanup_sandbox()
        return self._build_receipt(reason)

    async def stop(self, reason: str = "stop requested") -> PackLaneReceipt:
        """Stop the lane gracefully: cancel the child Run and reclaim Attempts.

        Lapsed-lease in-flight Attempts are reclaimed through the store's
        canonical reclaim before teardown, and their ids join the receipt, so
        the stop is auditable end to end. Attempts with a live lease stay
        owned by their worker (they may still resume).
        """
        if self._state in TERMINAL_RUN_STATUSES:
            return self._build_receipt(f"already terminal: {self._state.value}")

        self._state = RunStatus.CANCELLED
        try:
            await self._settle_child_run(RunStatus.CANCELLED, reason)
            await self.reclaim_attempts()
        finally:
            await self._cleanup_sandbox()
        return self._build_receipt(reason)

    async def reclaim_attempts(self) -> PackLaneReceipt:
        """Reclaim the child Run's in-flight Attempts per lease-lapse recovery semantics.

        Attempts whose execution lease has lapsed settle ``CANCELLED`` with a
        ``RECOVERED`` cause through the store's canonical reclaim; Attempts
        with a live lease stay untouched (they are still owned and may
        resume). Attempt ids the lane did not record itself (written after a
        process death) join the receipt so recovery evidence is complete.
        """
        reclaimed = await self._reclaim_inflight_attempts()
        for attempt_id in reclaimed:
            if attempt_id not in self._attempt_ids:
                self._attempt_ids.append(attempt_id)
        return self._build_receipt(f"reclaimed {len(reclaimed)} attempts")

    def _build_receipt(self, reason: str) -> PackLaneReceipt:
        receipt = PackLaneReceipt(
            lane_id=self._spec.lane_id,
            state=self._state,
            budget_consumed=self._budget_consumed,
            budget_remaining=self.budget_remaining,
            termination_reason=reason,
            attempt_ids=tuple(self._attempt_ids),
        )
        if receipt.is_terminal():
            # Terminal receipts are audit evidence (issue #2826): the budget
            # units land in the structured log so a ceiling stop or a fleet
            # quota stop is traceable before any composition root exists.
            logger.info(
                "pack lane terminated",
                lane_id=receipt.lane_id,
                state=receipt.state.value,
                budget_consumed=_budget_units(receipt.budget_consumed),
                budget_remaining=_budget_units(receipt.budget_remaining),
                termination_reason=receipt.termination_reason,
                attempt_ids=receipt.attempt_ids,
            )
        return receipt

    def _delegation_provenance(self) -> dict[str, Any]:
        manifest = self._spec.pack_manifest
        return {
            "parent_run_id": self._spec.parent_run_id,
            "delegation_key": f"pack-lane:{self._spec.lane_id}",
            "pack_id": manifest.pack_id,
            "pack_version": manifest.version,
            "pack_asset_id": self._spec.pack_asset_id,
            "pack_asset_version": self._spec.pack_asset_version,
        }

    async def _resolve_pack_asset(self) -> tuple[Any, str | None]:
        """Resolve the pack asset into the child Run's Graph and persona binding."""
        from maistro.extensions.packs import (
            PackAssetKind,
            PackAssetUnknown,
            instantiate_graph_asset,
            instantiate_persona_asset,
            instantiate_rubric_asset,
        )
        from maistro.graph.definitions import Graph

        try:
            asset = self._spec.pack_manifest.asset(
                self._spec.pack_asset_id, self._spec.pack_asset_version
            )
        except PackAssetUnknown as e:
            raise PackLanePackError(str(e)) from e

        graph: Graph
        persona_id: str | None = None
        if asset.kind is PackAssetKind.GRAPH_TEMPLATE:
            template = instantiate_graph_asset(
                self._spec.pack_manifest,
                self._spec.pack_asset_id,
                workspace_id=self._spec.workspace_id,
                version=self._spec.pack_asset_version,
            )
            graph = template.instantiate(
                project_id=self._spec.project_id,
                name=f"pack-lane:{asset.asset_id}",
            )
        else:
            if asset.kind is PackAssetKind.PERSONA:
                persona = instantiate_persona_asset(
                    self._spec.pack_manifest,
                    self._spec.pack_asset_id,
                    workspace_id=self._spec.workspace_id,
                    version=self._spec.pack_asset_version,
                )
                persona_id = persona.id
            elif asset.kind is PackAssetKind.RUBRIC:
                # Prove the rubric resolves in canonical shape; the eval seam
                # re-instantiates it when it scores, so nothing is stored here.
                instantiate_rubric_asset(
                    self._spec.pack_manifest,
                    self._spec.pack_asset_id,
                    goal_id=self._spec.goal_id,
                    goal_revision=self._spec.goal_revision,
                    workspace_id=self._spec.workspace_id,
                    project_id=self._spec.project_id,
                    authored_by=self._spec.parent_run_id,
                    version=self._spec.pack_asset_version,
                )
            # A persona/rubric lane carries no graph of its own: its child Run
            # holds an empty Graph as identity, and the delegation happens
            # through the wired runner without graph traversal.
            graph = Graph(
                graph_id=f"pack-lane-graph-{uuid.uuid4().hex[:8]}",
                workspace_id=self._spec.workspace_id,
                project_id=self._spec.project_id,
                name=f"pack-lane-{self._spec.pack_asset_id}",
                description="",
                nodes=[],
                edges=[],
            )
        return graph, persona_id

    async def _spawn_sandbox(self) -> SandboxInstance:
        """Spawn the Blast Door sandbox and keep the selected backend handle.

        Both the instance and the backend that produced it are retained:
        teardown must go through the very backend that spawned the instance,
        otherwise cleanup silently does nothing.
        """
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
        instance = cast("SandboxInstance", await backend.spawn(config=config))
        self._sandbox_backend = backend
        return instance

    async def _execute_with_budget_and_permissions(self) -> None:
        """Execute the child Run's graph nodes with budget and permission enforcement.

        For each admitted node
        1. the fleet quota gate is consulted — an exhausted window is a hard
           stop (:class:`PackLaneQuotaStop`);
        2. the remaining budget is checked — a zero ceiling stops the lane
           before the Attempt starts (:class:`PackLaneBudgetExhausted`);
        3. one canonical Attempt is delegated through the wired runner, which
           receives the remaining-budget snapshot (for mid-turn ceiling
           checks) and the permission gate (for every tool call);
        4. the Attempt's usage is extracted and added to the ledger.

        The lane never creates or owns Attempt identity; the runner wired to
        the canonical Run/Attempt services does. A lane whose pack asset is a
        persona or rubric runs a zero-node graph and completes without
        Attempts; graph assets with more than one node or any edge are
        rejected at admission, so the traversal semantics of a non-trivial
        graph remain with the canonical graph executor.
        """
        run = self.child_run
        assert run is not None  # admitted
        graph = run.graph.materialize()
        for index, node in enumerate(graph.nodes, start=1):
            if self._quota_gate is not None and await self._quota_gate():
                raise PackLaneQuotaStop(
                    f"fleet quota window exhausted before attempt {index} (node {node.node_id!r})"
                )
            remaining = self.budget_remaining
            if (
                remaining.tokens <= 0
                or remaining.micro_usd <= 0
                or remaining.wall_time_seconds <= 0
            ):
                raise PackLaneBudgetExhausted(
                    f"lane {self._spec.lane_id} hit its budget ceiling before attempt "
                    f"{index} (node {node.node_id!r}); remaining tokens={remaining.tokens} "
                    f"micro_usd={remaining.micro_usd} wall_time_s={remaining.wall_time_seconds}"
                )
            request = PackLaneAttemptRequest(
                lane_id=self._spec.lane_id,
                run_id=run.run_id,
                node_id=node.node_id,
                attempt_index=index,
                budget_remaining=remaining,
                permission_gate=self._permission_gate,
            )
            logger.info(
                "pack lane attempt delegated",
                lane_id=request.lane_id,
                run_id=request.run_id,
                node_id=request.node_id,
                attempt_index=request.attempt_index,
            )
            attempt = await self._attempt_runner(request)
            self._attempt_ids.append(attempt.attempt_id)
            usage = self._usage_extractor(attempt)
            self._budget_consumed = PackLaneBudget(
                tokens=self._budget_consumed.tokens + usage.tokens,
                micro_usd=self._budget_consumed.micro_usd + usage.micro_usd,
                wall_time_seconds=self._budget_consumed.wall_time_seconds + usage.wall_time_seconds,
                workspace_id=self._spec.budget.workspace_id,
                project_id=self._spec.budget.project_id,
                goal_id=self._spec.budget.goal_id,
                parent_run_id=self._spec.budget.parent_run_id,
                pack_id=self._spec.budget.pack_id,
                model_id=self._spec.budget.model_id,
            )

    async def _permission_gate(self, tool_name: str) -> None:
        """Fail closed on any tool outside the lane's allowlist."""
        if tool_name not in self._spec.allowed_tools:
            raise PackLaneSandboxError(
                f"tool {tool_name!r} is outside the lane allowlist "
                f"{sorted(self._spec.allowed_tools)}; denied"
            )

    async def _transition_child_run(
        self,
        target: RunStatus,
        *,
        error: str | None = None,
        result: object | None = None,
    ) -> None:
        """Walk the child Run along the canonical lifecycle path to ``target``.

        The Run lifecycle table (``RUN_TRANSITIONS``) is the authority: the
        lane never invents a jump (created -> running is illegal), it follows
        ``transition_path`` and stops on the first store refusal.
        """
        from maistro.runs.lifecycle import transition_path

        if self._child_run is None:
            return
        current = await self._run_store.get_run(self._child_run.run_id)
        if current is None:
            raise PackLaneError(f"child run {self._child_run.run_id!r} disappeared from the store")
        path = transition_path(current.status, target)
        for index, step in enumerate(path):
            last = index == len(path) - 1
            await self._run_store.transition_run(
                self._child_run.run_id,
                step,
                error=error if last else None,
                result=result if last else None,
            )

    async def _settle_child_run(self, target: RunStatus, reason: str) -> None:
        """Settle the child Run onto ``target`` along the canonical path."""
        if target is RunStatus.COMPLETED:
            await self._transition_child_run(
                RunStatus.COMPLETED,
                result={"lane_id": self._spec.lane_id, "termination_reason": reason},
            )
        else:
            await self._transition_child_run(target, error=reason)

    async def _cleanup_sandbox(self) -> None:
        """Destroy the sandbox through the backend that spawned it. Idempotent."""
        instance = self._sandbox_instance
        backend = self._sandbox_backend
        if instance is None or backend is None:
            return
        self._sandbox_instance = None
        self._sandbox_backend = None
        await backend.destroy(instance)

    async def _reclaim_inflight_attempts(self) -> list[str]:
        """Settle the child Run's lapsed-lease Attempts through the store's reclaim."""
        run = self.child_run
        if run is None:
            return []
        reclaimed: list[str] = []
        for node_run in await self._run_store.list_node_runs(run.run_id):
            for attempt in await self._run_store.list_attempts(node_run.node_run_id):
                if attempt.status in TERMINAL_ATTEMPT_STATUSES:
                    continue
                settled = await self._run_store.reclaim_expired_attempt(attempt.attempt_id)
                if settled is not None:
                    reclaimed.append(settled.attempt_id)
        return reclaimed


def create_pack_lane(
    pack_manifest: PackManifest,
    pack_asset_id: str,
    budget: PackLaneBudget,
    sandbox_config: SandboxConfig,
    actor_principal_id: str,
    parent_run_id: str,
    workspace_id: str,
    project_id: str,
    goal_id: str,
    *,
    allowed_tools: tuple[str, ...] = (),
    pack_asset_version: str | None = None,
    execution_mode: str = "interactive",
    goal_revision: int = 1,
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
        actor_principal_id=actor_principal_id,
        parent_run_id=parent_run_id,
        workspace_id=workspace_id,
        project_id=project_id,
        goal_id=goal_id,
        goal_revision=goal_revision,
    )


__all__ = [
    "PACK_LANE_USAGE_METRICS_KEY",
    "PackLane",
    "PackLaneAttemptRequest",
    "PackLaneAttemptRunner",
    "PackLaneAttemptUsage",
    "PackLaneBudget",
    "PackLaneBudgetExhausted",
    "PackLaneError",
    "PackLanePackError",
    "PackLaneQuotaGate",
    "PackLaneQuotaStop",
    "PackLaneReceipt",
    "PackLaneSandboxError",
    "PackLaneSpec",
    "PackLaneUsageExtractor",
    "create_pack_lane",
    "default_usage_extractor",
]
