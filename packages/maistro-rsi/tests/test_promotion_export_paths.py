"""Promotion exports must stay in the operator-selected export directory."""

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from maistro_rsi.promotion_review import (
    _authorized_export_roots,
    _export_patch,
    _write_export_patch,
)


@pytest.mark.parametrize(
    "stem",
    ["/../../x", "../evil", "x\\..\\x", "", "has space", "semi;colon", "a" * 65],
)
def test_export_rejects_path_components(tmp_path: Path, stem: str) -> None:
    export = tmp_path / "exports"
    export.mkdir()
    # Make a traversal payload viable rather than merely hitting a missing parent.
    (export / "0001-approved-").mkdir()
    with pytest.raises(ValueError, match="stem"):
        _export_patch(export, stem, "untrusted patch")
    assert not (tmp_path / "x.patch").exists()


def test_export_rejects_existing_patch_symlink_escape(tmp_path: Path) -> None:
    export = tmp_path / "exports"
    export.mkdir()
    outside = tmp_path / "outside.patch"
    outside.write_text("private patch")
    (export / "0001-approved-abc12345.patch").symlink_to(outside)
    with pytest.raises(ValueError, match="export directory"):
        _export_patch(export, "abc123456789", "candidate")
    assert outside.read_text() == "private patch"


def test_export_rejects_existing_patch_in_prefix_sibling(tmp_path: Path) -> None:
    """A found patch resolving into ``<export>_escape/`` is outside, not inside.

    The sibling's path starts with the export path's characters, so only the
    trailing separator in the containment check tells them apart.
    """
    export = tmp_path / "exports"
    export.mkdir()
    sibling = tmp_path / "exports_escape"
    sibling.mkdir()
    planted = sibling / "0001-approved-abc12345.patch"
    planted.write_text("private patch")
    (export / "0001-approved-abc12345.patch").symlink_to(planted)
    with pytest.raises(ValueError, match="export directory"):
        _export_patch(export, "abc123456789", "candidate")
    assert planted.read_text() == "private patch"


def test_export_rejects_existing_patch_resolving_to_export_dir(tmp_path: Path) -> None:
    """A "patch" that is a link back to the export directory is never returned."""
    export = tmp_path / "exports"
    export.mkdir()
    (export / "0001-approved-abc12345.patch").symlink_to(export, target_is_directory=True)
    with pytest.raises(ValueError, match="export directory"):
        _export_patch(export, "abc123456789", "candidate")


@pytest.mark.parametrize("target", ["outside", "prefix-sibling", "export-dir", "nested"])
def test_export_refuses_new_leaf_redirected_before_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """A link planted after the scan but before resolution is refused by the
    containment check itself, not only by exclusive creation at open."""
    export = tmp_path / "exports"
    export.mkdir()
    (tmp_path / "exports_escape").mkdir()
    (export / "d").mkdir()
    victims = {
        "outside": tmp_path / "outside.patch",
        "prefix-sibling": tmp_path / "exports_escape" / "0001-approved-abc12345.patch",
        # Inside the export directory but not its direct child.
        "nested": export / "d" / "0001-approved-abc12345.patch",
    }
    for victim in victims.values():
        victim.write_text("private patch")
    link_target = export if target == "export-dir" else victims[target]
    original_realpath = os.path.realpath

    def plant_then_resolve(path: object, *args: object, **kwargs: object) -> str:
        path_str = os.fspath(path)  # type: ignore[call-overload]
        if str(path_str).endswith("0001-approved-abc12345.patch"):
            Path(path_str).symlink_to(link_target, target_is_directory=link_target.is_dir())
        return original_realpath(path_str, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os.path, "realpath", plant_then_resolve)
    with pytest.raises(ValueError, match="export directory"):
        _export_patch(export, "abc123456789", "candidate")
    for victim in victims.values():
        assert victim.read_text() == "private patch"


def test_export_preserves_symlinked_parent_and_idempotence(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "linked").symlink_to(real, target_is_directory=True)
    export = tmp_path / "linked" / "exports"
    result = _export_patch(export, "abc123456789", "candidate")
    assert result.resolve().parent == real / "exports"
    assert result.read_text() == "candidate"
    assert _export_patch(export, "abc123456789", "second") == result
    assert result.read_text() == "candidate"


@pytest.mark.parametrize("target", ["another-export-dir", "missing-dirs"])
def test_export_refuses_a_link_at_the_export_directory_itself(tmp_path: Path, target: str) -> None:
    """Only the parent is resolved: a link planted at the export directory's
    own name is refused, never followed to another directory or created."""
    elsewhere = tmp_path / "other-run" / "export"
    if target == "another-export-dir":
        elsewhere.mkdir(parents=True)
    export = tmp_path / "exports"
    export.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ValueError, match="not links"):
        _export_patch(export, "abc123456789", "candidate")
    if target == "another-export-dir":
        assert list(elsewhere.iterdir()) == []
    else:
        assert not (tmp_path / "other-run").exists()


def test_export_reuses_the_loops_checkpoint_export(tmp_path: Path) -> None:
    """The loop exports a kept promotion as ``NNNN-<stem>.patch``; approving or
    resuming it later reuses that file instead of writing a duplicate."""
    export = tmp_path / "exports"
    export.mkdir()
    (export / "0001-abc12345.patch").write_text("from the loop")
    result = _export_patch(export, "abc123456789", "candidate")
    assert result.name == "0001-abc12345.patch"
    assert result.read_text() == "from the loop"
    assert sorted(p.name for p in export.iterdir()) == ["0001-abc12345.patch"]


def test_export_walk_refuses_dot_dot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``..`` part is refused while walking, before anything is created."""
    root = os.path.realpath(str(tmp_path / "root"))
    os.mkdir(root)
    monkeypatch.setattr("maistro_rsi.promotion_review._authorized_export_roots", lambda: (root,))
    with pytest.raises(ValueError, match="normalized"):
        _write_export_patch(os.path.join(root, "..", "beside"), "abc123456789", "candidate")
    assert not (tmp_path / "beside").exists()


def test_authorized_export_roots_honor_env_pathsep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RSI_WORK_ROOT / RSI_EXPORT_ROOTS entries are realpath'd into the allowlist."""
    work = tmp_path / "work"
    a = tmp_path / "a"
    b = tmp_path / "b"
    for path in (work, a, b):
        path.mkdir()
    monkeypatch.setenv("RSI_WORK_ROOT", str(work))
    monkeypatch.setenv("RSI_EXPORT_ROOTS", f"{a}{os.pathsep}{b}{os.pathsep}")
    roots = _authorized_export_roots()
    assert os.path.realpath(str(work)) in roots
    assert os.path.realpath(str(a)) in roots
    assert os.path.realpath(str(b)) in roots


def test_export_rejects_directory_outside_authorized_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Export roots are the platform temp dir plus RSI_* env allowlists."""
    monkeypatch.delenv("RSI_WORK_ROOT", raising=False)
    monkeypatch.delenv("RSI_EXPORT_ROOTS", raising=False)
    # A private directory that is not under gettempdir() — simulate by
    # shrinking the authorized set to an empty sibling allowlist.
    outside = tmp_path / "outside-exports"
    outside.mkdir()
    allow = tmp_path / "only-here"
    allow.mkdir()
    monkeypatch.setenv("RSI_EXPORT_ROOTS", str(allow))
    # Also override tempdir root so tmp_path itself is not implicitly trusted
    # when it happens to live under the real platform temp directory.
    monkeypatch.setenv("RSI_WORK_ROOT", str(allow))
    monkeypatch.setattr(
        "maistro_rsi.promotion_review._authorized_export_roots",
        lambda: (os.path.realpath(str(allow)),),
    )
    with pytest.raises(ValueError, match="authorized export root"):
        _export_patch(outside, "abc123456789", "candidate")
    assert list(outside.glob("*.patch")) == []


_LEAF = "0001-approved-abc12345.patch"


def _hook_leaf_open(
    monkeypatch: pytest.MonkeyPatch, before_open: Callable[[str, int | None], None]
) -> None:
    """Run ``before_open(path, dir_fd)`` just before the export leaf is created,
    whether it is opened relative to a directory descriptor or by full path."""
    original_open = os.open

    def hooked(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if str(os.fspath(path)).endswith(_LEAF):
            before_open(os.fspath(path), kwargs.get("dir_fd"))
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", hooked)


def test_export_refuses_leaf_symlink_created_at_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = tmp_path / "exports"
    outside = tmp_path / "outside.patch"
    outside.write_text("private patch")
    _hook_leaf_open(monkeypatch, lambda path, dir_fd: os.symlink(outside, path, dir_fd=dir_fd))
    with pytest.raises(FileExistsError):
        _export_patch(export, "abc123456789", "candidate")
    assert outside.read_text() == "private patch"


def test_export_writes_into_the_pinned_directory_when_it_is_swapped_for_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Swapping the export directory for a link after the checks cannot move
    the write: the file is created relative to the directory already opened."""
    export = tmp_path / "exports"
    export.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    moved = tmp_path / "moved"

    def swap(_path: str, _dir_fd: int | None) -> None:
        export.rename(moved)
        export.symlink_to(outside, target_is_directory=True)

    _hook_leaf_open(monkeypatch, swap)
    _export_patch(export, "abc123456789", "candidate")
    assert list(outside.iterdir()) == []
    assert (moved / _LEAF).read_text() == "candidate"


@pytest.mark.parametrize("linked", ["middle", "last"])
def test_export_refuses_a_directory_swapped_for_a_link_after_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linked: str
) -> None:
    """A component that became a link after the export path was resolved is
    refused while walking down to it, before anything is created through it."""
    root = os.path.realpath(str(tmp_path))
    monkeypatch.setattr("maistro_rsi.promotion_review._authorized_export_roots", lambda: (root,))
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "link").symlink_to(outside, target_is_directory=True)
    export_str = (
        os.path.join(root, "link", "exports") if linked == "middle" else os.path.join(root, "link")
    )
    with pytest.raises(ValueError, match="not links"):
        _write_export_patch(export_str, "abc123456789", "candidate")
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("kind", ["directory", "link-inside"])
def test_export_refuses_an_existing_patch_that_is_not_a_regular_file(
    tmp_path: Path, kind: str
) -> None:
    export = tmp_path / "exports"
    export.mkdir()
    if kind == "directory":
        (export / _LEAF).mkdir()
    else:
        (export / "real.patch").write_text("inside")
        (export / _LEAF).symlink_to(export / "real.patch")
    with pytest.raises(ValueError, match="export directory"):
        _export_patch(export, "abc123456789", "candidate")


def test_export_reuses_only_an_exact_name_match(tmp_path: Path) -> None:
    """A stem that is a suffix of another stem's export gets its own file."""
    export = tmp_path / "exports"
    first = _export_patch(export, "abc12345", "first")
    # Right suffix, but not a numbered export: never mistaken for one.
    (export / "draft-approved-c12345.patch").write_text("draft")
    second = _export_patch(export, "c12345", "second")
    assert first.name == "0001-approved-abc12345.patch"
    assert second.name == "0003-approved-c12345.patch"
    assert second.read_text() == "second"
    assert _export_patch(export, "c12345", "again") == second


@pytest.mark.parametrize("spelling", ["dot-dot", "root"])
def test_export_needs_a_named_export_directory(tmp_path: Path, spelling: str) -> None:
    """Only the parent is resolved, so the export directory must have a real name."""
    export = tmp_path / "x" / ".." if spelling == "dot-dot" else Path(tmp_path.anchor)
    with pytest.raises(ValueError, match="named directory"):
        _export_patch(export, "abc123456789", "candidate")
