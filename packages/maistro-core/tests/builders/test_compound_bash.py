"""Compound-bash splitter behavioral tests (SPEC-121526-2cb5)."""

from __future__ import annotations

from typing import Literal

import pytest

from maistro.security.sentinel.bash_split import (
    UnclassifiableBashError,
    headless_compound_verdict,
    split_compound_bash,
    verdict_for_fragments,
)

FragmentVerdict = Literal["deny", "ask", "allow"]


def _classify_demo(fragment: str) -> FragmentVerdict:
    if "rm -rf" in fragment:
        return "deny"
    if fragment.startswith("echo"):
        return "allow"
    return "ask"


@pytest.mark.ac("SPEC-121526-2cb5/AC-7")
@pytest.mark.contract("boundary")
def test_compound_command_most_restrictive_fragment_wins() -> None:
    fragments = split_compound_bash("echo ok && rm -rf .")
    assert len(fragments) == 2
    assert verdict_for_fragments(fragments, classify=_classify_demo) == "deny"


@pytest.mark.ac("SPEC-121526-2cb5/AC-7")
def test_single_allow_fragment_stays_allow() -> None:
    fragments = split_compound_bash("echo hello")
    assert verdict_for_fragments(fragments, classify=_classify_demo) == "allow"


@pytest.mark.ac("SPEC-121526-2cb5/AC-8")
def test_unterminated_quote_raises_unclassifiable() -> None:
    with pytest.raises(UnclassifiableBashError):
        split_compound_bash("echo 'no close")


@pytest.mark.ac("SPEC-121526-2cb5/AC-8")
def test_headless_maps_unclassifiable_to_deny_without_exec() -> None:
    assert headless_compound_verdict("echo 'broken", classify=_classify_demo) == "deny"


@pytest.mark.ac("SPEC-121526-2cb5/AC-8")
def test_split_respects_quotes_semicolon_inside_literal() -> None:
    parts = split_compound_bash("echo 'a;b'; echo two")
    assert len(parts) == 2
    assert ";" in parts[0]


@pytest.mark.parametrize(
    ("command", "expect_parts"),
    [
        ("true && false", 2),
        ("a; b", 2),
        ("a | b", 2),
    ],
)
def test_split_separators(command: str, expect_parts: int) -> None:
    assert len(split_compound_bash(command)) == expect_parts


@pytest.mark.ac("SPEC-121526-2cb5/AC-9")
def test_child_lane_cannot_widen_parent_tool_grant() -> None:
    from maistro.builders.lane_permissions import intersect_permissions

    parent = {"git_push": frozenset(), "read_file": frozenset({"admin"})}
    lane = {"git_push": frozenset({"admin"}), "read_file": frozenset({"admin", "user"})}
    effective = intersect_permissions(parent, lane)
    assert effective["git_push"] == frozenset()
    assert effective["read_file"] == frozenset({"admin"})
