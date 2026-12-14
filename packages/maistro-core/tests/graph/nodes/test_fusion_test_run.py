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
    # pytest's own numeric summary wording, not substring hits: "3 passed"
    # is three passing tests, not the word "passed" seen once.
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
    assert result.passed_tests == 3 and result.total_tests == 3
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
async def test_test_run_counts_come_from_numbers_not_substrings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Warnings that mention 'error' are not failed tests; multi-count
    summaries parse as their numbers (#2827 stage 2 record-keeping)."""

    import maistro.graph.nodes.fusion_test_run as fusion_test_run

    spy = _RunSpy(
        returncode=1,
        stdout=(
            "2 failed, 3 passed, 1 error in 0.30s\n"
            "============================= warnings summary =============================\n"
            "UserWarning: error while parsing config\n"
        ),
    )
    monkeypatch.setattr(fusion_test_run.subprocess, "run", spy)

    node = FusionTestRunNode()
    out = await node._execute(
        FusionTestRunIn(
            lanes=[{"lane_id": "lane-1", "worktree_path": _worktree_with_tests(tmp_path)}]
        ),
        _ctx(),
    )

    result = out.test_results[0]
    assert result.passed is False
    assert result.passed_tests == 3
    assert result.failed_tests == 3, "1 error + 2 failed; the warning's 'error' is not a test"
    assert result.total_tests == 6


@pytest.mark.asyncio
async def test_test_run_emits_judge_shaped_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage 2 hands the judge tested candidates, not bare test results.

    Each candidate carries the lane's recorded TestResult dump plus the work
    content the lane child Run produced (captured by fan-out and passed to
    this stage on the lane): the canonical executor merges stage outputs into
    the next stage's inputs by field name, so `candidates` is the field that
    carries tested candidates into fusion.judge.
    """

    import maistro.graph.nodes.fusion_test_run as fusion_test_run

    spy = _RunSpy(returncode=0, stdout="1 passed in 0.01s\n")
    monkeypatch.setattr(fusion_test_run.subprocess, "run", spy)

    node = FusionTestRunNode()
    out = await node._execute(
        FusionTestRunIn(
            lanes=[
                {
                    "lane_id": "lane-001-4f19c2ab",
                    "run_id": "run-child-9",
                    "worktree_path": _worktree_with_tests(tmp_path),
                    "outputs": {
                        "diff_summary": "changed line3",
                        "file_changes": [
                            {
                                "path": "src/x.py",
                                "hunks": [{"old_content": "line3\n", "new_content": "line3-b\n"}],
                            }
                        ],
                    },
                }
            ]
        ),
        _ctx(),
    )

    assert len(out.candidates) == 1
    candidate = out.candidates[0]
    assert candidate["lane_id"] == "lane-001-4f19c2ab"
    assert candidate["run_id"] == "run-child-9"
    assert candidate["diff_summary"] == "changed line3"
    assert candidate["file_changes"][0]["path"] == "src/x.py"
    assert candidate["file_changes"][0]["hunks"][0]["new_content"] == "line3-b\n"
    # The candidate embeds this lane's stage-2 verdict for the judge.
    assert candidate["test_results"]["passed"] is True
    assert candidate["test_results"]["lane_id"] == "lane-001-4f19c2ab"
    assert [t.lane_id for t in out.test_results] == ["lane-001-4f19c2ab"]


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
