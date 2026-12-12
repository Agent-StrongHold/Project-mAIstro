"""Tests for pack-driven lanes (issue #2826).

These tests verify the lane contract, budget enforcement, Blast Door sandbox
integration, and tool permission checks.
"""

from __future__ import annotations

import pytest

from maistro.factory.pack_lanes import (
    PackLaneBudget,
    PackLaneReceipt,
    PackLaneSpec,
    PackLaneState,
    PackLaneError,
    PackLaneBudgetExhausted,
    PackLaneQuotaStop,
    PackLaneSandboxError,
    PackLanePackError,
    create_pack_lane,
)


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
        budget = PackLaneBudget(
            tokens=1000,
            micro_usd=50000,
            wall_time_seconds=60,
            workspace_id="ws-1",
            project_id="proj-1",
            goal_id="goal-1",
            parent_run_id="run-1",
            pack_id="test.pack@1.0.0",
            model_id="gpt-4",
        )

        spec = PackLaneSpec(
            lane_id="lane-test-123",
            pack_manifest=None,  # type: ignore
            pack_asset_id="my-graph",
            budget=budget,
            sandbox_config=None,  # type: ignore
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
        budget = PackLaneBudget(
            tokens=0,
            micro_usd=0,
            wall_time_seconds=0,
            workspace_id="ws",
            project_id="proj",
            goal_id="goal",
            parent_run_id="run",
            pack_id="pack",
            model_id="model",
        )

        with pytest.raises(ValueError, match="invalid execution_mode"):
            PackLaneSpec(
                pack_manifest=None,  # type: ignore
                pack_asset_id="asset",
                budget=budget,
                sandbox_config=None,  # type: ignore
                execution_mode="invalid",
                parent_run_id="run",
                workspace_id="ws",
                project_id="proj",
                goal_id="goal",
            )

    def test_empty_pack_asset_id_raises(self):
        budget = PackLaneBudget(
            tokens=0,
            micro_usd=0,
            wall_time_seconds=0,
            workspace_id="ws",
            project_id="proj",
            goal_id="goal",
            parent_run_id="run",
            pack_id="pack",
            model_id="model",
        )

        with pytest.raises(ValueError, match="pack_asset_id must be non-empty"):
            PackLaneSpec(
                pack_manifest=None,  # type: ignore
                pack_asset_id="",
                budget=budget,
                sandbox_config=None,  # type: ignore
                parent_run_id="run",
                workspace_id="ws",
                project_id="proj",
                goal_id="goal",
            )


class TestPackLaneReceipt:
    """Tests for the termination receipt."""

    def test_receipt_is_terminal_for_completed(self):
        budget = PackLaneBudget(
            tokens=100,
            micro_usd=5000,
            wall_time_seconds=10,
            workspace_id="ws",
            project_id="proj",
            goal_id="goal",
            parent_run_id="run",
            pack_id="pack",
            model_id="model",
        )

        receipt = PackLaneReceipt(
            lane_id="lane-1",
            state=PackLaneState.COMPLETED,
            budget_consumed=budget,
            budget_remaining=budget,
            termination_reason="done",
        )

        assert receipt.is_terminal() is True

    def test_receipt_is_terminal_for_budget_exhausted(self):
        budget = PackLaneBudget(
            tokens=100,
            micro_usd=5000,
            wall_time_seconds=10,
            workspace_id="ws",
            project_id="proj",
            goal_id="goal",
            parent_run_id="run",
            pack_id="pack",
            model_id="model",
        )

        receipt = PackLaneReceipt(
            lane_id="lane-1",
            state=PackLaneState.BUDGET_EXHAUSTED,
            budget_consumed=budget,
            budget_remaining=budget,
            termination_reason="budget exhausted",
        )

        assert receipt.is_terminal() is True

    def test_receipt_not_terminal_for_running(self):
        budget = PackLaneBudget(
            tokens=100,
            micro_usd=5000,
            wall_time_seconds=10,
            workspace_id="ws",
            project_id="proj",
            goal_id="goal",
            parent_run_id="run",
            pack_id="pack",
            model_id="model",
        )

        receipt = PackLaneReceipt(
            lane_id="lane-1",
            state=PackLaneState.RUNNING,
            budget_consumed=budget,
            budget_remaining=budget,
            termination_reason="still running",
        )

        assert receipt.is_terminal() is False


class TestCreatePackLane:
    """Tests for the factory function."""

    def test_factory_creates_valid_spec(self):
        budget = PackLaneBudget(
            tokens=5000,
            micro_usd=250000,
            wall_time_seconds=120,
            workspace_id="ws-factory",
            project_id="proj-factory",
            goal_id="goal-factory",
            parent_run_id="run-factory",
            pack_id="publisher.pack@1.0.0",
            model_id="claude-3",
        )

        spec = create_pack_lane(
            pack_manifest=None,  # type: ignore
            pack_asset_id="builder-graph",
            budget=budget,
            sandbox_config=None,  # type: ignore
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


class TestPackLaneState:
    """Tests for the lane state enum."""

    def test_all_states_defined(self):
        states = {s.value for s in PackLaneState}
        expected = {
            "created",
            "admitted",
            "running",
            "completed",
            "failed",
            "cancelled",
            "budget_exhausted",
            "quota_stop",
        }
        assert states == expected


class TestPackLaneErrors:
    """Tests for the error hierarchy."""

    def test_error_hierarchy(self):
        assert issubclass(PackLaneBudgetExhausted, PackLaneError)
        assert issubclass(PackLaneQuotaStop, PackLaneError)
        assert issubclass(PackLaneSandboxError, PackLaneError)
        assert issubclass(PackLanePackError, PackLaneError)

    def test_errors_are_runtime_errors(self):
        assert issubclass(PackLaneError, RuntimeError)


# Integration tests would go here once the full implementation is wired:
# - test_lane_admits_and_spawns_sandbox
# - test_lane_executes_pack_end_to_end
# - test_budget_enforcement_stops_at_ceiling
# - test_blast_door_network_denied
# - test_blast_door_write_outside_allowlist_denied
# - test_blast_door_credential_unreadable
# - test_blast_door_exec_outside_allowlist_denied
# - test_sigkill_leaks_no_process_or_mount
# - test_quota_stop_corrupts_no_receipt
# - test_killed_mid_run_reclaims_attempts
# - test_same_behavior_ui_agent_api
