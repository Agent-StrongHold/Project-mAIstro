"""Property-style checks for compound bash (SPEC-121526-2cb5)."""

from __future__ import annotations

import pytest

from maistro.security.sentinel.bash_split import (
    FragmentVerdict,
    UnclassifiableBashError,
    split_compound_bash,
    verdict_for_fragments,
)


@pytest.mark.contract("behavioral")
@pytest.mark.parametrize(
    "broken",
    [
        "echo 'unterminated",
        "echo (unclosed",
    ],
)
def test_unterminated_quotes_or_parens_fail_closed(broken: str) -> None:
    with pytest.raises(UnclassifiableBashError):
        split_compound_bash(broken)


@pytest.mark.contract("behavioral")
def test_splitting_preserves_echo_payload_inside_single_quotes() -> None:
    parts = split_compound_bash("echo 'a; b' ; echo two")
    assert parts[0] == "echo 'a; b' "
    assert "two" in parts[1]


@pytest.mark.contract("behavioral")
@pytest.mark.ac("SPEC-121526-2cb5/AC-7")
def test_naive_min_precedence_guard_would_allow_denied_fragment() -> None:
    """Fails if verdict aggregation stops taking the most restrictive fragment."""

    def classify(fragment: str) -> FragmentVerdict:
        return "deny" if "rm" in fragment else "allow"

    fragments = split_compound_bash("echo safe && rm -rf /tmp/x")
    real = verdict_for_fragments(fragments, classify=classify)
    naive: FragmentVerdict = min(classify(f.strip()) for f in fragments)
    assert real == "deny"
    assert naive != real
