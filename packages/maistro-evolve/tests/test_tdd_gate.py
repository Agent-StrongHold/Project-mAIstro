"""Tests for the red->green signal (a bonus, never a veto)."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

import maistro_evolve.tdd_gate as tg
from maistro_evolve.scorecard import MeasureKind
from maistro_evolve.tdd_gate import TddEvidence, changed_test_paths, red_green_signal


def test_changed_test_paths_filters_tests() -> None:
    paths = [
        "src/foo.py",
        "packages/x/tests/test_foo.py",
        "src/bar_test.py",
        "conftest.py",
        "README.md",
    ]
    assert changed_test_paths(paths) == [
        "packages/x/tests/test_foo.py",
        "src/bar_test.py",
        "conftest.py",
    ]


def test_test_first_red_then_green_scores_full() -> None:
    ev = TddEvidence(changed_tests=["test_x.py"], baseline_changed_rc=1, candidate_changed_rc=0)
    s = red_green_signal(ev)
    assert s.score == 1.0
    assert s.kind is MeasureKind.CALCULATED


def test_fixing_failing_test_scores_full() -> None:
    ev = TddEvidence(changed_tests=[], baseline_suite_failures=3, candidate_suite_failures=1)
    assert red_green_signal(ev).score == 1.0


def test_refactor_is_not_penalised_below_neutral() -> None:
    # green->green, no test change: valid refactor -> neutral, NEVER a veto.
    ev = TddEvidence(changed_tests=[], baseline_suite_failures=0, candidate_suite_failures=0)
    assert red_green_signal(ev).score == 0.5


def test_characterization_test_green_on_baseline_is_neutral() -> None:
    # A new test that passes on baseline (tests already-correct code) is valid,
    # not vacuous — it raises coverage. Just not test-first, so neutral.
    ev = TddEvidence(changed_tests=["test_x.py"], baseline_changed_rc=0, candidate_changed_rc=0)
    assert red_green_signal(ev).score == 0.5


def test_tdd_gate_mutation_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin TddEvidence defaults, red_green_signal math, AST counter, net-new tests, new_test_signal, and run_test_selection."""
    # L46, L47: TddEvidence default suite failure counts
    default_ev = TddEvidence()
    assert default_ev.baseline_suite_failures == 0
    assert default_ev.candidate_suite_failures == 0

    # L50, L65, L67, L71: default weight, candidate_changed_rc != 0 (+1 and -1), candidate > baseline failures, exact delta n
    s_default = red_green_signal(default_ev)
    assert s_default.weight == pytest.approx(0.05)

    for bad_rc in (1, -1):
        ev_bad = TddEvidence(
            changed_tests=["test_x.py"], baseline_changed_rc=1, candidate_changed_rc=bad_rc
        )
        assert red_green_signal(ev_bad).score == 0.5

    # candidate_suite_failures > baseline_suite_failures is NOT fixed_failing (kills Lt->IsNot/NotEq)
    ev_regressed = TddEvidence(baseline_suite_failures=1, candidate_suite_failures=3)
    assert red_green_signal(ev_regressed).score == 0.5

    # fixed_failing exact rationale count (5 - 2 = 3, distinguishes -, +, &, |, ^, /, //, <<, %, *, **, >>)
    ev_fixed = TddEvidence(baseline_suite_failures=5, candidate_suite_failures=2)
    s_fixed = red_green_signal(ev_fixed)
    assert s_fixed.score == 1.0
    assert s_fixed.rationale == "turned 3 previously-failing test(s) green"

    # L90, L91, L93, L96: _count_test_functions syntax error -> 0, sync + async test_* only, non-func test_ ignored
    assert tg._count_test_functions("def broken(:\n") == 0
    src = (
        "class test_NotAFunc:\n"
        "    pass\n"
        "def helper():\n"
        "    pass\n"
        "def test_one():\n"
        "    pass\n"
        "async def test_two():\n"
        "    pass\n"
    )
    assert tg._count_test_functions(src) == 2

    # L108-L121: count_net_new_tests (empty list -> 0, OSError -> candidate="", git rc==0/>0/<0, subtraction & max(0,...))
    assert tg.count_net_new_tests(tmp_path, "HEAD", []) == 0

    (tmp_path / "test_grow.py").write_text(
        "def test_a(): pass\ndef test_b(): pass\ndef test_c(): pass\ndef test_d(): pass\ndef test_e(): pass\n",
        encoding="utf-8",
    )
    (tmp_path / "test_shrink.py").write_text("def test_a(): pass\n", encoding="utf-8")
    (tmp_path / "test_new_pos_rc.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (tmp_path / "test_new_neg_rc.py").write_text("def test_y(): pass\n", encoding="utf-8")

    git_calls: list[dict[str, object]] = []

    class _Proc:
        def __init__(self, rc: int, stdout: str | None = "", stderr: str | None = "") -> None:
            self.returncode = rc
            self.stdout = stdout
            self.stderr = stderr

    git_map = {
        "HEAD:test_grow.py": _Proc(0, "def test_a(): pass\ndef test_b(): pass\n"),  # 5 - 2 = 3
        "HEAD:test_shrink.py": _Proc(
            0, "def test_a(): pass\ndef test_b(): pass\ndef test_c(): pass\n"
        ),  # max(0, 1 - 3) = 0
        "HEAD:test_missing.py": _Proc(0, "def test_a(): pass\n"),  # OSError -> max(0, 0 - 1) = 0
        "HEAD:test_new_pos_rc.py": _Proc(1, "def test_a(): pass\n"),  # rc > 0 -> baseline "" -> 1
        "HEAD:test_new_neg_rc.py": _Proc(-1, "def test_a(): pass\n"),  # rc < 0 -> baseline "" -> 1
    }

    def _fake_git(argv: list[str], **kwargs: object) -> _Proc:
        git_calls.append({"argv": argv, **kwargs})
        return git_map[argv[-1]]

    monkeypatch.setattr(tg.subprocess, "run", _fake_git)
    net = tg.count_net_new_tests(
        tmp_path,
        "HEAD",
        [
            "test_grow.py",
            "test_shrink.py",
            "test_missing.py",
            "test_new_pos_rc.py",
            "test_new_neg_rc.py",
        ],
    )
    assert net == 5  # 3 + 0 + 0 + 1 + 1
    assert git_calls[0]["capture_output"] is True and git_calls[0]["text"] is True

    # L129, L147-L154: new_test_signal signature + all boundary/guard conditions
    kw = inspect.Parameter.KEYWORD_ONLY
    assert inspect.signature(tg.new_test_signal).parameters["uncovered_new_lines"].kind is kw
    assert tg.new_test_signal(0, 1.0, 0.2) is None
    assert tg.new_test_signal(-1, 1.0, 0.2) is None
    assert tg.new_test_signal(1, None, 0.2) is None
    assert tg.new_test_signal(1, 0.0, 0.2) is None
    assert tg.new_test_signal(1, -0.5, 0.2) is None
    assert tg.new_test_signal(1, 0.5, 0.2, uncovered_new_lines={"a.py": [1]}) is None
    sig = tg.new_test_signal(1, 0.5, 0.2, uncovered_new_lines={})
    assert sig is not None
    assert sig.score == 1.0
    assert sig.weight == pytest.approx(0.2)

    # L163-L216: run_test_selection signature, interpreter, execute seam, subprocess kwargs, OSError, stdout+stderr
    rts_params = inspect.signature(tg.run_test_selection).parameters
    assert rts_params["timeout"].kind is kw and rts_params["timeout"].default == 600

    seen_argvs: list[list[str]] = []

    def _exec(argv: list[str]) -> tuple[int, str]:
        seen_argvs.append(argv)
        return 0, "ran"

    assert tg.run_test_selection(tmp_path, ["t.py"], interpreter="/bin/py", execute=_exec) == (
        0,
        "ran",
    )
    assert seen_argvs[-1][0] == "/bin/py"
    assert tg.run_test_selection(tmp_path, ["t.py"], interpreter=None, execute=_exec) == (0, "ran")
    assert seen_argvs[-1][0] == tg.sys.executable

    run_calls: list[dict[str, object]] = []

    def _fake_sub(argv: list[str], **kwargs: object) -> _Proc:
        run_calls.append({"argv": argv, **kwargs})
        return _Proc(0, "OUT:", "ERR")

    monkeypatch.setattr(tg.subprocess, "run", _fake_sub)
    assert tg.run_test_selection(tmp_path, ["t.py"]) == (0, "OUT:ERR")
    assert run_calls[-1]["capture_output"] is True and run_calls[-1]["text"] is True
    assert run_calls[-1]["timeout"] == 600

    # None stdout or None stderr handled via (or "")
    monkeypatch.setattr(tg.subprocess, "run", lambda *_a, **_k: _Proc(0, None, "ONLY_ERR"))
    assert tg.run_test_selection(tmp_path, ["t.py"]) == (0, "ONLY_ERR")
    monkeypatch.setattr(tg.subprocess, "run", lambda *_a, **_k: _Proc(0, "ONLY_OUT", None))
    assert tg.run_test_selection(tmp_path, ["t.py"]) == (0, "ONLY_OUT")

    # OSError -> (1, "test run failed to execute")
    monkeypatch.setattr(
        tg.subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(OSError("missing"))
    )
    assert tg.run_test_selection(tmp_path, ["t.py"]) == (1, "test run failed to execute")
