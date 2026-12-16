"""Per-hunk unified-diff application (SPEC-121526-2cb5)."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@", re.MULTILINE)


class HunkDecision(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"
    EDIT = "edit"


@dataclass(frozen=True)
class DiffHunk:
    index: int
    text: str


def split_unified_diff(diff: str) -> list[DiffHunk]:
    """Split a unified diff into hunks (file headers excluded)."""
    matches = list(_HUNK_RE.finditer(diff))
    if not matches:
        return []
    hunks: list[DiffHunk] = []
    for idx, match in enumerate(matches):
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(diff)
        hunks.append(DiffHunk(index=idx, text=diff[start:end].rstrip() + "\n"))
    return hunks


def iter_diff_file_sections(diff: str) -> Iterator[tuple[str, list[DiffHunk]]]:
    """Yield ``(file_header, hunks)`` for each file block in a unified diff."""
    if not diff.strip():
        return
    if "diff --git" not in diff:
        marker = diff.find("@@")
        if marker >= 0:
            hunks = split_unified_diff(diff)
            if hunks:
                yield diff[:marker], hunks
        return
    parts = re.split(r"(?=^diff --git )", diff, flags=re.MULTILINE)
    for part in parts:
        chunk = part.strip()
        if not chunk:
            continue
        marker = chunk.find("@@")
        if marker < 0:
            continue
        header = chunk[:marker]
        hunks = split_unified_diff(chunk)
        if hunks:
            yield header, hunks


def apply_worktree_diff(
    repo_root: Path,
    diff: str,
    *,
    accepted_hunk_indices: set[int] | None = None,
    confirmed: bool,
) -> int:
    """Apply selected hunks across every file section; returns hunk apply count."""
    if not confirmed:
        raise PermissionError("human confirmation required for hunk apply")
    applied = 0
    for header, hunks in iter_diff_file_sections(diff):
        indices = (
            accepted_hunk_indices if accepted_hunk_indices is not None else {h.index for h in hunks}
        )
        selected = indices.intersection(h.index for h in hunks)
        if not selected:
            continue
        apply_selected_hunks(
            repo_root,
            file_header=header,
            hunks=hunks,
            accepted=selected,
            confirmed=True,
        )
        applied += len(selected)
    return applied


def build_partial_diff(file_header: str, hunks: list[DiffHunk], accepted: set[int]) -> str:
    selected = [h for h in hunks if h.index in accepted]
    if not selected:
        return ""
    return file_header + "".join(h.text for h in selected)


def apply_selected_hunks(
    repo_root: Path,
    *,
    file_header: str,
    hunks: list[DiffHunk],
    accepted: set[int],
    confirmed: bool,
) -> None:
    """Apply only accepted hunks; runs ``git apply --check`` before apply."""
    if not confirmed:
        raise PermissionError("human confirmation required for hunk apply")
    partial = build_partial_diff(file_header, hunks, accepted)
    if not partial.strip():
        raise ValueError("no hunks selected")
    proc = subprocess.run(
        ["git", "apply", "--check", "-"],
        input=partial,
        text=True,
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout or "git apply --check failed")
    apply_proc = subprocess.run(
        ["git", "apply", "-"],
        input=partial,
        text=True,
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if apply_proc.returncode != 0:
        raise RuntimeError(apply_proc.stderr or apply_proc.stdout or "git apply failed")
