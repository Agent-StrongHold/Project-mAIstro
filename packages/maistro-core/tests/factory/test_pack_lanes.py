"""Tests for pack-driven lanes (issue #2826).

These tests verify the lane contract, budget enforcement, Blast Door sandbox
integration, and tool permission checks. The lane delegates every Attempt
through a runner fake standing in for the canonical Run/Attempt services;
the lane itself must never fabricate Attempt identity.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maistro.extensions.packs import (
    PackAsset,
    PackAssetKind,
    PackGraphDefinition,
    PackGraphNode,
    PackManifest,
)
from maistro.factory.pack_lanes import (
    PACK_LANE_USAGE_METRICS_KEY,
    PackLane,
    PackLaneAttemptRequest,
    PackLaneAttemptUsage,
    PackLaneBudget,
    PackLaneBudgetExhausted,
    PackLaneError,
    PackLanePackError,
    PackLaneQuotaStop,
    PackLaneReceipt,
    PackLaneSandboxError,
    PackLaneSpec,
    create_pack_lane,
    default_usage_extractor,
)
from maistro.graph.definitions import Graph
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import (
    Attempt,
    AttemptStatus,
    CancellationCause,
    ExecutionLease,
    GraphSnapshot,
    Run,
    RunStatus,
)
from maistro.runs.store import InMemoryRunStore
from maistro.sandbox.protocol import SandboxConfig, SandboxInstance


def _make_budget(**overrides: object) -> PackLaneBudget:
    values: dict[str, object] = {
        "tokens": 1000,
        "micro_usd": 100000,
        "wall_time_seconds": 100,
        "workspace_id": "ws-1",
        "project_id": "proj-1",
        "goal_id": "goal-1",
        "parent_run_id": "run-parent",
        "pack_id": "publisher.pack@1.0.0",
        "model_id": "test-model",
    }
    values.update(overrides)
    return PackLaneBudget(**values)  # type: ignore[arg-type]


def _make_graph_manifest(*node_ids: str, edges: tuple[tuple[str, str], ...] = ()) -> PackManifest:
    """A minimal pack manifest whose graph asset declares the given nodes/edges."""
    asset = PackAsset(
        asset_id="lane-graph",
        version="1.0.0",
        kind=PackAssetKind.GRAPH_TEMPLATE,
        graph=PackGraphDefinition(
            name="pack lane graph",
            nodes=tuple(
                PackGraphNode(node_id=node_id, node_type="tool", name=node_id)
                for node_id in node_ids
            ),
            edges=edges,
        ),
    )
    return PackManifest(
        manifest_version=1,
        kind="domain-pack",
        pack_id="publisher.pack",
        name="Test Pack",
        version="1.0.0",
        publisher="publisher",
        api_version="1",
        capabilities=(),
        dependencies=(),
        assets=(asset,),
        source_sha256="a" * 64,
        raw=b"{}",
    )


def _make_spec(**overrides: object) -> PackLaneSpec:
    values: dict[str, object] = {
        # A lane admits only single-node, edge-free pack graph assets: the
        # lane performs no traversal of its own, so anything topological
        # belongs to the canonical graph executor.
        "pack_manifest": _make_graph_manifest("n1"),
        "pack_asset_id": "lane-graph",
        "budget": _make_budget(),
        "sandbox_config": SandboxConfig(),
        "actor_principal_id": "principal-1",
        "parent_run_id": "run-parent",
        "workspace_id": "ws-1",
        "project_id": "proj-1",
        "goal_id": "goal-1",
        "allowed_tools": ("read_file",),
    }
    values.update(overrides)
    return PackLaneSpec(**values)  # type: ignore[arg-type]


class FakeSandboxBackend:
    tier = "container"

    def __init__(self) -> None:
        self.spawned: list[SandboxInstance] = []
        self.destroyed: list[SandboxInstance] = []

    async def spawn(self, *, config: SandboxConfig) -> SandboxInstance:
        instance = SandboxInstance(
            id=f"sandbox-{len(self.spawned) + 1}", backend="fake", isolation_tier=self.tier
        )
        self.spawned.append(instance)
        return instance

    async def destroy(self, instance: SandboxInstance) -> None:
        self.destroyed.append(instance)


class FakeSandboxSelector:
    def __init__(self, backend: FakeSandboxBackend) -> None:
        self.backend = backend
        self.policies: list[object] = []

    def select(self, policy: object) -> tuple[str, FakeSandboxBackend]:
        self.policies.append(policy)
        return "container", self.backend

    def build_config(self, policy: object) -> SandboxConfig:
        return SandboxConfig()


class FakeNodeRun:
    """Minimal NodeRun-shaped object for the fake store."""

    def __init__(self, node_run_id: str) -> None:
        self.node_run_id = node_run_id


class FakeRunStore:
    """Protocol-shaped RunStore fake: create_run over a Graph, transitions, reclaims."""

    def __init__(self) -> None:
        self.runs: dict[str, Run] = {}
        self.node_runs: dict[str, list[FakeNodeRun]] = {}
        self.attempts: dict[str, list[Attempt]] = {}
        self.transitions: list[tuple[str, RunStatus]] = []
        self.create_kwargs: list[dict[str, object]] = []

    async def create_run(
        self,
        graph: Graph,
        *,
        parent_run_id: str | None = None,
        persona_id: str | None = None,
        actor_principal_id: str | None = None,
        provenance: dict[str, object] | None = None,
        goal_id: str | None = None,
        goal_revision: int | None = None,
        **_: object,
    ) -> Run:
        run = Run(
            run_id=f"run-{len(self.runs) + 1}",
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            graph=GraphSnapshot.from_graph(graph),
            parent_run_id=parent_run_id,
            persona_id=persona_id,
            actor_principal_id=actor_principal_id or "store-fallback",
            provenance=provenance or {},
            goal_id=goal_id,
            goal_revision=goal_revision,
            status=RunStatus.CREATED,
        )
        self.runs[run.run_id] = run
        self.node_runs[run.run_id] = []
        self.create_kwargs.append(
            {
                "parent_run_id": parent_run_id,
                "persona_id": persona_id,
                "actor_principal_id": actor_principal_id,
                "provenance": provenance,
                "goal_id": goal_id,
                "goal_revision": goal_revision,
                "node_count": len(graph.nodes),
            }
        )
        return run

    async def get_run(self, run_id: str) -> Run | None:
        return self.runs.get(run_id)

    async def transition_run(
        self,
        run_id: str,
        target: RunStatus,
        *,
        result: object | None = None,
        error: str | None = None,
        **_: object,
    ) -> Run:
        run = self.runs[run_id]
        updated = run.model_copy(update={"status": target, "result": result, "error": error})
        self.runs[run_id] = updated
        self.transitions.append((run_id, target))
        return updated

    async def list_node_runs(self, run_id: str) -> list[FakeNodeRun]:
        return list(self.node_runs.get(run_id, []))

    async def list_attempts(self, node_run_id: str) -> list[Attempt]:
        return list(self.attempts.get(node_run_id, []))

    async def reclaim_expired_attempt(
        self, attempt_id: str, *, now: datetime | None = None
    ) -> Attempt | None:
        for attempts in self.attempts.values():
            for index, attempt in enumerate(attempts):
                if attempt.attempt_id != attempt_id:
                    continue
                lease = attempt.execution_lease
                moment = now if now is not None else datetime.now(UTC)
                if lease is None or lease.expires_at is None or lease.expires_at > moment:
                    return None
                settled = attempt.model_copy(
                    update={
                        "status": AttemptStatus.CANCELLED,
                        "cancellation_cause": CancellationCause.RECOVERED,
                        "finished_at": moment,
                    }
                )
                attempts[index] = settled
                return settled
        raise KeyError(attempt_id)

    def add_node_run(self, run_id: str, node_run_id: str) -> None:
        self.node_runs.setdefault(run_id, []).append(FakeNodeRun(node_run_id))
        self.attempts.setdefault(node_run_id, [])

    def add_attempt(self, node_run_id: str, attempt: Attempt) -> None:
        self.attempts.setdefault(node_run_id, []).append(attempt)


class FakeRunner:
    """Stands in for the canonical Run/Attempt services wired as the lane runner."""

    def __init__(
        self,
        *,
        usage: PackLaneAttemptUsage | None = None,
        call_tool: str | None = None,
    ) -> None:
        self.requests: list[PackLaneAttemptRequest] = []
        self.usage = usage or PackLaneAttemptUsage(
            tokens=600, micro_usd=40000, wall_time_seconds=10
        )
        self.call_tool = call_tool

    async def __call__(self, request: PackLaneAttemptRequest) -> Attempt:
        self.requests.append(request)
        if self.call_tool is not None:
            await request.permission_gate(self.call_tool)
        return Attempt(
            node_run_id=f"node-run-{request.attempt_index}",
            ordinal=1,
            status=AttemptStatus.COMPLETED,
            finished_at=datetime.now(UTC),
            metrics={
                PACK_LANE_USAGE_METRICS_KEY: {
                    "tokens": self.usage.tokens,
                    "micro_usd": self.usage.micro_usd,
                    "wall_time_seconds": self.usage.wall_time_seconds,
                }
            },
        )


def _make_lane(
    store: FakeRunStore | None = None,
    spec: PackLaneSpec | None = None,
    *,
    runner: FakeRunner | None = None,
    quota_gate: object = None,
) -> tuple[PackLane, FakeRunStore, FakeSandboxBackend, FakeRunner]:
    store = store or FakeRunStore()
    backend = FakeSandboxBackend()
    runner = runner or FakeRunner()
    lane = PackLane(
        spec or _make_spec(),
        run_store=store,
        sandbox_selector=FakeSandboxSelector(backend),
        attempt_runner=runner,
        quota_gate=quota_gate,  # type: ignore[arg-type]
    )
    return lane, store, backend, runner


class TestPackLaneBudget:
    """Tests for the budget ledger data structure."""

    def test_valid_budget_creation(self):
        budget = PackLaneBudget(
            tokens=10000,
            micro_usd=500000,
            wall_time_seconds=300,
            workspace_id="ws-123",
            project_id="proj-456",
            goal_id="goal-789",
            parent_run_id="run-abc",
            pack_id="publisher.pack@1.0.0",
            model_id="gpt-4",
        )
        assert budget.tokens == 10000
        assert budget.micro_usd == 500000
        assert budget.wall_time_seconds == 300

    def test_negative_tokens_raises(self):
        with pytest.raises(ValueError, match="tokens must be a non-negative integer"):
            PackLaneBudget(
                tokens=-1,
                micro_usd=0,
                wall_time_seconds=0,
                workspace_id="ws",
                project_id="proj",
                goal_id="goal",
                parent_run_id="run",
                pack_id="pack",
                model_id="model",
            )

    def test_empty_workspace_id_raises(self):
        with pytest.raises(ValueError, match="workspace_id must be a non-empty string"):
            PackLaneBudget(
                tokens=0,
                micro_usd=0,
                wall_time_seconds=0,
                workspace_id="",
                project_id="proj",
                goal_id="goal",
                parent_run_id="run",
                pack_id="pack",
                model_id="model",
            )


class TestPackLaneSpec:
    """Tests for the lane specification."""

    def test_valid_spec_creation(self):
        spec = PackLaneSpec(
            lane_id="lane-test-123",
            pack_manifest=None,  # type: ignore
            pack_asset_id="my-graph",
            budget=_make_budget(),
            sandbox_config=None,  # type: ignore
            actor_principal_id="principal-1",
            allowed_tools=("read_file", "write_file"),
            execution_mode="interactive",
            parent_run_id="run-1",
            workspace_id="ws-1",
            project_id="proj-1",
            goal_id="goal-1",
        )

        assert spec.lane_id == "lane-test-123"
        assert spec.pack_asset_id == "my-graph"
        assert spec.allowed_tools == ("read_file", "write_file")
        assert spec.execution_mode == "interactive"

    def test_invalid_execution_mode_raises(self):
        with pytest.raises(ValueError, match="invalid execution_mode"):
            PackLaneSpec(
                pack_manifest=None,  # type: ignore
                pack_asset_id="asset",
                budget=_make_budget(),
                sandbox_config=None,  # type: ignore
                actor_principal_id="principal-1",
                execution_mode="invalid",
                parent_run_id="run",
                workspace_id="ws",
                project_id="proj",
                goal_id="goal",
            )

    def test_empty_pack_asset_id_raises(self):
        with pytest.raises(ValueError, match="pack_asset_id must be non-empty"):
            PackLaneSpec(
                pack_manifest=None,  # type: ignore
                pack_asset_id="",
                budget=_make_budget(),
                sandbox_config=None,  # type: ignore
                actor_principal_id="principal-1",
                parent_run_id="run",
                workspace_id="ws",
                project_id="proj",
                goal_id="goal",
            )

    def test_empty_actor_principal_id_raises(self):
        with pytest.raises(ValueError, match="actor_principal_id must be non-empty"):
            PackLaneSpec(
                pack_manifest=None,  # type: ignore
                pack_asset_id="asset",
                budget=_make_budget(),
                sandbox_config=None,  # type: ignore
                actor_principal_id="",
                parent_run_id="run",
                workspace_id="ws",
                project_id="proj",
                goal_id="goal",
            )

    def test_non_positive_goal_revision_raises(self):
        with pytest.raises(ValueError, match="goal_revision must be a positive integer"):
            PackLaneSpec(
                pack_manifest=None,  # type: ignore
                pack_asset_id="asset",
                budget=_make_budget(),
                sandbox_config=None,  # type: ignore
                actor_principal_id="principal-1",
                parent_run_id="run",
                workspace_id="ws",
                project_id="proj",
                goal_id="goal",
                goal_revision=0,
            )


class TestPackLaneReceipt:
    """Tests for the termination receipt."""

    def test_receipt_is_terminal_for_completed(self):
        budget = _make_budget()
        receipt = PackLaneReceipt(
            lane_id="lane-1",
            state=RunStatus.COMPLETED,
            budget_consumed=budget,
            budget_remaining=budget,
            termination_reason="done",
        )

        assert receipt.is_terminal() is True

    def test_receipt_is_terminal_for_failed_budget_exhaustion(self):
        # A budget ceiling is not a status of its own: the receipt records the
        # canonical FAILED status and the truthful cause in termination_reason.
        budget = _make_budget()
        receipt = PackLaneReceipt(
            lane_id="lane-1",
            state=RunStatus.FAILED,
            budget_consumed=budget,
            budget_remaining=budget,
            termination_reason="budget exhausted: mid-turn ceiling hit",
        )

        assert receipt.is_terminal() is True

    def test_receipt_not_terminal_for_running(self):
        budget = _make_budget()
        receipt = PackLaneReceipt(
            lane_id="lane-1",
            state=RunStatus.RUNNING,
            budget_consumed=budget,
            budget_remaining=budget,
            termination_reason="still running",
        )

        assert receipt.is_terminal() is False


class TestCreatePackLane:
    """Tests for the factory function."""

    def test_factory_creates_valid_spec(self):
        spec = create_pack_lane(
            pack_manifest=None,  # type: ignore
            pack_asset_id="builder-graph",
            budget=_make_budget(tokens=5000),
            sandbox_config=None,  # type: ignore
            actor_principal_id="principal-factory",
            parent_run_id="run-factory",
            workspace_id="ws-factory",
            project_id="proj-factory",
            goal_id="goal-factory",
            allowed_tools=("bash", "read", "write"),
            execution_mode="autonomous",
        )

        assert spec.pack_asset_id == "builder-graph"
        assert spec.allowed_tools == ("bash", "read", "write")
        assert spec.execution_mode == "autonomous"
        assert spec.budget.tokens == 5000
        assert spec.actor_principal_id == "principal-factory"


class TestPackLaneAttemptRequest:
    """The delegation payload fails fast on malformed input.

    The request is the one object the canonical executor consumes; the lane
    itself builds it from trusted state, but the contract guards the seam so
    a wiring mistake surfaces at construction, not inside an Attempt.
    """

    def _request(self, **overrides: object) -> PackLaneAttemptRequest:
        async def gate(tool_name: str) -> None:
            raise PackLaneSandboxError(f"denied: {tool_name}")

        values: dict[str, object] = {
            "lane_id": "lane-1",
            "run_id": "run-1",
            "node_id": "node-1",
            "attempt_index": 1,
            "budget_remaining": _make_budget(),
            "permission_gate": gate,
        }
        values.update(overrides)
        return PackLaneAttemptRequest(
            **values  # type: ignore[arg-type]
        )

    def test_valid_request_constructs(self):
        request = self._request()
        assert request.attempt_index == 1
        assert callable(request.permission_gate)

    def test_empty_run_id_is_rejected(self):
        with pytest.raises(ValueError, match="run_id must be a non-empty string"):
            self._request(run_id="")

    def test_empty_node_id_is_rejected(self):
        with pytest.raises(ValueError, match="node_id must be a non-empty string"):
            self._request(node_id="  ")

    def test_non_positive_attempt_index_is_rejected(self):
        with pytest.raises(ValueError, match="attempt_index must be a positive integer"):
            self._request(attempt_index=0)
        with pytest.raises(ValueError, match="attempt_index must be a positive integer"):
            self._request(attempt_index=True)  # bool is not an ordinal

    def test_non_callable_permission_gate_is_rejected(self):
        with pytest.raises(ValueError, match="permission_gate must be an awaitable callable"):
            self._request(permission_gate="not-a-gate")


class TestPackLaneErrors:
    """Tests for the error hierarchy."""

    def test_error_hierarchy(self):
        assert issubclass(PackLaneBudgetExhausted, PackLaneError)
        assert issubclass(PackLaneQuotaStop, PackLaneError)
        assert issubclass(PackLaneSandboxError, PackLaneError)
        assert issubclass(PackLanePackError, PackLaneError)

    def test_errors_are_runtime_errors(self):
        assert issubclass(PackLaneError, RuntimeError)


class TestDefaultUsageExtractor:
    """The Attempt.metrics extraction contract."""

    def test_reads_pack_lane_usage_metrics(self):
        attempt = Attempt(
            node_run_id="nr",
            ordinal=1,
            status=AttemptStatus.COMPLETED,
            finished_at=datetime.now(UTC),
            metrics={
                PACK_LANE_USAGE_METRICS_KEY: {"tokens": 12, "micro_usd": 34, "wall_time_seconds": 5}
            },
        )
        usage = default_usage_extractor(attempt)
        assert usage == PackLaneAttemptUsage(tokens=12, micro_usd=34, wall_time_seconds=5)

    def test_missing_metrics_read_as_zero(self):
        attempt = Attempt(
            node_run_id="nr",
            ordinal=1,
            status=AttemptStatus.COMPLETED,
            finished_at=datetime.now(UTC),
        )
        usage = default_usage_extractor(attempt)
        assert usage == PackLaneAttemptUsage(tokens=0, micro_usd=0, wall_time_seconds=0)

    def test_malformed_and_negative_values_read_as_zero(self):
        attempt = Attempt(
            node_run_id="nr",
            ordinal=1,
            status=AttemptStatus.COMPLETED,
            finished_at=datetime.now(UTC),
            metrics={
                PACK_LANE_USAGE_METRICS_KEY: {
                    "tokens": -3,
                    "micro_usd": "x",
                    "wall_time_seconds": True,
                }
            },
        )
        usage = default_usage_extractor(attempt)
        assert usage == PackLaneAttemptUsage(tokens=0, micro_usd=0, wall_time_seconds=0)


class TestPackLaneAdmission:
    """Admission resolves the pack asset and admits the child Run via the store."""

    async def test_admit_creates_child_run_from_pack_graph(self):
        lane, store, _backend, _ = _make_lane()
        receipt = await lane.admit()

        assert lane.state is RunStatus.CREATED
        assert receipt.state is RunStatus.CREATED
        assert lane.child_run is not None
        create = store.create_kwargs[0]
        assert create["node_count"] == 1  # the pack graph asset instantiated
        assert create["actor_principal_id"] == "principal-1"
        assert create["goal_id"] == "goal-1"
        assert create["goal_revision"] == 1
        provenance = create["provenance"]
        assert provenance["delegation_key"] == f"pack-lane:{lane.spec.lane_id}"
        assert provenance["pack_id"] == "publisher.pack"
        assert provenance["pack_asset_id"] == "lane-graph"
        # the child Run is admitted against its parent
        assert lane.child_run.parent_run_id == "run-parent"

    async def test_failed_sandbox_admission_settles_child_and_prevents_execution(self, monkeypatch):
        lane, store, backend, runner = _make_lane()

        async def refuse(*, config):
            raise RuntimeError("isolation unavailable")

        monkeypatch.setattr(backend, "spawn", refuse)
        with pytest.raises(RuntimeError, match="isolation unavailable"):
            await lane.admit()
        with pytest.raises(PackLaneError, match="sandbox"):
            await lane.execute()
        child = store.runs[lane.child_run.run_id]
        assert child.status is RunStatus.CANCELLED
        assert store.transitions == [(child.run_id, RunStatus.CANCELLED)]
        assert "isolation unavailable" in child.error
        assert runner.requests == []

    async def test_admit_spawns_sandbox_once(self):
        lane, _, backend, _ = _make_lane()
        await lane.admit()
        assert len(backend.spawned) == 1
        assert lane.child_run is not None

    async def test_double_admit_raises(self):
        lane, _, _, _ = _make_lane()
        await lane.admit()
        with pytest.raises(PackLaneError, match="lane already admitted"):
            await lane.admit()

    async def test_execute_without_admit_raises(self):
        lane, _, _, _ = _make_lane()
        with pytest.raises(PackLaneError, match="lane not admitted"):
            await lane.execute()

    async def test_unknown_pack_asset_fails_admission(self):
        lane, _, _, _ = _make_lane(spec=_make_spec(pack_asset_id="missing-asset"))
        with pytest.raises(PackLanePackError, match="missing-asset"):
            await lane.admit()

    async def test_multi_node_pack_graph_is_rejected_at_admission(self):
        # A lane performs no graph traversal of its own: walking a multi-node
        # graph in definition order would ignore topology and edge conditions
        # and duplicate the canonical graph executor's authority. Admission
        # refuses it before any child Run or sandbox exists.
        lane, store, backend, _ = _make_lane(
            spec=_make_spec(pack_manifest=_make_graph_manifest("n1", "n2"))
        )
        with pytest.raises(PackLanePackError, match="single-node graph assets"):
            await lane.admit()
        assert store.create_kwargs == []
        assert backend.spawned == []

    async def test_edged_pack_graph_is_rejected_at_admission(self):
        # Even one edge implies topology the lane must not interpret; only
        # the canonical graph executor may traverse edges. A single node with
        # a self-edge isolates the edge branch of the admission guard.
        manifest = _make_graph_manifest("n1", edges=(("n1", "n1"),))
        lane, store, backend, _ = _make_lane(spec=_make_spec(pack_manifest=manifest))
        with pytest.raises(PackLanePackError, match=r"1 node\(s\) and 1 edge\(s\)"):
            await lane.admit()
        assert store.create_kwargs == []
        assert backend.spawned == []


class TestPackLaneExecutionLoop:
    """The real execution loop: budget, permissions, quota, truthful receipts."""

    async def test_loop_executes_every_node_via_the_runner(self):
        lane, store, _, runner = _make_lane()
        await lane.admit()
        receipt = await lane.execute()

        assert lane.state is RunStatus.COMPLETED
        assert receipt.state is RunStatus.COMPLETED
        assert receipt.is_terminal() is True
        assert len(runner.requests) == 1
        assert [r.attempt_index for r in runner.requests] == [1]
        assert all(r.run_id == lane.child_run.run_id for r in runner.requests)
        assert len(receipt.attempt_ids) == 1
        # the child Run walked the canonical lifecycle (created -> queued ->
        # running) and terminalized completed
        assert store.transitions == [
            (lane.child_run.run_id, RunStatus.QUEUED),
            (lane.child_run.run_id, RunStatus.RUNNING),
            (lane.child_run.run_id, RunStatus.COMPLETED),
        ]

    async def test_budget_accumulates_from_attempt_usage(self):
        runner = FakeRunner(
            usage=PackLaneAttemptUsage(tokens=600, micro_usd=40000, wall_time_seconds=10)
        )
        lane, _, _, _ = _make_lane(runner=runner)
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.COMPLETED
        assert lane.budget_consumed.tokens == 600
        assert lane.budget_consumed.micro_usd == 40000
        assert lane.budget_consumed.wall_time_seconds == 10
        assert lane.budget_remaining.tokens == 400
        assert lane.budget_remaining.micro_usd == 60000
        # the runner call saw the budget remaining *before* its attempt
        assert runner.requests[0].budget_remaining.tokens == 1000

    async def test_midturn_budget_exhaustion_stops_the_lane_with_a_truthful_receipt(self):
        # PackLaneAttemptRequest carries the remaining-budget snapshot so the
        # wired executor can check the ceiling *during* its turn; hitting it
        # mid-turn surfaces as PackLaneBudgetExhausted and the lane stops
        # itself with a truthful receipt — it does not stop the fleet.
        async def exhausts_mid_turn(request: PackLaneAttemptRequest) -> Attempt:
            raise PackLaneBudgetExhausted(
                f"mid-turn ceiling hit with tokens={request.budget_remaining.tokens} left"
            )

        lane, _, _, _ = _make_lane(runner=exhausts_mid_turn)  # type: ignore[arg-type]
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.FAILED
        assert receipt.is_terminal() is True
        assert receipt.attempt_ids == ()  # the interrupted Attempt never completed
        assert "budget exhausted: mid-turn ceiling" in receipt.termination_reason

    async def test_zero_budget_never_starts_an_attempt(self):
        runner = FakeRunner()
        spec_budget = _make_budget(tokens=0, micro_usd=0, wall_time_seconds=0)
        spec = _make_spec(budget=spec_budget)
        lane, _, _, _ = _make_lane(spec=spec, runner=runner)
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.FAILED
        assert "budget exhausted" in receipt.termination_reason
        assert runner.requests == []
        assert receipt.attempt_ids == ()

    async def test_disallowed_tool_denied_fail_closed(self):
        runner = FakeRunner(call_tool="network_fetch")  # allowlist is ("read_file",)
        lane, _, _, _ = _make_lane(runner=runner)
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.FAILED
        assert "network_fetch" in receipt.termination_reason
        assert "outside the lane allowlist" in receipt.termination_reason
        assert len(runner.requests) == 1  # the first Attempt carried the denial

    async def test_allowed_tool_passes_the_permission_gate(self):
        runner = FakeRunner(call_tool="read_file")  # allowlist is ("read_file",)
        lane, _, _, _ = _make_lane(runner=runner)
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.COMPLETED
        assert len(runner.requests) == 1

    async def test_empty_allowlist_denies_every_tool(self):
        runner = FakeRunner(call_tool="read_file")
        spec = _make_spec(allowed_tools=())
        lane, _, _, _ = _make_lane(spec=spec, runner=runner)
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.FAILED
        assert "outside the lane allowlist" in receipt.termination_reason

    async def test_quota_stop_is_a_hard_stop_with_an_honest_reason(self):
        calls = {"count": 0}

        async def quota_gate() -> bool:
            calls["count"] += 1
            return True  # the fleet-wide window is exhausted

        runner = FakeRunner()
        lane, _, _, _ = _make_lane(runner=runner, quota_gate=quota_gate)
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.FAILED
        assert receipt.is_terminal() is True
        # the minted child-run node id rides in the reason; the stable part is
        # that the hard stop names the attempt it refused to start
        assert "fleet quota window exhausted before attempt 1 (node" in receipt.termination_reason
        assert runner.requests == []  # hard stop: no Attempt started
        assert calls["count"] == 1  # consulted once, ahead of the lane's only node

    async def test_quota_stop_corrupts_no_other_lane_receipt(self):
        async def always_exhausted() -> bool:
            return True

        first, _, _, _ = _make_lane()
        await first.admit()
        first_receipt = await first.execute()
        assert first_receipt.state is RunStatus.COMPLETED

        second, _, _, _ = _make_lane(quota_gate=always_exhausted)
        await second.admit()
        second_receipt = await second.execute()

        # the stopped lane's receipt is its own; the finished lane's receipt
        # is untouched and still says what happened
        assert second_receipt.state is RunStatus.FAILED
        assert "quota stop" in second_receipt.termination_reason
        assert second_receipt.termination_reason != first_receipt.termination_reason
        assert first_receipt.state is RunStatus.COMPLETED
        assert first_receipt.termination_reason == "pack execution completed"
        assert len(first_receipt.attempt_ids) == 1
        assert second_receipt.attempt_ids == ()

    async def test_child_run_settles_failed_on_budget_exhaustion(self):
        async def exhausts_mid_turn(request: PackLaneAttemptRequest) -> Attempt:
            raise PackLaneBudgetExhausted("mid-turn ceiling hit with tokens=0 left")

        lane, store, _, _ = _make_lane(runner=exhausts_mid_turn)  # type: ignore[arg-type]
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.FAILED
        child = store.runs[lane.child_run.run_id]
        assert child.status is RunStatus.FAILED
        assert "budget exhausted" in (child.error or "")

    async def test_runner_failure_yields_failed_receipt(self):
        async def broken_runner(request: PackLaneAttemptRequest) -> Attempt:
            raise RuntimeError("provider unavailable")

        lane, store, _, _ = _make_lane(runner=broken_runner)  # type: ignore[arg-type]
        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.FAILED
        assert "provider unavailable" in receipt.termination_reason
        child = store.runs[lane.child_run.run_id]
        assert child.status is RunStatus.FAILED


class TestPackLaneSandboxLifecycle:
    """Sandbox teardown goes through the backend that spawned the instance."""

    async def test_execute_destroys_sandbox_via_selected_backend(self):
        lane, _, backend, _ = _make_lane()
        await lane.admit()
        instance = backend.spawned[0]
        await lane.execute()

        assert backend.destroyed == [instance]

    async def test_stop_destroys_sandbox_and_cancels_child_run(self):
        lane, store, backend, _ = _make_lane()
        await lane.admit()
        receipt = await lane.stop("supervisor asked")

        assert receipt.state is RunStatus.CANCELLED
        assert backend.destroyed == [backend.spawned[0]]
        child = store.runs[lane.child_run.run_id]
        assert child.status is RunStatus.CANCELLED

    async def test_stop_after_terminal_state_is_truthful(self):
        lane, _, _, _ = _make_lane()
        await lane.admit()
        await lane.execute()
        receipt = await lane.stop("late stop")

        assert receipt.state is RunStatus.COMPLETED
        assert receipt.termination_reason == "already terminal: completed"


class TestPackLaneReclaim:
    """A lane killed mid-run: lapsed-lease Attempts are reclaimed canonically."""

    def _expired_attempt(self, node_run_id: str) -> Attempt:
        lease = ExecutionLease(
            node_run_id=node_run_id,
            attempt_id=f"attempt-{node_run_id}",
            lease_epoch=1,
            holder="dead-worker",
            issued_at=datetime.now(UTC) - timedelta(seconds=60),
            expires_at=datetime.now(UTC) - timedelta(seconds=30),
        )
        return Attempt(
            attempt_id=f"attempt-{node_run_id}",
            node_run_id=node_run_id,
            ordinal=1,
            status=AttemptStatus.RUNNING,
            execution_lease=lease,
        )

    def _live_attempt(self, node_run_id: str) -> Attempt:
        lease = ExecutionLease(
            node_run_id=node_run_id,
            attempt_id=f"attempt-{node_run_id}",
            lease_epoch=1,
            holder="live-worker",
            issued_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(seconds=300),
        )
        return Attempt(
            attempt_id=f"attempt-{node_run_id}",
            node_run_id=node_run_id,
            ordinal=1,
            status=AttemptStatus.RUNNING,
            execution_lease=lease,
        )

    async def test_lapsed_lease_attempt_is_reclaimed(self):
        lane, store, _, _ = _make_lane()
        await lane.admit()
        run_id = lane.child_run.run_id
        store.add_node_run(run_id, "node-run-1")
        store.add_attempt("node-run-1", self._expired_attempt("node-run-1"))

        receipt = await lane.reclaim_attempts()

        assert receipt.state is RunStatus.CREATED
        assert "reclaimed 1 attempts" in receipt.termination_reason
        assert "attempt-node-run-1" in receipt.attempt_ids
        settled = store.attempts["node-run-1"][0]
        assert settled.status is AttemptStatus.CANCELLED
        assert settled.cancellation_cause is CancellationCause.RECOVERED

    async def test_live_lease_attempt_is_left_to_resume(self):
        lane, store, _, _ = _make_lane()
        await lane.admit()
        run_id = lane.child_run.run_id
        store.add_node_run(run_id, "node-run-1")
        store.add_attempt("node-run-1", self._live_attempt("node-run-1"))

        receipt = await lane.reclaim_attempts()

        assert "reclaimed 0 attempts" in receipt.termination_reason
        assert store.attempts["node-run-1"][0].status is AttemptStatus.RUNNING

    async def test_terminal_attempts_are_never_reclaimed(self):
        lane, store, _, _ = _make_lane()
        await lane.admit()
        run_id = lane.child_run.run_id
        store.add_node_run(run_id, "node-run-1")
        done = Attempt(
            attempt_id="attempt-done",
            node_run_id="node-run-1",
            ordinal=1,
            status=AttemptStatus.COMPLETED,
            finished_at=datetime.now(UTC),
        )
        store.add_attempt("node-run-1", done)

        receipt = await lane.reclaim_attempts()

        assert "reclaimed 0 attempts" in receipt.termination_reason
        assert store.attempts["node-run-1"][0].status is AttemptStatus.COMPLETED

    async def test_reclaim_before_admit_is_empty(self):
        lane, _, _, _ = _make_lane()
        receipt = await lane.reclaim_attempts()
        assert "reclaimed 0 attempts" in receipt.termination_reason

    async def test_stop_reclaims_lapsed_inflight_attempts_into_the_receipt(self):
        # stop() reclaims lapsed-lease Attempts before teardown (its documented
        # contract), so a graceful stop's receipt carries the full evidence.
        lane, store, backend, _ = _make_lane()
        await lane.admit()
        run_id = lane.child_run.run_id
        store.add_node_run(run_id, "node-run-1")
        store.add_attempt("node-run-1", self._expired_attempt("node-run-1"))

        receipt = await lane.stop("supervisor asked")

        assert receipt.state is RunStatus.CANCELLED
        assert "attempt-node-run-1" in receipt.attempt_ids
        settled = store.attempts["node-run-1"][0]
        assert settled.status is AttemptStatus.CANCELLED
        assert settled.cancellation_cause is CancellationCause.RECOVERED
        assert backend.destroyed == [backend.spawned[0]]


class TestPackLaneAgainstCanonicalStore:
    """The lane's delegation holds against a real production-shaped RunStore.

    Every fake-backed assertion above is replayed here with the reference
    lifecycle store: the pack graph instantiates as the child Run's Graph, the
    child Run walks the canonical lifecycle (created -> queued -> running ->
    completed), and each Attempt lands as a durable NodeRun under it.
    """

    async def test_end_to_end_pack_lane_on_canonical_store(self):
        projects = InMemoryProjectScopeStore()
        root = await projects.create_root("ws-lane")
        project = await projects.create(
            workspace_id="ws-lane", parent_project_id=root.project_id, name="Lane"
        )
        store = InMemoryRunStore(project_store=projects)

        # Delegation requires a real parent Run (#47): create one canonically.
        parent = await store.create_run(
            Graph(workspace_id="ws-lane", project_id=project.project_id, name="parent"),
            actor_principal_id="principal-lane",
        )

        async def runner(request: PackLaneAttemptRequest) -> Attempt:
            node_run = await store.create_node_run(request.run_id, node_id=request.node_id)
            return Attempt(
                node_run_id=node_run.node_run_id,
                ordinal=1,
                status=AttemptStatus.COMPLETED,
                finished_at=datetime.now(UTC),
                metrics={
                    PACK_LANE_USAGE_METRICS_KEY: {
                        "tokens": 100,
                        "micro_usd": 5000,
                        "wall_time_seconds": 2,
                    }
                },
            )

        spec = _make_spec(
            pack_manifest=_make_graph_manifest("plan"),
            budget=_make_budget(
                workspace_id="ws-lane",
                project_id=project.project_id,
                parent_run_id=parent.run_id,
            ),
            workspace_id="ws-lane",
            project_id=project.project_id,
            parent_run_id=parent.run_id,
        )
        backend = FakeSandboxBackend()
        lane = PackLane(
            spec,
            run_store=store,
            sandbox_selector=FakeSandboxSelector(backend),
            attempt_runner=runner,
        )

        await lane.admit()
        receipt = await lane.execute()

        assert receipt.state is RunStatus.COMPLETED
        assert receipt.termination_reason == "pack execution completed"
        assert len(receipt.attempt_ids) == 1
        assert lane.budget_consumed.tokens == 100
        child = await store.get_run(lane.child_run.run_id)
        assert child is not None and child.status is RunStatus.COMPLETED
        node_runs = await store.list_node_runs(lane.child_run.run_id)
        assert [n.node_id for n in node_runs] == [
            n.node_id for n in lane.child_run.graph.materialize().nodes
        ]
        assert backend.destroyed == [backend.spawned[0]]


# Known remaining gaps for issue #2826 (recorded, not hidden):
# - end-to-end first-party pack run on a real repository with the egress ratchet
# - Blast Door landlock/seccomp integration tests at the lane level
# - UI/Agent/API parity harness
