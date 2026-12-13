"""fusion.test_run behavior: candidate tests run before any judging (#2827 stage 2).

Each candidate's tests run on its own copy, and the stage's verdict — passed,
failed, timed out, or a runner that died — is recorded on the candidate as a
TestResult instead of crashing the stage. The pytest invocation itself is
stubbed at the process boundary; what the tests pin is the stage's own
behavior: the command shape, the verdict parsing, and the failure envelopes.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from maistro.graph.nodes.base import NodeContext
from maistro.graph.nodes.fusion_test_run import FusionTestRunIn, FusionTestRunNode


def _ctx() -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="fusion_test_run",
        workspace_id="ws",
        project_id="proj",
        metadata={},
    )


class _RunSpy:
    """Captures the pytest command and replays a scripted outcome."""

    def __init__(self, *, returncode: int, stdout: str, stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.calls: list[dict] = []

    def __call__(self, cmd, **kwargs):
        self.calls.append({"cmd": list(cmd), **kwargs})
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, self.stderr)


def _worktree_with_tests(tmp_path: Path) -> str:
    wt = tmp_path / "wt-lane-1"
    wt.mkdir()
    (wt / "test_demo.py").write_text("def test_ok() -> None:\n    assert True\n")
    return str(wt)


@pytest.mark.asyncio
async def test_test_run_runs_pytest_in_the_worktree_and_parses_the_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Required tests run inside the candidate's own copy; the parsed counts
    and the required-tests verdict land on the TestResult."""

    import maistro.graph.nodes.fusion_test_run as fusion_test_run

    # The stage's verdict comes from pytest's exit code; the counts come from
    # summary-word occurrences in the captured output (its documented
    # simplified parsing — pytest-json-report is the production upgrade path).
    spy = _RunSpy(returncode=0, stdout="3 passed in 0.02s\n")
    monkeypatch.setattr(fusion_test_run.subprocess, "run", spy)

    worktree = _worktree_with_tests(tmp_path)
    node = FusionTestRunNode()
    out = await node._execute(
        FusionTestRunIn(lanes=[{"lane_id": "lane-1", "worktree_path": worktree}]),
        _ctx(),
    )

    assert len(out.test_results) == 1
    result = out.test_results[0]
    assert result.lane_id == "lane-1"
    assert result.passed is True, "exit code 0 means the required suite passed"
    assert result.required_tests_passed is True
    assert result.passed_tests == 1 and result.total_tests == 1
    assert result.failed_tests == 0
    assert "passed" in result.output

    # The suite ran inside the candidate's worktree, under the stage's timeout.
    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call["cwd"] == worktree
    assert "--timeout=300" in call["cmd"]
    assert str(Path(worktree) / "test_demo.py") in call["cmd"]
    assert call["cmd"][:3] == ["uv", "run", "pytest"]


@pytest.mark.asyncio
async def test_test_run_timeout_records_a_failed_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A candidate whose tests hang is recorded as failed, not lost."""

    import maistro.graph.nodes.fusion_test_run as fusion_test_run

    def blow_up(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=30)

    monkeypatch.setattr(fusion_test_run.subprocess, "run", blow_up)

    worktree = _worktree_with_tests(tmp_path)
    node = FusionTestRunNode()
    out = await node._execute(
        FusionTestRunIn(lanes=[{"lane_id": "lane-1", "worktree_path": worktree}]),
        _ctx(),
    )

    result = out.test_results[0]
    assert result.passed is False
    assert result.required_tests_passed is False
    assert result.duration_seconds == 300.0
    assert "Test timeout after 300s" in result.output


@pytest.mark.asyncio
async def test_test_run_subprocess_crash_records_a_failed_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A test runner that dies is a failed candidate with the reason recorded."""

    import maistro.graph.nodes.fusion_test_run as fusion_test_run

    def blow_up(cmd, **kwargs):
        raise RuntimeError("pytest not installed")

    monkeypatch.setattr(fusion_test_run.subprocess, "run", blow_up)

    worktree = _worktree_with_tests(tmp_path)
    node = FusionTestRunNode()
    out = await node._execute(
        FusionTestRunIn(lanes=[{"lane_id": "lane-1", "worktree_path": worktree}]),
        _ctx(),
    )

    result = out.test_results[0]
    assert result.passed is False
    assert result.required_tests_passed is False
    assert "pytest not installed" in result.output


@pytest.mark.asyncio
async def test_test_run_without_a_worktree_is_failed_without_a_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No worktree: the candidate is marked failed before any test runs."""

    import maistro.graph.nodes.fusion_test_run as fusion_test_run

    def no_runner(cmd, **kwargs):  # pragma: no cover - must never be reached
        raise AssertionError("no pytest may run without a worktree")

    monkeypatch.setattr(fusion_test_run.subprocess, "run", no_runner)

    node = FusionTestRunNode()
    out = await node._execute(
        FusionTestRunIn(lanes=[{"lane_id": "lane-1", "worktree_path": ""}]),
        _ctx(),
    )

    result = out.test_results[0]
    assert result.passed is False
    assert result.required_tests_passed is False
    assert result.error == "No worktree path"
