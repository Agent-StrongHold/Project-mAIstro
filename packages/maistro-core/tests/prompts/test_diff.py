"""Tests for the prompt diff engine."""

from __future__ import annotations

import difflib
import inspect
from dataclasses import FrozenInstanceError

import pytest

from maistro.prompts.diff import DiffLine, compute_diff


def _ops(lines: list[DiffLine]) -> list[tuple[str, str]]:
    return [(dl.op, dl.content) for dl in lines]


def test_removed_dashdashdash_line_is_remove_not_header() -> None:
    """A removed content line '---' must be op='remove', marker stripped."""
    old = "alpha\n---\nbeta\n"
    new = "alpha\nbeta\n"

    lines = compute_diff(old, new)

    # The '---' line was removed; it must be classified as a remove with the
    # leading diff marker stripped, NOT as a file header.
    removes = [dl for dl in lines if dl.op == "remove"]
    assert any(dl.content == "---" for dl in removes), _ops(lines)
    # It must NOT show up as a header carrying the un-stripped marker.
    assert not any(dl.op == "header" and dl.content == "----" for dl in lines), _ops(lines)


def test_added_plusplusplus_line_is_add_not_header() -> None:
    """An added content line '+++' must be op='add', marker stripped."""
    old = "alpha\nbeta\n"
    new = "alpha\n+++\nbeta\n"

    lines = compute_diff(old, new)

    adds = [dl for dl in lines if dl.op == "add"]
    assert any(dl.content == "+++" for dl in adds), _ops(lines)
    assert not any(dl.op == "header" and dl.content == "++++" for dl in lines), _ops(lines)


def test_line_numbers_do_not_drift_after_dashdashdash_removal() -> None:
    """Line numbers must keep advancing through a removed '---' content line."""
    old = "alpha\n---\nbeta\ngamma\n"
    new = "alpha\nbeta\ngamma\n"

    lines = compute_diff(old, new)

    # Find the removed '---' line and the surviving context/added lines after it.
    remove_dashes = next(dl for dl in lines if dl.op == "remove" and dl.content == "---")
    assert remove_dashes.old_lineno is not None

    # The removed '---' is the 2nd old line, so old_lineno == 2.
    assert remove_dashes.old_lineno == 2, _ops(lines)

    # 'gamma' is a context line; with the removal accounted for, its old_lineno
    # must be 4 (alpha=1, ---=2, beta=3, gamma=4) and new_lineno 3.
    gamma = next(dl for dl in lines if dl.content == "gamma")
    assert gamma.old_lineno == 4, _ops(lines)
    assert gamma.new_lineno == 3, _ops(lines)


def test_real_file_headers_still_classified_as_header() -> None:
    """Genuine '--- '/'+++ ' file headers must remain op='header'."""
    old = "alpha\n"
    new = "beta\n"

    lines = compute_diff(old, new, old_label="previous", new_label="current")

    headers = [dl for dl in lines if dl.op == "header"]
    # difflib emits '--- previous' and '+++ current' file headers.
    assert any(dl.content.startswith("--- ") for dl in headers), _ops(lines)
    assert any(dl.content.startswith("+++ ") for dl in headers), _ops(lines)
    # And the @@ hunk header.
    assert any(dl.content.startswith("@@") for dl in headers), _ops(lines)


def test_diff_line_frozen_kwonly_default_context_and_hunk_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dl = DiffLine(op="add", content="x", new_lineno=1)
    with pytest.raises(FrozenInstanceError):
        dl.op = "remove"  # type: ignore[misc]

    assert (
        inspect.signature(compute_diff).parameters["old_label"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # Default context_lines == 3 around a change in a 10-line document
    old_doc = "".join(f"line-{i}\n" for i in range(1, 11))
    new_doc = "".join(("CHANGED-5\n" if i == 5 else f"line-{i}\n") for i in range(1, 11))
    ctx_lines = [d for d in compute_diff(old_doc, new_doc) if d.op == "context"]
    assert [d.content for d in ctx_lines] == [
        "line-2",
        "line-3",
        "line-4",
        "line-6",
        "line-7",
        "line-8",
    ]

    # Multi-line addition starting at different old vs new line numbers (kills parts[1]->parts[2] & new_lineno += 1)
    old_shift = "".join(f"L{i}\n" for i in range(1, 15))
    new_shift = "NEW0\nNEW1\nNEW2\n" + "".join(
        ("EDIT10\nADD10B\n" if i == 10 else f"L{i}\n") for i in range(1, 15)
    )
    shifted = compute_diff(old_shift, new_shift)
    edit10 = next(d for d in shifted if d.op == "add" and d.content == "EDIT10")
    add10b = next(d for d in shifted if d.op == "add" and d.content == "ADD10B")
    rem10 = next(d for d in shifted if d.op == "remove" and d.content == "L10")
    assert rem10.old_lineno == 10
    assert edit10.new_lineno == 13
    assert add10b.new_lineno == 14

    # Synthetic unified_diff stream tests:
    # 1) Lines before any @@ start at old_lineno=0, new_lineno=0 (kills L54/L55)
    # 2) Exactly 3-part hunk header '@@ -5 +12' is parsed (kills len(parts) >= 4 / > 3 / != 3)
    # 3) 2-part hunk header '@@ -99' does NOT overwrite lineno (kills len(parts) >= 2)
    # 4) Malformed integer '@@ -bad +12 @@' caught by ValueError (kills except ValueError)
    synthetic = [
        "-pre-old\n",
        "+pre-new\n",
        "@@ -5 +12\n",
        "-at-five\n",
        "+at-twelve\n",
        "@@ -99\n",
        "-still-six\n",
        "@@ -bad +20 @@\n",
        "-still-seven\n",
    ]
    monkeypatch.setattr(difflib, "unified_diff", lambda *a, **kw: iter(synthetic))
    parsed = compute_diff("a", "b")
    by_content = {d.content: d for d in parsed}
    assert by_content["pre-old"].old_lineno == 0
    assert by_content["pre-new"].new_lineno == 0
    assert by_content["at-five"].old_lineno == 5
    assert by_content["at-twelve"].new_lineno == 12
    assert by_content["still-six"].old_lineno == 6
    assert by_content["still-seven"].old_lineno == 7
