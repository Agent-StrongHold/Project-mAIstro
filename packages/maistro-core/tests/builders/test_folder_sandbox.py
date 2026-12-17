"""File and command tools over a Builder's own folder (`maistro.builders.folder_sandbox`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from maistro.builders.errors import BlockedCommandError, SandboxEscapeError
from maistro.builders.folder_sandbox import BuilderFiles, FolderSandbox
from maistro.builders.sandbox import BuilderSandbox
from maistro.builders.vcs_git import GitVersionControl, GitWorkingCopy


@pytest.fixture
def copy(tmp_path: Path) -> GitWorkingCopy:
    return GitVersionControl().create(tmp_path / "work")


@pytest.fixture
def files(copy: GitWorkingCopy) -> FolderSandbox:
    return FolderSandbox(copy)


def test_it_is_a_builder_sandbox_with_a_listing(files: FolderSandbox) -> None:
    assert isinstance(files, BuilderSandbox)
    assert isinstance(files, BuilderFiles)


def test_write_read_and_list_start_from_an_empty_folder(
    files: FolderSandbox, copy: GitWorkingCopy
) -> None:
    assert files.list_files() == []

    files.write_file("src/app.py", "print('hi')\n")
    files.write_file("README.md", "# hi\n")

    assert files.read_file("src/app.py") == "print('hi')\n"
    assert (copy.root / "src" / "app.py").read_text() == "print('hi')\n"
    assert files.list_files() == ["README.md", "src/app.py"]
    assert files.list_files("**/*.py") == ["src/app.py"]


def test_edit_replaces_exactly_one_place(files: FolderSandbox) -> None:
    files.write_file("a.txt", "one\ntwo\none\n")

    assert files.edit_file("a.txt", "two", "2") == "edited a.txt (1 replacement)"
    assert files.read_file("a.txt") == "one\n2\none\n"

    with pytest.raises(ValueError, match="appears 2 times"):
        files.edit_file("a.txt", "one", "1")
    with pytest.raises(ValueError, match="appears 0 times"):
        files.edit_file("a.txt", "three", "3")
    assert files.read_file("a.txt") == "one\n2\none\n"


def test_search_names_the_files_that_contain_the_text(files: FolderSandbox) -> None:
    files.write_file("a.py", "needle = 1\n")
    files.write_file("docs/b.md", "a needle here\n")
    files.write_file("c.py", "nothing\n")

    assert files.search("needle") == ["a.py", "docs/b.md"]
    assert files.search("needle", glob="**/*.py") == ["a.py"]
    assert files.search("absent") == []


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/outside.txt", "a/../../outside.txt"])
def test_paths_outside_the_folder_are_refused(
    files: FolderSandbox, tmp_path: Path, path: str
) -> None:
    (tmp_path / "outside.txt").write_text("secret\n")

    with pytest.raises(SandboxEscapeError, match="escapes the Builder's folder"):
        files.read_file(path)
    with pytest.raises(SandboxEscapeError, match="escapes the Builder's folder"):
        files.write_file(path, "changed\n")

    assert (tmp_path / "outside.txt").read_text() == "secret\n"


def test_a_link_out_of_the_folder_is_refused_and_not_listed(
    files: FolderSandbox, copy: GitWorkingCopy, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("needle\n")
    (copy.root / "link.txt").symlink_to(outside)

    with pytest.raises(SandboxEscapeError):
        files.read_file("link.txt")
    with pytest.raises(SandboxEscapeError):
        files.write_file("link.txt", "changed\n")
    assert files.list_files() == []
    assert files.search("needle") == []
    assert outside.read_text() == "needle\n"


def test_the_version_control_folder_is_out_of_reach(
    files: FolderSandbox, copy: GitWorkingCopy
) -> None:
    config = copy.root / ".git" / "config"
    before = config.read_text()
    (copy.root / "sneaky").symlink_to(config)

    for path in (".git/config", ".git/hooks/pre-commit", "sneaky"):
        with pytest.raises(SandboxEscapeError, match="version-control folder"):
            files.write_file(path, "[core]\n")
    with pytest.raises(SandboxEscapeError, match="version-control folder"):
        files.read_file(".git/config")

    assert config.read_text() == before
    files.write_file("kept.txt", "config\n")
    assert files.list_files() == ["kept.txt"]
    assert files.search("core") == []


@pytest.mark.parametrize("glob", ["/etc/*", "../*", "a/../../*"])
def test_a_glob_cannot_leave_the_folder(files: FolderSandbox, glob: str) -> None:
    with pytest.raises(SandboxEscapeError, match="Glob"):
        files.list_files(glob)
    with pytest.raises(SandboxEscapeError, match="Glob"):
        files.search("x", glob=glob)


def test_commands_run_in_the_folder_and_blocked_ones_do_not(files: FolderSandbox) -> None:
    files.write_file("hello.txt", "from the folder\n")

    assert files.run_argv(["cat", "hello.txt"]) == "from the folder\n"
    with pytest.raises(BlockedCommandError):
        files.run_argv(["sudo", "true"])


def test_diff_is_the_working_copys_diff(files: FolderSandbox, copy: GitWorkingCopy) -> None:
    files.write_file("a.txt", "a\n")
    copy.commit("first")
    files.write_file("a.txt", "b\n")

    diff = files.diff()

    assert "-a" in diff
    assert "+b" in diff
