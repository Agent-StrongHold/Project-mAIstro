"""`fusion.test_run` — Run tests for each candidate before judging.

This is stage 2 of the Best-of-N fusion contract (#2827). The node takes the lanes
from fan_out and runs their tests in isolation. Results are recorded per candidate.
A candidate with failing required tests cannot outrank a passing one unless the
rubric says so, and the surface shows that it did.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from maistro.graph.nodes import register_node
from maistro.graph.nodes.base import (
    BaseNode,
    NodeContext,
    ReplaySemantics,
)
from maistro.graph.nodes.fusion_paths import FUSION_WORKTREE_ROOT


class TestResult(BaseModel):
    """Test results for one candidate."""

    lane_id: str
    run_id: str | None = None
    passed: bool = False
    total_tests: int = 0
    passed_tests: int = 0
    failed_tests: int = 0
    skipped_tests: int = 0
    duration_seconds: float = 0.0
    output: str = ""
    error: str | None = None
    required_tests_passed: bool = True  # Whether all required tests passed


class FusionTestRunIn(BaseModel):
    """Inputs for the fusion test-run stage."""

    lanes: list[dict[str, Any]] = Field(default_factory=list, description="Lanes from fan_out")
    required_test_patterns: list[str] = Field(
        default_factory=lambda: ["test_*.py"],
        description="Patterns for required tests (must pass to be eligible)",
    )
    optional_test_patterns: list[str] = Field(
        default_factory=list,
        description="Patterns for optional tests (informational)",
    )
    timeout_seconds: int = Field(default=300, gt=0, description="Timeout per candidate test run")
    worktree_base_path: str = Field(
        default=str(FUSION_WORKTREE_ROOT), description="Base path for isolated worktrees"
    )


class FusionTestRunOut(BaseModel):
    """Output from the fusion test-run stage."""

    test_results: list[TestResult] = Field(default_factory=list)
    candidates_with_passing_required: int = 0
    total_candidates: int = 0


@register_node
class FusionTestRunNode(BaseNode[FusionTestRunIn, FusionTestRunOut]):
    kind: ClassVar[str] = "fusion.test_run"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = FusionTestRunIn
    output_schema: ClassVar[type[BaseModel]] = FusionTestRunOut
    cost_hint: ClassVar[float] = 3.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.IDEMPOTENT
    external_io: ClassVar[bool] = True
    display_name: ClassVar[str] = "Fusion: Test Run"
    description: ClassVar[str] = (
        "Run tests for each candidate in isolation. Results recorded per candidate. "
        "Required test failures block candidate from outranking passing ones."
    )

    async def _run_tests_in_worktree(
        self,
        worktree_path: str,
        test_patterns: list[str],
        timeout_seconds: int,
    ) -> tuple[bool, int, int, int, float, str]:
        """Run tests in a worktree and return results."""
        if not worktree_path or not Path(worktree_path).exists():
            return False, 0, 0, 0, 0.0, "Worktree does not exist"

        # Find test files matching patterns
        test_files: list[str] = []
        for pattern in test_patterns:
            test_files.extend(str(p) for p in Path(worktree_path).rglob(pattern))

        if not test_files:
            return True, 0, 0, 0, 0.0, "No tests found"

        # Run pytest with JSON output
        cmd = [
            "uv",
            "run",
            "pytest",
            "--tb=short",
            "-q",
            f"--timeout={timeout_seconds}",
            *test_files,
        ]

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                cwd=worktree_path,
                timeout=timeout_seconds + 30,
            )

            # Parse output for test counts (simplified)
            output = result.stdout + result.stderr
            passed = result.returncode == 0

            # Simple parsing - in production use pytest-json-report
            total = output.count("passed") + output.count("failed") + output.count("error")
            passed_count = output.count("passed")
            failed_count = output.count("failed") + output.count("error")
            output.count("skipped")

            return passed, total, passed_count, failed_count, 0.0, output

        except subprocess.TimeoutExpired:
            return False, 0, 0, 0, float(timeout_seconds), f"Test timeout after {timeout_seconds}s"
        except Exception as exc:
            return False, 0, 0, 0, 0.0, str(exc)

    async def _execute(self, inputs: FusionTestRunIn, ctx: NodeContext) -> FusionTestRunOut:
        test_results: list[TestResult] = []
        passing_required = 0

        for lane_data in inputs.lanes:
            lane_id = lane_data.get("lane_id", "")
            worktree_path = lane_data.get("worktree_path", "")
            run_id = lane_data.get("run_id")

            if not worktree_path:
                test_results.append(
                    TestResult(
                        lane_id=lane_id,
                        run_id=run_id,
                        passed=False,
                        error="No worktree path",
                        required_tests_passed=False,
                    )
                )
                continue

            # Run required tests
            (
                req_passed,
                req_total,
                req_passed_count,
                req_failed,
                req_duration,
                req_output,
            ) = await self._run_tests_in_worktree(
                worktree_path, inputs.required_test_patterns, inputs.timeout_seconds
            )

            # Run optional tests
            (
                opt_passed,
                opt_total,
                opt_passed_count,
                opt_failed,
                opt_duration,
                opt_output,
            ) = await self._run_tests_in_worktree(
                worktree_path, inputs.optional_test_patterns, inputs.timeout_seconds
            )

            total_tests = req_total + opt_total
            passed_tests = req_passed_count + opt_passed_count
            failed_tests = req_failed + opt_failed
            both_passed = req_passed and opt_passed

            result = TestResult(
                lane_id=lane_id,
                run_id=run_id,
                passed=both_passed,
                total_tests=total_tests,
                passed_tests=passed_tests,
                failed_tests=failed_tests,
                duration_seconds=req_duration + opt_duration,
                output=req_output + "\n" + opt_output,
                required_tests_passed=req_passed,
            )
            test_results.append(result)

            if req_passed:
                passing_required += 1

        return FusionTestRunOut(
            test_results=test_results,
            candidates_with_passing_required=passing_required,
            total_candidates=len(inputs.lanes),
        )
