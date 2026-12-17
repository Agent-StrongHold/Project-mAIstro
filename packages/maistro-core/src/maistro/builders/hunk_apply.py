"""Per-hunk unified-diff application (SPEC-121526-2cb5)."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

# Groups 1 and 2 are the old and new line counts; either may be absent, meaning 1.
_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", re.MULTILINE)


class HunkDecision(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"
    EDIT = "edit"


@dataclass(frozen=True)
class DiffHunk:
    index: int
    text: str


def _lines_keeping_newlines(text: str) -> list[str]:
    """Split on ``\\n`` only, keeping each terminator.

    ``str.splitlines`` also breaks on form feeds and other separators, which
    are ordinary content inside a patch line.
    """
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _hunk_text(segment: str, old_count: str | None, new_count: str | None) -> str:
    """The hunk's own lines, byte for byte, counted off its ``@@`` header.

    A patch line is its prefix plus content, so trailing whitespace is data: a
    blank context line is a lone space, and stripping it leaves the hunk one
    line short of what its header declares (``error: corrupt patch``). The
    header's line counts say exactly where the hunk ends, so nothing is
    trimmed and anything after the counted lines is left out.
    """
    lines = _lines_keeping_newlines(segment)
    old_left = 1 if old_count is None else int(old_count)
    new_left = 1 if new_count is None else int(new_count)
    kept = [lines[0]]
    for line in lines[1:]:
        if line.startswith("\\"):
            # "\ No newline at end of file" annotates the line before it.
            kept.append(line)
            continue
        if old_left <= 0 and new_left <= 0:
            break
        prefix = line[:1]
        if prefix == "-":
            old_left -= 1
        elif prefix == "+":
            new_left -= 1
        elif prefix == " " or line in ("\n", "\r\n"):
            # An empty line is a blank context line whose leading space was
            # dropped in transit; git accepts it as context.
            old_left -= 1
            new_left -= 1
        else:
            break
        kept.append(line)
    text = "".join(kept)
    return text if text.endswith("\n") else text + "\n"


def split_unified_diff(diff: str) -> list[DiffHunk]:
    """Split a unified diff into hunks (file headers excluded)."""
    matches = list(_HUNK_RE.finditer(diff))
    if not matches:
        return []
    hunks: list[DiffHunk] = []
    for idx, match in enumerate(matches):
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(diff)
        hunks.append(
            DiffHunk(index=idx, text=_hunk_text(diff[start:end], match.group(1), match.group(2)))
        )
    return hunks


def iter_diff_file_sections(diff: str) -> Iterator[tuple[str, list[DiffHunk]]]:
    """Yield ``(file_header, hunks)`` for each file block in a unified diff."""
    if not diff.strip():
        return
    if "diff --git" not in diff:
        first_hunk = _HUNK_RE.search(diff)
        if first_hunk is not None:
            yield diff[: first_hunk.start()], split_unified_diff(diff)
        return
    parts = re.split(r"(?=^diff --git )", diff, flags=re.MULTILINE)
    for part in parts:
        # The section is used as written: stripping it would take the final
        # hunk's trailing blank context line with it.
        first_hunk = _HUNK_RE.search(part)
        if first_hunk is None:
            continue
        yield part[: first_hunk.start()], split_unified_diff(part)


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


def _git_apply(repo_root: Path, patch: str, *flags: str) -> None:
    proc = subprocess.run(
        ["git", "apply", *flags, "-"],
        input=patch,
        text=True,
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout or f"git apply {' '.join(flags)} failed")


def finalize_worktree_diff(
    repo_root: Path,
    diff: str,
    *,
    accepted_hunk_indices: set[int] | None = None,
    confirmed: bool,
) -> int:
    """Settle a diff whose changes are already in the working tree.

    ``apply_worktree_diff`` is for a diff produced somewhere else. When the
    diff was read from ``repo_root`` itself, as it is after an agent edits the
    directory in place, its changes are already there and applying it a second
    time can only fail (``patch does not apply``). Settling such a diff means
    keeping the accepted hunks as they stand and taking the rejected ones back
    out. Returns the number of hunks kept.

    Raises ``RuntimeError`` and changes nothing when the working tree no longer
    matches the diff.
    """
    if not confirmed:
        raise PermissionError("human confirmation required for hunk apply")
    if not diff.strip():
        return 0
    # Every change must still be present, exactly as captured.
    _git_apply(repo_root, diff, "--reverse", "--check")
    kept = 0
    reverts: list[str] = []
    for header, hunks in iter_diff_file_sections(diff):
        present = {h.index for h in hunks}
        selected = present if accepted_hunk_indices is None else present & accepted_hunk_indices
        kept += len(selected)
        rejected = present - selected
        if rejected:
            reverts.append(build_partial_diff(header, hunks, rejected))
    for revert in reverts:
        _git_apply(repo_root, revert, "--reverse", "--check")
    for revert in reverts:
        _git_apply(repo_root, revert, "--reverse")
    return kept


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
