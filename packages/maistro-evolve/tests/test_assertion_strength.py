"""Tests for the assertion-strength AST metric."""

from __future__ import annotations

from pathlib import Path

from maistro_evolve.assertion_strength import AssertionStrength, score_assertions


def _score(tmp_path: Path, code: str):
    f = tmp_path / "t.py"
    f.write_text(code, encoding="utf-8")
    return score_assertions(f)


def test_exact_value_assertion_scores_strong(tmp_path: Path) -> None:
    s = _score(tmp_path, "def test_a():\n    x = 41 + 1\n    assert x == 42\n")
    assert s.score == 1.0
    assert s.strong == 1


def test_weak_assertions_score_low(tmp_path: Path) -> None:
    s = _score(
        tmp_path,
        "def test_a():\n    assert f() is not None\n\ndef test_b():\n    assert g()\n",
    )
    assert s.score is not None and s.score <= 0.3
    assert s.weak == 2


def test_test_with_no_assertion_is_vacuous(tmp_path: Path) -> None:
    assert _score(tmp_path, "def test_a():\n    do_something()\n").score == 0.0


def test_assert_true_is_vacuous(tmp_path: Path) -> None:
    assert _score(tmp_path, "def test_a():\n    assert True\n").score == 0.0


def test_assert_equals_true_is_weak_not_strong(tmp_path: Path) -> None:
    s = _score(tmp_path, "def test_a():\n    assert flag == True\n")
    assert s.score == 0.3


def test_pytest_raises_counts_as_strong_ish(tmp_path: Path) -> None:
    code = "import pytest\n\ndef test_a():\n    with pytest.raises(ValueError):\n        f()\n"
    assert _score(tmp_path, code).score >= 0.8


def test_non_test_file_returns_none(tmp_path: Path) -> None:
    assert _score(tmp_path, "def helper():\n    return 1\n").score is None


def test_assertion_strength_mutation_contracts(tmp_path: Path) -> None:
    # L36-39 default dataclass fields all 0
    empty = AssertionStrength(score=None)
    assert (empty.n_tests, empty.n_assertions, empty.weak, empty.strong) == (0, 0, 0, 0)

    # L90: SyntaxError, OSError (missing file), and ValueError (null byte in source) all return score=None
    assert _score(tmp_path, "def broken(:\n").score is None
    assert score_assertions(tmp_path / "does_not_exist.py").score is None
    assert _score(tmp_path, "def test_a():\n    x = '\x00'\n").score is None

    # L28, L50, L58, L60: _MEDIUM=0.6 on isinstance (Name), mod.hasattr (Attribute), and `is obj` (non-Constant);
    # plain call `check(x)` is _WEAK=0.3
    assert _score(tmp_path, "def test_a():\n    assert isinstance(x, int)\n").score == 0.6
    assert _score(tmp_path, "def test_a():\n    assert mod.hasattr(x, 'y')\n").score == 0.6
    assert _score(tmp_path, "def test_a():\n    assert a is sentinel\n").score == 0.6
    assert _score(tmp_path, "def test_a():\n    assert plain_call(x)\n").score == 0.3

    # L29: exact _RAISES = 0.8 (not 1.8)
    assert (
        _score(
            tmp_path,
            "import pytest\ndef test_a():\n    with pytest.raises(ValueError):\n        f()\n",
        ).score
        == 0.8
    )

    # L73: non-raises `with` block inside test is NOT counted as _RAISES (remains vacuous 0.0)
    assert _score(tmp_path, "def test_a():\n    with ctx():\n        pass\n").score == 0.0

    # L47, L48: chained comparison `assert a is None != b` inspects ops[0] & comparators[0] (_WEAK=0.3),
    # NOT ops[-1] & comparators[-1] (_STRONG=1.0)
    assert _score(tmp_path, "def test_a():\n    assert a is None != b\n").score == 0.3

    # L99: helper function BEFORE test function must `continue`, NOT `break`!
    helper_first = _score(
        tmp_path,
        "def helper():\n    return 1\ndef test_real():\n    assert x == 1\n",
    )
    assert helper_first.score == 1.0
    assert helper_first.n_tests == 1

    # L102, L103, L105, L110:
    # - `assert True` (_VACUOUS=0.0 < _WEAK=0.3) counts in `weak` (kills L102 LtE_Eq/Is/GtE)
    # - 3 assertions [1.0, 0.3, 0.3] -> mean = 1.6/3 = 0.5333 (exact 4 decimals, kills L105 Div_Mul/Pow & L110 round 3/5)
    # - strong == 1, weak == 2 (not 3, kills L103 GtE_LtE)
    s_vac = _score(tmp_path, "def test_a():\n    assert True\n")
    assert s_vac.weak == 1
    assert s_vac.strong == 0

    s_mix = _score(
        tmp_path,
        "def test_a():\n    assert x == 1\n    assert y\n    assert z\n",
    )
    assert s_mix.score == 0.5333
    assert s_mix.n_assertions == 3
    assert s_mix.strong == 1
    assert s_mix.weak == 2
