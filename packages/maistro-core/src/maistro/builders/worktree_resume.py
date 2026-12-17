"""Resumable Builders worktrees and quarantine salvage (SPEC-121626-52fd @AC-11).

Additive module aligned cleanly with the parallel Builders harness branch
(ADR-121626-c306): provides deterministic quarantine salvage of dirty
worktrees, checkpoint-first branch resolution, and non-destructive 3-way
restore with strict archive path confinement and Attempt provenance.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import IO, Any

from maistro.builders.verifier import WorktreePathEscapeError, compute_tree_digest

WORKTREE_RESUME_EVIDENCE_KEY = "builders_worktree_resume"

_PATCH_FILENAME = "changes.patch"
_UNTRACKED_ARCHIVE_FILENAME = "untracked.tar.gz"
_GIT_TIMEOUT_S = 60.0
_COMPARE_CHUNK = 1 << 16


class WorktreeResumeError(RuntimeError):
    """Raised when a git worktree salvage or resume operation fails."""


class ResumeSource(StrEnum):
    """Resolution source chosen for resuming a Builders branch."""

    LOCAL_BRANCH = "local_branch"
    ORIGIN_BRANCH = "origin_branch"
    PR_HEAD = "pr_head"
    FRESH_START = "fresh_start"


@dataclass(frozen=True)
class SalvageBundle:
    """Quarantined dirty worktree state captured before pause, timeout, or eviction."""

    worktree: Path
    patch_path: Path
    untracked_archive_path: Path
    tree_digest: str
    files_salvaged: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True)
class ResumeResolution:
    """Deterministic branch resolution outcome for resuming an Attempt."""

    branch: str
    source: ResumeSource
    base_ref: str
    warning: str = ""


@dataclass(frozen=True)
class ResumeResult:
    """Structured outcome and Attempt provenance from restoring a worktree."""

    worktree: Path
    resolution: ResumeResolution
    patch_applied: bool
    conflicts: tuple[str, ...]
    untracked_restored: tuple[str, ...]
    tree_digest_after: str
    salvage_tree_digest: str | None
    provenance: dict[str, Any]


def _run_git(
    cwd: Path,
    args: list[str],
    *,
    check: bool = False,
    text: bool = True,
) -> subprocess.CompletedProcess[Any]:
    # SECURITY-REVIEW: Fixed argv list with shell=False and explicit `--` / ref
    # validation prevents command injection and git option smuggling.
    argv = ["git", "-C", str(cwd), *args]
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=text,
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if check and proc.returncode != 0:
        stderr = (
            proc.stderr.decode("utf-8", errors="replace")
            if isinstance(proc.stderr, bytes)
            else str(proc.stderr)
        ).strip()
        raise WorktreeResumeError(f"git {' '.join(args)} failed ({proc.returncode}): {stderr}")
    return proc


def _validate_ref_token(ref: str, *, field_name: str) -> str:
    cleaned = ref.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be non-empty")
    if cleaned.startswith("-") or "\x00" in cleaned or ".." in cleaned.split("/"):
        raise ValueError(f"{field_name} contains unsafe git ref syntax: {cleaned!r}")
    return cleaned


def _validate_branch_name(repo: Path, branch: str) -> str:
    cleaned = _validate_ref_token(branch, field_name="branch")
    proc = _run_git(repo, ["check-ref-format", "--branch", cleaned])
    if proc.returncode != 0:
        raise ValueError(f"Invalid git branch name: {cleaned!r}")
    return cleaned


def _validate_relative_member_path(raw_name: str) -> PurePosixPath:
    # SECURITY-REVIEW: Reject absolute paths, NUL bytes, drive prefixes, and
    # parent directory traversals before resolving against a worktree root.
    if "\x00" in raw_name:
        raise WorktreePathEscapeError(f"Archive path contains NUL byte: {raw_name!r}")
    normalized = raw_name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise WorktreePathEscapeError(f"Archive path must be relative: {raw_name!r}")
    posix = PurePosixPath(normalized)
    if not posix.parts or any(part in ("..", "") for part in posix.parts):
        raise WorktreePathEscapeError(f"Archive path escapes root: {raw_name!r}")
    return posix


def _ensure_contained_path(root: Path, rel: PurePosixPath) -> Path:
    resolved_root = Path(os.path.realpath(root))
    candidate = resolved_root.joinpath(*rel.parts)
    # Check every existing ancestor component so an existing symlink cannot
    # redirect extraction outside the worktree root.
    probe = resolved_root
    for part in rel.parts:
        probe = probe / part
        if os.path.islink(probe):
            raise WorktreePathEscapeError(f"Symlink component refused during restore: {rel}")
    resolved_candidate = Path(os.path.realpath(candidate))
    if not resolved_candidate.is_relative_to(resolved_root):
        raise WorktreePathEscapeError(f"Path {rel} resolves outside worktree root {resolved_root}")
    return candidate


def _collect_tracked_modified_files(worktree: Path, has_head: bool) -> list[str]:
    args = ["diff", "--name-only", "HEAD"] if has_head else ["diff", "--name-only"]
    proc = _run_git(worktree, args, check=True)
    return [line.strip() for line in str(proc.stdout).splitlines() if line.strip()]


def _collect_untracked_files(worktree: Path) -> list[str]:
    proc = _run_git(
        worktree,
        ["ls-files", "--others", "--exclude-standard", "-z"],
        check=True,
        text=False,
    )
    raw = bytes(proc.stdout)
    if not raw:
        return []
    return sorted(entry.decode("utf-8") for entry in raw.split(b"\x00") if entry)


def _archive_untracked_files(worktree: Path, untracked: list[str], archive_path: Path) -> list[str]:
    # SECURITY-REVIEW: Only regular non-symlink files strictly confined inside
    # the worktree root are written to untracked.tar.gz.
    resolved_root = Path(os.path.realpath(worktree))
    archived: list[str] = []
    with tarfile.open(archive_path, mode="w:gz") as tar:
        for rel_str in untracked:
            rel = _validate_relative_member_path(rel_str)
            full_path = resolved_root.joinpath(*rel.parts)
            if os.path.islink(full_path):
                raise WorktreePathEscapeError(
                    f"Refusing to salvage symlink untracked entry: {rel_str!r}"
                )
            resolved_full = Path(os.path.realpath(full_path))
            if not resolved_full.is_relative_to(resolved_root):
                raise WorktreePathEscapeError(
                    f"Untracked file {rel_str!r} escapes worktree root {resolved_root}"
                )
            if not resolved_full.is_file():
                continue
            tar.add(resolved_full, arcname=rel.as_posix(), recursive=False)
            archived.append(rel.as_posix())
    return archived


def salvage_worktree(worktree: Path, artifact_dir: Path) -> SalvageBundle:
    """Capture tracked diff, untracked non-ignored files, and worktree digest."""
    # SECURITY-REVIEW: Read-only inspection of worktree plus bounded artifact
    # writes to artifact_dir; rejects symlink/path-traversal escapes fail-closed.
    if not worktree.exists() or not worktree.is_dir():
        raise WorktreeResumeError(f"Worktree directory does not exist: {worktree}")

    artifact_dir.mkdir(parents=True, exist_ok=True)
    patch_path = artifact_dir / _PATCH_FILENAME
    archive_path = artifact_dir / _UNTRACKED_ARCHIVE_FILENAME

    has_head = _run_git(worktree, ["rev-parse", "--verify", "--quiet", "HEAD"]).returncode == 0
    diff_args = ["diff", "--binary", "HEAD"] if has_head else ["diff", "--binary"]
    diff_proc = _run_git(worktree, diff_args, check=True, text=False)
    patch_path.write_bytes(bytes(diff_proc.stdout))

    tracked_modified = _collect_tracked_modified_files(worktree, has_head=has_head)
    untracked = _collect_untracked_files(worktree)
    archived = _archive_untracked_files(worktree, untracked, archive_path)

    digest = compute_tree_digest(worktree)
    salvaged = tuple(sorted(set(tracked_modified) | set(archived)))
    return SalvageBundle(
        worktree=worktree,
        patch_path=patch_path,
        untracked_archive_path=archive_path,
        tree_digest=digest,
        files_salvaged=salvaged,
        created_at=datetime.now(UTC),
    )


def _ref_exists(repo: Path, ref: str) -> bool:
    return _run_git(repo, ["show-ref", "--verify", "--quiet", ref]).returncode == 0


def _resolve_commit(repo: Path, rev: str) -> str | None:
    proc = _run_git(repo, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"])
    if proc.returncode != 0:
        return None
    commit = str(proc.stdout).strip()
    return commit or None


def _resolve_origin_branch(
    repo: Path,
    clean_branch: str,
    *,
    allow_fetch: bool,
) -> ResumeResolution | None:
    local_ref = f"refs/heads/{clean_branch}"
    origin_ref = f"refs/remotes/origin/{clean_branch}"
    if allow_fetch:
        _run_git(
            repo,
            ["fetch", "--no-tags", "origin", f"{local_ref}:{origin_ref}"],
            check=False,
        )
    if not _ref_exists(repo, origin_ref):
        return None
    return ResumeResolution(
        branch=clean_branch,
        source=ResumeSource.ORIGIN_BRANCH,
        base_ref=origin_ref,
        warning="",
    )


def _resolve_pr_head(
    repo: Path,
    clean_branch: str,
    pr_head: str | None,
    *,
    allow_fetch: bool,
) -> ResumeResolution | None:
    if pr_head is None or not pr_head.strip():
        return None
    clean_pr_head = _validate_ref_token(pr_head, field_name="pr_head")
    pr_commit = _resolve_commit(repo, clean_pr_head)
    if pr_commit is None and allow_fetch:
        fetched = _run_git(repo, ["fetch", "--no-tags", "origin", clean_pr_head], check=False)
        if fetched.returncode == 0:
            pr_commit = _resolve_commit(repo, "FETCH_HEAD")
    if pr_commit is None:
        return None
    return ResumeResolution(
        branch=clean_branch,
        source=ResumeSource.PR_HEAD,
        base_ref=pr_commit,
        warning="",
    )


def resolve_resume_branch(
    repo: Path,
    branch: str,
    *,
    pr_head: str | None = None,
    default_base: str = "origin/develop",
    allow_fetch: bool = True,
) -> ResumeResolution:
    """Resolve the checkpoint source for *branch* without dropping existing history.

    Order:
    1. Existing local branch (``refs/heads/<branch>``).
    2. Origin branch (single-branch fetch when ``allow_fetch=True``).
    3. Explicit ``pr_head`` ref or commit (with single-ref fetch if needed).
    4. Loud ``FRESH START`` fallback onto *default_base*.
    """
    if not repo.exists() or not repo.is_dir():
        raise WorktreeResumeError(f"Repository path does not exist: {repo}")

    clean_branch = _validate_branch_name(repo, branch)
    clean_default_base = _validate_ref_token(default_base, field_name="default_base")

    local_ref = f"refs/heads/{clean_branch}"
    if _ref_exists(repo, local_ref):
        return ResumeResolution(
            branch=clean_branch,
            source=ResumeSource.LOCAL_BRANCH,
            base_ref=local_ref,
            warning="",
        )

    origin_resolution = _resolve_origin_branch(repo, clean_branch, allow_fetch=allow_fetch)
    if origin_resolution is not None:
        return origin_resolution

    pr_resolution = _resolve_pr_head(repo, clean_branch, pr_head, allow_fetch=allow_fetch)
    if pr_resolution is not None:
        return pr_resolution

    return ResumeResolution(
        branch=clean_branch,
        source=ResumeSource.FRESH_START,
        base_ref=clean_default_base,
        warning=(
            f"FRESH START: branch {clean_branch!r} was not found locally, on origin, "
            f"or via pr_head; creating fresh worktree from {clean_default_base!r}"
        ),
    )


def _create_worktree_for_resolution(
    repo: Path,
    worktree_path: Path,
    resolution: ResumeResolution,
) -> None:
    if worktree_path.exists():
        raise WorktreeResumeError(
            f"Target worktree path already exists; refusing to overwrite: {worktree_path}"
        )
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    if resolution.source is ResumeSource.LOCAL_BRANCH:
        # Never run `git checkout -b` over an existing branch; attach directly.
        _run_git(repo, ["worktree", "add", str(worktree_path), resolution.branch], check=True)
        return
    if resolution.source is ResumeSource.ORIGIN_BRANCH:
        _run_git(
            repo,
            [
                "worktree",
                "add",
                "--track",
                "-b",
                resolution.branch,
                str(worktree_path),
                resolution.base_ref,
            ],
            check=True,
        )
        return
    _run_git(
        repo,
        ["worktree", "add", "-b", resolution.branch, str(worktree_path), resolution.base_ref],
        check=True,
    )


def _apply_salvaged_patch(worktree_path: Path, patch_path: Path) -> tuple[bool, tuple[str, ...]]:
    if not patch_path.exists():
        return False, ()
    patch_bytes = patch_path.read_bytes()
    if not patch_bytes.strip():
        return False, ()

    proc = _run_git(worktree_path, ["apply", "--3way", str(patch_path)], check=False)
    if proc.returncode == 0:
        return True, ()

    # Non-destructive conflict surfacing: never `reset --hard` or discard changes.
    unmerged_proc = _run_git(
        worktree_path,
        ["diff", "--name-only", "--diff-filter=U"],
        check=False,
    )
    unmerged = [line.strip() for line in str(unmerged_proc.stdout).splitlines() if line.strip()]
    if unmerged:
        return False, tuple(sorted(set(unmerged)))
    stderr = str(proc.stderr).strip() or "git apply --3way failed without unmerged paths"
    return False, (stderr,)


def _validate_archive_members(
    worktree_path: Path,
    members: list[tarfile.TarInfo],
) -> list[tuple[tarfile.TarInfo, PurePosixPath]]:
    validated: list[tuple[tarfile.TarInfo, PurePosixPath]] = []
    for member in members:
        if member.issym() or member.islnk() or member.isdev() or member.isfifo():
            raise WorktreePathEscapeError(f"Refusing unsafe tar member type for {member.name!r}")
        if not (member.isfile() or member.isdir()):
            raise WorktreePathEscapeError(
                f"Refusing unsupported tar member type for {member.name!r}"
            )
        rel = _validate_relative_member_path(member.name)
        _ensure_contained_path(worktree_path, rel)
        validated.append((member, rel))
    return validated


def _same_bytes(existing: Path, src: IO[bytes], size: int) -> bool:
    if existing.stat().st_size != size:
        return False
    with existing.open("rb") as current:
        while True:
            ours = current.read(_COMPARE_CHUNK)
            theirs = src.read(_COMPARE_CHUNK)
            if ours != theirs:
                return False
            if not ours:
                return True


def _blocking_ancestor(root: Path, dest: Path) -> bool:
    """Whether a path component between ``root`` and ``dest`` is not a directory."""
    return any(
        parent.exists() and not parent.is_dir()
        for parent in dest.parents
        if parent != root and parent.is_relative_to(root)
    )


def _restore_archive_member(
    tar: tarfile.TarFile, member: tarfile.TarInfo, dest: Path
) -> bool | None:
    """Write one validated salvage member to ``dest``.

    Returns ``True`` when the file is in place, ``False`` when the checkout
    already holds something else at that path (a collision), and ``None`` when
    the member has no file to report (a directory, or nothing to read).
    """
    if member.isdir():
        if dest.exists() and not dest.is_dir():
            return False
        dest.mkdir(parents=True, exist_ok=True)
        return None
    src = tar.extractfile(member)
    if src is None:
        return None
    with src:
        if os.path.lexists(dest):
            return dest.is_file() and _same_bytes(dest, src, member.size)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # "xb" refuses a destination that appeared since the check above.
        with dest.open("xb") as out:
            shutil.copyfileobj(src, out)
    # Preserve ordinary user executable bit without setuid/setgid bits.
    safe_mode = 0o755 if (member.mode & 0o100) else 0o644
    os.chmod(dest, safe_mode)
    return True


def _extract_salvaged_untracked(
    worktree_path: Path, archive_path: Path
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Restore salvaged untracked files; returns ``(restored, collisions)``.

    A file that was untracked when it was salvaged can exist in the revision
    being resumed, for example because someone committed that path while the
    attempt was paused. Untracked files get no three-way merge, so writing the
    archive over the checkout would silently replace the newer implementation
    with stale bytes. Such a path is left exactly as checked out and returned
    as a collision; the salvaged version stays in the archive, which is never
    modified, so both versions survive and the caller reports a conflict.
    """
    # SECURITY-REVIEW: Two-pass archive extraction validates every member for
    # path traversal, symlinks, hardlinks, and device nodes BEFORE writing any
    # bytes into worktree_path.
    if not archive_path.exists():
        return (), ()
    restored: list[str] = []
    collisions: list[str] = []
    root = Path(os.path.realpath(worktree_path))
    with tarfile.open(archive_path, mode="r:gz") as tar:
        members = tar.getmembers()
        validated = _validate_archive_members(worktree_path, members)
        for member, rel in validated:
            dest = _ensure_contained_path(worktree_path, rel)
            outcome = (
                False
                if _blocking_ancestor(root, dest)
                else _restore_archive_member(tar, member, dest)
            )
            if outcome is None:
                continue
            (restored if outcome else collisions).append(rel.as_posix())
    return tuple(sorted(restored)), tuple(sorted(collisions))


def restore_worktree_with_salvage(
    repo: Path,
    worktree_path: Path,
    branch: str,
    *,
    salvage: SalvageBundle | None = None,
    pr_head: str | None = None,
    default_base: str = "origin/develop",
    allow_fetch: bool = True,
) -> ResumeResult:
    """Create a resumed worktree, apply salvaged diff via 3-way merge, and extract untracked files."""
    resolution = resolve_resume_branch(
        repo,
        branch,
        pr_head=pr_head,
        default_base=default_base,
        allow_fetch=allow_fetch,
    )
    _create_worktree_for_resolution(repo, worktree_path, resolution)

    patch_applied = False
    conflicts: tuple[str, ...] = ()
    untracked_restored: tuple[str, ...] = ()
    salvage_digest: str | None = None

    if salvage is not None:
        salvage_digest = salvage.tree_digest
        patch_applied, conflicts = _apply_salvaged_patch(worktree_path, salvage.patch_path)
        untracked_restored, untracked_collisions = _extract_salvaged_untracked(
            worktree_path,
            salvage.untracked_archive_path,
        )
        # A salvaged untracked file that the resumed revision already has is a
        # conflict to resolve, exactly like an unmerged tracked path.
        conflicts = tuple(sorted({*conflicts, *untracked_collisions}))

    tree_digest_after = compute_tree_digest(worktree_path)
    provenance: dict[str, Any] = {
        "evidence_key": WORKTREE_RESUME_EVIDENCE_KEY,
        "branch": resolution.branch,
        "source": resolution.source.value,
        "base_ref": resolution.base_ref,
        "warning": resolution.warning,
        "patch_applied": patch_applied,
        "conflicts": list(conflicts),
        "untracked_restored": list(untracked_restored),
        "salvage_tree_digest": salvage_digest,
        "tree_digest_after": tree_digest_after,
        "resumed_at": datetime.now(UTC).isoformat(),
    }
    return ResumeResult(
        worktree=worktree_path,
        resolution=resolution,
        patch_applied=patch_applied,
        conflicts=conflicts,
        untracked_restored=untracked_restored,
        tree_digest_after=tree_digest_after,
        salvage_tree_digest=salvage_digest,
        provenance=provenance,
    )


__all__ = [
    "WORKTREE_RESUME_EVIDENCE_KEY",
    "ResumeResolution",
    "ResumeResult",
    "ResumeSource",
    "SalvageBundle",
    "WorktreeResumeError",
    "resolve_resume_branch",
    "restore_worktree_with_salvage",
    "salvage_worktree",
]
