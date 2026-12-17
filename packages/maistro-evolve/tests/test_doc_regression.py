"""Documentation-regression detector: a docstring made *vaguer* is flagged, but
adding a docstring or faithfully rewording one is not (so it can back a veto)."""

from __future__ import annotations

from maistro_evolve.doc_regression import doc_regressions

_PRECISE = '''
"""Reflective prompt evolution.

Adopts GEPA (reflective prompt evolution) and MIPROv2 (grounded instruction
proposal) without a DSPy dependency. Per SPEC-202, candidates verified only by
`stub` benchmark scores are never accepted.
"""
'''

_VAGUE = '''
"""This module improves prompts.

It refines things over time and keeps the good ones.
"""
'''


def test_vaguer_docstring_is_flagged() -> None:
    regs = doc_regressions(_PRECISE, _VAGUE)
    assert regs, "a docstring that dropped GEPA/MIPROv2/DSPy/SPEC-202 and shrank should be flagged"
    assert "<module>" in regs[0]


def test_adding_a_docstring_is_not_a_regression() -> None:
    before = "def f():\n    return 1\n"
    after = 'def f():\n    """Return the constant 1 for `callers`."""\n    return 1\n'
    assert doc_regressions(before, after) == []


def test_faithful_reword_keeps_specifics_and_is_not_flagged() -> None:
    # Same references (GEPA, MIPROv2, SPEC-202), comparable length → not a regression.
    reworded = '''
"""Prompt evolution via reflection.

Uses GEPA (reflective prompt evolution) plus MIPROv2 (grounded instruction
proposal), no DSPy needed. SPEC-202: never accept a `stub`-only candidate.
"""
'''
    assert doc_regressions(_PRECISE, reworded) == []


def test_missing_symbol_or_removed_docstring_is_not_this_checks_job() -> None:
    # Candidate drops the docstring entirely (or the symbol) → not flagged here
    # (that's coverage's job, not specificity's).
    assert doc_regressions(_PRECISE, "x = 1\n") == []


def test_doc_regression_mutation_contracts() -> None:
    # L56: SyntaxError in either baseline or candidate returns [] without raising
    assert doc_regressions("def broken(:\n", "x = 1\n") == []
    assert doc_regressions(_PRECISE, "def broken(:\n") == []

    # L64, L68, L89: class + nested documented method + undocumented method + removed-doc sibling BEFORE regressed sibling
    base_cls = '''
class Widget:
    """Widget doc."""
    def dropped(self):
        """Uses GEPA, MIPROv2, DSPy, and SPEC-202 for exact prompt evolution."""
        pass
    def nodoc(self):
        pass
    def regressed(self):
        """Uses ALPHA, BETA, GAMMA, DELTA, EPSILON for SPEC-999 exact evolution work."""
        pass
'''
    cand_cls = '''
class Widget:
    """Widget doc."""
    def dropped(self):
        pass
    def nodoc(self):
        """Now has a doc."""
        pass
    def regressed(self):
        """Does stuff."""
        pass
'''
    regs = doc_regressions(base_cls, cand_cls)
    assert len(regs) == 1
    assert "Widget.regressed" in regs[0]
    # L93: sample caps at EXACTLY 4 lost tokens (3 commas in the parenthesized list)
    sample_part = regs[0].split("specifics (")[1].rstrip(")")
    assert len(sample_part.split(", ")) == 4

    # L26, L90 exact _SHRINK_RATIO = 0.75 boundary (base len=100 -> 75 NOT shrank, 74 IS shrank)
    base_100 = "Uses GEPA and MIPROv2 " + ("x" * (100 - len("Uses GEPA and MIPROv2 ")))
    assert len(base_100) == 100
    cand_75 = "y" * 75  # 75 == 0.75 * 100 -> NOT shrank (< not <=)
    cand_74 = "y" * 74  # 74 < 0.75 * 100 -> shrank + lost 2 tokens -> flagged!
    assert doc_regressions(f'"""{base_100}"""\n', f'"""{cand_75}"""\n') == []
    assert len(doc_regressions(f'"""{base_100}"""\n', f'"""{cand_74}"""\n')) == 1

    # L90 Mul_Add & 1.75: same length (100 vs 100) losing 2 tokens -> NOT shrank -> NOT flagged!
    cand_100_vague = "y" * 100
    assert doc_regressions(f'"""{base_100}"""\n', f'"""{cand_100_vague}"""\n') == []

    # L27, L91, L92: shrank (len=20 < 75) losing only 1 token while adding 3 NEW tokens ->
    # lost = base - cand has len 1 (< 2), whereas base | cand or base ^ cand has len >= 4!
    cand_add_new = "Uses GEPA NEW1 NEW2"  # keeps GEPA, loses MIPROv2 (1 lost), adds NEW1/NEW2
    assert doc_regressions(f'"""{base_100}"""\n', f'"""{cand_add_new}"""\n') == []

    # Shrank losing 0 tokens -> NOT flagged (kills L92 GtE_IsNot, GtE_NotEq, AndWithOr)
    cand_keep_both = "GEPA MIPROv2"
    assert doc_regressions(f'"""{base_100}"""\n', f'"""{cand_keep_both}"""\n') == []
