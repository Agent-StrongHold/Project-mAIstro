"""Diff-scoped mutation probe: strong tests kill introduced-behavior mutants;
weak/under-verifying tests let them survive. Real pytest subprocess runs (no
mocks) against throwaway source+test files, mirroring how the RSI loop scores a
candidate's changed tests against its changed source."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from maistro_evolve import mutation_probe as mp_mod
from maistro_evolve.mutation_probe import (
    MutationProbe,
    MutationRunner,
    _boolop_site,
    _build_plan,
    _compare_site,
    _const_site,
    _mutants,
    probe_diff_mutations,
)
from maistro_rsi.contained_validation import ContainmentUnavailable

# combine(a, b) == a * b + 1 — three mutable sites on the return line:
# Mult->Add, Add->Sub, and the constant 1->2.
_SOURCE = """def combine(a, b):
    return a * b + 1
"""
_RETURN_LINE = {2}


def _write(tmp_path: Path, source_body: str, test_body: str) -> tuple[Path, list[str]]:
    (tmp_path / "source.py").write_text(source_body, encoding="utf-8")
    (tmp_path / "test_source.py").write_text(test_body, encoding="utf-8")
    return tmp_path, ["test_source.py"]


def test_strong_tests_kill_every_mutant(tmp_path: Path) -> None:
    # Inputs chosen so each operator/constant mutation changes the result.
    tests = (
        "from source import combine\n"
        "def test_combine():\n"
        "    assert combine(2, 3) == 7\n"
        "    assert combine(3, 4) == 13\n"
        "    assert combine(0, 5) == 1\n"
    )
    cwd, selectors = _write(tmp_path, _SOURCE, tests)
    probe = probe_diff_mutations(cwd, {"source.py": _RETURN_LINE}, selectors, timeout=60)
    assert probe.available
    assert probe.total == 3
    assert probe.survived == 0
    assert probe.score == 1.0


def test_weak_test_lets_mutants_survive(tmp_path: Path) -> None:
    # A smoke test that never pins the value — every mutant still returns non-None,
    # so nothing is killed. This is the reward-hacking signature the gate exists
    # to catch: tests pass, but they do not constrain the behavior.
    tests = "from source import combine\ndef test_smoke():\n    assert combine(2, 3) is not None\n"
    cwd, selectors = _write(tmp_path, _SOURCE, tests)
    probe = probe_diff_mutations(cwd, {"source.py": _RETURN_LINE}, selectors, timeout=60)
    assert probe.available
    assert probe.total == 3
    assert probe.killed == 0
    assert probe.score == 0.0
    assert probe.survivors  # each survivor names the file:line it slipped through


def test_no_tests_is_unavailable(tmp_path: Path) -> None:
    cwd, _ = _write(tmp_path, _SOURCE, "def test_noop():\n    assert True\n")
    probe = probe_diff_mutations(cwd, {"source.py": _RETURN_LINE}, [], timeout=60)
    assert probe.available is False
    assert probe.score == 0.0


def test_no_mutable_lines_is_unavailable(tmp_path: Path) -> None:
    # Targeting a line with no mutable AST site (the def header) measures nothing.
    tests = "from source import combine\ndef test_c():\n    assert combine(1, 1) == 2\n"
    cwd, selectors = _write(tmp_path, _SOURCE, tests)
    probe = probe_diff_mutations(cwd, {"source.py": {1}}, selectors, timeout=60)
    assert probe.available is False


def test_source_is_restored_after_probe(tmp_path: Path) -> None:
    tests = "from source import combine\ndef test_c():\n    assert combine(1, 1) == 2\n"
    cwd, selectors = _write(tmp_path, _SOURCE, tests)
    probe_diff_mutations(cwd, {"source.py": _RETURN_LINE}, selectors, timeout=60)
    assert (cwd / "source.py").read_text(encoding="utf-8") == _SOURCE


def test_max_mutants_caps_the_run(tmp_path: Path) -> None:
    tests = (
        "from source import combine\n"
        "def test_combine():\n"
        "    assert combine(2, 3) == 7\n"
        "    assert combine(3, 4) == 13\n"
    )
    cwd, selectors = _write(tmp_path, _SOURCE, tests)
    probe = probe_diff_mutations(
        cwd, {"source.py": _RETURN_LINE}, selectors, timeout=60, max_mutants=1
    )
    assert probe.total == 1


def test_containment_failure_propagates(tmp_path: Path) -> None:
    # A contained read that fails (Docker gone, exec timeout) raises
    # ContainmentUnavailable — a RuntimeError. It must propagate, not be
    # swallowed into an empty plan: an empty plan reports the probe as
    # "unavailable" (skipped), letting an unevaluated candidate pass.
    class _BrokenRunner:
        def read_text(self, rel: str) -> str:
            raise ContainmentUnavailable("docker daemon unreachable")

        def write_text(self, rel: str, content: str) -> None:  # pragma: no cover
            raise AssertionError("never reached")

        def run_tests(
            self, selectors: list[str], *, timeout: int
        ) -> tuple[int, str]:  # pragma: no cover
            raise AssertionError("never reached")

    cwd, selectors = _write(tmp_path, _SOURCE, "def test_noop():\n    assert True\n")
    with pytest.raises(ContainmentUnavailable):
        probe_diff_mutations(cwd, {"source.py": _RETURN_LINE}, selectors, runner=_BrokenRunner())


def test_missing_host_file_is_still_skipped(tmp_path: Path) -> None:
    # Ordinary missing-file handling is preserved: the file is dropped from
    # the plan and the probe reports unavailable (nothing to measure).
    cwd, selectors = _write(tmp_path, _SOURCE, "def test_noop():\n    assert True\n")
    probe = probe_diff_mutations(cwd, {"gone.py": _RETURN_LINE}, selectors)
    assert not probe.available


def test_contained_runner_writes_the_mutant_into_the_tree_it_runs(
    tmp_path: Path,
) -> None:
    """The contained probe's happy path (#614): with a runner, the plan is read
    through it, each mutant is written through it (the tree the tests RUN
    against — the sandbox's copy, never the host worktree), the selectors reach
    the runner's test channel once per mutant, a mutant the tests catch counts
    as killed, and the original bytes are always restored — on the runner's
    tree AND on the host, which never saw the mutant at all."""
    (tmp_path / "source.py").write_text(_SOURCE, encoding="utf-8")

    class _Runner:
        def __init__(self) -> None:
            self.files = {"source.py": _SOURCE}
            self.runs: list[list[str]] = []

        def read_text(self, rel: str) -> str:
            return self.files[rel]

        def write_text(self, rel: str, content: str) -> None:
            self.files[rel] = content

        def run_tests(self, selectors: list[str], *, timeout: int) -> tuple[int, str]:
            self.runs.append(list(selectors))
            # the mutant is in place while this runs: the changed tests fail
            return (1, "1 failed")

    runner = _Runner()
    probe = probe_diff_mutations(
        tmp_path, {"source.py": _RETURN_LINE}, ["test_source.py"], runner=runner
    )

    assert probe.available is True
    assert probe.total >= 1
    assert probe.killed == probe.total
    assert not probe.survivors
    assert runner.runs == [["test_source.py"]] * probe.total
    assert runner.files["source.py"] == _SOURCE, "the runner's tree must be restored"
    host_after = (tmp_path / "source.py").read_text(encoding="utf-8")
    assert host_after == _SOURCE, "the host worktree must never see a mutant"


def test_score_rounds_and_summary_reads() -> None:
    # Pure unit: no subprocess. Two killed of three -> 0.6667.
    probe = MutationProbe(available=True, total=3, killed=2, survived=1, survivors=["m.py:4"])
    assert probe.score == 0.6667
    assert "killed" in probe.summary()
    assert "m.py:4" in probe.summary()
    assert "unavailable" in MutationProbe(available=False).summary()


def test_mutation_probe_mutation_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # L59/L278/L279/L280 keyword-only signatures & exact defaults
    assert (
        inspect.signature(MutationRunner.run_tests).parameters["timeout"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    sig_p = inspect.signature(probe_diff_mutations)
    assert sig_p.parameters["timeout"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_p.parameters["timeout"].default == 120
    assert sig_p.parameters["max_mutants"].default == 6

    # L222/L223/L224/L237 MutationProbe defaults & exact 5-survivor summary slice
    p0 = MutationProbe(available=True)
    assert (p0.total, p0.killed, p0.survived) == (0, 0, 0)
    p6 = MutationProbe(
        available=True, total=6, killed=0, survived=6, survivors=[f"s{i}" for i in range(6)]
    )
    s6 = p6.summary()
    assert "s4" in s6 and "s5" not in s6

    # L101/L103/L105/L109 _compare_site: single op, chained op (len=2), synthetic empty ops (len=0), unmapped op
    t_lt = ast.parse("a < b", mode="eval").body
    site_lt = _compare_site(t_lt, 1)
    assert site_lt is not None and site_lt.label == "compare Lt->GtE"
    site_lt.apply()
    assert ast.unparse(t_lt) == "a >= b"
    assert _compare_site(ast.parse("a < b < c", mode="eval").body, 1) is None
    assert _compare_site(ast.Compare(left=ast.Constant(1), ops=[], comparators=[]), 1) is None
    assert _compare_site(ast.parse("a in b", mode="eval").body, 1) is None

    # L120/L122 _boolop_site both and->or and or->and
    t_and = ast.parse("a and b", mode="eval").body
    s_and = _boolop_site(t_and, 1)
    assert s_and is not None and s_and.label == "boolop and->or"
    s_and.apply()
    assert ast.unparse(t_and) == "a or b"

    t_or = ast.parse("a or b", mode="eval").body
    s_or = _boolop_site(t_or, 1)
    assert s_or is not None and s_or.label == "boolop or->and"
    s_or.apply()
    assert ast.unparse(t_or) == "a and b"

    # L142/L143/L151 _const_site: bool flip (True->False) and int bump (3->4, distinct from +2/^1/<<1/%1/>>1/-1)
    c_bool = ast.Constant(True)
    s_bool = _const_site(c_bool, 1)
    assert s_bool is not None and s_bool.label == "const True->False"
    s_bool.apply()
    assert c_bool.value is False

    c_num = ast.Constant(3)
    s_num = _const_site(c_num, 1)
    assert s_num is not None and s_num.label == "const 3->4"
    s_num.apply()
    assert c_num.value == 4

    # L198/L208/L209 _mutants: SyntaxError -> empty; unparse error skips & continues to next site
    assert list(_mutants("def bad(:", {1})) == []
    real_unparse = ast.unparse
    unparse_calls = {"n": 0}

    def _flaky_unparse(tree: ast.AST) -> str:
        unparse_calls["n"] += 1
        if unparse_calls["n"] == 1:
            raise RuntimeError("exotic ast")
        return real_unparse(tree)

    monkeypatch.setattr(ast, "unparse", _flaky_unparse)
    muts = list(_mutants("x = 3 + 4\n", {1}))
    monkeypatch.setattr(ast, "unparse", real_unparse)
    assert len(muts) >= 1

    # L256/L257/L264/L266/L267/L269 _build_plan boundaries
    (tmp_path / "b_real.py").write_text("z = 3\n", encoding="utf-8")
    (tmp_path / "c_real.py").write_text("y = 3\n", encoding="utf-8")
    # max_mutants=-1 returns [] immediately (kills >= -> == and is at L256)
    assert _build_plan(tmp_path, {"b_real.py": {1}}, max_mutants=-1) == []
    # max_mutants=1 across 2 files stops at 1 (kills L256 > & L257 break->continue)
    assert len(_build_plan(tmp_path, {"b_real.py": {1}, "c_real.py": {1}}, max_mutants=1)) == 1
    # missing file before existing file is skipped (kills L264 continue->break)
    plan_skip = _build_plan(tmp_path, {"a_missing.py": {1}, "b_real.py": {1}}, max_mutants=5)
    assert len(plan_skip) == 1 and plan_skip[0][0] == "b_real.py"

    # L266/L267 no-op mutant (equal non-interned copy of source) skipped, followed by mutant < source
    src_z = "z = 3\n"
    monkeypatch.setattr(
        mp_mod,
        "_mutants",
        lambda _s, _l: [(1, "".join([src_z])), (1, "a = 3\n"), (1, "b = 3\n")],
    )
    plan_noop = _build_plan(tmp_path, {"b_real.py": {1}}, max_mutants=1)
    assert plan_noop == [("b_real.py", 1, "a = 3\n")]
    # L269 with max_mutants=0 stops after loop guard; test inner cap directly with negative after first append impossible,
    # so verify max_mutants=2 gets exactly 2 (and max_mutants=1 gets 1, not 2)
    plan_two = _build_plan(tmp_path, {"b_real.py": {1}}, max_mutants=2)
    assert len(plan_two) == 2

    # L338/L346 probe_diff_mutations: negative rc (-1) counts as killed; killed=1, survived=1 -> total=2 (not | or ^)
    class _SeqRunner:
        def __init__(self, rcs: list[int]) -> None:
            self.files = {"b_real.py": src_z}
            self._rcs = iter(rcs)

        def read_text(self, rel: str) -> str:
            return self.files[rel]

        def write_text(self, rel: str, content: str) -> None:
            self.files[rel] = content

        def run_tests(self, selectors: list[str], *, timeout: int) -> tuple[int, str]:
            return (next(self._rcs), "")

    res_mix = probe_diff_mutations(
        tmp_path,
        {"b_real.py": {1}},
        ["test_x.py"],
        max_mutants=2,
        runner=_SeqRunner([-1, 0]),
    )
    assert (res_mix.killed, res_mix.survived, res_mix.total) == (1, 1, 2)
