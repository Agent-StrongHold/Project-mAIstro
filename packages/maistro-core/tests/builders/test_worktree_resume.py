"""Real-git behavioral and security tests for Slice 2B resumable worktrees & salvage."""

from __future__ import annotations

import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from maistro.builders.verifier import WorktreePathEscapeError, compute_tree_digest
from maistro.builders.worktree_resume import (
    WORKTREE_RESUME_EVIDENCE_KEY,
    ResumeSource,
    SalvageBundle,
    WorktreeResumeError,
    _validate_relative_member_path,
    resolve_resume_branch,
    restore_worktree_with_salvage,
    salvage_worktree,
)


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Maistro Test",
        "GIT_AUTHOR_EMAIL": "test@maistro.local",
        "GIT_COMMITTER_NAME": "Maistro Test",
        "GIT_COMMITTER_EMAIL": "test@maistro.local",
    }
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return proc.stdout.strip()


def _init_origin_and_clone(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create bare origin + seeder clone + fresh worker clone on ``develop``."""
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(origin, "init", "--bare", "--initial-branch=develop")

    seeder = tmp_path / "seeder"
    subprocess.run(
        ["git", "clone", str(origin), str(seeder)],
        capture_output=True,
        text=True,
        check=True,
    )
    _git(seeder, "checkout", "-B", "develop")
    (seeder / ".gitignore").write_text("*.ignored\n", encoding="utf-8")
    (seeder / "app.py").write_text("line1 = 1\nline2 = 2\nline3 = 3\n", encoding="utf-8")
    _git(seeder, "add", ".gitignore", "app.py")
    _git(seeder, "commit", "-m", "initial develop commit")
    _git(seeder, "push", "-u", "origin", "develop")

    repo = tmp_path / "repo"
    subprocess.run(
        ["git", "clone", str(origin), str(repo)],
        capture_output=True,
        text=True,
        check=True,
    )
    return origin, seeder, repo


class TestResolveResumeBranch:
    def test_prefers_local_branch_and_preserves_history(self, tmp_path: Path) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        _git(repo, "checkout", "-b", "feat/local-work")
        (repo / "local.txt").write_text("local commit\n", encoding="utf-8")
        _git(repo, "add", "local.txt")
        _git(repo, "commit", "-m", "local work")
        _git(repo, "checkout", "develop")

        res = resolve_resume_branch(repo, "feat/local-work", allow_fetch=False)
        assert res.source is ResumeSource.LOCAL_BRANCH
        assert res.base_ref == "refs/heads/feat/local-work"
        assert res.warning == ""

        wt = tmp_path / "wt-local"
        restored = restore_worktree_with_salvage(repo, wt, "feat/local-work", allow_fetch=False)
        assert restored.resolution.source is ResumeSource.LOCAL_BRANCH
        assert (wt / "local.txt").read_text(encoding="utf-8") == "local commit\n"
        assert restored.provenance["evidence_key"] == WORKTREE_RESUME_EVIDENCE_KEY
        assert restored.provenance["source"] == "local_branch"

    def test_fetches_single_origin_branch_when_absent_locally(self, tmp_path: Path) -> None:
        _, seeder, repo = _init_origin_and_clone(tmp_path)
        _git(seeder, "checkout", "-b", "feat/remote-only")
        (seeder / "remote.txt").write_text("from origin\n", encoding="utf-8")
        _git(seeder, "add", "remote.txt")
        _git(seeder, "commit", "-m", "remote commit")
        _git(seeder, "push", "-u", "origin", "feat/remote-only")

        # Without fetch, repo does not yet know about feat/remote-only -> FRESH_START.
        no_fetch = resolve_resume_branch(repo, "feat/remote-only", allow_fetch=False)
        assert no_fetch.source is ResumeSource.FRESH_START
        assert no_fetch.warning.startswith("FRESH START:")

        # With allow_fetch=True, single-branch fetch resolves ORIGIN_BRANCH.
        fetched = resolve_resume_branch(repo, "feat/remote-only", allow_fetch=True)
        assert fetched.source is ResumeSource.ORIGIN_BRANCH
        assert fetched.base_ref == "refs/remotes/origin/feat/remote-only"
        assert fetched.warning == ""

        wt = tmp_path / "wt-origin"
        restored = restore_worktree_with_salvage(repo, wt, "feat/remote-only", allow_fetch=True)
        assert (wt / "remote.txt").read_text(encoding="utf-8") == "from origin\n"
        assert restored.resolution.source is ResumeSource.ORIGIN_BRANCH

    def test_resolves_pr_head_via_fetch_and_fresh_start_fallback(self, tmp_path: Path) -> None:
        _, seeder, repo = _init_origin_and_clone(tmp_path)
        _git(seeder, "checkout", "-b", "pr-source")
        (seeder / "pr_file.txt").write_text("from pr head\n", encoding="utf-8")
        _git(seeder, "add", "pr_file.txt")
        _git(seeder, "commit", "-m", "pr commit")
        _git(seeder, "push", "origin", "HEAD:refs/pull/77/head")

        res_pr = resolve_resume_branch(
            repo,
            "feat/issue-77",
            pr_head="refs/pull/77/head",
            allow_fetch=True,
        )
        assert res_pr.source is ResumeSource.PR_HEAD
        assert len(res_pr.base_ref) == 40
        assert res_pr.warning == ""

        wt_pr = tmp_path / "wt-pr"
        restored_pr = restore_worktree_with_salvage(
            repo,
            wt_pr,
            "feat/issue-77",
            pr_head="refs/pull/77/head",
            allow_fetch=True,
        )
        assert (wt_pr / "pr_file.txt").read_text(encoding="utf-8") == "from pr head\n"
        assert restored_pr.provenance["source"] == "pr_head"

        # Missing everywhere -> loud FRESH START fallback onto origin/develop.
        res_fresh = resolve_resume_branch(
            repo,
            "feat/brand-new",
            pr_head="refs/pull/999/head",
            default_base="origin/develop",
            allow_fetch=True,
        )
        assert res_fresh.source is ResumeSource.FRESH_START
        assert res_fresh.warning.startswith("FRESH START:")
        assert res_fresh.base_ref == "origin/develop"

        wt_fresh = tmp_path / "wt-fresh"
        restored_fresh = restore_worktree_with_salvage(
            repo,
            wt_fresh,
            "feat/brand-new",
            default_base="origin/develop",
            allow_fetch=False,
        )
        assert restored_fresh.resolution.source is ResumeSource.FRESH_START
        assert restored_fresh.provenance["warning"].startswith("FRESH START:")
        assert (wt_fresh / "app.py").exists()

    def test_rejects_invalid_branch_and_missing_repo(self, tmp_path: Path) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        with pytest.raises(WorktreeResumeError, match="does not exist"):
            resolve_resume_branch(tmp_path / "missing", "feat/x")
        with pytest.raises(ValueError, match="non-empty"):
            resolve_resume_branch(repo, "   ")
        with pytest.raises(ValueError, match="unsafe git ref"):
            resolve_resume_branch(repo, "--upload-pack=evil")
        with pytest.raises(ValueError, match="Invalid git branch name"):
            resolve_resume_branch(repo, "bad..branch")


class TestSalvageAndRestore:
    @pytest.mark.ac("SPEC-121626-52fd/AC-11")
    def test_salvage_and_three_way_restore_round_trip(self, tmp_path: Path) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        wt1 = tmp_path / "wt1"
        _git(repo, "worktree", "add", "-b", "feat/resume-me", str(wt1), "origin/develop")

        # Dirty tracked change + untracked nested file + executable script + gitignored file.
        (wt1 / "app.py").write_text("line1 = 100\nline2 = 2\nline3 = 3\n", encoding="utf-8")
        nested = wt1 / "notes" / "draft.md"
        nested.parent.mkdir(parents=True)
        nested.write_text("# draft\n", encoding="utf-8")
        script = wt1 / "run.sh"
        script.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        os.chmod(script, 0o755)
        (wt1 / "scratch.ignored").write_text("should not be archived\n", encoding="utf-8")

        artifact_dir = tmp_path / "salvage-artifacts"
        bundle = salvage_worktree(wt1, artifact_dir)

        assert bundle.patch_path.exists()
        assert bundle.untracked_archive_path.exists()
        assert "app.py" in bundle.files_salvaged
        assert "notes/draft.md" in bundle.files_salvaged
        assert "run.sh" in bundle.files_salvaged
        assert "scratch.ignored" not in bundle.files_salvaged

        # Evict wt1 cleanly (branch still exists in repo).
        _git(repo, "worktree", "remove", "--force", str(wt1))

        # Restore into a new worktree wt2 with salvage bundle.
        wt2 = tmp_path / "wt2"
        result = restore_worktree_with_salvage(
            repo,
            wt2,
            "feat/resume-me",
            salvage=bundle,
            allow_fetch=False,
        )
        assert result.resolution.source is ResumeSource.LOCAL_BRANCH
        assert result.patch_applied is True
        assert result.conflicts == ()
        assert result.untracked_restored == ("notes/draft.md", "run.sh")
        assert (wt2 / "app.py").read_text(encoding="utf-8") == "line1 = 100\nline2 = 2\nline3 = 3\n"
        assert (wt2 / "notes" / "draft.md").read_text(encoding="utf-8") == "# draft\n"
        assert os.stat(wt2 / "run.sh").st_mode & 0o100
        assert not (wt2 / "scratch.ignored").exists()
        assert result.tree_digest_after == compute_tree_digest(wt2)
        assert result.provenance["patch_applied"] is True
        assert result.provenance["untracked_restored"] == ["notes/draft.md", "run.sh"]

    def test_non_destructive_conflict_surfacing_preserves_worktree(self, tmp_path: Path) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        wt1 = tmp_path / "wt-conflict-1"
        _git(repo, "worktree", "add", "-b", "feat/conflict", str(wt1), "origin/develop")

        # Worker edits line 1 locally, then gets salvaged.
        (wt1 / "app.py").write_text("line1 = 'worker'\nline2 = 2\nline3 = 3\n", encoding="utf-8")
        bundle = salvage_worktree(wt1, tmp_path / "salvage-conflict")
        _git(repo, "worktree", "remove", "--force", str(wt1))

        # Meanwhile another commit lands on feat/conflict editing the same line!
        wt_mid = tmp_path / "wt-mid"
        _git(repo, "worktree", "add", str(wt_mid), "feat/conflict")
        (wt_mid / "app.py").write_text(
            "line1 = 'upstream'\nline2 = 2\nline3 = 3\n", encoding="utf-8"
        )
        _git(wt_mid, "add", "app.py")
        _git(wt_mid, "commit", "-m", "conflicting upstream edit")
        _git(repo, "worktree", "remove", str(wt_mid))

        # Restoring with salvage must surface conflict explicitly without `reset --hard`.
        wt2 = tmp_path / "wt-conflict-2"
        result = restore_worktree_with_salvage(
            repo,
            wt2,
            "feat/conflict",
            salvage=bundle,
            allow_fetch=False,
        )
        assert result.patch_applied is False
        assert "app.py" in result.conflicts
        content = (wt2 / "app.py").read_text(encoding="utf-8")
        assert "<<<<<<<" in content
        assert "worker" in content
        assert "upstream" in content

    def test_salvaged_untracked_file_never_overwrites_one_the_resumed_revision_has(
        self, tmp_path: Path
    ) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        wt1 = tmp_path / "wt-untracked-1"
        _git(repo, "worktree", "add", "-b", "feat/untracked", str(wt1), "origin/develop")

        # The paused worker left three untracked files behind.
        (wt1 / "helper.py").write_text("stale = 'worker draft'\n", encoding="utf-8")
        (wt1 / "same.txt").write_text("identical\n", encoding="utf-8")
        (wt1 / "sized.txt").write_text("aaaa\n", encoding="utf-8")
        (wt1 / "fresh.txt").write_text("only in the salvage\n", encoding="utf-8")
        (wt1 / "pkg").mkdir()
        (wt1 / "pkg" / "inner.txt").write_text("under a directory\n", encoding="utf-8")
        bundle = salvage_worktree(wt1, tmp_path / "salvage-untracked")
        _git(repo, "worktree", "remove", "--force", str(wt1))

        # While it was paused, someone committed two of those paths, one with
        # different content, and a plain file where the worker had a directory.
        wt_mid = tmp_path / "wt-untracked-mid"
        _git(repo, "worktree", "add", str(wt_mid), "feat/untracked")
        (wt_mid / "helper.py").write_text(
            "current = 'committed implementation'\n", encoding="utf-8"
        )
        (wt_mid / "same.txt").write_text("identical\n", encoding="utf-8")
        (wt_mid / "sized.txt").write_text("bbbb\n", encoding="utf-8")
        (wt_mid / "pkg").write_text("now a file\n", encoding="utf-8")
        _git(wt_mid, "add", "helper.py", "same.txt", "sized.txt", "pkg")
        _git(wt_mid, "commit", "-m", "commit paths the paused worker had untracked")
        _git(repo, "worktree", "remove", str(wt_mid))

        wt2 = tmp_path / "wt-untracked-2"
        result = restore_worktree_with_salvage(
            repo, wt2, "feat/untracked", salvage=bundle, allow_fetch=False
        )

        # The committed implementation is untouched and the clash is reported.
        assert (wt2 / "helper.py").read_text(encoding="utf-8") == (
            "current = 'committed implementation'\n"
        )
        assert (wt2 / "pkg").read_text(encoding="utf-8") == "now a file\n"
        assert (wt2 / "sized.txt").read_text(encoding="utf-8") == "bbbb\n"
        assert result.conflicts == ("helper.py", "pkg/inner.txt", "sized.txt")
        assert result.provenance["conflicts"] == ["helper.py", "pkg/inner.txt", "sized.txt"]
        # Files that do not clash, or already hold the same bytes, are restored.
        assert result.untracked_restored == ("fresh.txt", "same.txt")
        assert (wt2 / "fresh.txt").read_text(encoding="utf-8") == "only in the salvage\n"
        # The salvaged version is still in the archive, so nothing was lost.
        with tarfile.open(bundle.untracked_archive_path, mode="r:gz") as tar:
            member = tar.extractfile("helper.py")
            assert member is not None
            assert member.read() == b"stale = 'worker draft'\n"

    def test_salvaged_directory_never_replaces_a_file_the_resumed_revision_has(
        self, tmp_path: Path
    ) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        archive = tmp_path / "dir-over-file.tar.gz"
        with tarfile.open(archive, mode="w:gz") as tar:
            as_dir = tarfile.TarInfo(name="app.py")
            as_dir.type = tarfile.DIRTYPE
            tar.addfile(as_dir)
            child = tarfile.TarInfo(name="app.py/child.txt")
            child.size = 6
            tar.addfile(child, io.BytesIO(b"child\n"))
        bundle = SalvageBundle(
            worktree=tmp_path,
            patch_path=tmp_path / "does-not-exist.patch",
            untracked_archive_path=archive,
            tree_digest="sha256:0",
            files_salvaged=(),
            created_at=salvage_worktree(repo, tmp_path / "seed-dir-over-file").created_at,
        )

        wt = tmp_path / "wt-dir-over-file"
        before = (repo / "app.py").read_text(encoding="utf-8")
        result = restore_worktree_with_salvage(
            repo, wt, "feat/dir-over-file", salvage=bundle, allow_fetch=False
        )

        assert (wt / "app.py").read_text(encoding="utf-8") == before
        assert result.conflicts == ("app.py", "app.py/child.txt")
        assert result.untracked_restored == ()

    def test_corrupt_patch_and_empty_patch_handling(self, tmp_path: Path) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        wt_clean = tmp_path / "wt-clean"
        _git(repo, "worktree", "add", "-b", "feat/clean", str(wt_clean), "origin/develop")
        clean_bundle = salvage_worktree(wt_clean, tmp_path / "clean-salvage")
        _git(repo, "worktree", "remove", str(wt_clean))

        wt_restored = tmp_path / "wt-clean-2"
        res_clean = restore_worktree_with_salvage(
            repo, wt_restored, "feat/clean", salvage=clean_bundle, allow_fetch=False
        )
        assert res_clean.patch_applied is False
        assert res_clean.conflicts == ()
        assert res_clean.untracked_restored == ()

        bad_patch = tmp_path / "bad.patch"
        bad_patch.write_text("not a valid git diff\n", encoding="utf-8")
        bad_bundle = SalvageBundle(
            worktree=wt_clean,
            patch_path=bad_patch,
            untracked_archive_path=tmp_path / "missing-archive.tar.gz",
            tree_digest="sha256:0",
            files_salvaged=(),
            created_at=clean_bundle.created_at,
        )
        wt_bad = tmp_path / "wt-bad"
        res_bad = restore_worktree_with_salvage(
            repo, wt_bad, "feat/bad-patch", salvage=bad_bundle, allow_fetch=False
        )
        assert res_bad.patch_applied is False
        assert len(res_bad.conflicts) == 1

    def test_refuses_existing_target_worktree_and_missing_worktree_salvage(
        self, tmp_path: Path
    ) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        with pytest.raises(WorktreeResumeError, match="does not exist"):
            salvage_worktree(tmp_path / "missing-wt", tmp_path / "art")

        existing = tmp_path / "already-here"
        existing.mkdir()
        with pytest.raises(WorktreeResumeError, match="already exists"):
            restore_worktree_with_salvage(repo, existing, "feat/new", allow_fetch=False)

    def test_salvage_refuses_untracked_symlink(self, tmp_path: Path) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        wt = tmp_path / "wt-symlink"
        _git(repo, "worktree", "add", "-b", "feat/symlink", str(wt), "origin/develop")
        outside = tmp_path / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        os.symlink(outside, wt / "escape_link")

        with pytest.raises(WorktreePathEscapeError, match="symlink"):
            salvage_worktree(wt, tmp_path / "art-symlink")


class TestArchivePathConfinement:
    @pytest.mark.parametrize(
        "malicious_member",
        [
            ("traversal", "../escape.txt", tarfile.REGTYPE, ""),
            ("nested_traversal", "sub/../../escape.txt", tarfile.REGTYPE, ""),
            ("backslash_traversal", r"..\escape.txt", tarfile.REGTYPE, ""),
            ("windows_drive", "C:/escape.txt", tarfile.REGTYPE, ""),
            ("absolute", "/tmp/escape.txt", tarfile.REGTYPE, ""),
            ("symlink", "link.txt", tarfile.SYMTYPE, "/etc/passwd"),
            ("hardlink", "hard.txt", tarfile.LNKTYPE, "app.py"),
            ("fifo", "pipe.fifo", tarfile.FIFOTYPE, ""),
        ],
    )
    def test_malicious_archive_member_refused_before_any_extraction(
        self,
        tmp_path: Path,
        malicious_member: tuple[str, str, bytes, str],
    ) -> None:
        _, _, repo = _init_origin_and_clone(tmp_path)
        label, member_name, member_type, linkname = malicious_member
        archive = tmp_path / f"evil-{label}.tar.gz"

        with tarfile.open(archive, mode="w:gz") as tar:
            good = tarfile.TarInfo(name="innocent.txt")
            good_bytes = b"should not be extracted either"
            good.size = len(good_bytes)
            tar.addfile(good, io.BytesIO(good_bytes))

            evil = tarfile.TarInfo(name=member_name)
            evil.type = member_type
            if member_type == tarfile.REGTYPE:
                evil_bytes = b"pwned"
                evil.size = len(evil_bytes)
                tar.addfile(evil, io.BytesIO(evil_bytes))
            else:
                evil.linkname = linkname
                tar.addfile(evil)

        empty_patch = tmp_path / f"empty-{label}.patch"
        empty_patch.write_bytes(b"")
        bundle = SalvageBundle(
            worktree=tmp_path,
            patch_path=empty_patch,
            untracked_archive_path=archive,
            tree_digest="sha256:0",
            files_salvaged=(),
            created_at=salvage_worktree(repo, tmp_path / f"seed-{label}").created_at,
        )

        wt = tmp_path / f"wt-evil-{label}"
        with pytest.raises(WorktreePathEscapeError):
            restore_worktree_with_salvage(
                repo,
                wt,
                f"feat/evil-{label}",
                salvage=bundle,
                allow_fetch=False,
            )
        # All-or-nothing validation: even the earlier innocent member was NOT written.
        assert not (wt / "innocent.txt").exists()
        assert not (tmp_path / "escape.txt").exists()

    def test_nul_byte_path_and_directory_archive_member_and_git_error(self, tmp_path: Path) -> None:
        with pytest.raises(WorktreePathEscapeError, match="NUL"):
            _validate_relative_member_path("bad\x00name.txt")

        _, _, repo = _init_origin_and_clone(tmp_path)
        archive = tmp_path / "with-dir.tar.gz"
        with tarfile.open(archive, mode="w:gz") as tar:
            d = tarfile.TarInfo(name="empty_dir")
            d.type = tarfile.DIRTYPE
            tar.addfile(d)

        bundle = SalvageBundle(
            worktree=tmp_path,
            patch_path=tmp_path / "does-not-exist.patch",
            untracked_archive_path=archive,
            tree_digest="sha256:0",
            files_salvaged=(),
            created_at=salvage_worktree(repo, tmp_path / "seed-dir").created_at,
        )
        wt = tmp_path / "wt-dir"
        res = restore_worktree_with_salvage(
            repo, wt, "feat/with-dir", salvage=bundle, allow_fetch=False
        )
        assert (wt / "empty_dir").is_dir()
        assert res.patch_applied is False

        # Non-existent default_base raises WorktreeResumeError on worktree add.
        with pytest.raises(WorktreeResumeError, match="git worktree add"):
            restore_worktree_with_salvage(
                repo,
                tmp_path / "wt-bad-base",
                "feat/bad-base",
                default_base="origin/does-not-exist",
                allow_fetch=False,
            )
