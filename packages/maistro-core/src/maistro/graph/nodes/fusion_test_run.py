"""`fusion.test_run` — Run tests for each candidate before judging.

This is stage 2 of the Best-of-N fusion contract (#2827). The node takes the lanes
from fan_out and runs their tests in isolation. Results are recorded per candidate.
A candidate with failing required tests cannot outrank a passing one unless the
rubric says so, and the surface shows that it did.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping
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
    """Output from the fusion test-run stage.

    ``candidates`` is shaped for the judge stage's input: one dict per tested
    lane that actually has a worktree, carrying the lane's recorded
    ``TestResult`` dump plus the lane metadata and work content the lane child
    Run produced (``diff_summary``/``file_changes`` when the lane emitted
    them). The canonical executor merges immediate-predecessor outputs into
    the next stage's inputs by field name, so this field is what carries the
    tested candidates into ``fusion.judge`` — without it the judge runs on an
    empty candidate list while test results exist. A lane without a worktree
    is recorded as a failed ``TestResult`` only: there is nothing to judge.
    """

    test_results: list[TestResult] = Field(default_factory=list)
    candidates: list[dict[str, Any]] = Field(default_factory=list)


def _candidate_from_lane(lane_data: Mapping[str, Any], result: TestResult) -> dict[str, Any]:
    """One judge-shaped candidate dict for a tested lane.

    The candidate carries the lane's recorded ``TestResult`` dump plus the
    work content the lane's child Run produced: ``diff_summary`` and
    ``file_changes`` pass through from the lane's captured outputs when the
    lane graph emitted them (fusion.fan_out records the lane's terminal node
    output on the lane). The stage never invents work content — a lane that
    produced none yields a candidate whose test results still rank it.
    """

    outputs = lane_data.get("outputs")
    outputs = outputs if isinstance(outputs, Mapping) else {}
    raw_changes = outputs.get("file_changes")
    file_changes = (
        [change for change in raw_changes if isinstance(change, dict)]
        if isinstance(raw_changes, list)
        else []
    )
    return {
        "lane_id": str(lane_data.get("lane_id", "")),
        "run_id": lane_data.get("run_id"),
        "worktree_path": str(lane_data.get("worktree_path", "")),
        "test_results": result.model_dump(),
        "diff_summary": str(outputs.get("diff_summary", "")),
        "file_changes": file_changes,
    }


_PYTEST_COUNT = re.compile(r"\b(\d+) (passed|failed|errors?)\b")


def _parse_pytest_counts(output: str) -> tuple[int, int, int]:
    """Parse pytest's numeric summary counts from captured output.

    Counts come from ``<N> passed|failed|errors`` occurrences — pytest's own
    summary wording — not from substring hits: ``3 passed in 0.02s`` parses
    as 3, and the word "error" inside a warning's text (no count before it)
    is not a failed test. Totals cover the outcomes pytest reports; skips and
    deselections are neither passes nor failures and are left out by design.
    """

    passed = failed = errored = 0
    for count, word in _PYTEST_COUNT.findall(output):
        n = int(count)
        if word == "passed":
            passed += n
        elif word == "failed":
            failed += n
        else:
            errored += n
    return passed + failed + errored, passed, failed + errored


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

            # Parse test counts from pytest's own numeric summary wording.
            output = result.stdout + result.stderr
            passed = result.returncode == 0

            total, passed_count, failed_count = _parse_pytest_counts(output)

            return passed, total, passed_count, failed_count, 0.0, output

        except subprocess.TimeoutExpired:
            return False, 0, 0, 0, float(timeout_seconds), f"Test timeout after {timeout_seconds}s"
        except Exception as exc:
            return False, 0, 0, 0, 0.0, str(exc)

    async def _execute(self, inputs: FusionTestRunIn, ctx: NodeContext) -> FusionTestRunOut:
        test_results: list[TestResult] = []
        candidates: list[dict[str, Any]] = []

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
            candidates.append(_candidate_from_lane(lane_data, result))

        return FusionTestRunOut(test_results=test_results, candidates=candidates)
