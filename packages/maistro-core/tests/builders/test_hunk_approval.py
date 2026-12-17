"""Per-hunk diff apply behavioral tests (SPEC-121526-2cb5)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from maistro.builders.hunk_apply import (
    DiffHunk,
    apply_selected_hunks,
    finalize_worktree_diff,
    iter_diff_file_sections,
    split_unified_diff,
)


def _apply_each_section(repo: Path, diff: str) -> int:
    """Apply every hunk of a diff produced elsewhere, one file section at a time."""
    applied = 0
    for header, hunks in iter_diff_file_sections(diff):
        apply_selected_hunks(
            repo,
            file_header=header,
            hunks=hunks,
            accepted={hunk.index for hunk in hunks},
            confirmed=True,
        )
        applied += len(hunks)
    return applied


def _diff(repo: Path, content: str) -> str:
    (repo / "sample.txt").write_text(content, encoding="utf-8")
    return subprocess.run(
        ["git", "diff", "sample.txt"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@pytest.mark.ac("SPEC-121526-2cb5/AC-10")
def test_only_accepted_hunks_land_in_worktree(git_repo: Path) -> None:
    target = git_repo / "sample.txt"
    diff_first = _diff(git_repo, "alpha\ninsert-first\nbravo\ncharlie\ndelta\n")
    hunk_first = split_unified_diff(diff_first)[0]
    header = diff_first[: diff_first.find("@@")]
    subprocess.run(["git", "checkout", "--", "sample.txt"], cwd=git_repo, check=True)
    hunk_second_raw = split_unified_diff(
        _diff(git_repo, "alpha\nbravo\ncharlie\ndelta\ninsert-second\n")
    )[0]
    subprocess.run(["git", "checkout", "--", "sample.txt"], cwd=git_repo, check=True)
    hunks = [hunk_first, DiffHunk(index=1, text=hunk_second_raw.text)]
    apply_selected_hunks(
        git_repo,
        file_header=header,
        hunks=hunks,
        accepted={0},
        confirmed=True,
    )
    text = target.read_text(encoding="utf-8")
    assert "insert-first" in text
    assert "insert-second" not in text


def test_iter_diff_file_sections_splits_git_diff(git_repo: Path) -> None:
    full = _diff(git_repo, "alpha\nbravo\nchanged\ncharlie\ndelta\n")
    sections = list(iter_diff_file_sections(full))
    assert len(sections) == 1
    header, hunks = sections[0]
    assert header.startswith("diff --git")
    assert len(hunks) >= 1


@pytest.mark.ac("SPEC-121526-2cb5/AC-10")
def test_every_hunk_of_a_diff_from_elsewhere_applies(git_repo: Path) -> None:
    target = git_repo / "sample.txt"
    full = _diff(git_repo, "alpha\nbravo\nagent-edit\ncharlie\ndelta\n")
    subprocess.run(["git", "checkout", "--", "sample.txt"], cwd=git_repo, check=True)
    count = _apply_each_section(git_repo, full)
    assert count >= 1
    assert "agent-edit" in target.read_text(encoding="utf-8")


@pytest.mark.ac("SPEC-121526-2cb5/AC-10")
def test_unconfirmed_apply_refuses(git_repo: Path) -> None:
    full_diff = _diff(git_repo, "alpha\nbravo\nchanged\ncharlie\ndelta\n")
    header_end = full_diff.find("@@")
    header = full_diff[:header_end]
    hunks = split_unified_diff(full_diff)
    with pytest.raises(PermissionError):
        apply_selected_hunks(
            git_repo,
            file_header=header,
            hunks=hunks,
            accepted={0},
            confirmed=False,
        )


def _commit_sample(repo: Path, content: str) -> None:
    (repo / "sample.txt").write_text(content, encoding="utf-8")
    subprocess.run(["git", "commit", "-am", "baseline"], cwd=repo, check=True, capture_output=True)


@pytest.mark.ac("SPEC-121526-2cb5/AC-10")
def test_hunk_ending_in_blank_context_line_still_applies(git_repo: Path) -> None:
    # The last context line of this hunk is an empty line of the file: in the
    # patch it is a lone space. Trimming it left the hunk one line short of
    # its header and git refused the whole patch as corrupt.
    _commit_sample(git_repo, "alpha\nbravo\ncharlie\n\n")
    full = _diff(git_repo, "alpha\nbravo\nagent-edit\ncharlie\n\n")
    assert full.endswith(" \n")
    subprocess.run(["git", "checkout", "--", "sample.txt"], cwd=git_repo, check=True)

    assert split_unified_diff(full)[0].text.endswith(" charlie\n \n")
    assert _apply_each_section(git_repo, full) == 1
    assert (git_repo / "sample.txt").read_text(encoding="utf-8") == (
        "alpha\nbravo\nagent-edit\ncharlie\n\n"
    )


@pytest.mark.ac("SPEC-121526-2cb5/AC-10")
def test_trailing_spaces_in_the_last_patch_line_are_applied(git_repo: Path) -> None:
    full = _diff(git_repo, "alpha\nbravo\ncharlie\ndelta\ntrailing  \n")
    subprocess.run(["git", "checkout", "--", "sample.txt"], cwd=git_repo, check=True)

    sections = list(iter_diff_file_sections(full))
    assert sections[0][1][-1].text.endswith("+trailing  \n")
    assert _apply_each_section(git_repo, full) == 1
    assert (git_repo / "sample.txt").read_text(encoding="utf-8").endswith("delta\ntrailing  \n")


def test_split_stops_at_the_line_counts_in_the_hunk_header() -> None:
    hunk = "@@ -1,2 +1,3 @@\n alpha\n+inserted\n bravo\n"
    assert split_unified_diff(hunk + "\n\ntext after the patch\n")[0].text == hunk
    # A header without counts means one line on that side.
    assert split_unified_diff("@@ -1 +1 @@\n-old\n+new\nnot part of it\n")[0].text == (
        "@@ -1 +1 @@\n-old\n+new\n"
    )
    # The no-newline marker belongs to the line before it, even when it is last.
    marker = "@@ -1 +1 @@\n-old\n+new\n\\ No newline at end of file\n"
    assert split_unified_diff(marker)[0].text == marker
    # A form feed inside a line is content, not a line break.
    feed = "@@ -1 +1 @@\n-old\n+new\x0cpage\n"
    assert split_unified_diff(feed)[0].text == feed
    # A blank context line that lost its leading space in transit still counts.
    dropped = "@@ -1,3 +1,3 @@\n alpha\n\n-bravo\n+charlie\n"
    assert split_unified_diff(dropped)[0].text == dropped
    # A line that is not a patch line ends the hunk, even short of its counts.
    assert split_unified_diff("@@ -1,3 +1,3 @@\n alpha\nnot a patch line\n")[0].text == (
        "@@ -1,3 +1,3 @@\n alpha\n"
    )
    # Input cut off without a final newline still yields a terminated hunk.
    assert split_unified_diff("@@ -1 +1 @@\n-old\n+new")[0].text == "@@ -1 +1 @@\n-old\n+new\n"


_EDITED = "alpha-edit\nbravo\ncharlie\ndelta\n" + "filler\n" * 8 + "tail-edit\n"


def _two_hunk_edit(repo: Path) -> str:
    _commit_sample(repo, "alpha\nbravo\ncharlie\ndelta\n" + "filler\n" * 8 + "tail\n")
    full = _diff(repo, _EDITED)
    assert len(split_unified_diff(full)) == 2
    return full


@pytest.mark.ac("SPEC-121526-2cb5/AC-10")
def test_a_diff_read_from_the_edited_directory_is_settled_not_replayed(git_repo: Path) -> None:
    # The interactive screen's sandbox edits the directory in place, so the
    # pending diff describes changes that are already there.
    full = _two_hunk_edit(git_repo)
    with pytest.raises(RuntimeError):
        _apply_each_section(git_repo, full)

    assert finalize_worktree_diff(git_repo, full, confirmed=True) == 2
    assert (git_repo / "sample.txt").read_text(encoding="utf-8") == _EDITED


@pytest.mark.ac("SPEC-121526-2cb5/AC-10")
def test_settling_keeps_accepted_hunks_and_takes_rejected_ones_back_out(git_repo: Path) -> None:
    full = _two_hunk_edit(git_repo)

    assert finalize_worktree_diff(git_repo, full, accepted_hunk_indices={1}, confirmed=True) == 1
    assert (git_repo / "sample.txt").read_text(encoding="utf-8") == (
        "alpha\nbravo\ncharlie\ndelta\n" + "filler\n" * 8 + "tail-edit\n"
    )


def test_settling_refuses_and_changes_nothing_when_the_directory_moved_on(git_repo: Path) -> None:
    full = _two_hunk_edit(git_repo)
    (git_repo / "sample.txt").write_text("someone else rewrote this\n", encoding="utf-8")

    with pytest.raises(RuntimeError):
        finalize_worktree_diff(git_repo, full, accepted_hunk_indices={0}, confirmed=True)
    assert (git_repo / "sample.txt").read_text(encoding="utf-8") == "someone else rewrote this\n"
    with pytest.raises(PermissionError):
        finalize_worktree_diff(git_repo, full, confirmed=False)
    assert finalize_worktree_diff(git_repo, "", confirmed=True) == 0
