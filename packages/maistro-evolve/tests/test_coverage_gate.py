"""Tests for the coverage gate/score (subprocess stubbed — no real test run)."""

from __future__ import annotations

import inspect
import json
import subprocess
from pathlib import Path

import pytest

import maistro_evolve.coverage_gate as cg


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True)


def test_gate_fails_when_coverage_drops() -> None:
    g = cg.coverage_gate(80.0, 70.0)
    assert g.passed is False
    assert "70.0" in g.reason


def test_gate_passes_within_tolerance_or_improved() -> None:
    assert cg.coverage_gate(80.0, 79.7).passed is True  # within 0.5 tol
    assert cg.coverage_gate(80.0, 85.0).passed is True  # improved


def test_gate_not_enforced_when_coverage_unavailable() -> None:
    assert cg.coverage_gate(None, 80.0).passed is True
    assert cg.coverage_gate(80.0, None).passed is True


def test_coverage_signal_scores_the_delta_not_the_absolute() -> None:
    # Reward the direction of the move: flat is neutral, a gain trends to 1.0, a
    # drop toward 0.0 — so a restyle (flat) no longer scores the suite's standing
    # coverage like every other candidate.
    assert cg.coverage_signal(60.0, 60.0, 0.2).score == 0.5  # flat → neutral
    assert cg.coverage_signal(60.0, 61.0, 0.2).score == 0.75  # +1pp over a 2pp swing
    assert cg.coverage_signal(60.0, 75.0, 0.2).score == 1.0  # big gain → clamped 1.0
    assert cg.coverage_signal(60.0, 55.0, 0.2).score == 0.0  # drop → clamped 0.0
    s = cg.coverage_signal(60.0, 75.0, 0.2)
    assert "+15.0pp" in s.rationale
    assert s.detail["delta"] == 15.0


def test_measure_coverage_parses_totals(monkeypatch) -> None:
    class R:
        returncode = 0
        stdout = json.dumps({"totals": {"percent_covered": 87.5}})

    monkeypatch.setattr(cg.subprocess, "run", lambda *a, **k: R())
    assert cg.measure_coverage(".") == 87.5


def test_measure_coverage_none_on_unparseable(monkeypatch) -> None:
    class R:
        returncode = 0
        stdout = "not json at all"

    monkeypatch.setattr(cg.subprocess, "run", lambda *a, **k: R())
    assert cg.measure_coverage(".") is None


def test_new_source_lines_finds_added_lines(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.co")
    _git(repo, "config", "user.name", "t")
    (repo / "m.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "branch", "base")
    (repo / "m.py").write_text(
        "def a():\n    return 1\n\n\ndef b():\n    return 2\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")

    added = cg.new_source_lines(repo, "base", ["m.py"])
    assert "m.py" in added
    # The new def b(): return 2 body — exact line numbers depend on the diff,
    # but there must be new lines recorded and none from the untouched def a().
    assert added["m.py"]
    assert 1 not in added["m.py"] and 2 not in added["m.py"]


def test_new_source_lines_empty_when_file_unchanged(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.co")
    _git(repo, "config", "user.name", "t")
    (repo / "m.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "branch", "base")

    assert cg.new_source_lines(repo, "base", ["m.py"]) == {}


def test_uncovered_new_lines_intersects_added_and_missing() -> None:
    new_lines = {"m.py": {5, 6, 7}, "n.py": {10}}
    missing = {"m.py": [6, 20, 21], "n.py": []}
    result = cg.uncovered_new_lines(new_lines, missing)
    assert result == {"m.py": [6]}  # only the intersection; n.py fully covered


def test_uncovered_new_lines_empty_when_all_covered() -> None:
    new_lines = {"m.py": {5, 6}}
    missing = {"m.py": [100]}
    assert cg.uncovered_new_lines(new_lines, missing) == {}


def test_coverage_gate_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin defaults, signatures, subprocess args, diff parsing, gate tolerance, and signal math."""
    kw = inspect.Parameter.KEYWORD_ONLY
    assert inspect.signature(cg.measure_coverage).parameters["source"].kind is kw
    assert inspect.signature(cg.measure_coverage).parameters["timeout"].default == 900
    assert inspect.signature(cg.measure_coverage_detailed).parameters["source"].kind is kw
    assert inspect.signature(cg.measure_coverage_detailed).parameters["timeout"].default == 900
    assert inspect.signature(cg.coverage_gate).parameters["tolerance"].kind is kw
    assert inspect.signature(cg.coverage_gate).parameters["tolerance"].default == 0.5

    # L78: explicit interpreter vs None -> sys.executable
    seen_argvs: list[list[str]] = []

    def _exec(argv: list[str]) -> tuple[int, str, str]:
        seen_argvs.append(argv)
        return (
            0,
            '{"totals": {"percent_covered": 80.0}, "files": {"a\\\\b.py": {"missing_lines": [3, 4]}, "c.py": {"missing_lines": []}}}',
            "",
        )

    total, missing = cg.measure_coverage_detailed(".", interpreter="/custom/py", execute=_exec)
    assert seen_argvs[0][0] == "/custom/py"
    assert total == 80.0
    assert missing == {"a/b.py": [3, 4]}

    seen_argvs.clear()
    cg.measure_coverage_detailed(".", interpreter=None, execute=_exec)
    assert seen_argvs[0][0] == cg.sys.executable

    # L107, L108, L116, L117, L118, L121, L125: subprocess kwargs, timeout=120, OSError, rc<0 and rc>0
    sub_calls: list[dict[str, object]] = []

    class _OkProc:
        def __init__(self, rc: int = 0, stdout: str = "") -> None:
            self.returncode = rc
            self.stdout = stdout

    def _fake_run(argv: list[str], **kwargs: object) -> _OkProc:
        sub_calls.append({"argv": argv, **kwargs})
        return _OkProc(0, '{"totals": {"percent_covered": 50.0}, "files": {}}')

    monkeypatch.setattr(cg.subprocess, "run", _fake_run)
    assert cg.measure_coverage_detailed(".") == (50.0, {})
    assert sub_calls[0]["capture_output"] is True and sub_calls[0]["text"] is True
    assert sub_calls[1]["capture_output"] is True and sub_calls[1]["text"] is True
    assert sub_calls[1]["timeout"] == 120

    # OSError caught (L121)
    monkeypatch.setattr(
        cg.subprocess, "run", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("no binary"))
    )
    assert cg.measure_coverage_detailed(".") == (None, {})

    # rc < 0 and rc > 0 with non-empty valid JSON stdout BOTH return (None, {}) (L125)
    valid_json = '{"totals": {"percent_covered": 99.0}, "files": {}}'
    for bad_rc in (-1, 1):
        assert cg.measure_coverage_detailed(
            ".", execute=lambda _a, _rc=bad_rc: (_rc, valid_json, "")
        ) == (None, {})
    # rc == 0 with blank stdout returns (None, {}) (L125 or->and)
    assert cg.measure_coverage_detailed(".", execute=lambda _a: (0, "   ", "")) == (None, {})

    # L159, L161, L162, L168, L172, L174, L175, L176: new_source_lines diff parser
    diff_calls: list[dict[str, object]] = []
    diff_map = {
        "neg.py": _OkProc(-1, "@@ -1 +1 @@\n+x\n"),
        "pos.py": _OkProc(1, "@@ -1 +1 @@\n+x\n"),
        "empty.py": _OkProc(0, ""),
        "good.py": _OkProc(
            0,
            "--- a/good.py\n"
            "+++ b/good.py\n"
            "@@ -10,2 +10,3 @@\n"
            "-removed_line\n"
            "+added_10\n"
            "+added_11\n"
            "--- fake_sep\n",
        ),
    }

    def _fake_git(argv: list[str], **kwargs: object) -> _OkProc:
        diff_calls.append({"argv": argv, **kwargs})
        return diff_map[argv[-1]]

    monkeypatch.setattr(cg.subprocess, "run", _fake_git)
    added = cg.new_source_lines(".", "base", ["neg.py", "pos.py", "empty.py", "good.py"])
    assert diff_calls[0]["timeout"] == 60
    assert added == {"good.py": {10, 11}}

    # L206, L207, L208: coverage_gate exact tolerance boundary, delta math, and sign for >0, ==0, <0
    g_exact = cg.coverage_gate(80.0, 79.5, tolerance=0.5)
    assert g_exact.passed is True
    assert "(-0.5, tol 0.5)" in g_exact.reason
    g_zero = cg.coverage_gate(80.0, 80.0)
    assert "(+0.0, tol 0.5)" in g_zero.reason
    g_pos = cg.coverage_gate(80.0, 80.4)
    assert "(+0.4, tol 0.5)" in g_pos.reason
    g_neg = cg.coverage_gate(80.0, 79.8)
    assert "(-0.2, tol 0.5)" in g_neg.reason

    # L232, L235, L236: coverage_signal None candidate, exact delta=0/+0.5/-0.5 signs, swing != 2
    s_none = cg.coverage_signal(None, None, weight=1.0)
    assert s_none.detail["candidate"] == 0.0
    assert "+0.0pp" in s_none.rationale
    s_pos = cg.coverage_signal(80.0, 80.5, weight=1.0)
    assert "+0.5pp" in s_pos.rationale
    s_neg = cg.coverage_signal(80.0, 79.5, weight=1.0)
    assert "coverage -0.5pp" in s_neg.rationale

    monkeypatch.setattr(cg, "_COVERAGE_SWING_PP", 3.0)
    s_swing = cg.coverage_signal(80.0, 81.5, weight=1.0)
    assert s_swing.score == pytest.approx(0.5 + 1.5 / (2 * 3.0))
