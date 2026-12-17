"""Plain-git backend for the version-control protocol (`maistro.builders.vcs_git`)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import maistro.builders.vcs_git as vcs_git
from maistro.builders.vcs_git import GitVersionControl, GitWorkingCopy
from maistro.protocols.version_control import (
    Revision,
    VersionControl,
    VersionControlError,
    WorkingCopy,
)


@pytest.fixture
def vcs() -> GitVersionControl:
    return GitVersionControl()


def _raw_git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_backend_satisfies_the_protocols(vcs: GitVersionControl, tmp_path: Path) -> None:
    assert isinstance(vcs, VersionControl)
    assert vcs.backend == "git"
    copy = vcs.create(tmp_path / "work")
    assert isinstance(copy, WorkingCopy)


def test_create_starts_from_a_missing_folder(vcs: GitVersionControl, tmp_path: Path) -> None:
    root = tmp_path / "nested" / "work"
    copy = vcs.create(root)

    assert copy.root == root.resolve()
    assert (root / ".git").is_dir()
    assert copy.head() is None
    assert copy.status() == ""
    assert copy.log() == ()
    assert _raw_git(root, "symbolic-ref", "--short", "HEAD") == "main"


def test_create_accepts_an_existing_empty_folder(vcs: GitVersionControl, tmp_path: Path) -> None:
    root = tmp_path / "work"
    root.mkdir()
    assert vcs.create(root).head() is None


def test_create_refuses_a_folder_with_content(vcs: GitVersionControl, tmp_path: Path) -> None:
    root = tmp_path / "work"
    root.mkdir()
    (root / "already.txt").write_text("here")

    with pytest.raises(VersionControlError, match="not an empty folder"):
        vcs.create(root)
    assert not (root / ".git").exists()


def test_create_refuses_a_file(vcs: GitVersionControl, tmp_path: Path) -> None:
    target = tmp_path / "a-file"
    target.write_text("x")
    with pytest.raises(VersionControlError, match="not an empty folder"):
        vcs.create(target)


def test_commit_records_every_pending_change(vcs: GitVersionControl, tmp_path: Path) -> None:
    copy = vcs.create(tmp_path / "work")
    (copy.root / "app.py").write_text("print('one')\n")
    (copy.root / "pkg").mkdir()
    (copy.root / "pkg" / "mod.py").write_text("x = 1\n")

    revision = copy.commit("add the app\n\nlonger body")

    assert isinstance(revision, Revision)
    assert revision.summary == "add the app"
    assert revision.revision_id == copy.head() == _raw_git(copy.root, "rev-parse", "HEAD")
    assert copy.status() == ""
    assert _raw_git(copy.root, "ls-files").splitlines() == ["app.py", "pkg/mod.py"]


def test_commit_with_nothing_pending_returns_none(vcs: GitVersionControl, tmp_path: Path) -> None:
    copy = vcs.create(tmp_path / "work")
    assert copy.commit("nothing yet") is None

    (copy.root / "a.txt").write_text("a\n")
    first = copy.commit("first")
    assert first is not None
    assert copy.commit("again") is None
    assert copy.head() == first.revision_id


@pytest.mark.parametrize("message", ["", "   ", "\n\t"])
def test_commit_refuses_a_blank_message(
    vcs: GitVersionControl, tmp_path: Path, message: str
) -> None:
    copy = vcs.create(tmp_path / "work")
    (copy.root / "a.txt").write_text("a\n")
    with pytest.raises(VersionControlError, match="must not be blank"):
        copy.commit(message)
    assert copy.head() is None


def test_status_and_diff_show_new_changed_and_removed_files(
    vcs: GitVersionControl, tmp_path: Path
) -> None:
    copy = vcs.create(tmp_path / "work")
    (copy.root / "keep.txt").write_text("old line\n")
    (copy.root / "gone.txt").write_text("bye\n")
    copy.commit("base")

    (copy.root / "keep.txt").write_text("new line\n")
    (copy.root / "gone.txt").unlink()
    (copy.root / "fresh.txt").write_text("hello\n")

    status = copy.status()
    assert "keep.txt" in status
    assert "gone.txt" in status
    assert "fresh.txt" in status

    diff = copy.diff()
    assert "-old line" in diff
    assert "+new line" in diff
    assert "+hello" in diff
    assert "-bye" in diff

    # Looking at the diff records nothing and loses nothing.
    assert copy.log(limit=5)[0].summary == "base"
    after = copy.commit("second")
    assert after is not None
    assert _raw_git(copy.root, "ls-files").splitlines() == ["fresh.txt", "keep.txt"]


def test_diff_before_the_first_commit_shows_new_files(
    vcs: GitVersionControl, tmp_path: Path
) -> None:
    copy = vcs.create(tmp_path / "work")
    (copy.root / "first.txt").write_text("content\n")
    assert "+content" in copy.diff()
    assert copy.head() is None


def test_log_is_newest_first_and_bounded(vcs: GitVersionControl, tmp_path: Path) -> None:
    copy = vcs.create(tmp_path / "work")
    ids = []
    for n in range(3):
        (copy.root / "n.txt").write_text(f"{n}\n")
        revision = copy.commit(f"step {n}")
        assert revision is not None
        ids.append(revision.revision_id)

    log = copy.log()
    assert [r.summary for r in log] == ["step 2", "step 1", "step 0"]
    assert [r.revision_id for r in log] == list(reversed(ids))
    assert [r.summary for r in copy.log(limit=1)] == ["step 2"]
    assert copy.log(limit=0) == ()


def test_open_attaches_to_an_existing_working_copy(vcs: GitVersionControl, tmp_path: Path) -> None:
    created = vcs.create(tmp_path / "work")
    (created.root / "a.txt").write_text("a\n")
    revision = created.commit("first")
    assert revision is not None

    reopened = vcs.open(tmp_path / "work")
    assert isinstance(reopened, GitWorkingCopy)
    assert reopened.root == created.root
    assert reopened.head() == revision.revision_id


def test_open_refuses_what_is_not_a_working_copy_top(
    vcs: GitVersionControl, tmp_path: Path
) -> None:
    with pytest.raises(VersionControlError, match="not a folder"):
        vcs.open(tmp_path / "missing")

    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(VersionControlError, match="not the top folder"):
        vcs.open(plain)

    copy = vcs.create(tmp_path / "work")
    inner = copy.root / "sub"
    inner.mkdir()
    with pytest.raises(VersionControlError, match="not the top folder"):
        vcs.open(inner)


def test_the_recorded_author_is_the_builder_not_the_caller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Someone Else")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "someone@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Someone Else")

    copy = GitVersionControl().create(tmp_path / "default")
    (copy.root / "a.txt").write_text("a\n")
    copy.commit("first")
    assert _raw_git(copy.root, "log", "-1", "--format=%an <%ae> / %cn <%ce>") == (
        "Maistro Builder <builder@maistro.local> / Maistro Builder <builder@maistro.local>"
    )

    named = GitVersionControl(author_name=" Ada ", author_email=" ada@example.test ")
    other = named.create(tmp_path / "named")
    (other.root / "a.txt").write_text("a\n")
    other.commit("first")
    assert _raw_git(other.root, "log", "-1", "--format=%an <%ae>") == "Ada <ada@example.test>"


@pytest.mark.parametrize(("name", "email"), [("", "a@b.test"), ("Ada", "  ")])
def test_a_blank_author_is_refused(name: str, email: str) -> None:
    with pytest.raises(ValueError, match="must not be blank"):
        GitVersionControl(author_name=name, author_email=email)


def test_the_callers_environment_does_not_reach_git(
    vcs: GitVersionControl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAISTRO_TEST_SECRET", "do-not-leak")
    seen: list[dict[str, str]] = []
    real_run = subprocess.run

    def spy(argv: list[str], **kwargs: object) -> object:
        seen.append(dict(kwargs["env"]))  # type: ignore[call-overload]
        return real_run(argv, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(vcs_git.subprocess, "run", spy)
    vcs.create(tmp_path / "work").status()

    assert seen
    for env in seen:
        assert "MAISTRO_TEST_SECRET" not in env
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_CONFIG_NOSYSTEM"] == "1"
        assert "HOME" not in env


def test_hooks_in_the_working_copy_do_not_run(vcs: GitVersionControl, tmp_path: Path) -> None:
    copy = vcs.create(tmp_path / "work")
    hook = copy.root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho ran > hook-ran.txt\nexit 1\n")
    hook.chmod(0o755)

    (copy.root / "a.txt").write_text("a\n")
    revision = copy.commit("first")

    assert revision is not None
    assert not (copy.root / "hook-ran.txt").exists()


def test_programs_named_in_the_working_copys_own_config_do_not_run(
    vcs: GitVersionControl, tmp_path: Path
) -> None:
    copy = vcs.create(tmp_path / "work")
    (copy.root / "a.txt").write_text("a\n")
    copy.commit("first")
    marker = tmp_path / "ran.txt"
    script = tmp_path / "planted.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {marker}\n")
    script.chmod(0o755)
    with (copy.root / ".git" / "config").open("a") as config:
        config.write(
            f"[core]\n\tfsmonitor = {script}\n[diff]\n\texternal = {script}\n"
            f'[diff "planted"]\n\ttextconv = {script}\n'
        )
    (copy.root / ".gitattributes").write_text("*.txt diff=planted\n")
    (copy.root / "a.txt").write_text("b\n")

    status = copy.status()
    diff = copy.diff()

    assert " M a.txt" in status
    assert "-a" in diff
    assert "+b" in diff
    assert not marker.exists()


def test_a_failing_git_command_names_the_command(vcs: GitVersionControl, tmp_path: Path) -> None:
    copy = vcs.create(tmp_path / "work")
    with pytest.raises(VersionControlError, match="git log failed"):
        vcs_git._run_git(copy.root, ("log", "--no-such-flag"), env=vcs._env)


def test_missing_git_and_timeouts_are_reported(
    vcs: GitVersionControl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = vcs.create(tmp_path / "work")

    def no_git(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(vcs_git.subprocess, "run", no_git)
    with pytest.raises(VersionControlError, match="not installed"):
        copy.status()

    def too_slow(*args: object, **kwargs: object) -> object:
        raise subprocess.TimeoutExpired(cmd="git", timeout=60)

    monkeypatch.setattr(vcs_git.subprocess, "run", too_slow)
    with pytest.raises(VersionControlError, match="git status timed out after 60s"):
        copy.status()


def test_a_commit_git_did_not_record_is_an_error(
    vcs: GitVersionControl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = vcs.create(tmp_path / "work")
    (copy.root / "a.txt").write_text("a\n")
    monkeypatch.setattr(GitWorkingCopy, "head", lambda self: None)
    with pytest.raises(VersionControlError, match="recorded no revision"):
        copy.commit("first")
