"""Per-hunk diff apply behavioral tests (SPEC-121526-2cb5)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from maistro.builders.hunk_apply import (
    DiffHunk,
    apply_selected_hunks,
    apply_worktree_diff,
    iter_diff_file_sections,
    split_unified_diff,
)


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
def test_apply_worktree_diff_applies_all_hunks_by_default(git_repo: Path) -> None:
    target = git_repo / "sample.txt"
    full = _diff(git_repo, "alpha\nbravo\nagent-edit\ncharlie\ndelta\n")
    subprocess.run(["git", "checkout", "--", "sample.txt"], cwd=git_repo, check=True)
    count = apply_worktree_diff(git_repo, full, confirmed=True)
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
